#!/usr/bin/env python3
"""Run state for issue-pilot, kept on disk so it survives `/clear`.

A run spans several Claude Code conversations on purpose -- that is the whole
point of the tool -- so nothing about it can live in the conversation.  The plan,
which issue is next, what phase 1 was told, which commits closed what and why a
run stopped all live in one JSON file per repository, under
`$ISSUE_PILOT_HOME/state` (`~/.claude/issue-pilot/state` by default).

Subcommands
  init <issues...> [--branch B] [--base-branch B] [--base-commit SHA] [--repo R] [--notes TEXT]
        Builds the plan (issues_plan.py) and stores it, together with the
        commit of the base branch the run branch was cut from.
  fix-add --description-file PATH [--issues N [N ...]] [--notes]
        Appends a review fix (`fix-<k>`) to the plan, as a pending item of its
        own.  Refused while an issue is not done, while the run is blocked,
        when a named issue is not in the run, or when the description is empty;
        and, once a pull request is recorded, unless fix-gate accepts it.  On a
        pull request whose checks fail the fix carries the evidence
        (`fix.pull_request`, and the failing checks and their log tails
        appended to its description).  No flag chooses between those two: it is
        read from the state and from GitHub.
        `--notes` says the request is the notes left in the files (an empty
        /issue-pilot:fix), not words: it is passed by commands/fix.md, never
        typed.  Only with it is there a way in when no run is open (see
        fix-gate): the state is replaced by a standalone run, a plan whose only
        item is `fix-1`, with no issues, on a branch named
        `<branch_prefix>-fix-<UTC timestamp>` that issues_run.sh --fix cuts from
        the recorded `base_commit`.  With it, fix-add is also refused unless
        `notes_marker` is set and notes_scan finds a note at the commit the fix
        starts from (the local base branch, or the run branch in review mode), so
        that a standalone run exists only because there were notes; `--issues` is
        refused in the standalone case.
  fix-gate [--notes]
        The decision fix-add takes, without adding anything.  Prints
        `{"mode": "review"}` (no pull request recorded) or
        `{"mode": "pr_failure", "pull_request": {...}}` (the recorded pull
        request is open, at the run branch's commit, with a failing check; the
        logs are left out) and exits 0.  With `--notes` it can also print
        `{"mode": "standalone"}`: there is no open run (no state file, a run that
        landed with merge, push or branch, or one whose pull request GitHub
        reports merged or closed), and an empty request attended from notes
        starts one.  Without `--notes` those three cases are refusals (a fix
        with text needs a plan and a run before it), and with it `pr_failure`
        is refused (failing checks need the finding in words).  A refusal prints
        `error: <message>` on stderr and `{"mode": "refused", "reason": "<code>"}`
        on stdout, and exits 2 (1, with only the message, when there is no state
        and no `--notes`).  Both commands call the same function, so they cannot
        disagree.
  fix-publish
        After the driver applied fixes that came from a pull request's failing
        checks: pushes the run branch to origin (by refspec, never forced) and
        posts ONE comment on the pull request, generated here -- a line per
        fix with its id, title, commit and the checks it addressed.  Records
        what was pushed and commented on each fix (`fix.published`), so it is
        idempotent: after a failed comment it pushes again (a no-op) and only
        then comments.  Exits 0 once it pushed and commented, 3 (as `next` does
        for "nothing left") with `nothing to publish` on stdout when nothing was
        waiting, so the driver tells the two apart without reading prose; 2
        while an item is not done or the run is blocked, 1 when the push or the
        comment fails (the push stays recorded).
  next  Prints the next pending item (an issue number or `fix-<k>`) and
        whether the conversation must be cleared before starting it.  Exits 3
        when the run is finished.
  engine --model M --effort E [--engine NAME] [--pinned]   Records the model and
        effort level the run's sessions are being launched on, and the engine
        (the CLI that runs them); claude is stored as no engine at all.  With
        --pinned (the run was started with `issues_run.sh --engine`) the engine
        is stored even when it is claude, with `engine_pinned: true`, so that
        --resume and --fix stay on it whatever the settings say; the key is
        stored only then.  `status` names the engine when it is not claude, or
        when it is pinned; a state with none recorded means claude.
  attempt <id> [--undo]        Records another attempt on an issue or fix.
        --undo takes one back (never below zero): the driver uses it when a
        session was refused before it could do anything (a model the CLI does
        not offer), which is not an attempt.
  session <uuid>              Records the conversation the run is currently in.
  done <id> [--commit SHA]     Marks an issue or fix implemented.
  block <id> [--reason TEXT]   Marks an issue or fix blocked; the run stops there.
  unblock [id]  Clears the blocked flag and puts the blocked item back to
        pending, so `next` hands it out again.  With no argument it reopens
        whatever is currently blocked.
  pr <url> --number N --base B [--closes-automatically] [--kind K] [--head SHA]
        Records the pull request that closes the run, or -- with --kind merge,
        push or branch, and a one-line description in place of the URL -- the
        landing that closed it instead.
  show  Dumps the whole state as JSON.
  status  The same thing for a human: what is done, what is next, what stopped.
  quick The fast answer while a run is going: is the driver alive, how far it
        got and whether the usage guard has paused or halted it.  Reads only
        driver.pid and the guard's halt file and log tail; no network.
  report  What /issue-pilot:status shows.  While the driver is running it is
        `report     : quick` followed by `quick`; otherwise `report     : full`
        followed by `status`, the usage guard's --check, and the tails of
        driver.log and of the latest session log.
  wait [--interval SECONDS]
        Blocks while the detached driver is alive, looking at driver.pid every
        SECONDS (60 by default), then sends a best-effort desktop notification
        and prints the full report.  /issue-pilot:run and /issue-pilot:fix run
        it as a background command, so the conversation that started the run is
        woken up once, when the run stops, at no cost in model turns while it
        goes.  With no driver.pid there is nothing to wait for: it says so and
        prints the full report at once.  If the driver stops without the state ever
        naming its branch (it died before initialising the run) it says so, prints
        the tail of that driver's log, notifies, and exits 1.
  driver-pointer [--branch B --pid N --log PATH]
        `issues_run.sh --detach` records which driver it launched (branch, pid,
        log, start time) in `state/issues-driver-<slug>.json`, next to the state
        file, with all three options.  With none it prints the pointer as JSON,
        and exits 1 when there is none.  `quick`, `report` and `wait` resolve
        the driver from it rather than from the branch the state names, which
        until the child has initialised its run is still the previous run's.
        Without a pointer (a run detached by an older version) they look at
        `logs/<state branch>/driver.pid` as they always did.
  path  Prints the state file for this repository.

Where `<id>` appears, it is either an issue number or a review fix id
(`fix-1`, `fix-2`, ...); `status`, `attempts` and `commits` are keyed by the
same string either way.
"""
import argparse
import datetime
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import notes_scan  # noqa: E402
import pilot_config  # noqa: E402
import pr_checks  # noqa: E402

