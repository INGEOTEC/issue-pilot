#!/usr/bin/env python3
"""Register a local completion observer after a successful Codex detach."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import time

import issues_state as runs
import pilot_config
from pilot_host import shell_host

INTERVAL = 60
RETRIES = 5
RETRY_DELAY = 0.2
STATUS = "$issue-pilot-status"
MANUAL = f"Follow the run with {STATUS}."
ITEM = re.compile(r"(?:fix-)?[0-9]{1,12}")
GENERATION = re.compile(r"[a-f0-9]{32}")
DRIVER_TAIL_BYTES = 8192


def read_object(path):
    data = json.loads(path.read_text())
    if not isinstance(data, dict):
        raise ValueError("expected an object")
    return data


class Launch:
    """The observer follows one pointer and one PID, unlike the manual wait."""

    def __init__(self, root, pid, generation):
        self.root = root
        self.pid = pid
        self.generation = generation
        self.pointer_file = runs.driver_pointer_path(root)
        self.state_file = runs.state_path(root)
        self.report_file = runs.watch_report_path(self.pointer_file, generation)
        self.registration = self.pointer_file.with_suffix(f".watch-{generation}")
        self.pointer = read_object(self.pointer_file)
        self.pid_file = Path(self.pointer["log"]).parent / "driver.pid"

    def current(self, sleep=time.sleep):
        """Treat a readable replacement as final. Retry transient file errors."""
        for _ in range(RETRIES):
            try:
                if read_object(self.pointer_file) != self.pointer:
                    return False
                return int(self.pid_file.read_text()) == self.pid
            except (OSError, ValueError):
                sleep(RETRY_DELAY)
        return False

    def final_state(self, sleep=time.sleep):
        for _ in range(RETRIES):
            try:
                state = read_object(self.state_file)
                if (state.get("driver_generation") == self.generation
                        and state.get("branch") == self.pointer["branch"]
                        and state.get("repo_root") == self.root
                        and isinstance(state.get("status"), dict)
                        and isinstance(state.get("plan"), list)):
                    return state
            except (OSError, ValueError):
                pass
            sleep(RETRY_DELAY)
        return None

    def driver_tail(self):
        # Read at most one bounded suffix. Only recognize fixed driver messages
        # and numeric fields. Neither the log nor the model's reason is relayed.
        try:
            with Path(self.pointer["log"]).open("rb") as log:
                log.seek(max(0, os.fstat(log.fileno()).st_size - DRIVER_TAIL_BYTES))
                return log.read(DRIVER_TAIL_BYTES).decode(errors="replace")
        except OSError:
            return ""


def driver_alive(pid):
    if not runs.pid_alive(pid):
        return False
    # Some container init processes leave orphaned children as zombies.
    if sys.platform.startswith("linux"):
        try:
            return not Path(f"/proc/{pid}/stat").read_text().rsplit(") ", 1)[1].startswith("Z ")
        except FileNotFoundError:
            return False
        except (OSError, IndexError):
            pass
    return True


def notifier():
    if sys.platform == "darwin":
        apple_script = shutil.which("osascript")
        if apple_script:
            return [apple_script, "-e", "on run argv",
                    "-e", "display notification (item 1 of argv) with title (item 2 of argv)",
                    "-e", "end run", "--"]
    notify_send = shutil.which("notify-send")
    if notify_send:
        return [notify_send, "--"]
    return None


def dispatch(command, message):
    if command is None:
        return "no desktop notifier available"
    # osascript takes the message first, notify-send takes the title first.
    args = [message, "issue-pilot"] if command[1] == "-e" else ["issue-pilot", message]
    try:
        out = subprocess.run(command + args, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             timeout=runs.NOTIFY_TIMEOUT)
    except subprocess.TimeoutExpired:
        return "notifier timed out; delivery unknown"
    except OSError:
        return "could not start the desktop notifier"
    if out.returncode:
        return f"desktop notifier exited {out.returncode}; delivery unknown"
    return "desktop notifier accepted the request; visibility unverified"


def item_summary(items):
    shown = ", ".join(runs.label(item) for item in items[:5])
    return f"{shown} and {len(items) - 5} more" if len(items) > 5 else shown


def known_block_reason(reason):
    repeated = re.match(
        r"two consecutive sessions ended without changing anything \(exit ([0-9]{1,3})\)",
        reason)
    if repeated:
        return f"two sessions made no progress (exit {repeated[1]})"
    exhausted = re.match(r"([0-9]{1,4}) sessions ended without marking the issue done;", reason)
    if exhausted:
        return f"{exhausted[1]} sessions ended before marking the item done"
    return f"see {STATUS} for the recorded cause"


def terminal_report(launch, state, tail):
    exit_line = re.search(
        rf"(?m)^issue-pilot driver {launch.generation} exited ([0-9]{{1,3}})$", tail)
    code = int(exit_line[1]) if exit_line else None
    report = {
        "generation": launch.generation,
        "branch": launch.pointer["branch"],
        "started_at": launch.pointer["started_at"],
        "driver": {"pid": launch.pid, "exit_code": code},
        "version": pilot_config.running_copy()[1],
        "initialised": state is not None,
        "done": [], "pending": [], "blocked": [],
        "next": STATUS,
    }
    if state is None:
        cause = "Driver stopped before its run state was available"
        if code is not None:
            cause += f" (exit {code})"
    else:
        for field in ("engine", "model", "effort"):
            report[field] = state.get(field)
        for item, status in state["status"].items():
            if ITEM.fullmatch(item) and isinstance(status, str) and status in (
                    "done", "pending", "blocked"):
                report[status].append(item)
        if report["blocked"]:
            blocked = state.get("blocked") or {}
            reason = known_block_reason(str(blocked.get("reason", ""))[:240])
            cause = runs.stop_message({
                "blocked": {"issue": report["blocked"][0], "reason": reason}})
            report["next"] = "issues_run.sh --resume --detach"
        elif re.search(r"(?m)^stopping: the usage guard halted this run -- ", tail):
            cause = "The usage guard halted the run"
        elif report["pending"] or code != 0:
            cause = ("Driver stopped unexpectedly" if code is None
                     else f"Driver stopped (exit {code})")
            if report["pending"]:
                cause += f" with {item_summary(report['pending'])} pending"
            if re.search(r"(?m)^publishing failed; staying on ", tail):
                report["next"] = "issues_run.sh --fix --detach"
            elif code == 78:
                cause += "; check the engine settings and prerequisites"
        else:
            cause = runs.stop_message(state)
            pr = state.get("pull_request")
            if not pr:
                report["next"] = "$issue-pilot-pr or $issue-pilot-fix"
            elif not pr.get("closes_automatically"):
                report["next"] = "$issue-pilot-close after merging"
    report["outcome"] = cause
    return report


def save_report(launch, report, delivery):
    runs.write_atomic(launch.report_file, json.dumps({**report, "delivery": delivery}, indent=2))


def observe(launch, interval=INTERVAL, sleep=time.sleep):
    while launch.current(sleep):
        if not driver_alive(launch.pid):
            break
        sleep(interval)
    else:
        return

    state = launch.final_state(sleep)
    report = terminal_report(launch, state, launch.driver_tail())
    if not launch.current(sleep):
        return
    # The registration remains held until this receipt is written. If delivery
    # is uncertain, another invocation must not submit the same notice again.
    save_report(launch, report, "desktop delivery outcome unknown")
    if not launch.current(sleep):
        return
    message = f"{report['outcome']}. Next: {report['next']}."
    delivery = dispatch(notifier(), message)
    if launch.current(sleep):
        save_report(launch, report, delivery)


def register(launch):
    if not launch.current():
        print(f"Driver was replaced. {MANUAL}")
        return
    try:
        fd = os.open(launch.registration, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        print(f"Completion observer already registered. {MANUAL}")
        return
    os.close(fd)
    spawned = False
    try:
        try:
            previous = read_object(launch.report_file)
        except (OSError, ValueError):
            previous = {}
        if previous.get("generation") == launch.generation:
            print(f"Completion notice already processed. {MANUAL}")
            return
        command = notifier()
        # As with the detached driver, ignore HUP as well as leaving the
        # caller's process group. No inherited pipes keep the tool open.
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "observe",
                          str(launch.pid), launch.generation, "--repo-root", launch.root],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
        spawned = True
        if command:
            print(f"Completion mode: desktop alert where available. {MANUAL}")
        else:
            print(f"Completion mode: manual status (no desktop notifier available). {MANUAL}")
    finally:
        if not spawned:
            launch.registration.unlink(missing_ok=True)


def registration_required():
    return shell_host() == "codex" and os.environ.get("ISSUE_PILOT_RUN") != "1"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("register", "observe"))
    parser.add_argument("pid", type=int)
    parser.add_argument("generation")
    parser.add_argument("--repo-root")
    args = parser.parse_args()

    if args.action == "register":
        if not registration_required():
            return 0
        root = pilot_config.repo_root()
        if not pilot_config.load(root)["watch"]:
            print(f"Completion notices disabled. {MANUAL}")
            return 0
        if os.name != "posix" or not hasattr(signal, "SIGHUP"):
            print(f"Completion mode: manual status (observer unavailable). {MANUAL}")
            return 0
    else:
        root = args.repo_root

    if args.pid <= 0 or not GENERATION.fullmatch(args.generation):
        return 1
    registration = runs.driver_pointer_path(root).with_suffix(f".watch-{args.generation}")
    try:
        launch = Launch(root, args.pid, args.generation)
        if (launch.pointer.get("generation") != args.generation
                or launch.pointer.get("pid") != args.pid):
            if args.action == "register":
                print(f"Driver was replaced. {MANUAL}")
            return 0
        if args.action == "register":
            register(launch)
        else:
            observe(launch)
    except (OSError, KeyError, ValueError):
        return 1
    finally:
        if args.action == "observe":
            registration.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
