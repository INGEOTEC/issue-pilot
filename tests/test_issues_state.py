"""The run state: the only thing that survives the `/clear` between issues.

Every guarantee the driver relies on is here -- that `next` hands out issues in
order, that a blocked run stops, that `--resume` can reopen it -- so these tests
are really tests of the driver's control flow.
"""
import datetime
import json
import os
import pathlib
import shutil
import subprocess
import sys
import unittest

from support import SCRIPTS, PilotTestCase, issue


class RunState(PilotTestCase):
    def setUp(self):
        super().setUp()
        self.write_issues({1: issue(1, "first"),
                           2: issue(2, "second", body="builds on #1"),
                           3: issue(3, "third")})

    def init(self, *numbers, **kwargs):
        args = [str(n) for n in (numbers or (1, 2, 3))]
        args += ["--branch", kwargs.get("branch", "issues-1-2-3")]
        if "notes" in kwargs:
            args += ["--notes", kwargs["notes"]]
        return self.run_script("issues_state.py", "init", *args)

    def next_issue(self):
        out = self.run_script("issues_state.py", "next", check=False)
        return out, (json.loads(out.stdout) if out.stdout.strip() else {})

    def state(self):
        return json.loads(self.run_script("issues_state.py", "show").stdout)

    def test_init_records_plan_status_and_notes(self):
        self.init(notes="answers from phase 1")
        state = self.state()
        self.assertEqual(state["branch"], "issues-1-2-3")
        self.assertEqual(state["notes"], "answers from phase 1")
        self.assertEqual(state["status"], {"1": "pending", "2": "pending",
                                           "3": "pending"})
        self.assertEqual([p["issue"] for p in state["plan"]], [1, 2, 3])

    def test_without_a_run_every_command_says_so(self):
        out = self.run_script("issues_state.py", "show", check=False)
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("no run in progress", out.stderr)

    def test_next_hands_out_pending_issues_in_order(self):
        self.init()
        _, first = self.next_issue()
        self.assertEqual(first["issue"], 1)
        self.assertTrue(first["clear_before"])
        self.assertEqual(first["remaining"], [1, 2, 3])

        self.run_script("issues_state.py", "done", "1", "--commit", "abc123")
        _, second = self.next_issue()
        self.assertEqual(second["issue"], 2)
        # #2 names #1, so it must keep the conversation.
        self.assertFalse(second["clear_before"])
        self.assertEqual(second["depends_on"], [1])

    def test_next_exits_3_when_the_run_is_finished(self):
        self.init(1)
        self.run_script("issues_state.py", "done", "1")
        out, payload = self.next_issue()
        self.assertEqual(out.returncode, 3)
        self.assertTrue(payload["finished"])
        self.assertIsNone(payload["blocked"])

    def test_done_records_the_commit(self):
        self.init()
        self.run_script("issues_state.py", "done", "1", "--commit", "deadbeef")
        self.assertEqual(self.state()["commits"]["1"], "deadbeef")

    def test_a_blocked_run_stops_even_with_issues_left(self):
        self.init()
        self.run_script("issues_state.py", "block", "1", "--reason", "tests are red")
        out, payload = self.next_issue()
        self.assertEqual(out.returncode, 3)
        self.assertEqual(payload["blocked"]["issue"], 1)
        self.assertEqual(payload["blocked"]["reason"], "tests are red")

    def test_unblock_hands_the_issue_out_again(self):
        self.init()
        self.run_script("issues_state.py", "block", "2", "--reason", "x")
        self.run_script("issues_state.py", "unblock")
        _, payload = self.next_issue()
        self.assertEqual(payload["issue"], 1)
        self.assertEqual(self.state()["status"]["2"], "pending")
        self.assertIsNone(self.state()["blocked"])

    def test_unblock_without_a_blocked_issue_is_not_an_error(self):
        self.init()
        out = self.run_script("issues_state.py", "unblock")
        self.assertIn("nothing was blocked", out.stdout)

    def test_finishing_a_blocked_issue_clears_the_flag(self):
        # --resume reopens the issue and a later attempt finishes it; leaving
        # the flag behind would stop a run that is no longer stuck.
        self.init()
        self.run_script("issues_state.py", "block", "1", "--reason", "x")
        self.run_script("issues_state.py", "unblock")
        self.run_script("issues_state.py", "done", "1")
        self.assertIsNone(self.state()["blocked"])
        _, payload = self.next_issue()
        self.assertEqual(payload["issue"], 2)

    def test_the_session_is_recorded(self):
        self.init()
        self.assertIsNone(self.state()["session"])
        self.run_script("issues_state.py", "session", "0f0f0f0f-0000-4000-8000-000000000001")
        self.assertEqual(self.state()["session"], "0f0f0f0f-0000-4000-8000-000000000001")

    def test_the_session_can_be_cleared(self):
        # Codex gives a conversation its own id; when the engine cannot learn it, the
        # stored one is forgotten so the next attempt starts a new conversation.
        self.init()
        self.run_script("issues_state.py", "session", "0f0f0f0f-0000-4000-8000-000000000001")
        out = self.run_script("issues_state.py", "session", "--clear")
        self.assertIsNone(self.state()["session"])
        self.assertEqual(out.stdout.strip(), "session cleared")
        self.run_script("issues_state.py", "session", "--clear")       # and again: harmless
        self.assertIsNone(self.state()["session"])

    def test_session_takes_an_id_or_clear_and_not_both_or_neither(self):
        self.init()
        for args in ((), ("0f0f", "--clear")):
            with self.subTest(args=args):
                out = self.run_script("issues_state.py", "session", *args, check=False)
                self.assertNotEqual(out.returncode, 0)

    def test_attempts_are_counted(self):
        self.init()
        self.run_script("issues_state.py", "attempt", "1")
        self.run_script("issues_state.py", "attempt", "1")
        self.assertEqual(self.state()["attempts"]["1"], 2)

    def test_state_is_per_repository(self):
        self.init()
        path = self.run_script("issues_state.py", "path").stdout.strip()
        self.assertIn(str(self.repo).strip("/").replace("/", "-"), path)
        self.assertTrue(path.startswith(str(self.home)))

    def test_status_reads_the_run_out_loud(self):
        self.init(notes="do not touch the parser")
        self.run_script("issues_state.py", "done", "1", "--commit", "c0ffee1234")
        self.run_script("issues_state.py", "block", "2", "--reason", "needs a decision")
        out = self.run_script("issues_state.py", "status").stdout
        self.assertIn("issues-1-2-3", out)
        self.assertIn("c0ffee123", out)
        self.assertIn("STOPPED on #2", out)
        self.assertIn("needs a decision", out)
        self.assertIn("do not touch the parser", out)

    def test_status_names_opencode_for_an_opencode_run_and_the_others_as_before(self):
        self.init()
        self.run_script("issues_state.py", "engine", "--model", "default",
                        "--effort", "default", "--engine", "opencode")
        self.assertEqual(self.state()["engine"], "opencode")
        out = self.run_script("issues_state.py", "status").stdout
        self.assertIn("model      : default, effort default (opencode)\n", out)
        self.assertNotIn("credits", out)          # a Copilot-only line
        self.run_script("issues_state.py", "engine", "--model", "claude-agent/sonnet#high",
                        "--effort", "high", "--engine", "opencode")
        self.assertIn("model      : claude-agent/sonnet#high, effort high (opencode)\n",
                      self.run_script("issues_state.py", "status").stdout)

    def test_engine_records_the_cli_only_when_it_is_not_claude(self):
        self.init()
        before = self.run_script("issues_state.py", "status").stdout
        self.run_script("issues_state.py", "engine", "--model", "sonnet", "--effort", "high")
        self.assertNotIn("engine", self.state())
        self.run_script("issues_state.py", "engine", "--model", "sonnet",
                        "--effort", "high", "--engine", "claude")
        self.assertNotIn("engine", self.state())
        self.assertIn("model      : sonnet, effort high\n",
                      self.run_script("issues_state.py", "status").stdout)
        self.assertNotIn("(claude)", self.run_script("issues_state.py", "status").stdout)
        self.assertNotEqual(before, "")
        self.run_script("issues_state.py", "engine", "--model", "claude-sonnet-5.5",
                        "--effort", "high", "--engine", "copilot")
        self.assertEqual(self.state()["engine"], "copilot")
        out = self.run_script("issues_state.py", "status").stdout
        self.assertIn("model      : claude-sonnet-5.5, effort high (copilot)\n", out)
        # Going back to claude forgets it.
        self.run_script("issues_state.py", "engine", "--model", "sonnet",
                        "--effort", "high", "--engine", "claude")
        self.assertNotIn("engine", self.state())

    def test_a_pinned_engine_is_stored_only_when_it_was_pinned(self):
        self.init()
        self.run_script("issues_state.py", "engine", "--model", "sonnet", "--effort", "high",
                        "--engine", "claude")
        self.assertNotIn("engine_pinned", self.state())
        self.run_script("issues_state.py", "engine", "--model", "sonnet", "--effort", "high",
                        "--engine", "claude", "--pinned")
        # Pinned, claude is said out loud: no engine at all is what a setting may move.
        self.assertEqual(self.state()["engine"], "claude")
        self.assertIs(self.state()["engine_pinned"], True)
        self.assertIn("model      : sonnet, effort high (claude)\n",
                      self.run_script("issues_state.py", "status").stdout)
        self.run_script("issues_state.py", "engine", "--model", "claude-sonnet-5.5",
                        "--effort", "high", "--engine", "copilot", "--pinned")
        self.assertEqual(self.state()["engine"], "copilot")
        self.assertIs(self.state()["engine_pinned"], True)
        # Recorded again without the flag, the run is no longer pinned.
        self.run_script("issues_state.py", "engine", "--model", "claude-sonnet-5.5",
                        "--effort", "high", "--engine", "copilot")
        self.assertEqual(self.state()["engine"], "copilot")
        self.assertNotIn("engine_pinned", self.state())
        self.run_script("issues_state.py", "engine", "--model", "sonnet", "--effort", "high",
                        "--engine", "claude")
        self.assertNotIn("engine", self.state())

    def test_the_pin_survives_the_commands_that_rewrite_the_state(self):
        self.init()
        self.run_script("issues_state.py", "engine", "--model", "sonnet", "--effort", "high",
                        "--engine", "copilot", "--pinned")
        self.run_script("issues_state.py", "session", "abc")
        self.run_script("issues_state.py", "attempt", "1")
        self.run_script("issues_state.py", "block", "1", "--reason", "stuck")
        self.run_script("issues_state.py", "unblock")
        self.run_script("issues_state.py", "done", "1", "--commit", "abc1234")
        state = self.state()
        self.assertEqual(state["engine"], "copilot")
        self.assertIs(state["engine_pinned"], True)

    def test_a_state_written_before_the_pin_reads_as_not_pinned(self):
        self.init()
        state = self.state()
        self.assertNotIn("engine_pinned", state)
        self.assertNotIn("engine", state)
        out = self.run_script("issues_state.py", "status").stdout
        self.assertNotIn("(claude)", out)

    def test_status_adds_up_the_credits_of_a_copilot_run_and_only_then(self):
        self.init()
        logs = self.home / "logs" / "issues-1-2-3"
        logs.mkdir(parents=True)
        (logs / "issue-1-attempt-1.usage.json").write_text(json.dumps({"totalNanoAiu": 2499750000}))
        (logs / "issue-2-attempt-1.usage.json").write_text(json.dumps({"totalNanoAiu": 1000000000}))
        (logs / "issue-3-attempt-1.usage.json").write_text("not json")
        self.run_script("issues_state.py", "engine", "--model", "m", "--effort", "high")
        self.assertNotIn("credits", self.run_script("issues_state.py", "status").stdout)
        self.run_script("issues_state.py", "engine", "--model", "m", "--effort", "high",
                        "--engine", "copilot")
        out = self.run_script("issues_state.py", "status").stdout
        self.assertIn("credits    : 3.50 AI credits spent so far\n", out)
        self.assertLess(out.index("model      :"), out.index("credits    :"))

    def test_attempt_undo_takes_one_back_and_stops_at_zero(self):
        self.init()
        self.run_script("issues_state.py", "attempt", "1")
        self.run_script("issues_state.py", "attempt", "1")
        self.run_script("issues_state.py", "attempt", "1", "--undo")
        self.assertEqual(self.state()["attempts"]["1"], 1)
        self.run_script("issues_state.py", "attempt", "1", "--undo")
        self.run_script("issues_state.py", "attempt", "1", "--undo")
        self.assertEqual(self.state()["attempts"]["1"], 0)

    def test_a_pull_request_into_the_default_branch_needs_no_follow_up(self):
        self.init(1)
        self.run_script("issues_state.py", "done", "1")
        self.run_script("issues_state.py", "pr", "https://gh/pr/7",
                        "--number", "7", "--base", "main",
                        "--closes-automatically")
        out = self.run_script("issues_state.py", "status").stdout
        self.assertIn("https://gh/pr/7 -> main", out)
        self.assertNotIn("/issue-pilot:close", out)

    def test_a_pull_request_elsewhere_says_the_issues_must_be_closed(self):
        # GitHub only honours "Closes #n" on a merge into the default branch.
        self.init(1)
        self.run_script("issues_state.py", "done", "1")
        self.run_script("issues_state.py", "pr", "https://gh/pr/7",
                        "--number", "7", "--base", "develop")
        out = self.run_script("issues_state.py", "status").stdout
        self.assertIn("will NOT close the issues", out)
        self.assertIn("/issue-pilot:close", out)

    def test_pr_records_the_kind_and_head_of_a_landing(self):
        self.init(1)
        self.run_script("issues_state.py", "done", "1")
        out = self.run_script("issues_state.py", "pr", "merged into main at abc1234",
                              "--kind", "merge", "--base", "main", "--head", "abc1234def",
                              "--closes-automatically")
        self.assertEqual(out.stdout.strip(), "landing recorded: merged into main at abc1234")
        record = self.state()["pull_request"]
        self.assertEqual((record["kind"], record["head"], record["base"]),
                         ("merge", "abc1234def", "main"))

    def test_a_pull_request_is_recorded_with_its_kind_too(self):
        self.init(1)
        out = self.run_script("issues_state.py", "pr", "https://gh/pr/7", "--number", "7", "--base", "main")
        self.assertEqual(out.stdout.strip(), "pull request https://gh/pr/7 recorded")
        self.assertEqual(self.state()["pull_request"]["kind"], "pull_request")

    def test_status_shows_a_landed_line_for_each_other_kind(self):
        for kind, automatic in (("merge", True), ("push", False), ("branch", False)):
            with self.subTest(kind=kind):
                self.init(1)
                self.run_script("issues_state.py", "done", "1")
                args = ["pr", "described %s" % kind, "--kind", kind, "--base", "main"]
                self.run_script("issues_state.py", *args, *(["--closes-automatically"] if automatic else []))
                out = self.run_script("issues_state.py", "status").stdout
                self.assertIn("landed     : described %s -> main" % kind, out)
                self.assertNotIn("pull req   :", out)
                self.assertEqual("the issues stay open until the branch is merged" in out, not automatic)
                self.assertEqual("/issue-pilot:close" in out, not automatic)

    def test_a_record_without_a_kind_is_a_pull_request(self):
        # State files written before landings existed have no `kind`.
        self.init(1)
        self.run_script("issues_state.py", "done", "1")
        self.run_script("issues_state.py", "pr", "https://gh/pr/7", "--number", "7", "--base", "main",
                        "--closes-automatically")
        path = next(self.home.glob("state/issues-run-*.json"))
        state = json.loads(path.read_text())
        del state["pull_request"]["kind"], state["pull_request"]["head"]
        path.write_text(json.dumps(state))
        out = self.run_script("issues_state.py", "status").stdout
        self.assertIn("pull req   : https://gh/pr/7 -> main", out)
        self.assertNotIn("landed", out)

    def test_the_last_line_names_the_landing(self):
        self.init(1)
        self.run_script("issues_state.py", "done", "1")
        self.assertIn("every issue is done -- open the pull request with /issue-pilot:pr",
                      self.run_script("issues_state.py", "status").stdout)
        self.write_config({"test_command": "true", "base_branch": "main", "landing": "merge"})
        self.assertIn("every issue is done -- finish the run with /issue-pilot:pr",
                      self.run_script("issues_state.py", "status").stdout)

    def test_status_points_at_the_pull_request_when_everything_is_done(self):
        self.init(1)
        self.run_script("issues_state.py", "done", "1")
        self.assertIn("/issue-pilot:pr", self.run_script("issues_state.py", "status").stdout)

    def test_engine_records_the_model_and_status_reads_it_back(self):
        self.init()
        self.run_script("issues_state.py", "engine", "--model", "opus", "--effort", "low")
        state = self.state()
        self.assertEqual(state["model"], "opus")
        self.assertEqual(state["effort"], "low")
        out = self.run_script("issues_state.py", "status").stdout
        self.assertIn("model      : opus, effort low", out)

    def test_status_says_nothing_about_the_model_when_it_was_never_recorded(self):
        # A state file written before `engine` existed has no such field, and
        # must still print a full, correct status -- this is the regression
        # that matters, since status is the one command people run to find out
        # what a half-finished run is doing.
        self.init()
        state = self.state()
        self.assertNotIn("model", state)
        out = self.run_script("issues_state.py", "status")
        self.assertEqual(out.returncode, 0)
        self.assertNotIn("model", out.stdout)

    def test_status_names_the_running_version_and_where_it_runs_from(self):
        # Not hardcoded: this very commit changes the version, and a literal
        # would fail again at every future release.
        self.init()
        manifest = json.loads((SCRIPTS.parent / ".claude-plugin" / "plugin.json").read_text())
        out = self.run_script("issues_state.py", "status").stdout
        self.assertIn(f"issue-pilot: {manifest['version']}", out)
        self.assertIn(str(SCRIPTS.parent), out)

    def test_status_on_a_copy_with_no_manifest_reports_the_version_as_unknown(self):
        # The pre-change install.sh layout: scripts/ and hooks/, no
        # .claude-plugin/ beside them.  Status must still work, not merely
        # avoid a traceback.
        self.init()
        lib = pathlib.Path(self.tmp.name) / "lib"
        shutil.copytree(SCRIPTS, lib / "scripts")
        out = subprocess.run(
            [sys.executable, str(lib / "scripts" / "issues_state.py"), "status"],
            cwd=self.repo, capture_output=True, text=True, env=self.env)
        self.assertEqual(out.returncode, 0)
        self.assertIn("issue-pilot: unknown", out.stdout)
        self.assertIn(str(lib), out.stdout)