MARKS = {"done": "+", "pending": ".", "blocked": "!"}
FIX_ID = re.compile(r"^fix-(\d+)$")


def parse_key(text):
    """An issue number as `int`, or a `fix-<k>` id kept as `str`."""
    text = str(text)
    if FIX_ID.match(text):
        return text
    return int(text)


def item_key(text):
    """argparse `type=` for a positional that accepts either form."""
    try:
        return parse_key(text)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"{text!r} is not an issue number or a fix id (fix-<k>)")


def sort_key(item):
    """Issues before fixes, each in their own numeric order."""
    return (0, item) if isinstance(item, int) else (1, item)


def label(n):
    """`#4` for an issue, `fix-2` for a review fix."""
    return str(n) if str(n).startswith("fix-") else f"#{n}"


def now():
    return datetime.datetime.now(datetime.timezone.utc).replace(
        microsecond=0).isoformat()


def repo_slug(root=None):
    # The rule lives in pilot_config so the notes path and this file's name
    # cannot drift apart.
    return pilot_config.repo_slug(root)


def write_atomic(path, text):
    """Write `text` to `path` so a concurrent reader never sees a partial file.

    `Path.write_text` truncates the file and then writes it, so a `report` or
    a `wait` reading the state at the wrong instant found it empty (review fix-2:
    the CI failure of a `report` run during a detached driver's update).  The text
    goes to a file of its own in the same directory -- same filesystem, a name
    unique to this process -- and `os.replace` swaps it in: a reader sees the
    previous complete file or the new complete one.  It does not serialise two
    writers that read-modify-write at once; that is not what it is for.
    """
    path = pathlib.Path(path)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def state_path(root=None):
    return pilot_config.state_dir() / f"issues-run-{repo_slug(root)}.json"


def driver_pointer_path(root=None):
    """Next to the state file: which driver was launched last, by whom."""
    return pilot_config.state_dir() / f"issues-driver-{repo_slug(root)}.json"


def watch_report_path(pointer_path, generation):
    return pointer_path.with_suffix(f".watch-{generation}.json")


def branch_log_dir(branch):
    return pilot_config.home() / "logs" / (branch or "run")


