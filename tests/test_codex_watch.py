"""Local Codex completion decisions with a fake clock and desktop notifier."""
from concurrent.futures import ThreadPoolExecutor
import contextlib
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from support import SCRIPTS

sys.path.insert(0, str(SCRIPTS))
import codex_watch as watch  # noqa: E402


class Observer(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = str(Path(temp.name).resolve())
        env = mock.patch.dict(os.environ, {"ISSUE_PILOT_HOME": self.root})
        env.start()
        self.addCleanup(env.stop)
        self.pid = 4321
        self.generation = "a" * 32
        self.log = Path(self.root) / "driver.log"
        self.pointer = {
            "branch": "issues-1-2", "pid": self.pid, "started_at": "2027-01-01T00:00:00Z",
            "generation": self.generation, "log": str(self.log)}
        self.pointer_file = watch.runs.driver_pointer_path(self.root)
        self.write(self.pointer_file, self.pointer)
        (self.log.parent / "driver.pid").write_text(str(self.pid))
        self.launch = watch.Launch(self.root, self.pid, self.generation)
        self.state = {
            "repo_root": self.root, "branch": self.pointer["branch"],
            "driver_generation": self.generation, "status": {"1": "done", "fix-1": "done"},
            "plan": [{"issue": 1}, {"issue": "fix-1"}],
            "model": "fixture-model", "effort": "high", "engine": "codex"}
        self.write(self.launch.state_file, self.state)

    def write(self, path, value):
        watch.runs.write_atomic(path, json.dumps(value))

    def result(self):
        return json.loads(self.launch.report_file.read_text())

    def test_240_minute_ticks_only_check_local_files_and_pid(self):
        ticks = []

        def sleep(seconds):
            self.assertEqual(seconds, 60)
            self.assertFalse(self.launch.report_file.exists())
            ticks.append(seconds)
            if len(ticks) == 240:
                self.log.write_text(f"issue-pilot driver {self.generation} exited 0\n")

        with (mock.patch.object(watch, "driver_alive", side_effect=lambda pid: len(ticks) < 240),
              mock.patch.object(watch, "notifier", return_value=["notify-send", "--"]),
              mock.patch.object(watch.subprocess, "Popen",
                                side_effect=AssertionError("unexpected child process")),
              mock.patch.object(socket, "socket", side_effect=AssertionError("unexpected network")),
              mock.patch.object(watch.subprocess, "run", return_value=mock.Mock(returncode=0))
              as subprocess_run):
            watch.observe(self.launch, sleep=sleep)
        self.assertEqual(len(ticks), 240)
        subprocess_run.assert_called_once()
        self.assertEqual(subprocess_run.call_args.args[0][:3],
                         ["notify-send", "--", "issue-pilot"])
        self.assertEqual(self.result()["done"], ["1", "fix-1"])
        self.assertEqual(self.result()["model"], "fixture-model")
        self.assertIn("visibility unverified", self.result()["delivery"])

    def test_replacement_during_state_read_retires_without_alert(self):
        original = self.launch.final_state

        def read(sleep):
            state = original(sleep)
            self.write(self.pointer_file, {**self.pointer, "generation": "b" * 32})
            return state

        with (mock.patch.object(self.launch, "final_state", side_effect=read),
              mock.patch.object(watch, "driver_alive", return_value=False),
              mock.patch.object(watch, "dispatch") as send):
            watch.observe(self.launch)
        send.assert_not_called()
        self.assertFalse(self.launch.report_file.exists())

    def test_pid_file_replacement_also_retires(self):
        self.launch.pid_file.write_text(str(self.pid + 1))
        with mock.patch.object(watch, "driver_alive") as alive:
            watch.observe(self.launch)
        alive.assert_not_called()
        self.assertFalse(self.launch.report_file.exists())

    def test_partial_pointer_and_state_writes_are_retried(self):
        self.pointer_file.write_text("{")
        self.launch.state_file.write_text("{")
        repairs = iter(((self.pointer_file, self.pointer), (self.launch.state_file, self.state)))

        def repair(seconds):
            self.assertEqual(seconds, watch.RETRY_DELAY)
            self.write(*next(repairs))

        with (mock.patch.object(watch, "driver_alive", return_value=False),
              mock.patch.object(watch, "notifier", return_value=None)):
            watch.observe(self.launch, sleep=repair)
        self.assertTrue(self.result()["initialised"])
        self.assertIn("stopped unexpectedly", self.result()["outcome"])
        self.assertEqual(self.result()["delivery"], "no desktop notifier available")

    def test_state_for_previous_launch_on_same_branch_is_never_reported(self):
        self.write(self.launch.state_file, {**self.state, "driver_generation": "b" * 32})
        with (mock.patch.object(watch, "driver_alive", return_value=False),
              mock.patch.object(watch, "dispatch", return_value="fixture") as send):
            watch.observe(self.launch, sleep=lambda _: None)
        self.assertEqual(self.result()["done"], [])
        self.assertIn("before its run state was available", send.call_args.args[1])

    def test_blocked_reason_and_logs_are_never_forwarded_verbatim(self):
        self.state["status"].update({"fix-1": "blocked", "2": "pending"})
        self.state["blocked"] = {"issue": "fix-1",
                                 "reason": "private token and /Users/xyz\x1b]0"}
        self.write(self.launch.state_file, self.state)
        self.log.write_text("private prompt\n" f"issue-pilot driver {self.generation} exited 1\n")
        with (mock.patch.object(watch, "driver_alive", return_value=False),
              mock.patch.object(watch, "dispatch", return_value="fixture") as send):
            watch.observe(self.launch)
        self.assertEqual(self.result()["pending"], ["2"])
        self.assertEqual(self.result()["blocked"], ["fix-1"])
        self.assertIn("Blocked on fix-1", send.call_args.args[1])
        self.assertIn("issues_run.sh --resume --detach", send.call_args.args[1])
        self.assertNotIn("private", self.launch.report_file.read_text())
        self.assertNotIn("private", send.call_args.args[1])

    def test_concurrent_registration_and_terminal_receipt_prevent_duplicates(self):
        with (mock.patch.object(watch.signal, "signal"),
              mock.patch.object(watch, "notifier", return_value=None),
              mock.patch.object(watch.subprocess, "Popen") as start,
              contextlib.redirect_stdout(io.StringIO()), ThreadPoolExecutor(4) as pool):
            list(pool.map(watch.register, [self.launch] * 8))
            self.assertTrue(self.launch.registration.exists())
            self.assertTrue(start.call_args.kwargs["start_new_session"])
            self.assertEqual(start.call_args.kwargs["stdin"], subprocess.DEVNULL)
            watch.save_report(self.launch, {"generation": self.generation}, "delivery unknown")
            self.launch.registration.unlink()
            watch.register(self.launch)
        start.assert_called_once()
        self.assertFalse(self.launch.registration.exists())

    def test_failed_observer_spawn_releases_registration(self):
        with (mock.patch.object(watch, "notifier", return_value=None),
              mock.patch.object(watch.signal, "signal"),
              mock.patch.object(watch.subprocess, "Popen", side_effect=OSError)):
            with self.assertRaises(OSError):
                watch.register(self.launch)
        self.assertFalse(self.launch.registration.exists())

    def test_only_positive_codex_callers_watch_and_workers_do_not_register(self):
        for env, expected in (
            ({}, False), ({"CLAUDECODE": "1"}, False), ({"COPILOT_CLI": "1"}, False),
            ({"OPENCODE": "1"}, False), ({"CODEX_THREAD_ID": "chat"}, True),
            ({"CODEX_THREAD_ID": "chat", "ISSUE_PILOT_RUN": "1"}, False),
            ({"CODEX_THREAD_ID": "chat", "CLAUDECODE": "1"}, False),
        ):
            with self.subTest(env=env), mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(watch.registration_required(), expected)

    def test_project_or_environment_opt_out_registers_nothing(self):
        for config, override in (({"watch": False}, {}), ({"watch": True}, {"ISSUE_PILOT_WATCH": "0"})):
            self.write(Path(self.root) / ".issue-pilot.json", config)
            with (self.subTest(config=config), mock.patch.dict(
                    os.environ, {"CODEX_THREAD_ID": "chat", **override}, clear=True),
                  mock.patch.object(watch.pilot_config, "repo_root", return_value=self.root),
                  mock.patch.object(sys, "argv", ["watch", "register", str(self.pid), self.generation]),
                  mock.patch.object(watch, "register") as register,
                  contextlib.redirect_stdout(io.StringIO()) as output):
                self.assertEqual(watch.main(), 0)
                register.assert_not_called()
                self.assertIn("Completion notices disabled", output.getvalue())

    def test_notifier_timeout_permission_denial_and_missing_tool(self):
        for result, error, expected in (
            (1, None, "desktop notifier exited 1; delivery unknown"),
            (None, PermissionError(), "could not start the desktop notifier"),
            (None, subprocess.TimeoutExpired(["notify-send"], 10),
             "notifier timed out; delivery unknown"),
        ):
            with self.subTest(expected=expected), mock.patch.object(
                    watch.subprocess, "run", return_value=mock.Mock(returncode=result),
                    side_effect=error) as call:
                self.assertEqual(watch.dispatch(["notify-send", "--"], "outcome"), expected)
                call.assert_called_once()
                self.assertEqual(call.call_args.kwargs["timeout"], 10)
        self.assertEqual(watch.dispatch(None, "outcome"), "no desktop notifier available")