class FixItems(RunState):
    """Review fixes: a plan item of their own, applied by the same driver.

    Not a GitHub issue -- see #10 -- so they are added and driven entirely
    through this state, on a run whose issues are all already done.
    """

    def description_file(self, text="fix the thing\nmore detail\n"):
        path = pathlib.Path(self.tmp.name) / "fix.txt"
        path.write_text(text)
        return path

    def fix_add(self, *, issues=None, description="fix the thing", check=True, notes=False):
        args = ["fix-add", "--description-file", str(self.description_file(description))]
        if issues:
            args += ["--issues"] + [str(n) for n in issues]
        if notes:
            args.append("--notes")
        return self.run_script("issues_state.py", *args, check=check)

    def leave_a_note(self, marker="\\COMMENT{", text="x \\COMMENT{shorten this}\n"):
        """Set `notes_marker` and commit a note on the checked-out branch (main)."""
        self.write_config({"test_command": "true", "notes_marker": marker})
        (self.repo / "paper.tex").write_text(text)
        self._git("add", "paper.tex")
        self._git("commit", "-qm", "a note")

    def finish_all(self):
        self.init()
        for n in (1, 2, 3):
            self.run_script("issues_state.py", "done", str(n))

    def test_fix_add_appends_a_pending_fix_with_its_dependencies(self):
        self.finish_all()
        out = self.fix_add(issues=[1, 3])
        self.assertEqual(out.stdout.strip(), "fix-1")
        state = self.state()
        item = state["plan"][-1]
        self.assertEqual(item["issue"], "fix-1")
        self.assertEqual(item["depends_on"], [1, 3])
        self.assertFalse(item["clear_before"])
        self.assertEqual(state["status"]["fix-1"], "pending")
        self.assertEqual(state["attempts"]["fix-1"], 0)

    def test_fix_add_with_no_issues_starts_a_fresh_conversation(self):
        self.finish_all()
        self.fix_add()
        item = self.state()["plan"][-1]
        self.assertEqual(item["depends_on"], [])
        self.assertTrue(item["clear_before"])

    def test_a_second_fix_is_fix_2_after_fix_1_in_the_plan(self):
        self.finish_all()
        self.fix_add()
        out = self.fix_add()
        self.assertEqual(out.stdout.strip(), "fix-2")
        self.assertEqual([p["issue"] for p in self.state()["plan"][-2:]],
                         ["fix-1", "fix-2"])

    def test_fix_add_is_refused_once_the_run_is_landed(self):
        # `merge`, `push` and `branch` end the run for good; only a pull request
        # with failing checks is taken back (see FixAfterPullRequest).  A fix
        # with text never starts a run of its own.
        for kind in ("merge", "push", "branch"):
            with self.subTest(kind=kind):
                self.finish_all()
                self.run_script("issues_state.py", "pr", "described " + kind, "--kind", kind,
                                "--base", "main", "--closes-automatically")
                out = self.fix_add(check=False)
                self.assertEqual(out.returncode, 2)
                self.assertIn("landed", out.stderr)
                self.assertEqual(len(self.state()["plan"]), 3)
                next(self.home.glob("state/issues-run-*.json")).unlink()

    def test_fix_add_for_notes_on_a_landed_run_starts_a_standalone_run(self):
        # The one way in once the run is over: an empty fix attending notes (see
        # StandaloneFixRun for the state it leaves).
        self.leave_a_note()
        for kind in ("merge", "push", "branch"):
            with self.subTest(kind=kind):
                self.finish_all()
                self.run_script("issues_state.py", "pr", "described " + kind, "--kind", kind,
                                "--base", "main", "--closes-automatically")
                out = self.fix_add(check=False, notes=True)
                self.assertEqual(out.returncode, 0, out.stderr)
                self.assertEqual(out.stdout.strip(), "fix-1")
                state = self.state()
                self.assertTrue(state["standalone"])
                self.assertEqual([p["issue"] for p in state["plan"]], ["fix-1"])
                self.assertNotIn("pull_request", state)
                next(self.home.glob("state/issues-run-*.json")).unlink()

    def test_fix_add_is_refused_for_a_pull_request_that_is_not_failing(self):
        self.finish_all()
        self.run_script("issues_state.py", "pr", "https://gh/pr/1",
                        "--number", "1", "--base", "main", "--closes-automatically")
        out = self.fix_add(check=False)       # gh has no such pull request: it fails
        self.assertEqual(out.returncode, 2)
        self.assertIn("pull request #1", out.stderr)

    def test_fix_add_is_refused_while_an_issue_is_still_pending(self):
        self.init()
        self.run_script("issues_state.py", "done", "1")
        out = self.fix_add(check=False)
        self.assertEqual(out.returncode, 2)
        self.assertIn("#2", out.stderr)
        self.assertIn("#3", out.stderr)

    def test_fix_add_is_refused_while_the_run_is_blocked(self):
        self.finish_all()
        self.fix_add()
        self.run_script("issues_state.py", "block", "fix-1", "--reason", "needs more thought")
        out = self.fix_add(check=False)
        self.assertEqual(out.returncode, 2)
        self.assertIn("blocked", out.stderr)

    def test_fix_add_is_refused_when_a_named_issue_is_not_in_the_run(self):
        self.finish_all()
        out = self.fix_add(issues=[99], check=False)
        self.assertEqual(out.returncode, 2)
        self.assertIn("#99", out.stderr)

    def test_fix_add_is_refused_when_the_description_is_empty(self):
        self.finish_all()
        out = self.fix_add(description="   \n", check=False)
        self.assertEqual(out.returncode, 2)
        self.assertIn("empty", out.stderr)

    def test_next_hands_out_a_pending_fix_with_its_spec(self):
        self.finish_all()
        self.fix_add(issues=[1])
        _, payload = self.next_issue()
        self.assertEqual(payload["issue"], "fix-1")
        self.assertEqual(payload["fix"]["issues"], [1])
        self.assertIn("fix the thing", payload["fix"]["description"])

    def test_next_exits_3_once_the_fix_is_done(self):
        self.finish_all()
        self.fix_add()
        self.run_script("issues_state.py", "done", "fix-1")
        out, payload = self.next_issue()
        self.assertEqual(out.returncode, 3)
        self.assertTrue(payload["finished"])

    def test_done_block_unblock_attempt_all_work_on_a_fix_id(self):
        self.finish_all()
        self.fix_add()
        self.run_script("issues_state.py", "attempt", "fix-1")
        self.assertEqual(self.state()["attempts"]["fix-1"], 1)

        self.run_script("issues_state.py", "block", "fix-1", "--reason", "x")
        self.assertEqual(self.state()["blocked"]["issue"], "fix-1")

        self.run_script("issues_state.py", "unblock")
        self.assertEqual(self.state()["status"]["fix-1"], "pending")
        self.assertIsNone(self.state()["blocked"])

        self.run_script("issues_state.py", "done", "fix-1", "--commit", "cafefeed")
        self.assertEqual(self.state()["status"]["fix-1"], "done")
        self.assertEqual(self.state()["commits"]["fix-1"], "cafefeed")

    def test_status_lists_a_fix_in_the_table_with_its_title(self):
        self.finish_all()
        self.fix_add(issues=[1], description="do the thing better\nmore detail\n")
        out = self.run_script("issues_state.py", "status").stdout
        self.assertIn("fix-1", out)
        self.assertIn("do the thing better", out)


HEAD_ARG = "issues-1-2-3"