def log_dir(state):
    d = branch_log_dir(state.get("branch"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def write_driver_pointer(branch, pid, log, generation=None):
    pointer = {"branch": branch, "pid": pid, "log": str(log),
               "started_at": now()}
    if generation:
        pointer["generation"] = generation
    write_atomic(driver_pointer_path(), json.dumps(pointer, indent=2))
    return pointer


def read_driver_pointer():
    """The pointer `--detach` left, or None when missing or unreadable."""
    try:
        pointer = json.loads(driver_pointer_path().read_text())
    except (OSError, ValueError):
        return None
    return pointer if isinstance(pointer, dict) and pointer.get("branch") else None


def driver(state):
    """(pid, running, branch) for a detached run, or None if never detached.

    The driver is the one the pointer names when there is a pointer -- the state
    file only describes a run once the child has initialised it, and until then
    it still describes the previous one.  Without a pointer (a run detached by an
    older version) it is the driver of the branch the state names.  Either way
    the pid is read again from that branch's `driver.pid` on every call, because
    `--resume` and `--fix` start a new driver with a new pid.

    `os.kill(pid, 0)` is the portable way to ask; a recycled pid can make this
    say "running" about somebody else's process, which is a good deal better
    than the alternative of not reporting it at all.
    """
    pointer = read_driver_pointer()
    if pointer:
        branch = pointer["branch"]
        pid_file = branch_log_dir(branch) / "driver.pid"
    else:
        branch = state.get("branch")
        pid_file = log_dir(state) / "driver.pid"
    if not pid_file.exists():
        return None
    try:
        pid = int(pid_file.read_text().strip())
    except ValueError:
        return None
    return pid, pid_alive(pid), branch


def pid_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


GUARD_TAIL_BYTES = 64 * 1024
GUARD_PAUSE = re.compile(
    r"^(\S+) throttling: (\S+) window at (\d+)% >= \d+%, sleeping (\d+)s")


def guard_halt_file():
    return pilot_config.home() / "usage-guard.halt"


def guard_log_file():
    return pilot_config.home() / "usage-guard.log"


def guard_state(at=None):
    """What the usage guard is doing, from the files it leaves; no probe.

    `halted -- <reason>` while `usage-guard.halt` exists.  `paused until ...`
    when the last `throttling:` / `resuming after wait` line of the log is a
    `throttling:` whose sleep has not ended.  `ok` otherwise.  The log is shared
    by every session under the home, which is right: the windows are
    account-wide, so a pause logged by any of them holds this run too.
    """
    halt = guard_halt_file()
    if halt.exists():
        return f"halted -- {halt.read_text().strip() or 'no reason recorded'}"
    log = guard_log_file()
    try:
        with open(log, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - GUARD_TAIL_BYTES))
            tail = fh.read().decode("utf-8", "replace")
    except OSError:
        return "ok"
    lines = tail.splitlines()
    if size > GUARD_TAIL_BYTES:
        lines = lines[1:]  # the first line is cut in the middle
    for line in reversed(lines):
        if " resuming after wait" in line:
            return "ok"
        m = GUARD_PAUSE.match(line)
        if not m:
            continue
        try:
            start = datetime.datetime.strptime(
                m.group(1), "%Y-%m-%dT%H:%M:%SZ").replace(
                    tzinfo=datetime.timezone.utc)
        except ValueError:
            return "ok"
        until = start + datetime.timedelta(seconds=int(m.group(4)))
        current = at or datetime.datetime.now(datetime.timezone.utc)
        if until <= current:
            return "ok"
        return (f"paused until {until:%Y-%m-%d %H:%M:%S} UTC "
                f"({m.group(2)} at {m.group(3)}%)")
    return "ok"


def load():
    p = state_path()
    if not p.exists():
        sys.exit(f"no run in progress ({p} does not exist); run `init` first")
    return json.loads(p.read_text())


def load_or_none():
    """The state, or None when this repository has no run state at all."""
    p = state_path()
    return json.loads(p.read_text()) if p.exists() else None


def has_issues(state):
    """Whether the plan has any issue; a standalone fix run has only fixes."""
    return any(isinstance(item["issue"], int) for item in state["plan"])


def save(state):
    state["updated_at"] = now()
    write_atomic(state_path(),
                 json.dumps(state, indent=2, ensure_ascii=False))


def cmd_init(args):
    cmd = [sys.executable, str(HERE / "issues_plan.py")]
    if args.repo:
        cmd += ["--repo", args.repo]
    cmd += [str(n) for n in args.issues]
    out = subprocess.run(cmd, capture_output=True, text=True)
    if out.returncode != 0:
        sys.exit(out.stderr.strip())
    plan = json.loads(out.stdout)
    state = {
        "repo_root": pilot_config.repo_root(),
        "repo": args.repo,
        "branch": args.branch,
        "base_branch": args.base_branch,
        "base_commit": args.base_commit or None,
        "notes": args.notes or "",
        "plan": plan["plan"],
        "status": {str(n): "pending" for n in plan["issues"]},
        "attempts": {str(n): 0 for n in plan["issues"]},
        "session": None,
        "commits": {},
        "blocked": None,
        "created_at": now(),
    }
    save(state)
    print(json.dumps(state, indent=2, ensure_ascii=False))


REFUSAL_HINTS = {
    "merged": "the pull request is already merged, so the run is over; plan new "
              "work with /issue-pilot:plan",
    "closed": "the pull request is closed, so the run is over; plan new work "
              "with /issue-pilot:plan",
    "pending": "the checks of the pull request are still running and none has "
               "failed; try again when they finish",
    "not_failing": "no check of the pull request is failing; a finding of "
                   "another kind goes in by hand",
    "no_checks": "the pull request has no checks, so nothing is failing; a "
                 "finding of another kind goes in by hand",
}


def local_head_of(state):
    """The commit the run branch is at in the repository, or None."""
    if not state.get("branch"):
        return None
    out = subprocess.run(
        ["git", "-C", state.get("repo_root") or ".", "rev-parse", "--verify", "-q",
         f"refs/heads/{state['branch']}^{{commit}}"],
        capture_output=True, text=True)
    return (out.stdout.strip() or None) if out.returncode == 0 else None


def fix_gate(state, notes=False):
    """Decide whether a review fix may be added: `(mode, code, message, evidence)`.

    `mode` is `review` (no pull request recorded: the plain path),
    `pr_failure` (the recorded pull request is open, at the run branch's commit,
    with a failing check; `evidence` says which), `standalone` or `refused`,
    with a `code` and a `message` that says what to do.  The one place this is
    decided: fix-add and fix-gate both call it.

    `notes` says the request is the notes left in the files, not words.  A fix
    with text needs a plan and a run before it: with no open run (`state` is
    None, the run landed with merge, push or branch, or GitHub reports its pull
    request merged or closed) it is refused, as it always was.  Notes are the
    one way in then, and the mode is `standalone`: the fix starts a run of its
    own.  And failing checks need the finding in words, so `pr_failure` is
    refused for notes.
    """
    if state is None:
        # (Only reachable with `notes`: without it the caller needs a run.)
        return "standalone", None, None, None

    issue_numbers = {item["issue"] for item in state["plan"]
                     if isinstance(item["issue"], int)}
    not_done = sorted(n for n in issue_numbers if state["status"][str(n)] != "done")
    if not_done:
        return ("refused", "not_done",
                "fix-add is refused while an issue is not done yet: " +
                ", ".join(f"#{n}" for n in not_done), None)

    if state.get("blocked"):
        return ("refused", "blocked",
                "fix-add is refused while the run is blocked; "
                "resolve or unblock it first.", None)

    pr = state.get("pull_request")
    if not pr:
        return "review", None, None, None

    if pr.get("kind", "pull_request") != "pull_request":
        if notes:
            # The run is over: notes found now start a run of their own.
            return "standalone", None, None, None
        return ("refused", "landed",
                "fix-add is refused once the run is landed (" +
                f"{pr.get('kind')}); what was published would no longer "
                "describe the branch.", None)

    pending = [item["issue"] for item in state["plan"]
               if (item.get("fix") or {}).get("pull_request")
               and state["status"][str(item["issue"])] == "pending"]
    if pending:
        return ("refused", "fix_pending",
                f"{label(pending[0])} still has to correct the failing checks of the "
                "pull request; apply it with issues_run.sh --fix first.", None)

    # Correcting review finding (review fix-1): a done fix that was applied
    # locally but not yet pushed and commented leaves the run branch ahead of
    # the pull request, which would read as a head mismatch and send the user to
    # push by hand.  The way out is the driver, which records what it published.
    unpublished = publishable(state)
    if unpublished:
        return ("refused", "fix_unpublished",
                f"{label(unpublished[0]['issue'])} is applied but not yet published to pull "
                f"request #{pr.get('number')}; issues_run.sh --fix pushes the branch and "
                "comments on it (do not push by hand).", None)

    if not pr.get("number"):
        return ("refused", "gh_failed",
                f"the pull request {pr.get('url')} was recorded without a number, "
                "so its checks cannot be looked at.", None)
    local = local_head_of(state)
    result = pr_checks.inspect(pr["number"], local)
    verdict = result["verdict"]
    if verdict == "failing":
        if notes:
            return ("refused", "notes_pr_failure",
                    f"pull request #{pr['number']} has failing checks, and a fix on them "
                    "needs the finding in words: give it to /issue-pilot:fix instead of "
                    "attending notes.", None)
        return "pr_failure", None, None, result
    if verdict in ("merged", "closed") and notes:
        # As over as a landed run.  An open pull request never gets here.
        return "standalone", None, None, None
    if verdict == "head_mismatch":
        message = (f"the pull request #{pr['number']} is at {result['head']} but the "
                   f"local run branch {state.get('branch')} is at {local or 'no commit'}; "
                   "push or pull first, so the checks describe the code the fix starts from.")
    elif verdict == "gh_failed":
        message = f"GitHub could not be asked about pull request #{pr['number']}: {result['error']}"
    else:
        message = f"pull request #{pr['number']}: {REFUSAL_HINTS[verdict]}."
    return "refused", verdict, message, None


def refuse(message):
    print(f"error: {message}", file=sys.stderr)
    sys.exit(2)


def cmd_fix_gate(args):
    # With no `--notes` a missing state is `load()`'s "no run in progress", as ever.
    mode, code, message, evidence = fix_gate(
        load_or_none() if args.notes else load(), notes=args.notes)
    if mode == "refused":
        print(json.dumps({"mode": "refused", "reason": code}))
        refuse(message)
    payload = {"mode": mode}
    if mode == "pr_failure":
        payload["pull_request"] = pr_checks.without_logs(evidence)
    print(json.dumps(payload, indent=2, ensure_ascii=False))


def git_output(root, *argv):
    """stdout of a git command in `root`, or None when it fails."""
    out = subprocess.run(["git", "-C", root, *argv], capture_output=True, text=True)
    return out.stdout.strip() if out.returncode == 0 else None


def require_notes(ref, what):
    """Refuse (exit 2) unless `notes_marker` is set and `ref` has a note.

    `what` names the ref in the message.  Called by fix-add before anything is
    written, so that a run which exists only because there were notes cannot be
    started on no notes by a command file that forgot to look.
    """
    cfg = pilot_config.load()
    marker = cfg.get("notes_marker")
    if not isinstance(marker, str) or not marker.strip():
        refuse("--notes needs `notes_marker` set in .issue-pilot.json: without it "
               "nothing says what a note looks like, and an empty request is not a request.")
    try:
        found = notes_scan.scan(marker, ref, pilot_config.repo_root(),
                                notes_scan.excluded_paths(cfg))
    except RuntimeError as exc:
        refuse(f"could not look for notes ({marker}) in {what}: {exc}")
    if not found:
        refuse(f"no note ({marker}) was found in {what}, so there is nothing to attend; "
               "give the finding in words instead.")


def standalone_state(description, issues):
    """The state of a run that has no issues, only `fix-1`; shaped like init's.

    Nothing is created in git: the driver cuts the branch (issues_run.sh --fix)
    from `base_commit`, which is the commit the local base branch is at now.
    The command that calls this synced the base a moment before, so that is
    what is on the remote.
    """
    if issues:
        refuse("--issues names issues of a run, and there is none open: this "
               "fix starts a run of its own, with no issue in it.")
    cfg = pilot_config.load()
    root = pilot_config.repo_root()
    base = pilot_config.resolve_base_branch(cfg)
    base_commit = git_output(root, "rev-parse", "--verify", "-q",
                             f"refs/heads/{base}^{{commit}}")
    if not base_commit:
        refuse(f"there is no local branch {base} to start the fix from; check "
               "it out (or run /issue-pilot:init) and try again.")
    require_notes(base_commit, f"the base branch {base} ({base_commit[:9]})")
    branch = pilot_config.fix_branch_name(cfg)
    if git_output(root, "rev-parse", "--verify", "-q", f"refs/heads/{branch}"):
        refuse(f"the branch {branch} already exists; try again in a second.")
    fid = "fix-1"
    return {
        "repo_root": root,
        "repo": None,
        "branch": branch,
        "base_branch": base,
        "base_commit": base_commit,
        "notes": "",
        "standalone": True,
        "plan": [{
            "issue": fid,
            "title": description.splitlines()[0][:70],
            "depends_on": [],
            "clear_before": True,
            "fix": {"description": description, "issues": [], "added_at": now()},
        }],
        "status": {fid: "pending"},
        "attempts": {fid: 0},
        "session": None,
        "commits": {},
        "blocked": None,
        "created_at": now(),
    }


def cmd_fix_add(args):
    state = load_or_none() if args.notes else load()
    mode, _, message, evidence = fix_gate(state, notes=args.notes)
    if mode == "refused":
        refuse(message)

    if mode == "standalone":
        description = args.description_file.read_text().strip()
        if not description:
            refuse(f"{args.description_file} is empty.")
        state = standalone_state(description, args.issues)
        save(state)
        print("fix-1")
        return

    if args.notes:
        # The run branch is where the fix will be made, so that is where the notes are.
        require_notes(local_head_of(state) or "refs/heads/" + str(state.get("branch")),
                      f"the run branch {state.get('branch')}")

    issue_numbers = {item["issue"] for item in state["plan"]
                     if isinstance(item["issue"], int)}
    issues = sorted(set(args.issues or []))
    unknown = [n for n in issues if n not in issue_numbers]
    if unknown:
        refuse("not part of this run: " +
               ", ".join(f"#{n}" for n in unknown))

    description = args.description_file.read_text().strip()
    if not description:
        refuse(f"{args.description_file} is empty.")

    existing = [int(FIX_ID.match(item["issue"]).group(1)) for item in state["plan"]
               if isinstance(item["issue"], str) and FIX_ID.match(item["issue"])]
    fid = f"fix-{max(existing, default=0) + 1}"

    item = {
        "issue": fid,
        "title": description.splitlines()[0][:70],
        "depends_on": issues,
        "clear_before": not issues,
        "fix": {
            "description": description,
            "issues": issues,
            "added_at": now(),
        },
    }
    if mode == "pr_failure":
        # What the pull request's checks reported, so the session that applies
        # the fix has it in `next` and never has to ask GitHub.
        item["fix"]["pull_request"] = evidence
        item["fix"]["description"] = description + "\n\n" + pr_checks.render(evidence)
    state["plan"].append(item)
    state["status"][fid] = "pending"
    state["attempts"][fid] = 0
    save(state)
    print(fid)


PUBLISH_NOTHING = 3   # fix-publish's exit status when nothing was waiting
PUBLISH_ATTRIBUTION = "🤖 Generated with [Claude Code](https://claude.com/claude-code)"


def publishable(state):
    """The done fixes that came from a pull request and are not commented on yet."""
    return [item for item in state["plan"]
            if (item.get("fix") or {}).get("pull_request")
            and state["status"][str(item["issue"])] == "done"
            and not (item["fix"].get("published") or {}).get("commented")]


def publish_comment(state, items):
    """The body of the one comment a publish posts, generated here, not written."""
    lines = ["Pushed the following fixes for the failing checks of this pull request:", ""]
    for item in items:
        fid = str(item["issue"])
        commit = (state.get("commits") or {}).get(fid)
        checks = ", ".join(pr_checks.label_of(c) for c in item["fix"]["pull_request"]["checks"])
        lines.append(f"- **{fid}**: {item['title']} (commit `{(commit or 'unknown')[:9]}`); "
                     f"addresses: {checks}")
    lines += ["", "The checks of the new commit have not been waited for.", "",
              PUBLISH_ATTRIBUTION]
    return "\n".join(lines) + "\n"


def cmd_fix_publish(args):
    state = load()
    not_done = [label(i["issue"]) for i in state["plan"]
                if state["status"][str(i["issue"])] != "done"]
    if not_done:
        refuse("fix-publish is refused while an item is not done: " + ", ".join(not_done))
    if state.get("blocked"):
        refuse("fix-publish is refused while the run is blocked; resolve or unblock it first.")
    items = publishable(state)
    if not items:
        print("nothing to publish")
        sys.exit(PUBLISH_NOTHING)

    root, branch = state.get("repo_root") or ".", state["branch"]
    push = subprocess.run(
        ["git", "-C", root, "push", "origin", f"refs/heads/{branch}:refs/heads/{branch}"],
        capture_output=True, text=True)
    if push.returncode != 0:
        print(f"error: git push origin {branch} failed:\n{(push.stderr or push.stdout).strip()}",
              file=sys.stderr)
        sys.exit(1)
    head = local_head_of(state)
    for item in items:
        item["fix"]["published"] = {"head": head, "pushed_at": now()}
    save(state)

    number, url = state["pull_request"].get("number"), state["pull_request"].get("url")
    with tempfile.TemporaryDirectory() as tmp:
        body = pathlib.Path(tmp) / "comment.md"
        body.write_text(publish_comment(state, items))
        comment = subprocess.run(["gh", "pr", "comment", str(number), "--body-file", str(body)],
                                 capture_output=True, text=True, cwd=root)
    if comment.returncode != 0:
        print(f"error: gh pr comment on #{number} failed:\n"
              f"{(comment.stderr or comment.stdout).strip()}", file=sys.stderr)
        sys.exit(1)
    for item in items:
        item["fix"]["published"]["commented"] = True
    save(state)
    print(f"pushed {branch} and commented on {url}")


def cmd_next(args):
    state = load()
    if state.get("blocked"):
        print(json.dumps({"finished": True, "blocked": state["blocked"]}, indent=2))
        sys.exit(3)
    for item in state["plan"]:
        if state["status"][str(item["issue"])] == "pending":
            payload = {
                "issue": item["issue"],
                "title": item["title"],
                "depends_on": item["depends_on"],
                "clear_before": item["clear_before"],
                "branch": state["branch"],
                "notes": state["notes"],
                "attempts": state.get("attempts", {}).get(str(item["issue"]), 0),
                "remaining": [i["issue"] for i in state["plan"]
                              if state["status"][str(i["issue"])] == "pending"],
            }
            if item.get("fix"):
                payload["fix"] = item["fix"]
            print(json.dumps(payload, indent=2, ensure_ascii=False))
            return
    print(json.dumps({"finished": True, "blocked": None}, indent=2))
    sys.exit(3)


def cmd_engine(args):
    state = load()
    state["model"] = args.model
    state["effort"] = args.effort
    # Absent means claude, so a Claude run's state is what it always was and
    # a run moved back to claude does not keep a stale copilot.
    # A run started with --engine is pinned: it has to say claude out loud, since
    # "no engine" is what lets a setting move a run to the other CLI on --resume.
    if args.engine and (args.engine != "claude" or args.pinned):
        state["engine"] = args.engine
    elif args.engine:
        state.pop("engine", None)
    if args.pinned and args.engine:
        state["engine_pinned"] = True
    else:
        state.pop("engine_pinned", None)
    if args.driver_generation:
        state["driver_generation"] = args.driver_generation
    else:
        state.pop("driver_generation", None)
    save(state)
    print(f"engine recorded: model={args.model} effort={args.effort}")


def cmd_session(args):
    if args.clear == (args.uuid is not None):
        sys.exit("error: session takes an id, or --clear, not both and not neither")
    state = load()
    # --clear: the engine could not learn the id Codex gave the conversation, so
    # the next attempt must start a new one instead of resuming a made-up id.
    state["session"] = None if args.clear else args.uuid
    save(state)
    print("session cleared" if args.clear else f"session {args.uuid} recorded")


def cmd_attempt(args):
    state = load()
    key = str(args.issue)
    step = -1 if args.undo else 1
    state.setdefault("attempts", {})[key] = max(0, state.get("attempts", {}).get(key, 0) + step)
    save(state)
    print(f"issue {args.issue}: attempt {state['attempts'][key]}")


def cmd_done(args):
    state = load()
    state["status"][str(args.issue)] = "done"
    if args.commit:
        state["commits"][str(args.issue)] = args.commit
    # An issue can be blocked and then finished by a later attempt; leaving the
    # flag behind would stop the run on an issue that is no longer stuck.
    if (state.get("blocked") or {}).get("issue") == args.issue:
        state["blocked"] = None
    save(state)
    print(f"issue {args.issue} marked done")


def cmd_block(args):
    state = load()
    state["status"][str(args.issue)] = "blocked"
    state["blocked"] = {"issue": args.issue, "reason": args.reason or "",
                        "at": now()}
    save(state)
    print(f"issue {args.issue} marked blocked; run stops here")


def cmd_unblock(args):
    state = load()
    issues = [args.issue] if args.issue is not None else []
    if not issues and state.get("blocked"):
        issues = [state["blocked"]["issue"]]
    # A run can only ever be blocked on one issue, but reopen anything marked
    # blocked so a hand-edited state file cannot leave a stale entry behind.
    issues += [parse_key(n) for n, st in state["status"].items()
               if st == "blocked" and parse_key(n) not in issues]
    if not issues:
        print("nothing was blocked")
        return
    for n in issues:
        state["status"][str(n)] = "pending"
    state["blocked"] = None
    save(state)
    print("reopened as pending: " + ", ".join(str(n) for n in sorted(issues, key=sort_key)))


def cmd_pr(args):
    state = load()
    state["pull_request"] = {
        "url": args.url,
        "number": args.number,
        "base": args.base,
        # GitHub closes the issues a pull request references only when it merges
        # into the repository's default branch.  Anywhere else, closing them is
        # our job, and the run has to say so rather than leave them open for
        # weeks in the belief that it was handled.
        "closes_automatically": bool(args.closes_automatically),
        # What kind of landing this was.  The key stays `pull_request` whatever
        # it is: fix-add, the hook and the state files of runs made before the
        # other landings existed all read it, and none needs a migration.  A
        # record with no `kind` is a pull request.  For the other kinds `url` is
        # a one-line description of what happened instead of an address.
        "kind": args.kind,
        "head": args.head,
    }
    save(state)
    if args.kind == "pull_request":
        print(f"pull request {args.url} recorded")
    else:
        print(f"landing recorded: {args.url}")


def landing_of(state):
    """The project's `landing` setting, for wording only.

    `status` is what people run when something is already wrong, so a broken
    configuration file must not stop it: it falls back to the default.
    """
    try:
        return pilot_config.load(state.get("repo_root"))["landing"]
    except SystemExit:
        return "pull_request"


def credits_spent(state):
    """AI credits the sessions of a Copilot run have spent, from the usage file each
    one wrote (`--usage-output-file`, next to its log); None for any other run,
    and when there is nothing readable to add up."""
    if state.get("engine") != "copilot":
        return None
    nano, found = 0, False
    for path in branch_log_dir(state.get("branch")).glob("*.usage.json"):
        try:
            nano += int(json.loads(path.read_text())["totalNanoAiu"])
            found = True
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return nano / 1e9 if found else None


def cmd_status(args):
    """The state file, read out loud.  `show` is for scripts; this is for people."""
    state = load()
    attempts = state.get("attempts", {})

    root, version = pilot_config.running_copy()
    print(f"issue-pilot: {version or 'unknown'}")
    print(f"             {root}")
    print(f"repository : {state['repo_root']}")
    off = state.get("base_branch") or "?"
    if state.get("base_commit"):
        off += f" at {state['base_commit'][:9]}"
    print(f"branch     : {state.get('branch')} (off {off})")
    model = state.get("model")
    if model:
        effort = state.get("effort")
        line = f"model      : {model}, effort {effort}" if effort else f"model      : {model}"
        # Only a run that is not on Claude says so: that output is read by
        # scripts and by habit, and a state recorded before engines has none.
        if state.get("engine") and (state["engine"] != "claude" or state.get("engine_pinned")):
            line += f" ({state['engine']})"
        print(line)
        credits = credits_spent(state)
        if credits is not None:
            print(f"credits    : {credits:.2f} AI credits spent so far")
    print(f"started    : {state.get('created_at', '?')}")
    running = driver(state)
    if running:
        pid, alive, drv_branch = running
        line = f"driver     : {'running' if alive else 'not running'} (pid {pid})"
        if drv_branch != state.get("branch"):
            line += f" for {drv_branch}, which never initialised its run"
        print(f"{line}, log {branch_log_dir(drv_branch) / 'driver.log'}")
    print()
    for item in state["plan"]:
        n = str(item["issue"])
        st = state["status"][n]
        deps = ", ".join(f"#{d}" for d in item["depends_on"]) or "-"
        line = (f" {MARKS.get(st, '?')} {label(item['issue']):<7} {st:<8} "
                f"fresh={str(item['clear_before']):<5} depends={deps:<12} "
                f"attempts={attempts.get(n, 0)}")
        if state["commits"].get(n):
            line += f" commit={state['commits'][n][:9]}"
        print(line)
        print(f"     {item['title']}")
        failing = (item.get("fix") or {}).get("pull_request")
        if failing:
            print(f"     failing checks of {failing['url']}: " +
                  ", ".join(c["name"] for c in failing["checks"]))
    print()

    pr = state.get("pull_request")
    if pr and pr.get("kind", "pull_request") == "pull_request":
        print(f"pull req   : {pr['url']} -> {pr['base']}")
        if not pr.get("closes_automatically"):
            print("             merging this will NOT close the issues (the base is not")
            print("             the default branch); run /issue-pilot:close after.")
        print()
    elif pr:
        print(f"landed     : {pr['url']} -> {pr['base']}")
        if not pr.get("closes_automatically"):
            print("             the issues stay open until the branch is merged;")
            print("             run /issue-pilot:close then.")
        print()

    blocked = state.get("blocked")
    if blocked:
        print(f"STOPPED on {label(blocked['issue'])}: {blocked.get('reason') or 'no reason recorded'}")
        print(f"logs: {log_dir(state)}")
        print("retry it with: issues_run.sh --resume")
    elif all(v == "done" for v in state["status"].values()):
        pr = state.get("pull_request")
        if pr and pr.get("kind", "pull_request") == "pull_request":
            waiting = publishable(state)
            if waiting:
                print("every item is done, but " +
                      ", ".join(label(i["issue"]) for i in waiting) +
                      f" not yet published to the pull request {pr['url']} -- "
                      "issues_run.sh --fix pushes the branch and comments on it")
            else:
                print(f"every item is done -- the pull request is {pr['url']}")
        else:
            # A run of fixes only has no issue to talk about.
            what = "issue" if has_issues(state) else "item"
            if landing_of(state) == "pull_request":
                print(f"every {what} is done -- open the pull request with /issue-pilot:pr")
            else:
                print(f"every {what} is done -- finish the run with /issue-pilot:pr")
    else:
        pending = [n for n, v in state["status"].items() if v == "pending"]
        print(f"pending: {', '.join(label(n) for n in pending)}")
        print(f"logs: {log_dir(state)}")

    if state.get("notes"):
        print()
        print("--- phase 1 notes ---")
        print(state["notes"])


def cmd_quick(args):
    """Is the run moving?  Only reads small files; no network, no session logs."""
    state = load()
    running = driver(state)
    if running is None:
        print("driver     : not detached")
    else:
        pid, alive, drv_branch = running
        if drv_branch != state.get("branch"):
            # The state still describes another run: this driver has not got
            # as far as initialising its own (or died before it could).
            if alive:
                print(f"driver     : starting {drv_branch} (pid {pid})")
            else:
                print(f"driver     : not running (pid {pid}), stopped before "
                      f"initialising {drv_branch}")
            print("progress   : not initialised yet")
            print(f"guard      : {guard_state()}")
            print(f"log        : {branch_log_dir(drv_branch) / 'driver.log'}")
            return
        print(f"driver     : {'running' if alive else 'not running'} (pid {pid})")
    statuses = state["status"]
    done = sum(1 for v in statuses.values() if v == "done")
    current = next((label(i["issue"]) for i in state["plan"]
                    if statuses[str(i["issue"])] != "done"), None)
    print(f"progress   : {done}/{len(statuses)} done, current {current or '-'}")
    print(f"guard      : {guard_state()}")
    print(f"log        : {log_dir(state) / 'driver.log'}")


REPORT_TAIL_LINES = 40
GUARD_CHECK_TIMEOUT = 60


def tail_lines(path, n=REPORT_TAIL_LINES):
    """The last `n` lines of a file, reading only its end; [] if unreadable."""
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - 64 * 1024))
            lines = fh.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []
    return lines[-n:]


