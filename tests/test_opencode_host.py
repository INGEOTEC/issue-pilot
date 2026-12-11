"""opencode as a host (issue 70): how `pilot_host.py` recognises it, and what the
driver does with the answer.

New file beside tests/test_claude_contract.py, whose `HostDetection` is not
edited: what that pins for Claude Code and Copilot CLI is checked there, and
this file pins what is added.  Nothing here starts a real `opencode`.
"""
import json
import os
import shutil
import subprocess
import sys
import unittest

from support import HOST_MARKERS, SCRIPTS, PilotTestCase, issue

sys.path.insert(0, str(SCRIPTS))
import pilot_host  # noqa: E402


class HostDetection(unittest.TestCase):
    def test_the_shell_table_with_opencode(self):
        for env, expected in (
                ({"OPENCODE": "1"}, "opencode"),
                ({"OPENCODE": "1", "CLAUDECODE": ""}, "opencode"),
                ({"OPENCODE": "1", "COPILOT_CLI": "0"}, "opencode"),
                ({"OPENCODE": "1", "OPENCODE_SESSION_ID": "ses_x", "OPENCODE_TERMINAL": "1"}, "opencode"),
                ({"OPENCODE": "1", "CLAUDECODE": "1"}, "ambiguous"),
                ({"OPENCODE": "1", "COPILOT_CLI": "1"}, "ambiguous"),
                ({"OPENCODE": "1", "CLAUDECODE": "1", "COPILOT_CLI": "1"}, "ambiguous"),
                # Not a positive answer: nothing else than OPENCODE=1 counts.
                ({"OPENCODE": "0"}, "none"),
                ({"OPENCODE": ""}, "none"),
                ({"OPENCODE": "0", "CLAUDECODE": "1"}, "claude"),
                ({"OPENCODE_SESSION_ID": "ses_x"}, "none")):
            with self.subTest(env=env):
                self.assertEqual(pilot_host.shell_host(env), expected)

    def test_without_opencode_every_answer_is_what_it_always_was(self):
        for env, expected in (
                ({}, "none"),
                ({"CLAUDECODE": "1"}, "claude"),
                ({"COPILOT_CLI": "1"}, "copilot"),
                ({"COPILOT_CLI": "1", "CLAUDECODE": ""}, "copilot"),
                ({"COPILOT_CLI": "1", "CLAUDECODE": "1"}, "ambiguous"),
                ({"COPILOT_CLI": "0", "CLAUDECODE": "1"}, "claude"),
                ({"COPILOT_CLI": "0"}, "none")):
            with self.subTest(env=env):
                self.assertEqual(pilot_host.shell_host(env), expected)

    def test_a_hook_never_answers_opencode(self):
        for env, expected in (({"OPENCODE": "1"}, "claude"),
                              ({"OPENCODE": "1", "COPILOT_HOOK_DEPTH": "1"}, "copilot"),
                              ({"OPENCODE": "1", "CLAUDECODE": "1"}, "claude")):
            with self.subTest(env=env):
                self.assertEqual(pilot_host.hook_host(env), expected)

    def test_the_command_line_gives_the_same_answers(self):
        base = {k: v for k, v in os.environ.items()
                if k not in HOST_MARKERS and not k.startswith(("COPILOT_", "OPENCODE"))}
        for question, extra, expected in (
                ("shell", {"OPENCODE": "1"}, "opencode"),
                ("shell", {"OPENCODE": "1", "CLAUDECODE": "1"}, "ambiguous"),
                ("hook", {"OPENCODE": "1"}, "claude")):
            with self.subTest(question=question, extra=extra):
                out = subprocess.run([sys.executable, str(SCRIPTS / "pilot_host.py"), question],
                                     capture_output=True, text=True, env={**base, **extra})
                self.assertEqual((out.returncode, out.stdout), (0, expected + "\n"))


class DriverEngine(PilotTestCase):
    def setUp(self):
        super().setUp()
        self.install_stub("opencode")
        self.write_issues({1: issue(1, "first")})
        self.configure({})

    def configure(self, extra):
        self.write_config({"test_command": "true", **extra})
        self._git("push", "-q", "origin", "main")

    def run_under(self, env, *args):
        out = self.run_driver("--no-interview", "1", *args, env=env)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        return out

    def which(self):
        return {"claude": len(self.claude_calls()), "copilot": len(self.copilot_calls()),
                "opencode": len(self.opencode_calls())}

    def test_started_from_an_opencode_session_the_driver_runs_on_opencode(self):
        self.run_under({"OPENCODE": "1"})
        self.assertEqual(self.which(), {"claude": 0, "copilot": 0, "opencode": 1})
        state = json.loads(self.run_script("issues_state.py", "show").stdout)
        self.assertEqual(state["engine"], "opencode")

    def test_the_engine_setting_beats_the_host(self):
        self.configure({"engine": "claude"})
        self.run_under({"OPENCODE": "1"})
        self.assertEqual(self.which(), {"claude": 1, "copilot": 0, "opencode": 0})

    def test_the_environment_variable_and_the_option_beat_the_host(self):
        self.run_under({"OPENCODE": "1", "ISSUE_PILOT_ENGINE": "claude"})
        self.assertEqual(self.which(), {"claude": 1, "copilot": 0, "opencode": 0})
        self._git("checkout", "-q", "main")
        self._git("branch", "-D", "issues-1")
        shutil.rmtree(self.home / "state", ignore_errors=True)
        self.run_under({"OPENCODE": "1"}, "--engine", "claude")
        self.assertEqual(self.which(), {"claude": 2, "copilot": 0, "opencode": 0})

    def test_two_markers_run_claude_and_say_so_whichever_they_are(self):
        for markers in ({"OPENCODE": "1", "CLAUDECODE": "1"},
                        {"OPENCODE": "1", "COPILOT_CLI": "1"}):
            with self.subTest(markers=markers):
                before = self.which()["claude"]
                out = self.run_under(markers)
                self.assertEqual(self.which()["claude"], before + 1)
                self.assertEqual(self.which()["opencode"], 0)
                notes = [l for l in out.stderr.splitlines() if l.startswith("note:")]
                self.assertEqual(len(notes), 1)
                for word in ("OPENCODE", "COPILOT_CLI", "CLAUDECODE", "uses claude",
                             "ISSUE_PILOT_ENGINE"):
                    self.assertIn(word, notes[0])
                self._git("checkout", "-q", "main")
                self._git("branch", "-D", "issues-1")
                shutil.rmtree(self.home / "state", ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