class FixAfterPullRequest(RunState):
    """`fix-add` and `fix-gate` once a pull request is recorded.

    One function decides (`fix_gate`), and GitHub is only asked when a pull
    request is recorded, through the fake `gh` and its two variables.
    """

    description_file = FixItems.description_file
    fix_add = FixItems.fix_add
    finish_all = FixItems.finish_all

    def setUp(self):
        super().setUp()
        self.git("branch", HEAD_ARG)
        self.head = self.git("rev-parse", HEAD_ARG)

    def record_pull_request(self, number=7, kind=None):
        args = ["pr", "https://github.com/o/r/pull/%d" % number, "--number", str(number),
                "--base", "main", "--closes-automatically"]
        if kind:
            args = ["pr", "described " + kind, "--kind", kind, "--base", "main"]
        self.finish_all()
        self.run_script("issues_state.py", *args)

    def serve(self, checks, state="OPEN", head=None, number=7, logs=None):
        pull = {"number": number, "url": "https://github.com/o/r/pull/%d" % number,
                "state": state, "headRefOid": head or self.head, "headRefName": HEAD_ARG,
                "statusCheckRollup": checks}
        self.env["FAKE_GH_PR_VIEW"] = json.dumps({str(number): pull})
        self.env["FAKE_GH_RUN_LOGS"] = json.dumps(logs or {})

    def check(self, name="tests (3.10)", conclusion="FAILURE", status="COMPLETED", job=5):
        return {"__typename": "CheckRun", "name": name, "workflowName": "CI",
                "status": status, "conclusion": conclusion,
                "detailsUrl": "https://github.com/o/r/actions/runs/9/job/%d" % job}

    def edit_state(self, edit):
        path = pathlib.Path(self.run_script("issues_state.py", "path").stdout.strip())
        state = json.loads(path.read_text())
        edit(state)
        path.write_text(json.dumps(state))

    def mark_published(self, fid):
        """As if the driver had pushed and commented for `fid`."""
        def edit(state):
            item = next(i for i in state["plan"] if i["issue"] == fid)
            item["fix"]["published"] = {"head": self.head, "pushed_at": "now", "commented": True}
        self.edit_state(edit)

    def gate(self, check=False, notes=False):
        return self.run_script("issues_state.py", "fix-gate", *(["--notes"] if notes else []),
                               check=check)

    leave_a_note = FixItems.leave_a_note

    def failing(self, logs=None):
        self.record_pull_request()
        self.serve([self.check(), self.check("lint", "SUCCESS", job=6)],
                   logs=logs if logs is not None else {"5": "FAILED test_x\nboom\n"})

    def test_without_a_pull_request_the_gate_is_review_and_gh_is_not_called(self):
        self.finish_all()
        self.env["PATH"] = self.path_without_gh()         # any call to gh would fail
        out = self.gate(check=True)
        self.assertEqual(json.loads(out.stdout), {"mode": "review"})
        self.fix_add()
        self.assertEqual(self.state()["plan"][-1]["issue"], "fix-1")
        self.assertNotIn("pull_request", self.state()["plan"][-1]["fix"])

    def test_a_failing_pull_request_opens_the_gate_and_fix_add_appends_a_fix(self):
        self.failing()
        out = self.gate(check=True)
        verdict = json.loads(out.stdout)
        self.assertEqual(verdict["mode"], "pr_failure")
        self.assertEqual(verdict["pull_request"]["number"], 7)
        self.assertNotIn("log", verdict["pull_request"]["checks"][0])
        self.assertEqual(self.fix_add(issues=[2]).stdout.strip(), "fix-1")
        state = self.state()
        self.assertEqual(state["status"]["fix-1"], "pending")
        self.assertEqual(state["plan"][-1]["depends_on"], [2])

    def test_the_fix_carries_the_evidence(self):
        self.failing()
        self.fix_add(description="make the tests pass\nmore detail")
        item = self.state()["plan"][-1]
        evidence = item["fix"]["pull_request"]
        self.assertEqual((evidence["number"], evidence["url"], evidence["head"]),
                         (7, "https://github.com/o/r/pull/7", self.head))
        self.assertEqual(len(evidence["checks"]), 1)
        check = evidence["checks"][0]
        self.assertEqual((check["name"], check["workflow"], check["result"], check["url"]),
                         ("tests (3.10)", "CI", "FAILURE",
                          "https://github.com/o/r/actions/runs/9/job/5"))
        self.assertEqual(check["log"], "FAILED test_x\nboom")
        description = item["fix"]["description"]
        self.assertTrue(description.startswith("make the tests pass\nmore detail\n\n"))
        self.assertIn("## Failing checks on pull request #7", description)
        self.assertIn("- CI / tests (3.10): FAILURE", description)
        self.assertTrue(description.rstrip().endswith("```"))
        self.assertIn("boom", description)
        self.assertEqual(item["title"], "make the tests pass")
        _, payload = self.next_issue()
        self.assertIn("boom", payload["fix"]["description"])

    def test_a_long_log_is_cut_and_a_missing_one_is_noted_without_refusing(self):
        self.failing(logs={"5": "\n".join("line %d" % k for k in range(400))})
        self.fix_add()
        log = self.state()["plan"][-1]["fix"]["pull_request"]["checks"][0]["log"]
        self.assertEqual(len(log.splitlines()), 150)
        self.assertTrue(log.endswith("line 399"))

        self.env["FAKE_GH_RUN_LOGS"] = "{}"
        # The first fix is still pending: finish and publish it so the gate looks again.
        self.run_script("issues_state.py", "done", "fix-1")
        self.mark_published("fix-1")
        self.serve([self.check()], logs={})
        out = self.fix_add(check=False)
        self.assertEqual(out.returncode, 0, out.stderr)
        fix = self.state()["plan"][-1]["fix"]
        self.assertIsNone(fix["pull_request"]["checks"][0]["log"])
        self.assertIn("no log", fix["pull_request"]["checks"][0]["log_note"])
        self.assertIn("no log", fix["description"])

    def assert_refused(self, reason, text):
        before = self.state()
        gate = self.gate()
        self.assertEqual(gate.returncode, 2)
        self.assertEqual(json.loads(gate.stdout), {"mode": "refused", "reason": reason})
        self.assertIn(text, gate.stderr)
        add = self.fix_add(check=False)
        self.assertEqual(add.returncode, 2)
        self.assertEqual(add.stderr, gate.stderr)
        self.assertEqual(self.state(), before)

    def test_every_other_state_of_the_pull_request_is_refused_with_its_reason(self):
        self.record_pull_request()
        ok, bad = self.check("a", "SUCCESS"), self.check()
        cases = [
            ("merged", dict(checks=[bad], state="MERGED"), "/issue-pilot:plan"),
            ("closed", dict(checks=[bad], state="CLOSED"), "/issue-pilot:plan"),
            ("pending", dict(checks=[ok, self.check("slow", "", "IN_PROGRESS")]),
             "still running"),
            ("not_failing", dict(checks=[ok, self.check("s", "SKIPPED")]), "by hand"),
            ("no_checks", dict(checks=[]), "by hand"),
            ("head_mismatch", dict(checks=[bad], head="c" * 40), "push or pull first"),
        ]
        for reason, kwargs, text in cases:
            with self.subTest(reason=reason):
                self.serve(**kwargs)
                self.assert_refused(reason, text)

    def test_the_head_mismatch_names_both_commits(self):
        self.record_pull_request()
        self.serve([self.check()], head="c" * 40)
        err = self.gate().stderr
        self.assertIn("c" * 40, err)
        self.assertIn(self.head, err)

    def test_a_run_branch_that_does_not_exist_is_a_head_mismatch(self):
        self.record_pull_request()
        self.git("branch", "-D", HEAD_ARG)
        self.serve([self.check()])
        self.assert_refused("head_mismatch", "no commit")

    def test_gh_failing_refuses_instead_of_falling_back_to_review(self):
        self.record_pull_request()
        self.env.pop("FAKE_GH_PR_VIEW", None)             # gh pr view exits 1
        self.assert_refused("gh_failed", "pull request #7")
        self.env["PATH"] = self.path_without_gh()
        self.assert_refused("gh_failed", "not installed")

    def test_a_merged_or_closed_pull_request_is_no_open_run_for_notes_only(self):
        # As over as a landed run: text is refused (see the refusals above), and
        # notes start a run of their own.
        self.record_pull_request()
        for state in ("MERGED", "CLOSED"):
            with self.subTest(state=state):
                self.serve([self.check()], state=state)
                out = self.gate(check=True, notes=True)
                self.assertEqual(json.loads(out.stdout), {"mode": "standalone"})

    def test_a_landed_run_is_refused_without_asking_github(self):
        self.record_pull_request(kind="merge")
        self.serve([self.check()])
        self.assert_refused("landed", "landed")

    def test_a_landed_run_is_standalone_for_notes_without_asking_github(self):
        self.record_pull_request(kind="merge")
        self.env["PATH"] = self.path_without_gh()         # any call to gh would fail
        out = self.gate(check=True, notes=True)
        self.assertEqual(json.loads(out.stdout), {"mode": "standalone"})

    def test_notes_are_refused_on_a_pull_request_with_failing_checks(self):
        self.failing()
        gate = self.gate(notes=True)
        self.assertEqual(gate.returncode, 2)
        self.assertEqual(json.loads(gate.stdout), {"mode": "refused", "reason": "notes_pr_failure"})
        self.assertIn("finding in words", gate.stderr)
        add = self.fix_add(check=False, notes=True)
        self.assertEqual(add.returncode, 2)
        self.assertEqual(add.stderr, gate.stderr)
        self.assertEqual(self.gate().returncode, 0)        # the same run, with text: accepted

    def test_notes_do_not_change_the_review_mode_or_the_other_refusals(self):
        self.finish_all()
        self.assertEqual(json.loads(self.gate(check=True, notes=True).stdout), {"mode": "review"})
        self.record_pull_request()
        self.serve([self.check("a", "SUCCESS")])
        text, notes = self.gate(), self.gate(notes=True)
        self.assertEqual((text.returncode, notes.returncode), (2, 2))
        self.assertEqual(text.stdout, notes.stdout)
        self.assertEqual(text.stderr, notes.stderr)

    def test_a_second_fix_is_refused_while_a_pull_request_fix_is_pending(self):
        self.failing()
        self.fix_add()
        self.assert_refused("fix_pending", "fix-1")
        self.run_script("issues_state.py", "done", "fix-1")
        self.assert_refused("fix_unpublished", "issues_run.sh --fix")
        self.mark_published("fix-1")
        self.assertEqual(self.gate().returncode, 0)

    def test_an_unpublished_fix_is_refused_before_github_is_asked(self):
        # Review fix-1: applied locally, not pushed yet, so the run branch is
        # ahead of the pull request; "push or pull first" would send the user to
        # push by hand, and the driver is what publishes.
        self.failing()
        self.fix_add()
        self.run_script("issues_state.py", "done", "fix-1")
        self.env.pop("FAKE_GH_PR_VIEW")                      # any call to gh would say gh_failed
        self.assert_refused("fix_unpublished", "fix-1")
        self.assertNotIn("push or pull", self.gate().stderr)
        self.edit_state(lambda s: s["plan"][-1]["fix"].update(
            published={"head": self.head, "pushed_at": "now"}))   # pushed, comment failed
        self.assert_refused("fix_unpublished", "fix-1")

    def test_the_old_refusals_come_first(self):
        self.init()
        self.run_script("issues_state.py", "done", "1")
        self.assert_refused("not_done", "#2")

    def test_fix_gate_and_fix_add_agree_on_standalone_too(self):
        self.record_pull_request()
        self.serve([self.check()], state="MERGED")
        self.leave_a_note()
        gate = self.gate(check=True, notes=True)
        self.assertEqual(json.loads(gate.stdout), {"mode": "standalone"})
        self.assertEqual(self.fix_add(notes=True).stdout.strip(), "fix-1")
        self.assertTrue(self.state()["standalone"])
        # And without the flag both refuse, the same way.
        next(self.home.glob("state/issues-run-*.json")).unlink()
        self.record_pull_request()
        self.assert_refused("merged", "/issue-pilot:plan")

    def test_fix_gate_and_fix_add_agree(self):
        self.record_pull_request()
        for checks in ([self.check()], [self.check("a", "SUCCESS")], []):
            self.serve(checks)
            gate = self.gate()
            add = self.fix_add(check=False)
            self.assertEqual(gate.returncode == 0, add.returncode == 0)
            if add.returncode == 0:
                self.run_script("issues_state.py", "done", "fix-1")

    def test_fix_gate_without_a_run_says_so(self):
        out = self.gate()
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("no run in progress", out.stderr)
        add = self.fix_add(check=False)
        self.assertEqual((add.returncode, add.stderr), (out.returncode, out.stderr))

    def test_fix_gate_for_notes_without_a_run_is_standalone(self):
        self.env["PATH"] = self.path_without_gh()         # nobody is asked about anything
        out = self.gate(check=True, notes=True)
        self.assertEqual(json.loads(out.stdout), {"mode": "standalone"})
        self.assertFalse(list(self.home.glob("state/issues-run-*.json")))

    def test_an_open_pull_request_is_never_no_run(self):
        # The refusals that stay, next to the one that went away: the pull
        # request is open, so it is still a run, whatever its checks say.
        self.record_pull_request()
        self.serve([self.check("a", "SUCCESS")])
        self.assertEqual(self.gate().returncode, 2)

    def test_status_names_the_failing_checks_under_the_fix(self):
        self.failing()
        self.fix_add(description="make the tests pass")
        lines = self.run_script("issues_state.py", "status").stdout.splitlines()
        k = next(i for i, line in enumerate(lines) if "fix-1" in line)
        self.assertIn("make the tests pass", lines[k + 1])
        self.assertEqual(lines[k + 2].strip(),
                         "failing checks of https://github.com/o/r/pull/7: tests (3.10)")

    def test_status_of_a_review_fix_has_no_checks_line(self):
        self.finish_all()
        self.fix_add()
        self.assertNotIn("failing checks", self.run_script("issues_state.py", "status").stdout)