def latest_attempt_log(state):
    """The most recently written session log of the run, picked by mtime."""
    logs = [p for pattern in ("issue-*-attempt-*.log", "fix-*-attempt-*.log")
            for p in log_dir(state).glob(pattern)]
    return max(logs, key=lambda p: p.stat().st_mtime, default=None)


def guard_check(state=None):
    """Output of `usage-guard.sh --check`, or a one-line error; never raises.

    A run on Copilot is read as one (its plan budget), and one on Codex on Codex's
    own two windows (never Claude's; the guard takes that reading when it is told
    ISSUE_PILOT_ENGINE=codex).  One on opencode takes no
    reading, whichever CLI this report is asked from, unless its model is a
    `claude-agent/...` one: those are served by the local Claude Code, so the
    Claude windows are what the run spends and they are read as for a Claude run.
    Any other run is read exactly as it always was.
    """
    root, _ = pilot_config.running_copy()
    script = pathlib.Path(root) / "hooks" / "usage-guard.sh"
    env = None
    if (state or {}).get("engine") in ("copilot", "opencode", "codex"):
        env = {**os.environ, "ISSUE_PILOT_ENGINE": state["engine"]}
        env.pop("ISSUE_PILOT_OPENCODE_PROVIDER", None)
        if state["engine"] == "opencode" and str(state.get("model") or "").startswith("claude-agent/"):
            env["ISSUE_PILOT_OPENCODE_PROVIDER"] = "claude-agent"
    try:
        out = subprocess.run([str(script), "--check"], capture_output=True,
                             text=True, timeout=GUARD_CHECK_TIMEOUT, env=env)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"usage check failed: {exc}"
    text = (out.stdout + out.stderr).strip()
    if out.returncode != 0:
        text = f"usage check failed (exit {out.returncode})" + (f":\n{text}" if text else "")
    return text or "usage check printed nothing"