class StandaloneFixRun(RunState):
    """`fix-add --notes` with no open run: a run of fixes only, on a branch of its own.

    Reached only with the internal `--notes` flag, on a project that sets
    `notes_marker` and has a note at the base branch; a fix with text is refused
    when there is no run (see FixItems and FixAfterPullRequest).
    """

    description_file = FixItems.description_file
    leave_a_note = FixItems.leave_a_note
    finish_all = FixItems.finish_all

    def setUp(self):
        super().setUp()
        self.leave_a_note()

    def fix_add(self, *, notes=True, **kwargs):
        return FixItems.fix_add(self, notes=notes, **kwargs)

    def configure(self, **extra):
        self.write_config({"test_command": "true", "notes_marker": "\\COMMENT{", **extra})

    def gate_notes(self, *args, check=False):
        return self.run_script("issues_state.py", "fix-gate", *args, check=check)

    def test_fix_add_with_no_state_creates_the_standalone_state(self):
        branches = self.git("branch", "--format=%(refname:short)")
        status = self.git("status", "--porcelain")
        out = self.fix_add(description="change the thing\nmore detail")
        self.assertEqual(out.stdout.strip(), "fix-1")
        state = self.state()
        self.assertTrue(state["standalone"])
        self.assertRegex(state["branch"], r"^issues-fix-\d{8}-\d{6}$")
        self.assertEqual(state["base_branch"], "main")
        self.assertEqual(state["base_commit"], self.git("rev-parse", "main"))
        self.assertNotIn("pull_request", state)
        self.assertEqual(state["notes"], "")
        self.assertEqual(state["status"], {"fix-1": "pending"})
        self.assertEqual(state["attempts"], {"fix-1": 0})
        self.assertEqual(state["commits"], {})
        self.assertIsNone(state["blocked"])
        self.assertEqual(len(state["plan"]), 1)
        item = state["plan"][0]
        self.assertEqual((item["issue"], item["depends_on"], item["clear_before"]),
                         ("fix-1", [], True))
        self.assertEqual(item["title"], "change the thing")
        self.assertEqual(item["fix"]["description"], "change the thing\nmore detail")
        self.assertEqual(item["fix"]["issues"], [])
        # Nothing but the state was touched: the branch is cut by the driver.
        self.assertEqual(self.git("branch", "--format=%(refname:short)"), branches)
        self.assertEqual(self.git("status", "--porcelain"), status)

    def test_the_branch_follows_the_configured_prefix(self):
        self.configure(branch_prefix="edits")
        self.fix_add()
        self.assertRegex(self.state()["branch"], r"^edits-fix-\d{8}-\d{6}$")

    def test_the_base_branch_is_the_configured_one(self):
        self._git("branch", "develop")
        self.configure(base_branch="develop")
        self._git("checkout", "-q", "develop")
        (self.repo / "dev.tex").write_text("\\COMMENT{on develop}\n")
        self._git("add", "dev.tex")
        self._git("commit", "-qm", "a note on develop")
        self._git("checkout", "-q", "main")
        self.fix_add()
        self.assertEqual(self.state()["base_branch"], "develop")
        self.assertEqual(self.state()["base_commit"], self.git("rev-parse", "develop"))
        self.assertNotEqual(self.state()["base_commit"], self.git("rev-parse", "main"))

    def test_issues_are_refused_in_standalone_mode(self):
        out = self.fix_add(issues=[3], check=False)
        self.assertEqual(out.returncode, 2)
        self.assertIn("--issues", out.stderr)
        self.assertFalse(list(self.home.glob("state/issues-run-*.json")))

    def test_an_empty_description_is_refused(self):
        out = self.fix_add(description="  \n", check=False)
        self.assertEqual(out.returncode, 2)
        self.assertFalse(list(self.home.glob("state/issues-run-*.json")))

    def test_the_branch_name_is_the_prefix_and_a_utc_timestamp(self):
        sys.path.insert(0, str(SCRIPTS))
        import pilot_config
        at = datetime.datetime(2026, 11, 29, 18, 2, 55, tzinfo=datetime.timezone.utc)
        self.assertEqual(pilot_config.fix_branch_name({"branch_prefix": "issues"}, at),
                         "issues-fix-20261129-180255")

    def test_a_branch_that_already_exists_stops_it(self):
        # The name comes from the clock to the second: pre-create every name the
        # next two seconds could give, which is what a collision looks like.
        now = datetime.datetime.now(datetime.timezone.utc)
        for k in range(-1, 4):
            at = now + datetime.timedelta(seconds=k)
            self._git("branch", at.strftime("issues-fix-%Y%m%d-%H%M%S"))
        out = self.fix_add(check=False)
        self.assertEqual(out.returncode, 2)
        self.assertIn("already exists", out.stderr)
        self.assertFalse(list(self.home.glob("state/issues-run-*.json")))

    def test_it_replaces_the_state_of_a_landed_run(self):
        self.finish_all()
        self.run_script("issues_state.py", "pr", "merged into main", "--kind", "merge",
                        "--base", "main", "--closes-automatically")
        self.fix_add()
        state = self.state()
        self.assertEqual(list(state["status"]), ["fix-1"])
        self.assertNotIn("pull_request", state)
        self.assertNotEqual(state["branch"], "issues-1-2-3")

    def test_a_second_fix_after_the_first_goes_through_review_mode(self):
        self.fix_add(description="first")
        self.run_script("issues_state.py", "done", "fix-1", "--commit", "abc123")
        gate = self.gate_notes("--notes")
        self.assertEqual(json.loads(gate.stdout), {"mode": "review"})
        before = self.state()
        # The run branch is where the notes of a review-mode fix are read from.
        self._git("branch", before["branch"], "main")
        self.assertEqual(self.fix_add(description="second").stdout.strip(), "fix-2")
        state = self.state()
        self.assertEqual([p["issue"] for p in state["plan"]], ["fix-1", "fix-2"])
        self.assertEqual(state["branch"], before["branch"])
        self.assertTrue(state["standalone"])
        self.assertEqual(state["status"], {"fix-1": "done", "fix-2": "pending"})

    def test_the_gate_still_refuses_what_it_refused_on_a_standalone_run(self):
        self.fix_add(description="first")
        out = self.gate_notes("--notes")
        # fix-1 is pending, which a review run accepts too (no issue is "not done").
        self.assertEqual(out.returncode, 0)
        self.run_script("issues_state.py", "block", "fix-1", "--reason", "stuck")
        out = self.gate_notes("--notes")
        self.assertEqual(out.returncode, 2)
        self.assertEqual(json.loads(out.stdout), {"mode": "refused", "reason": "blocked"})

    def test_status_does_not_talk_about_issues(self):
        self.fix_add(description="change the thing")
        out = self.run_script("issues_state.py", "status").stdout
        self.assertIn("fix-1", out)
        prose = [line for line in out.splitlines()
                 if not line.startswith(("branch", "logs:", "issue-pilot", " "*13))]
        self.assertNotIn("issue", "\n".join(prose))
        self.run_script("issues_state.py", "done", "fix-1", "--commit", "abc123")
        self.configure(landing="merge", tracker="local", base_branch="main")
        out = self.run_script("issues_state.py", "status").stdout
        self.assertIn("every item is done -- finish the run with /issue-pilot:pr", out)
        self.assertNotIn("/issue-pilot:close", out)
        self.assertNotIn("every issue", out)

    def test_status_says_open_the_pull_request_when_landing_is_a_pull_request(self):
        self.fix_add(description="change the thing")
        self.run_script("issues_state.py", "done", "fix-1")
        out = self.run_script("issues_state.py", "status").stdout
        self.assertIn("every item is done -- open the pull request with /issue-pilot:pr", out)

    def test_without_the_flag_there_is_no_way_in_and_nothing_is_written(self):
        out = self.fix_add(notes=False, check=False)
        self.assertEqual(out.returncode, 1)
        self.assertIn("no run in progress", out.stderr)
        self.assertFalse(list(self.home.glob("state/issues-run-*.json")))
        self.assertEqual(self.gate_notes().returncode, 1)
        self.assertEqual(json.loads(self.gate_notes("--notes", check=True).stdout),
                         {"mode": "standalone"})

    def test_fix_add_for_notes_is_refused_when_there_is_no_marker(self):
        self.write_config({"test_command": "true"})
        out = self.fix_add(check=False)
        self.assertEqual(out.returncode, 2)
        self.assertIn("notes_marker", out.stderr)
        self.assertFalse(list(self.home.glob("state/issues-run-*.json")))
        # The gate does not look at the files: it still says where this would go.
        self.assertEqual(json.loads(self.gate_notes("--notes", check=True).stdout),
                         {"mode": "standalone"})

    def test_fix_add_for_notes_is_refused_when_there_is_no_note(self):
        self._git("rm", "-q", "paper.tex")
        self._git("commit", "-qm", "the note is attended")
        out = self.fix_add(check=False)
        self.assertEqual(out.returncode, 2)
        self.assertIn("no note", out.stderr)
        self.assertFalse(list(self.home.glob("state/issues-run-*.json")))

    def test_the_note_has_to_be_at_the_base_branch_not_in_the_working_tree(self):
        self._git("rm", "-q", "paper.tex")
        self._git("commit", "-qm", "the note is attended")
        (self.repo / "later.tex").write_text("\\COMMENT{uncommitted}\n")
        self.assertEqual(self.fix_add(check=False).returncode, 2)

    def test_the_marker_definition_alone_is_not_a_note(self):
        (self.repo / "paper.tex").write_text("\\newcommand{\\COMMENT}[1]{[#1]}\n")
        self._git("commit", "-qam", "only the definition")
        self.assertEqual(self.fix_add(check=False).returncode, 2)

    def test_a_review_fix_for_notes_needs_a_note_on_the_run_branch(self):
        self.finish_all()
        self.run_script("issues_state.py", "done", "1")        # a run with issues, not landed
        branch = self.state()["branch"]
        self._git("branch", branch, "main")
        self._git("checkout", "-q", branch)
        self._git("rm", "-q", "paper.tex")
        self._git("commit", "-qm", "attended")
        self._git("checkout", "-q", "main")                    # main still has the note
        out = self.fix_add(check=False)
        self.assertEqual(out.returncode, 2)
        self.assertIn(f"the run branch {branch}", out.stderr)
        self.assertEqual(len(self.state()["plan"]), 3)
        self._git("checkout", "-q", branch)
        (self.repo / "paper.tex").write_text("\\COMMENT{again}\n")
        self._git("add", "paper.tex")
        self._git("commit", "-qm", "a new note")
        self._git("checkout", "-q", "main")
        self.assertEqual(self.fix_add().stdout.strip(), "fix-1")
        self.assertEqual(self.state()["plan"][-1]["issue"], "fix-1")
        self.assertNotIn("standalone", self.state())

    def test_the_issue_wording_is_unchanged_for_a_run_with_issues(self):
        self.finish_all()
        out = self.run_script("issues_state.py", "status").stdout
        self.assertIn("every issue is done", out)


class FixPublish(FixAfterPullRequest):
    """`fix-publish`: push the run branch and comment once, idempotently."""

    def applied_fix(self):
        """A pull-request fix that the driver applied: a commit, and `done`."""
        self.failing()
        self.fix_add(description="make the tests pass")
        self._git("checkout", "-q", HEAD_ARG)
        (self.repo / "fix.txt").write_text("the fix\n")
        self._git("add", "fix.txt")
        self._git("commit", "-qm", "fix the tests")
        self.commit = self.git("rev-parse", "HEAD")
        self._git("checkout", "-q", "main")
        self.run_script("issues_state.py", "done", "fix-1", "--commit", self.commit)

    def publish(self, check=True, env=None):
        return self.run_script("issues_state.py", "fix-publish", check=check, env=env)

    def comments(self):
        path = pathlib.Path(self.env["FAKE_GH_PR_COMMENT_LOG"])
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def origin_branch(self):
        out = subprocess.run(["git", "-C", str(self.origin), "rev-parse", "--verify", "-q",
                              "refs/heads/" + HEAD_ARG], capture_output=True, text=True)
        return out.stdout.strip()

    def test_it_pushes_the_run_branch_and_comments_once(self):
        self.applied_fix()
        out = self.publish()
        self.assertEqual(out.stdout.strip(),
                         "pushed issues-1-2-3 and commented on https://github.com/o/r/pull/7")
        self.assertEqual(self.origin_branch(), self.commit)
        comments = self.comments()
        self.assertEqual(len(comments), 1)
        self.assertEqual(comments[0]["args"][0], "7")
        published = self.state()["plan"][-1]["fix"]["published"]
        self.assertEqual(published["head"], self.commit)
        self.assertTrue(published["pushed_at"])
        self.assertTrue(published["commented"])

    def test_the_comment_names_the_fix_its_commit_and_the_checks(self):
        self.applied_fix()
        self.publish()
        body = self.comments()[0]["body"]
        self.assertIn("**fix-1**: make the tests pass", body)
        self.assertIn("`%s`" % self.commit[:9], body)
        self.assertIn("CI / tests (3.10)", body)
        self.assertNotIn("lint", body)           # that check passed
        self.assertTrue(body.rstrip().endswith(
            "🤖 Generated with [Claude Code](https://claude.com/claude-code)"))

    def test_run_again_it_does_nothing(self):
        self.applied_fix()
        self.publish()
        before = self.state()
        out = self.publish(check=False)
        self.assertEqual((out.returncode, out.stdout.strip()), (3, "nothing to publish"))
        self.assertEqual(len(self.comments()), 1)
        self.assertEqual(self.state(), before)

    def test_nothing_to_publish_has_its_own_exit_status(self):
        # The driver tells "pushed and commented" from "nothing was waiting" by
        # the exit status (0 vs 3), not by reading the words.
        self.applied_fix()
        self.assertEqual(self.publish(check=False).returncode, 0)
        self.assertEqual(self.publish(check=False).returncode, 3)

    def test_with_nothing_to_publish_it_calls_neither_git_push_nor_gh(self):
        self.finish_all()
        self.fix_add()                                  # a review fix: no pull request
        self.run_script("issues_state.py", "done", "fix-1")
        self.env["PATH"] = self.path_without_gh()
        out = self.publish(check=False)
        self.assertEqual((out.returncode, out.stdout.strip()), (3, "nothing to publish"))
        self.assertEqual(self.origin_branch(), "")

    def test_it_is_refused_while_an_item_is_not_done(self):
        self.failing()
        self.fix_add()
        out = self.publish(check=False)
        self.assertEqual(out.returncode, 2)
        self.assertIn("fix-1", out.stderr)
        self.assertEqual(self.comments(), [])
        self.assertEqual(self.origin_branch(), "")

    def test_it_is_refused_while_the_run_is_blocked(self):
        self.applied_fix()
        self.run_script("issues_state.py", "block", "fix-1", "--reason", "x")
        out = self.publish(check=False)
        self.assertEqual(out.returncode, 2)
        self.assertEqual(self.comments(), [])

    def test_a_failed_push_exits_1_and_records_nothing(self):
        self.applied_fix()
        self._git("remote", "set-url", "origin", str(self.origin.parent / "gone.git"))
        before = self.state()
        out = self.publish(check=False)
        self.assertEqual(out.returncode, 1)
        self.assertIn("git push", out.stderr)
        self.assertEqual(self.comments(), [])
        self.assertEqual(self.state(), before)

    def test_a_failed_comment_keeps_the_push_and_the_retry_only_comments(self):
        self.applied_fix()
        out = self.publish(check=False, env={"FAKE_GH_PR_COMMENT_FAIL": "1"})
        self.assertEqual(out.returncode, 1)
        self.assertIn("gh pr comment", out.stderr)
        self.assertEqual(self.origin_branch(), self.commit)
        published = self.state()["plan"][-1]["fix"]["published"]
        self.assertEqual(published["head"], self.commit)
        self.assertNotIn("commented", published)

        self.publish()
        self.assertEqual(len(self.comments()), 1)
        self.assertTrue(self.state()["plan"][-1]["fix"]["published"]["commented"])
        again = self.publish(check=False)
        self.assertEqual((again.returncode, again.stdout.strip()), (3, "nothing to publish"))
        self.assertEqual(len(self.comments()), 1)

    def test_the_comment_lists_every_fix_that_was_waiting(self):
        # The gate admits one pull-request fix at a time, so a second waiting
        # fix is made by hand here: publish itself still handles several.
        self.applied_fix()
        self.publish(env={"FAKE_GH_PR_COMMENT_FAIL": "1"}, check=False)

        def add_second(state):
            second = json.loads(json.dumps(state["plan"][-1]))
            second["issue"], second["title"] = "fix-2", "and the lint"
            second["fix"].pop("published")
            state["plan"].append(second)
            state["status"]["fix-2"] = "done"
            state["attempts"]["fix-2"] = 0
            state["commits"]["fix-2"] = self.commit
        self.edit_state(add_second)
        self.publish()
        body = self.comments()[0]["body"]
        self.assertIn("**fix-1**", body)
        self.assertIn("**fix-2**", body)
        self.assertEqual(len(self.comments()), 1)


    def status_last_line(self):
        lines = [l for l in self.run_script("issues_state.py", "status").stdout.splitlines()
                 if l.strip()]
        return next(l for l in lines if l.startswith(("every ", "pending")))

    def test_status_says_what_is_next_once_every_item_is_done(self):
        # No pull request: as ever.
        self.finish_all()
        self.assertEqual(self.status_last_line(),
                         "every issue is done -- open the pull request with /issue-pilot:pr")
        # A pull request and nothing waiting: it is open already, say where.
        self.record_pull_request()
        line = self.status_last_line()
        self.assertEqual(line, "every item is done -- the pull request is https://github.com/o/r/pull/7")

    def test_status_sends_an_unpublished_fix_to_the_driver_not_to_a_new_pull_request(self):
        self.applied_fix()
        line = self.status_last_line()
        self.assertIn("fix-1", line)
        self.assertIn("issues_run.sh --fix", line)
        self.assertNotIn("open the pull request", line)
        self.publish()
        self.assertEqual(self.status_last_line(),
                         "every item is done -- the pull request is https://github.com/o/r/pull/7")

    def test_status_of_a_landed_run_is_unchanged(self):
        self.record_pull_request(kind="merge")
        self.assertEqual(self.status_last_line(),
                         "every issue is done -- open the pull request with /issue-pilot:pr")


class QuickHelpers(PilotTestCase):
    """A run of three issues in a repository, and the files `quick` reads."""

    def setUp(self):
        super().setUp()
        self.write_issues({1: issue(1, "first"), 2: issue(2, "second"),
                           3: issue(3, "third")})
        self.run_script("issues_state.py", "init", "1", "2", "3",
                        "--branch", "issues-1-2-3")

    def quick(self):
        return self.run_script("issues_state.py", "quick").stdout

    def log_dir(self):
        d = self.home / "logs" / "issues-1-2-3"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def point_at(self, branch, pid):
        """Record the driver `--detach` would have launched, through the CLI."""
        self.run_script("issues_state.py", "driver-pointer", "--branch", branch,
                        "--pid", str(pid), "--log", str(self.home / "logs" / branch / "driver.log"))

    def stamp(self, ago=0):
        t = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=ago)
        return t.strftime("%Y-%m-%dT%H:%M:%SZ")

    def guard_log(self, *lines):
        self.home.mkdir(parents=True, exist_ok=True)
        (self.home / "usage-guard.log").write_text("\n".join(lines) + "\n")

    def lib_with_marking_guard(self):
        """A copy of the plugin whose usage-guard.sh leaves a marker when run."""
        lib = pathlib.Path(self.tmp.name) / "lib"
        shutil.copytree(SCRIPTS, lib / "scripts")
        (lib / "hooks").mkdir()
        self.marker = pathlib.Path(self.tmp.name) / "guard-ran"
        guard = lib / "hooks" / "usage-guard.sh"
        guard.write_text(f"#!/bin/sh\ntouch '{self.marker}'\necho GUARD-CHECK-OUTPUT\n")
        guard.chmod(0o755)
        return lib


class Quick(QuickHelpers):
    """`quick`: the answer `/issue-pilot:status` gives while the driver runs."""

    def test_a_live_driver_pid_is_running(self):
        (self.log_dir() / "driver.pid").write_text(f"{os.getpid()}\n")
        self.assertIn(f"driver     : running (pid {os.getpid()})", self.quick())

    def test_a_dead_driver_pid_is_not_running(self):
        proc = subprocess.Popen(["true"])
        proc.wait()
        (self.log_dir() / "driver.pid").write_text(f"{proc.pid}\n")
        self.assertIn(f"driver     : not running (pid {proc.pid})", self.quick())

    def test_no_driver_pid_is_not_detached(self):
        self.assertIn("driver     : not detached", self.quick())

    def test_without_a_run_it_says_so(self):
        shutil.rmtree(self.home / "state")
        out = self.run_script("issues_state.py", "quick", check=False)
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("no run in progress", out.stderr)

    def test_a_halt_file_is_shown_with_its_text(self):
        self.home.mkdir(parents=True, exist_ok=True)
        (self.home / "usage-guard.halt").write_text("weekly window at 97%\n")
        self.assertIn("guard      : halted -- weekly window at 97%", self.quick())

    def test_a_pause_that_has_not_ended_is_shown_with_its_window(self):
        self.guard_log(f"{self.stamp(60)} throttling: 5h window at 81% >= 70%, sleeping 3600s")
        out = self.quick()
        self.assertIn("guard      : paused until", out)
        self.assertIn("(5h at 81%)", out)

    def test_a_pause_followed_by_resuming_is_ok(self):
        self.guard_log(f"{self.stamp(60)} throttling: 5h window at 81% >= 70%, sleeping 3600s",
                       f"{self.stamp(10)} resuming after wait")
        self.assertIn("guard      : ok", self.quick())

    def test_a_pause_whose_sleep_has_ended_is_ok(self):
        self.guard_log(f"{self.stamp(7200)} throttling: 5h window at 81% >= 70%, sleeping 3600s")
        self.assertIn("guard      : ok", self.quick())

    def test_no_guard_files_is_ok(self):
        self.assertIn("guard      : ok", self.quick())

    def test_a_pause_is_found_in_the_tail_of_a_large_log(self):
        filler = [f"{self.stamp(5000)} ok: 5h window at 10% (threshold 70%)"] * 5000
        self.guard_log(*filler,
                       f"{self.stamp(5)} throttling: 5h window at 81% >= 70%, sleeping 3600s")
        self.assertIn("guard      : paused until", self.quick())

    def test_progress_counts_done_items_and_names_the_current_one(self):
        self.run_script("issues_state.py", "done", "1")
        self.assertIn("progress   : 1/3 done, current #2", self.quick())

    def test_progress_names_a_fix_as_current(self):
        for n in "123":
            self.run_script("issues_state.py", "done", n)
        desc = pathlib.Path(self.tmp.name) / "fix.txt"
        desc.write_text("do the thing better\n")
        self.run_script("issues_state.py", "fix-add", "--description-file", str(desc),
                        "--issues", "1")
        self.assertIn("progress   : 3/4 done, current fix-1", self.quick())

    def test_the_log_line_names_driver_log(self):
        self.assertIn("driver.log", self.quick())


class DriverPointer(QuickHelpers):
    """`driver-pointer` and what `quick` and `report` make of it."""

    def pointer(self, check=True):
        return self.run_script("issues_state.py", "driver-pointer", check=check)

    def test_no_pointer_exits_one(self):
        out = self.pointer(check=False)
        self.assertEqual(out.returncode, 1)
        self.assertEqual(out.stdout, "")

    def test_the_pointer_round_trips_and_sits_next_to_the_state_file(self):
        self.point_at("issues-7-8", 4242)
        data = json.loads(self.pointer().stdout)
        self.assertEqual(data["branch"], "issues-7-8")
        self.assertEqual(data["pid"], 4242)
        self.assertTrue(data["log"].endswith("issues-7-8/driver.log"))
        self.assertIn("started_at", data)
        state_file = pathlib.Path(self.run_script("issues_state.py", "path").stdout.strip())
        (file,) = state_file.parent.glob("issues-driver-*.json")
        self.assertEqual(file.name.replace("issues-driver-", "issues-run-"), state_file.name)

    def test_the_pointer_is_rewritten_by_the_next_detach(self):
        self.point_at("issues-7-8", 1)
        self.point_at("issues-9", 2)
        self.assertEqual(json.loads(self.pointer().stdout)["branch"], "issues-9")

    def test_an_unreadable_pointer_is_no_pointer(self):
        self.point_at("issues-7-8", 1)
        state_file = pathlib.Path(self.run_script("issues_state.py", "path").stdout.strip())
        (file,) = state_file.parent.glob("issues-driver-*.json")
        file.write_text("{not json")
        self.assertEqual(self.pointer(check=False).returncode, 1)

    def test_a_pointer_for_the_states_branch_behaves_as_driver_pid_does(self):
        (self.log_dir() / "driver.pid").write_text(f"{os.getpid()}\n")
        self.point_at("issues-1-2-3", os.getpid())
        out = self.quick()
        self.assertIn(f"driver     : running (pid {os.getpid()})", out)
        self.assertIn("progress   : 0/3 done", out)

    def test_the_pid_comes_from_the_pointers_branch_not_the_states(self):
        # The state names issues-1-2-3 and has a dead pid; the pointer names
        # another branch whose driver.pid is alive.
        proc = subprocess.Popen(["true"])
        proc.wait()
        (self.log_dir() / "driver.pid").write_text(f"{proc.pid}\n")
        other = self.home / "logs" / "issues-7-8"
        other.mkdir(parents=True)
        (other / "driver.pid").write_text(f"{os.getpid()}\n")
        self.point_at("issues-7-8", os.getpid())
        out = self.quick()
        self.assertIn(f"driver     : starting issues-7-8 (pid {os.getpid()})", out)
        self.assertIn("progress   : not initialised yet", out)
        self.assertIn("logs/issues-7-8/driver.log", out)
        self.assertNotIn("issues-1-2-3", out)

    def test_report_is_quick_while_the_pointed_driver_is_starting(self):
        other = self.home / "logs" / "issues-7-8"
        other.mkdir(parents=True)
        (other / "driver.pid").write_text(f"{os.getpid()}\n")
        self.point_at("issues-7-8", os.getpid())
        out = self.run_script("issues_state.py", "report").stdout
        self.assertTrue(out.startswith("report     : quick\n"))
        self.assertIn("starting issues-7-8", out)

    def test_status_names_the_pointers_log(self):
        other = self.home / "logs" / "issues-7-8"
        other.mkdir(parents=True)
        (other / "driver.pid").write_text(f"{os.getpid()}\n")
        self.point_at("issues-7-8", os.getpid())
        out = self.run_script("issues_state.py", "status").stdout
        self.assertIn("for issues-7-8", out)
        self.assertIn("logs/issues-7-8/driver.log", out)

    def test_a_dead_pointed_driver_says_it_stopped_before_initialising(self):
        proc = subprocess.Popen(["true"])
        proc.wait()
        other = self.home / "logs" / "issues-7-8"
        other.mkdir(parents=True)
        (other / "driver.pid").write_text(f"{proc.pid}\n")
        self.point_at("issues-7-8", proc.pid)
        out = self.quick()
        self.assertIn("stopped before initialising issues-7-8", out)