def print_full_report(state, args):
    """The report for a run that is not going: status, usage, and log tails."""
    print("report     : full")
    print()
    cmd_status(args)
    print()
    print("--- usage ---")
    print(guard_check(state))
    print()
    driver_log = log_dir(state) / "driver.log"
    print(f"--- driver.log ({driver_log}) ---")
    print("\n".join(tail_lines(driver_log)) or "(empty or missing)")
    latest = latest_attempt_log(state)
    if latest:
        print()
        print(f"--- {latest.name} ({latest}) ---")
        print("\n".join(tail_lines(latest)) or "(empty)")


def cmd_report(args):
    """What `/issue-pilot:status` shows: the quick answer while the driver is
    running, otherwise the full report.  The choice is made here, in code."""
    pointer = read_driver_pointer()
    generation = (pointer or {}).get("generation")
    if generation and re.fullmatch(r"[a-f0-9]{32}", generation):
        try:
            observation = json.loads(
                watch_report_path(driver_pointer_path(), generation).read_text())
        except (OSError, ValueError):
            observation = None
        # A timeout can leave the observer watching a driver that never
        # initialized state. Show its own outcome even if there is no run
        # state or the existing state belongs to an earlier launch.
        if observation and not observation["initialised"] and read_driver_pointer() == pointer:
            state = load_or_none()
            if not state or state["updated_at"] <= pointer["started_at"]:
                print("report     : full")
                print()
                print(f"issue-pilot: {observation['version'] or 'unknown'}")
                print(f"branch     : {pointer['branch']}")
                print(f"driver     : not running (pid {pointer['pid']}), log {pointer['log']}")
                print(observation["outcome"])
                print(f"completion : {observation['delivery']}")
                return
    else:
        observation = None
    state = load()
    running = driver(state)
    if running and running[1]:
        print("report     : quick")
        cmd_quick(args)
        return
    print_full_report(state, args)
    if (observation and state.get("driver_generation") == generation
            and read_driver_pointer() == pointer):
        print(f"\ncompletion : {observation['delivery']}")