class Report(QuickHelpers):
    """`report`: the one command `/issue-pilot:status` runs; it chooses."""

    def report(self, lib=None):
        script = (lib / "scripts" if lib else SCRIPTS) / "issues_state.py"
        return subprocess.run([sys.executable, str(script), "report"], cwd=self.repo,
                              capture_output=True, text=True, env=self.env)

    def test_a_live_driver_gets_the_quick_answer_and_never_runs_the_guard(self):
        lib = self.lib_with_marking_guard()
        (self.log_dir() / "driver.pid").write_text(f"{os.getpid()}\n")
        (self.log_dir() / "driver.log").write_text("SECRET-LOG-LINE\n")
        out = self.report(lib)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertTrue(out.stdout.startswith("report     : quick\n"))
        self.assertIn("driver     : running", out.stdout)
        self.assertIn("progress   :", out.stdout)
        self.assertNotIn("SECRET-LOG-LINE", out.stdout)
        self.assertNotIn("GUARD-CHECK-OUTPUT", out.stdout)
        self.assertFalse(self.marker.exists())

    def assert_full(self, out, marker):
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertTrue(out.stdout.startswith("report     : full\n"))
        self.assertIn("repository :", out.stdout)  # the status table
        self.assertIn("--- usage ---", out.stdout)
        self.assertIn("GUARD-CHECK-OUTPUT", out.stdout)
        self.assertIn("--- driver.log", out.stdout)
        self.assertIn(marker, out.stdout)
        order = [out.stdout.index(x) for x in
                 ("repository :", "--- usage ---", "--- driver.log")]
        self.assertEqual(order, sorted(order))

    def test_a_dead_driver_gets_the_full_report(self):
        lib = self.lib_with_marking_guard()
        proc = subprocess.Popen(["true"])
        proc.wait()
        (self.log_dir() / "driver.pid").write_text(f"{proc.pid}\n")
        (self.log_dir() / "driver.log").write_text("one\nDRIVER-TAIL\n")
        self.assert_full(self.report(lib), "DRIVER-TAIL")
        self.assertTrue(self.marker.exists())

    def test_no_driver_pid_gets_the_full_report(self):
        lib = self.lib_with_marking_guard()
        (self.log_dir() / "driver.log").write_text("DRIVER-TAIL\n")
        self.assert_full(self.report(lib), "DRIVER-TAIL")

    def test_the_full_report_tails_only_the_last_lines_of_a_log(self):
        lib = self.lib_with_marking_guard()
        (self.log_dir() / "driver.log").write_text(
            "".join(f"line {i}\n" for i in range(200)))
        out = self.report(lib).stdout
        self.assertIn("line 199", out)
        self.assertIn("line 160", out)
        self.assertNotIn("line 159\n", out)

    def test_the_full_report_includes_the_most_recent_session_log(self):
        lib = self.lib_with_marking_guard()
        old = self.log_dir() / "issue-1-attempt-1.log"
        new = self.log_dir() / "issue-fix-1-attempt-1.log"
        old.write_text("OLD-SESSION\n")
        new.write_text("NEW-SESSION\n")
        os.utime(old, (1, 1))
        out = self.report(lib).stdout
        self.assertIn("NEW-SESSION", out)
        self.assertNotIn("OLD-SESSION", out)
        self.assertIn("--- issue-fix-1-attempt-1.log", out)

    def test_a_failing_guard_does_not_crash_the_report(self):
        lib = self.lib_with_marking_guard()
        guard = lib / "hooks" / "usage-guard.sh"
        guard.write_text("#!/bin/sh\necho boom >&2\nexit 7\n")
        out = self.report(lib)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("usage check failed (exit 7)", out.stdout)
        self.assertIn("boom", out.stdout)
        self.assertIn("--- driver.log", out.stdout)

    def test_a_missing_guard_does_not_crash_the_report(self):
        lib = self.lib_with_marking_guard()
        (lib / "hooks" / "usage-guard.sh").unlink()
        out = self.report(lib)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("usage check failed", out.stdout)

    def test_without_a_run_it_fails_as_status_does(self):
        shutil.rmtree(self.home / "state")
        out = self.report()
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("no run in progress", out.stderr)

    def test_status_md_is_one_unconditional_command(self):
        text = (SCRIPTS.parent / "commands" / "status.md").read_text()
        self.assertEqual(text.count("```bash"), 1)
        self.assertIn("issues_state.py\" report", text)
        self.assertNotIn("--check", text)
        self.assertNotIn("if the driver", text.lower())


class Wait(QuickHelpers):
    """`wait`: block while the detached driver lives, then notify and report."""

    def setUp(self):
        super().setUp()
        self.lib = self.lib_with_marking_guard()
        self.notify_log = pathlib.Path(self.env["FAKE_NOTIFY_LOG"])

    def start_wait(self, env=None):
        return subprocess.Popen(
            [sys.executable, str(self.lib / "scripts" / "issues_state.py"),
             "wait", "--interval", "0.1"], cwd=self.repo, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env={**self.env, **(env or {})})

    def wait_cmd(self, env=None):
        proc = self.start_wait(env)
        out, err = proc.communicate(timeout=30)
        return subprocess.CompletedProcess(proc.args, proc.returncode, out, err)

    def dead_pid(self):
        proc = subprocess.Popen(["true"])
        proc.wait()
        return proc.pid

    def notifications(self):
        if not self.notify_log.exists():
            return []
        return self.notify_log.read_text().splitlines()

    def test_a_dead_driver_returns_promptly_with_the_full_report(self):
        (self.log_dir() / "driver.pid").write_text(f"{self.dead_pid()}\n")
        (self.log_dir() / "driver.log").write_text("one\nDRIVER-TAIL\n")
        out = self.wait_cmd()
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertTrue(out.stdout.startswith("report     : full\n"))
        for part in ("repository :", "--- usage ---", "GUARD-CHECK-OUTPUT",
                     "--- driver.log", "DRIVER-TAIL"):
            self.assertIn(part, out.stdout)

    def test_the_report_is_the_one_report_prints_for_a_stopped_driver(self):
        (self.log_dir() / "driver.pid").write_text(f"{self.dead_pid()}\n")
        (self.log_dir() / "driver.log").write_text("DRIVER-TAIL\n")
        report = subprocess.run(
            [sys.executable, str(self.lib / "scripts" / "issues_state.py"), "report"],
            cwd=self.repo, capture_output=True, text=True, env=self.env)
        self.assertEqual(self.wait_cmd().stdout, report.stdout)

    def test_a_live_driver_keeps_it_waiting_until_the_driver_exits(self):
        child = subprocess.Popen(["sleep", "60"])
        self.addCleanup(lambda: (child.poll() is None and child.kill(), child.wait()))
        (self.log_dir() / "driver.pid").write_text(f"{child.pid}\n")
        proc = self.start_wait()
        self.addCleanup(lambda: (proc.poll() is None and proc.kill(), proc.wait()))
        with self.assertRaises(subprocess.TimeoutExpired):
            proc.wait(timeout=1)
        self.assertEqual(self.notifications(), [])
        child.kill()
        child.wait()  # reaped: an unreaped zombie still answers kill(pid, 0)
        out, err = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 0, err)
        self.assertTrue(out.startswith("report     : full\n"))
        self.assertEqual(len(self.notifications()), 1)

    def test_a_new_pid_written_while_waiting_is_the_one_that_counts(self):
        first = subprocess.Popen(["sleep", "60"])
        second = subprocess.Popen(["sleep", "60"])
        for child in (first, second):
            self.addCleanup(lambda c=child: (c.poll() is None and c.kill(), c.wait()))
        (self.log_dir() / "driver.pid").write_text(f"{first.pid}\n")
        proc = self.start_wait()
        self.addCleanup(lambda: (proc.poll() is None and proc.kill(), proc.wait()))
        (self.log_dir() / "driver.pid").write_text(f"{second.pid}\n")
        first.kill()
        first.wait()
        with self.assertRaises(subprocess.TimeoutExpired):
            proc.wait(timeout=1)
        second.kill()
        second.wait()
        proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 0)

    def test_no_driver_pid_returns_at_once_and_says_so(self):
        out = self.wait_cmd()
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("no detached driver", out.stdout.splitlines()[0])
        self.assertIn("report     : full", out.stdout)
        self.assertIn("--- usage ---", out.stdout)
        self.assertEqual(self.notifications(), [])

    def test_the_notification_says_the_run_finished(self):
        for n in ("1", "2", "3"):
            self.run_script("issues_state.py", "done", n)
        (self.log_dir() / "driver.pid").write_text(f"{self.dead_pid()}\n")
        self.wait_cmd()
        (call,) = self.notifications()
        self.assertIn("issues-1-2-3", call)
        self.assertIn("Finished", call)

    def test_the_notification_says_what_is_pending(self):
        self.run_script("issues_state.py", "done", "1")
        (self.log_dir() / "driver.pid").write_text(f"{self.dead_pid()}\n")
        self.wait_cmd()
        (call,) = self.notifications()
        self.assertIn("pending", call)
        self.assertIn("#2", call)

    def test_the_notification_names_the_blocked_item(self):
        self.run_script("issues_state.py", "done", "1")
        self.run_script("issues_state.py", "block", "2", "--reason", "tests are red")
        (self.log_dir() / "driver.pid").write_text(f"{self.dead_pid()}\n")
        self.wait_cmd()
        (call,) = self.notifications()
        self.assertIn("Blocked on #2", call)
        self.assertIn("tests are red", call)

    def test_a_failing_notify_send_changes_nothing(self):
        (self.log_dir() / "driver.pid").write_text(f"{self.dead_pid()}\n")
        good = self.wait_cmd()
        failing = self.wait_cmd(env={"FAKE_NOTIFY_EXIT": "1"})
        self.assertEqual(failing.returncode, 0, failing.stderr)
        self.assertEqual(failing.stdout, good.stdout)
        self.assertEqual(len(self.notifications()), 2)

    def test_a_missing_notify_send_changes_nothing(self):
        (self.log_dir() / "driver.pid").write_text(f"{self.dead_pid()}\n")
        # A PATH with only the tools the script needs, and no notify-send.
        bare = pathlib.Path(self.tmp.name) / "bare-bin"
        bare.mkdir()
        for tool in ("git", "true", "sh"):
            (bare / tool).symlink_to(shutil.which(tool))
        out = self.wait_cmd(env={"PATH": str(bare)})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertTrue(out.stdout.startswith("report     : full\n"))
        self.assertEqual(self.notifications(), [])

    def test_a_hung_notify_send_does_not_hang_wait(self):
        (self.log_dir() / "driver.pid").write_text(f"{self.dead_pid()}\n")
        slow = pathlib.Path(self.tmp.name) / "slow-bin"
        slow.mkdir()
        (slow / "notify-send").write_text("#!/bin/sh\nsleep 60\n")
        (slow / "notify-send").chmod(0o755)
        script = self.lib / "scripts" / "issues_state.py"
        code = ("import sys; sys.path.insert(0, %r); import issues_state; "
                "issues_state.NOTIFY_TIMEOUT = 0.5; "
                "issues_state.notify('t', 'm'); print('returned')"
                % str(self.lib / "scripts"))
        out = subprocess.run([sys.executable, "-c", code], cwd=self.repo,
                             capture_output=True, text=True, timeout=30,
                             env={**self.env, "PATH": f"{slow}{os.pathsep}{self.env['PATH']}"})
        self.assertIn("returned", out.stdout, out.stderr)
        self.assertTrue(script.exists())

    def other_driver(self, pid, log=None):
        """A driver for issues-7-8 while the state still names issues-1-2-3."""
        other = self.home / "logs" / "issues-7-8"
        other.mkdir(parents=True, exist_ok=True)
        (other / "driver.pid").write_text(f"{pid}\n")
        if log is not None:
            (other / "driver.log").write_text(log)
        self.point_at("issues-7-8", pid)

    def rewrite_state_as(self, branch):
        self.run_script("issues_state.py", "init", "1", "2", "--branch", branch)

    def test_a_pointer_for_the_states_branch_waits_like_driver_pid(self):
        child = subprocess.Popen(["sleep", "60"])
        self.addCleanup(lambda: (child.poll() is None and child.kill(), child.wait()))
        self.point_at("issues-1-2-3", child.pid)
        (self.log_dir() / "driver.pid").write_text(f"{child.pid}\n")
        proc = self.start_wait()
        self.addCleanup(lambda: (proc.poll() is None and proc.kill(), proc.wait()))
        with self.assertRaises(subprocess.TimeoutExpired):
            proc.wait(timeout=1)
        child.kill()
        child.wait()
        out, err = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 0, err)
        self.assertTrue(out.startswith("report     : full\n"))

    def test_a_driver_still_starting_another_run_keeps_wait_waiting(self):
        child = subprocess.Popen(["sleep", "60"])
        self.addCleanup(lambda: (child.poll() is None and child.kill(), child.wait()))
        self.other_driver(child.pid)
        proc = self.start_wait()
        self.addCleanup(lambda: (proc.poll() is None and proc.kill(), proc.wait()))
        with self.assertRaises(subprocess.TimeoutExpired):
            proc.wait(timeout=1)
        self.assertEqual(self.notifications(), [])

    def test_the_run_being_initialised_and_the_driver_stopping_gives_its_full_report(self):
        child = subprocess.Popen(["sleep", "60"])
        self.addCleanup(lambda: (child.poll() is None and child.kill(), child.wait()))
        self.other_driver(child.pid)
        proc = self.start_wait()
        self.addCleanup(lambda: (proc.poll() is None and proc.kill(), proc.wait()))
        self.rewrite_state_as("issues-7-8")
        child.kill()
        child.wait()
        out, err = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 0, err)
        self.assertTrue(out.startswith("report     : full\n"))
        self.assertIn("branch     : issues-7-8", out)
        self.assertEqual(len(self.notifications()), 1)

    def test_a_driver_that_dies_before_initialising_exits_one_with_its_log(self):
        child = subprocess.Popen(["sleep", "60"])
        self.addCleanup(lambda: (child.poll() is None and child.kill(), child.wait()))
        self.other_driver(child.pid, log="one\nDRIVER-TAIL\n")
        proc = self.start_wait()
        self.addCleanup(lambda: (proc.poll() is None and proc.kill(), proc.wait()))
        child.kill()
        child.wait()
        out, err = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 1, err)
        self.assertIn("driver for issues-7-8 stopped before initialising the run "
                      f"(pid {child.pid}); the state still describes issues-1-2-3", out)
        self.assertIn("DRIVER-TAIL", out)
        self.assertNotIn("report     : full", out)
        (call,) = self.notifications()
        self.assertIn("stopped before initialising", call)

    def test_without_a_run_it_fails_as_status_does(self):
        shutil.rmtree(self.home / "state")
        out = self.wait_cmd()
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("no run in progress", out.stderr)


class AtomicWrites(RunState):
    """The state is replaced whole, never truncated and rewritten in place.

    Review fix-2: a `report` read the state file empty while a driver was
    saving it, and crashed with a JSONDecodeError.
    """

    def run_python(self, code):
        return subprocess.run(
            [sys.executable, "-c",
             "import sys; sys.path.insert(0, %r); import issues_state\n%s"
             % (str(SCRIPTS), code)],
            cwd=self.repo, capture_output=True, text=True, timeout=60,
            env=self.env)

    def state_file(self):
        return pathlib.Path(self.run_script("issues_state.py", "path").stdout.strip())

    def leftovers(self):
        return [p.name for p in self.state_file().parent.iterdir()
                if p.name.endswith(".tmp")]

    def test_a_save_leaves_no_temporary_file_and_writes_what_it_always_wrote(self):
        self.init()
        self.run_script("issues_state.py", "next")
        self.assertEqual(self.leftovers(), [])
        text = self.state_file().read_text()
        self.assertEqual(text, json.dumps(json.loads(text), indent=2, ensure_ascii=False))

    def test_a_save_interrupted_before_the_replace_keeps_the_previous_state(self):
        self.init()
        path = self.state_file()
        before = path.read_text()
        out = self.run_python(
            "import os\n"
            "def boom(*a, **k): raise OSError('interrupted')\n"
            "os.replace = boom\n"
            "s = issues_state.load(); s['notes'] = 'changed'\n"
            "try:\n    issues_state.save(s)\n"
            "except OSError as e:\n    print('raised', e)\n")
        self.assertIn("raised interrupted", out.stdout, out.stderr)
        self.assertEqual(path.read_text(), before)
        self.assertEqual(self.leftovers(), [])

    def test_the_state_is_complete_at_the_instant_of_the_replace(self):
        self.init()
        path = self.state_file()
        out = self.run_python(
            "import os, json\n"
            "real = os.replace\n"
            "seen = []\n"
            "def spy(src, dst):\n"
            "    seen.append(json.loads(open(dst).read())['notes'])\n"
            "    seen.append(json.loads(open(src).read())['notes'])\n"
            "    real(src, dst)\n"
            "os.replace = spy\n"
            "s = issues_state.load(); old = s['notes']; s['notes'] = 'changed'\n"
            "issues_state.save(s)\n"
            "print(json.dumps([old] + seen))\n")
        old, at_destination, in_temporary = json.loads(out.stdout)
        self.assertEqual(at_destination, old)
        self.assertEqual(in_temporary, "changed")
        self.assertEqual(json.loads(path.read_text())["notes"], "changed")

    def test_the_driver_pointer_is_written_the_same_way(self):
        self.init()
        out = self.run_python(
            "import os\n"
            "def boom(*a, **k): raise OSError('interrupted')\n"
            "issues_state.write_driver_pointer('issues-1', 1, '/tmp/x')\n"
            "first = issues_state.driver_pointer_path().read_text()\n"
            "os.replace = boom\n"
            "try:\n    issues_state.write_driver_pointer('issues-2', 2, '/tmp/y')\n"
            "except OSError:\n    pass\n"
            "print(issues_state.driver_pointer_path().read_text() == first)\n")
        self.assertEqual(out.stdout.strip(), "True", out.stderr)
        self.assertEqual(self.leftovers(), [])

    def test_a_state_that_does_not_exist_is_still_refused(self):
        out = self.run_script("issues_state.py", "show", check=False)
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("no run in progress", out.stderr)


class FixCommandFollowsTheGate(unittest.TestCase):
    """commands/fix.md decides nothing about the run: it runs fix-gate and obeys."""

    def setUp(self):
        self.text = (SCRIPTS.parent / "commands" / "fix.md").read_text()
        self.step1 = self.text.split("## 1.", 1)[1].split("## 2.", 1)[0]

    def test_step_1_is_the_gate_and_nothing_else(self):
        self.assertIn('issues_state.py" fix-gate', self.step1)
        for forbidden in ('issues_state.py" status', 'issues_state.py" show'):
            self.assertNotIn(forbidden, self.step1)
        for mode in ('"mode": "review"', '"mode": "pr_failure"', '"mode": "standalone"',
                     "exits non-zero"):
            self.assertIn(mode, self.step1)
        self.assertIn("**Stop.**", self.step1)

    def test_the_standalone_row_syncs_the_base_and_is_only_for_notes(self):
        flat = " ".join(self.step1.split())
        self.assertIn("base_sync.sh", flat)
        self.assertIn("Only with `--notes`", flat)
        # A fix with text with no run is `/issue-pilot:plan` again.
        self.assertIn("suggest `/issue-pilot:plan $ARGUMENTS`", flat)
        self.assertIn("no run in progress", flat)

    def test_text_and_notes_are_two_ways_in_with_and_without_the_flag(self):
        flat = " ".join(self.text.split())
        self.assertIn("## The two ways in: text, or notes", self.text)
        for needle in ("call of `issues_state.py` below is made **without `--notes`**",
                       "call of `issues_state.py` below is made **with `--notes`**",
                       "fix-gate [--notes]", "Pass `--notes` only when `$ARGUMENTS` is empty",
                       "[--issues <n> ...] [--notes]", "Pass `--notes` exactly when you passed it",
                       "A fix **with text** always corrects a run",
                       "never types", "refused, writing nothing, unless `notes_marker` is set"):
            self.assertIn(needle, flat)
        self.assertNotIn("starts a **standalone fix run**: a run with no issues, only fixes, "
                         "on a branch of its own, which `/issue-pilot:pr` lands like any other. "
                         "Nothing is created in the tracker. Which of the three", flat)
        self.assertNotIn("small edit", flat)

    def test_the_standalone_differences_are_marked_in_every_step(self):
        flat = " ".join(self.text.split())
        for needle in ("**Standalone:** there is no run branch, no diff and no issue to read",
                       "**Not asked when standalone**",
                       "always when **standalone**",
                       "**Standalone:** the branch does not exist yet",
                       "**standalone:** the branch that was created",
                       "`/issue-pilot:pr` lands it"):
            self.assertIn(needle, flat)

    def test_the_old_judgements_about_the_state_are_gone(self):
        self.assertNotIn("is already recorded", self.text)
        self.assertNotIn("Any issue still `pending`", self.text)

    def test_the_pull_request_mode_says_what_the_driver_does(self):
        flat = " ".join(self.text.split())
        for needle in ("do **not** paste check names or logs", "push the branch and comment",
                       "base branch", "no `/issue-pilot:pr` to run afterwards"):
            self.assertIn(needle, flat)


class StandaloneFixText(unittest.TestCase):
    """The prompts and docs that describe a run with no issues."""

    ROOT = SCRIPTS.parent

    def flat(self, name):
        return " ".join((self.ROOT / name).read_text().split())

    def test_the_session_prompt_gives_the_standalone_commit_message_and_why(self):
        text = self.flat("scripts/prompts/one.md")
        self.assertIn("`standalone` is true in `issues_state.py show`", text)
        self.assertIn("`<summary> (fix-<k>)`", text)
        self.assertIn("about a review finding found after the fact", text)
        self.assertIn("which was untrue", text)

    def test_the_pull_request_command_handles_a_run_with_no_issues(self):
        text = self.flat("commands/pr.md")
        self.assertIn("**A run with no issues**", text)
        self.assertIn("no `Closes` lines, no `Issues:` line", text)
        self.assertIn("`--closes-automatically`", text)

    def test_the_readme_and_the_commands_say_how_a_small_edit_goes_in(self):
        readme = self.flat("README.md")
        self.assertIn("standalone fix runs", readme)
        self.assertNotIn("`/issue-pilot:fix make the introduction shorter`", readme)
        self.assertNotIn("small edit — a note left", readme)
        self.assertIn("A fix with text needs a run before it, and is refused otherwise", readme)
        self.assertIn("`--notes`", readme)
        self.assertIn("A small edit described in words, with no run, goes through "
                      "`/issue-pilot:plan`", readme)
        self.assertIn("standalone", self.flat("commands/status.md"))
        self.assertIn("standalone", self.flat("commands/run.md"))

    def test_fix_md_says_what_an_empty_request_means_and_runs_the_scanner(self):
        text = self.flat("commands/fix.md")
        self.assertIn("## The two ways in: text, or notes", self.text_of("commands/fix.md"))
        self.assertLess(text.index("The two ways in: text, or notes"), text.index("## 0."))
        self.assertIn('scripts/notes_scan.py" list --ref <ref>', text)
        for needle in ("base branch in `standalone` mode and the run branch in `review`",
                       "exits 3 or prints `[]`", "**stop**",
                       "In `pr_failure` mode they are refused",
                       "lists every note verbatim with its `path:line`",
                       "delete the note's call", "leaving the definition of the marker",
                       "`notes_scan.py list` on the run branch prints `[]`",
                       "the text is the request"):
            self.assertIn(needle, text)
        self.assertIn("notes_marker", text.split("---", 2)[1])     # the argument-hint

    def test_fix_md_does_not_claim_the_hook_found_notes(self):
        # Review fix-1: the hook lets an empty fix through on the marker alone,
        # because the notes may still be on the remote; the scan after the sync
        # is what refuses an empty request with no note.
        text = self.flat("commands/fix.md")
        self.assertNotIn("its tracked files carry at least one note", text)
        for needle in ("**without looking for notes**", "a hook must not fetch",
                       "**and no note at all**", "decided by the scanner's output and exit status",
                       "no note was found in the synced base branch"):
            self.assertIn(needle, text)

    def test_the_readme_documents_notes_marker_and_the_overleaf_loop(self):
        text = self.flat("README.md")
        self.assertIn("| `notes_marker` | none |", text)
        self.assertIn("### Notes in the files", self.text_of("README.md"))
        self.assertIn("`issues_dir` are not scanned", text)
        self.assertIn("leave notes in the document on Overleaf", text)
        self.assertIn("reaches the command without anything being looked for first", text)
        self.assertIn("refused by the command, after the sync", text)
        self.assertNotIn("no marker, or no note, an empty", text)
        self.assertIn("notes_marker", self.flat("CHANGELOG.md"))

    def test_init_asks_about_the_notes_marker_for_any_kind_of_project(self):
        # Review fix-4: the notes are not a LaTeX feature, so the question is
        # always asked and its options come from `detect`'s "notes" entry.
        text = " ".join(self.text_of("commands/init.md").split())
        self.assertIn("always asked", text)
        self.assertNotIn("asked only when", text)
        self.assertNotIn("do not ask", text.split("Notes left in the files")[1].split("Do not ask about")[0])
        for needle in ("`notes.found`", "`notes.suggested`", "`notes.source`",
                       "inside a comment of a program"):
            self.assertIn(needle, text)

    def test_the_readme_presents_the_notes_as_independent_of_the_language(self):
        text = self.flat("README.md")
        section = text.split("### Notes in the files")[1].split("### Not supported")[0]
        self.assertIn("Quarto", section)
        self.assertIn("# \\COMMENT{use a log scale}", section)
        self.assertIn("`/issue-pilot:init` always asks", section)
        self.assertIn("any tracked file", section)
        self.assertIn("`report.qmd`", section)

    def text_of(self, name):
        return (self.ROOT / name).read_text()

    def test_no_new_command_file_was_added(self):
        names = sorted(p.name for p in (self.ROOT / "commands").glob("*.md"))
        self.assertEqual(names, ["bug.md", "close.md", "fix.md", "init.md", "plan.md", "pr.md",
                                 "run.md", "status.md", "usage.md"])


class WatchInTheCommands(unittest.TestCase):
    """run.md and fix.md are the only instructions that start `wait`."""

    def text(self, name):
        return (SCRIPTS.parent / "commands" / name).read_text()

    def test_run_and_fix_start_wait_in_the_background_when_watch_is_on(self):
        for name in ("run.md", "fix.md"):
            text = self.text(name)
            for needle in ('pilot_config.py" get watch',
                           'issues_state.py" wait', "run_in_background"):
                self.assertTrue(needle in text, f"{name} lacks {needle}")

    def test_a_failed_detach_stops_before_the_wait(self):
        for name in ("run.md", "fix.md"):
            text = " ".join(self.text(name).split())
            for needle in ("exits non-zero", "do **not** start the background `wait`",
                           "stopped before initialising"):
                self.assertIn(needle, text, f"{name} lacks {needle}")

    def test_run_md_writes_the_notes_with_the_write_tool_in_one_step(self):
        text = self.text("run.md")
        self.assertIn("Write tool", text)
        self.assertIn("shell chain", text)

    def test_run_md_asks_for_a_fresh_notes_path(self):
        self.assertIn("notes-file --fresh", self.text("run.md"))

    def test_init_md_always_writes_model_and_effort(self):
        # Corrects a review finding (fix-1): init used to leave out model and
        # effort when they were the defaults.  Since fix-3 it is `write` that
        # does it, in code, and the command file says so.
        text = " ".join(self.text("init.md").split())
        self.assertIn("always writes `model`, `effort`, `tracker` and `landing`", text)
        self.assertIn("even when they are the defaults", text)

    def test_init_md_has_the_script_keep_read_and_write_the_file(self):
        # Review fix-3: a file rewritten by the session keeps only what the
        # session remembered, so reading and writing are the script's.
        text = " ".join(self.text("init.md").split())
        self.assertIn('pilot_config.py" current', text)
        self.assertIn('pilot_config.py" write --values-file', text)
        self.assertIn("Do not write `.issue-pilot.json` with the Write tool", text)
        self.assertIn("a file rewritten by a session keeps only what that session remembered", text)
        self.assertIn('"detected"', text)
        self.assertIn("notes_marker", text)
        self.assertIn("kept", text)
        self.assertIn("`write`'s output", text)
        # The sentences that told the session which keys to include are gone.
        self.assertNotIn("with `test_command`, `base_branch`, `model` and `effort` always", text)
        self.assertNotIn("plus any other setting that differs from its default", text)

    def test_status_md_never_waits(self):
        self.assertNotIn("wait", self.text("status.md").replace("do not wait", ""))