NOTIFY_TIMEOUT = 10


def notify(title, message):
    """A desktop notification, if this machine has a way to show one.

    Best effort and nothing more: a missing tool, a failing one or a hung one
    must never change what `wait` prints or its exit status, because the report
    that follows is the part that matters.
    """
    if shutil.which("notify-send"):
        cmd = ["notify-send", title, message]
    elif sys.platform == "darwin" and shutil.which("osascript"):
        # The text goes in as arguments, so quotes in it need no escaping.
        cmd = ["osascript",
               "-e", "on run argv",
               "-e", "display notification (item 1 of argv) with title (item 2 of argv)",
               "-e", "end run", message, title]
    else:
        return
    try:
        subprocess.run(cmd, capture_output=True, timeout=NOTIFY_TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        pass


def stop_message(state):
    """One line on why the driver stopped, read from the state."""
    blocked = state.get("blocked")
    if blocked:
        return (f"Blocked on {label(blocked['issue'])}: "
                f"{blocked.get('reason') or 'no reason recorded'}")
    pending = [n for n, v in state["status"].items() if v == "pending"]
    if pending:
        return f"Stopped with {', '.join(label(n) for n in pending)} still pending"
    return f"Finished: every {'issue' if has_issues(state) else 'item'} is done"


def cmd_wait(args):
    """Block until the detached driver has stopped, then say so and report."""
    state = load()
    running = driver(state)
    if running is None:
        print("no detached driver to wait for (no driver.pid for this run)")
        print()
        print_full_report(state, args)
        return
    # The pid is read again on every pass: `--resume` and `--fix` start a new
    # driver, which writes a new pid, and the one that matters is the latest.
    while running and running[1]:
        time.sleep(args.interval)
        running = driver(state)
    state = load()
    if running and running[2] != state.get("branch"):
        # The driver is gone and the state never came to describe its run: it
        # died between being launched and initialising it (base sync failed,
        # say).  The state in front of us belongs to a previous run, so its
        # report would be a different run's.
        pid, _, branch = running
        message = (f"driver for {branch} stopped before initialising the run "
                   f"(pid {pid}); the state still describes {state.get('branch')}")
        notify(f"issue-pilot: {branch}", message)
        driver_log = branch_log_dir(branch) / "driver.log"
        print(message)
        print()
        print(f"--- driver.log ({driver_log}) ---")
        print("\n".join(tail_lines(driver_log)) or "(empty or missing)")
        sys.exit(1)
    notify(f"issue-pilot: {state.get('branch') or 'run'}", stop_message(state))
    print_full_report(state, args)


def cmd_driver_pointer(args):
    if args.branch is None and args.pid is None and args.log is None:
        pointer = read_driver_pointer()
        if pointer is None:
            print(f"no driver pointer ({driver_pointer_path()})", file=sys.stderr)
            sys.exit(1)
        print(json.dumps(pointer, indent=2))
        return
    if args.branch is None or args.pid is None or args.log is None:
        sys.exit("driver-pointer: --branch, --pid and --log go together")
    pointer = write_driver_pointer(args.branch, args.pid, args.log, args.generation)
    print(json.dumps(pointer, indent=2))


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init")
    p.add_argument("issues", nargs="+", type=int)
    p.add_argument("--branch")
    p.add_argument("--base-branch")
    p.add_argument("--base-commit")
    p.add_argument("--repo")
    p.add_argument("--notes")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("fix-add")
    p.add_argument("--description-file", required=True, type=pathlib.Path)
    p.add_argument("--issues", nargs="+", type=int, default=[])
    p.add_argument("--notes", action="store_true",
                   help="the request is the notes in the files (passed by commands/fix.md)")
    p.set_defaults(func=cmd_fix_add)

    p = sub.add_parser("fix-gate")
    p.add_argument("--notes", action="store_true",
                   help="the request is the notes in the files (passed by commands/fix.md)")
    p.set_defaults(func=cmd_fix_gate)
    sub.add_parser("fix-publish").set_defaults(func=cmd_fix_publish)

    sub.add_parser("next").set_defaults(func=cmd_next)

    p = sub.add_parser("engine")
    p.add_argument("--model", required=True)
    p.add_argument("--effort", required=True)
    p.add_argument("--engine")
    p.add_argument("--driver-generation", help=argparse.SUPPRESS)
    p.add_argument("--pinned", action="store_true",
                   help="the engine was chosen with issues_run.sh --engine: the run stays on it")
    p.set_defaults(func=cmd_engine)

    p = sub.add_parser("session"); p.add_argument("uuid", nargs="?")
    p.add_argument("--clear", action="store_true",
                   help="forget the stored session id, so the next attempt starts a new conversation")
    p.set_defaults(func=cmd_session)

    p = sub.add_parser("attempt"); p.add_argument("issue", type=item_key)
    p.add_argument("--undo", action="store_true")
    p.set_defaults(func=cmd_attempt)

    p = sub.add_parser("done"); p.add_argument("issue", type=item_key)
    p.add_argument("--commit"); p.set_defaults(func=cmd_done)

    p = sub.add_parser("block"); p.add_argument("issue", type=item_key)
    p.add_argument("--reason"); p.set_defaults(func=cmd_block)

    p = sub.add_parser("unblock")
    p.add_argument("issue", nargs="?", type=item_key)
    p.set_defaults(func=cmd_unblock)

    p = sub.add_parser("pr")
    p.add_argument("url")
    p.add_argument("--number", type=int)
    p.add_argument("--base")
    p.add_argument("--closes-automatically", action="store_true")
    p.add_argument("--kind", choices=["pull_request", "merge", "push", "branch"],
                   default="pull_request")
    p.add_argument("--head", help="the commit the run landed (the tip of the run branch)")
    p.set_defaults(func=cmd_pr)

    sub.add_parser("show").set_defaults(
        func=lambda a: print(json.dumps(load(), indent=2, ensure_ascii=False)))
    sub.add_parser("status").set_defaults(func=cmd_status)
    sub.add_parser("quick").set_defaults(func=cmd_quick)
    sub.add_parser("report").set_defaults(func=cmd_report)
    p = sub.add_parser("wait")
    p.add_argument("--interval", type=float, default=60,
                   help="seconds between looks at driver.pid (default 60)")
    p.set_defaults(func=cmd_wait)
    p = sub.add_parser("driver-pointer")
    p.add_argument("--branch")
    p.add_argument("--pid", type=int)
    p.add_argument("--log")
    p.add_argument("--generation", help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_driver_pointer)
    sub.add_parser("path").set_defaults(func=lambda a: print(state_path()))

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