class IssuesGoThroughTheTracker(unittest.TestCase):
    """The commands and the per-issue prompt name one tool for issues, not `gh`."""

    FILES = ("commands/plan.md", "commands/run.md", "commands/fix.md",
             "scripts/prompts/one.md", "scripts/issues_run.sh")

    def text(self, name):
        return (SCRIPTS.parent / name).read_text()

    def test_only_the_update_edit_is_left_calling_gh_issue(self):
        lines = [(name, line.strip()) for name in self.FILES
                 for line in self.text(name).splitlines() if "gh issue" in line]
        self.assertEqual(len(lines), 1, lines)
        self.assertEqual(lines[0][0], "commands/plan.md")
        self.assertIn("gh issue edit", lines[0][1])

    def test_the_prompt_refers_to_the_tracker_the_way_the_driver_substitutes(self):
        text = self.text("scripts/prompts/one.md")
        self.assertTrue(text.startswith("issue-pilot item: {{ITEM}}"))
        self.assertNotIn("${CLAUDE_PLUGIN_ROOT}", text)
        self.assertNotIn("$ARGUMENTS", text)
        self.assertIn('python3 "{{ROOT}}/scripts/issues_tracker.py"', text)

    def test_the_commands_refer_to_it_through_the_plugin_root(self):
        for name in ("commands/plan.md", "commands/run.md", "commands/fix.md"):
            self.assertIn('python3 "${CLAUDE_PLUGIN_ROOT}/scripts/issues_tracker.py"',
                          self.text(name), name)

    def test_finishing_an_issue_is_spelled_out_in_order(self):
        text = self.text("scripts/prompts/one.md")
        order = [text.index(needle) for needle in (
            "(issue #<n>)", "git rev-parse HEAD", "issues_tracker.py\" comment <n> --body-file",
            "issues_tracker.py\" commit -m 'Record the outcome of issue #<n>'",
            "issues_state.py\" done <n> --commit <hash>")]
        self.assertEqual(order, sorted(order))
        self.assertNotIn('--commit "$(git rev-parse HEAD)"', text)

    def test_pr_md_hands_other_landings_to_run_land(self):
        text = self.text("commands/pr.md")
        self.assertIn('bash "${CLAUDE_PLUGIN_ROOT}/scripts/run_land.sh"', text)
        self.assertIn("run_land.sh\" --close-issues-only", text)
        self.assertIn("get landing", text)
        self.assertIn("Finish an issue-pilot run: open its pull request, or land it the way "
                      "the project is configured", text)
        self.assertIn("(local tracker, closed on this branch)", text)

    def test_init_md_step_5_proves_validity_after_everything_is_written(self):
        # Corrects a review finding (fix-1): "If that reports a problem" had come
        # to follow the exclude command instead of the check.
        text = self.text("commands/init.md")
        step = text.split("## 5. Write it", 1)[1].split("## 6.", 1)[0]
        order = [step.index(n) for n in (
            "base_sync.sh", "exclude .issue-pilot.json", "pilot_config.py\" write --values-file",
            "mkdir -p <issues_dir>", "exclude <issues_dir>/", "pilot_config.py\" check",
            "If that reports a problem")]
        self.assertEqual(order, sorted(order))

    def test_close_md_names_merge_in_step_2(self):
        text = self.text("commands/close.md")
        self.assertIn("`kind` is `merge`, `push` or `branch`", text)
        self.assertIn("it is reached only when closing the issues failed at landing time", " ".join(text.split()))

    def test_close_md_works_for_every_landing_and_tracker(self):
        text = self.text("commands/close.md")
        self.assertNotIn("gh issue", text)
        self.assertIn("issues_tracker.py\" close <n>", text)
        self.assertIn("issues_tracker.py\" commit --push", text)
        self.assertIn("git merge-base --is-ancestor <head>", text)
        self.assertIn("--force", text)
        self.assertIn("Close the issues of a run once its work is merged, when nothing "
                      "closed them automatically", text)

    def test_init_md_asks_everything_in_three_rounds(self):
        text = " ".join(self.text("commands/init.md").split())
        for needle in ("pilot_config.py\" hosting", "pilot_config.py\" exclude .issue-pilot.json",
                       "pilot_config.py\" tracking", "config_land.sh\" --direct",
                       "three rounds", "`tracker`", "`landing`", "`.issue-pilot.json`",
                       "The issues directory", "kept out", "versioned",
                       "(GitHub or not)"):
            self.assertIn(needle, text)
        # The pull-request flow is still there for GitHub.
        self.assertIn('config_land.sh" --merge', self.text("commands/init.md"))

    def test_the_readme_documents_every_setting_and_the_feature(self):
        sys.path.insert(0, str(SCRIPTS))
        import pilot_config
        readme = (SCRIPTS.parent / "README.md").read_text()
        rows = {line.split("|")[1].strip().strip("`") for line in readme.splitlines()
                if line.startswith("| `") and line.count("|") >= 4}
        for key in pilot_config.DEFAULTS:
            self.assertIn(key, rows, "README settings table lacks %s" % key)
        self.assertIn("## Without GitHub", readme)
        for needle in ("Overleaf", "landing", "issue-pilot:comment", ".git/info/exclude",
                       "Not supported"):
            self.assertIn(needle, readme)

    def test_the_example_configuration_lists_every_setting(self):
        sys.path.insert(0, str(SCRIPTS))
        import pilot_config
        example = json.loads((SCRIPTS.parent / ".issue-pilot.example.json").read_text())
        self.assertEqual(set(example), set(pilot_config.DEFAULTS))

    def test_the_release_is_one_section_with_unreleased_above_it(self):
        changelog = (SCRIPTS.parent / "CHANGELOG.md").read_text()
        version = json.loads((SCRIPTS.parent / ".claude-plugin" / "plugin.json").read_text())["version"]
        self.assertEqual(version, "0.16.1")
        self.assertEqual(changelog.count("## [0.16.1] - "), 1)
        # "[Unreleased]" sits above the release. It is not required to be empty:
        # changes that do not warrant a release (the website) wait there.
        self.assertLess(changelog.index("## [Unreleased]"), changelog.index("## [0.16.1] - "))
        self.assertNotRegex(changelog, r"\[0\.(9\.[1-9]|10\.[2-9]|11\.[1-9]|12\.[1-9]|13\.[3-9]|14\.[2-9]|15\.[1-9]|16\.[2-9]|1[7-9]\.\d+)\]")

    def test_plan_commits_and_pushes_the_new_issue(self):
        text = self.text("commands/plan.md")
        self.assertIn("commit --push", text)
        self.assertIn("Add issue <n>: <title>", text)


class WorksWithOrWithoutGithubText(unittest.TestCase):
    """The text a person meets first does not describe a GitHub-only tool."""

    ROOT = SCRIPTS.parent

    def read(self, name):
        return (self.ROOT / name).read_text()

    def test_plugin_and_marketplace_carry_the_same_description(self):
        plugin = json.loads(self.read(".claude-plugin/plugin.json"))
        market = json.loads(self.read(".claude-plugin/marketplace.json"))
        entry = [p for p in market["plugins"] if p["name"] == "issue-pilot"][0]
        self.assertEqual(plugin["description"], entry["description"])
        self.assertNotIn("GitHub issues into", plugin["description"])
        self.assertNotIn("list of GitHub issues", plugin["description"])
        self.assertIn("without it", plugin["description"])
        self.assertNotIn("GitHub issues", market["description"])
        # The catalog moved to INGEOTEC/plugins (issue 79).
        self.assertIn("INGEOTEC/plugins", market["description"])
        for keyword in ("git", "local-issues", "overleaf"):
            self.assertIn(keyword, plugin["keywords"])

    def test_readme_has_where_it_works_with_the_four_cases(self):
        text = self.read("README.md")
        self.assertIn("\n## Where it works\n", text)
        self.assertLess(text.index("## Where it works"), text.index("\n## Install\n"))
        section = text.split("## Where it works", 1)[1].split("\n## ", 1)[0]
        rows = [line for line in section.splitlines() if line.startswith("| ")]
        # the header and the four cases (the separator starts with `|-`)
        self.assertEqual(len(rows), 5, rows)
        for case, row in zip(("GitHub", "server of your own", "Overleaf", "No remote"), rows[1:]):
            self.assertIn(case, row)
        self.assertIn("(#without-github)", section)
        self.assertIn("\n## Without GitHub\n", text)

    def test_no_text_presents_github_as_the_only_way(self):
        phrases = ("list of GitHub issues", "not a GitHub issue", "no GitHub comment")
        for name in (".claude-plugin/plugin.json", ".claude-plugin/marketplace.json",
                     "commands/run.md", "commands/fix.md", "commands/plan.md",
                     "commands/pr.md", "commands/close.md", "commands/init.md",
                     "scripts/prompts/one.md", "README.md", "CONTRIBUTING.md"):
            text = self.read(name)
            for phrase in phrases:
                self.assertNotIn(phrase, text, name)


class GuardCheckOnOpencode(PilotTestCase):
    """`guard_check` for an opencode run: read for a claude-agent model, never otherwise."""

    def setUp(self):
        super().setUp()
        self.install_stub("curl")
        self.home.mkdir(parents=True, exist_ok=True)

    def report(self, state):
        out = subprocess.run(
            [sys.executable, "-c", "import issues_state; print(issues_state.guard_check(%r))" % state],
            cwd=SCRIPTS, capture_output=True, text=True,
            env={**self.env, "FAKE_CURL_LOG": str(self.home / "curl.log"), "USAGE_GUARD_INTERVAL": "0",
                 "FAKE_CODE": "200", "FAKE_HEADERS": "HTTP/1.1 200 OK\r\n\r\n"})
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout

    def test_a_claude_agent_model_is_read_as_a_claude_run(self):
        out = self.report({"engine": "opencode", "model": "claude-agent/sonnet"})
        self.assertNotIn("no usage reading for the opencode engine", out)
        self.assertTrue((self.home / "curl.log").exists())

    def test_any_other_model_takes_no_reading(self):
        for model in ("ollama/x", "default", "claude-agentx/y", None):
            with self.subTest(model=model):
                out = self.report({"engine": "opencode", "model": model})
                self.assertIn("no usage reading for the opencode engine", out)
                self.assertFalse((self.home / "curl.log").exists())

    def test_the_model_of_a_run_on_another_engine_is_not_looked_at(self):
        self.assertNotIn("opencode engine", self.report({"engine": "claude", "model": "claude-agent/x"}))


class GuardCheckOnCodex(PilotTestCase):
    """`guard_check` for a Codex run (issues 97 and 100): Codex's windows, never Claude's."""

    def setUp(self):
        super().setUp()
        self.install_stub("curl")
        self.install_stub("codex")
        self.home.mkdir(parents=True, exist_ok=True)

    def report(self, state, **env):
        out = subprocess.run(
            [sys.executable, "-c", "import issues_state; print(issues_state.guard_check(%r))" % state],
            cwd=SCRIPTS, capture_output=True, text=True,
            env={**self.env, "FAKE_CURL_LOG": str(self.home / "curl.log"), "USAGE_GUARD_INTERVAL": "0",
                 "FAKE_CODE": "200", "FAKE_HEADERS": "HTTP/1.1 200 OK\r\n\r\n", **env})
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout

    LIMITS = json.dumps({"rateLimits": {
        "primary": {"usedPercent": 33, "windowDurationMins": 300, "resetsAt": 4102444800},
        "secondary": {"usedPercent": 44, "windowDurationMins": 10080, "resetsAt": 4102444800}}})

    def test_a_codex_run_shows_codexs_windows(self):
        for model in ("gpt-x", "default", "claude-agent/sonnet", None):
            with self.subTest(model=model):
                out = self.report({"engine": "codex", "model": model}, FAKE_CODEX_RATE_LIMITS=self.LIMITS)
                report = json.loads(out)
                self.assertEqual(report["source"], "codex_rate_limits")
                self.assertEqual([(w["window"], w["percent"]) for w in report["windows"]],
                                 [("5h", 33), ("7d", 44)])
                self.assertFalse((self.home / "curl.log").exists())

    def test_a_codex_run_with_no_reading_says_why(self):
        report = json.loads(self.report({"engine": "codex"}))
        self.assertEqual(report["windows"], [])
        self.assertIn("did not answer", report["reason"])

    def test_the_halt_shown_is_codexs_own(self):
        (self.home / "usage-guard.halt").write_text("a Claude window\n")
        (self.home / "usage-guard-codex.halt").write_text("codex 7d window at 95%\n")
        report = json.loads(self.report({"engine": "codex"}, FAKE_CODEX_RATE_LIMITS=self.LIMITS))
        self.assertEqual(report["halt"], "codex 7d window at 95%")

    def test_a_run_on_another_engine_is_not_taken_for_codex(self):
        out = self.report({"engine": "claude"}, FAKE_CODEX_RATE_LIMITS=self.LIMITS)
        self.assertNotIn("codex_rate_limits", out)


if __name__ == "__main__":
    unittest.main()
