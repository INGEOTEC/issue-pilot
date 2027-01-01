"""The driver's control flow, exercised end to end against a fake `claude`.

What matters here is not that code gets written -- the fake writes a file -- but
that the driver makes the right decisions around it: when a conversation is
cleared, when a dead session is continued, when a run stops for good, and what it
refuses to start.
"""
import json
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from support import SCRIPTS, PilotTestCase, issue

sys.path.insert(0, str(SCRIPTS))
import detach_driver  # noqa: E402


class Run(PilotTestCase):
    def setUp(self):
        super().setUp()
        self.write_issues({1: issue(1, "first"),
                           2: issue(2, "second", body="builds on #1"),
                           3: issue(3, "third")})
        self.write_config({"test_command": "true"})
        self._git("push", "-q", "origin", "main")

    def plan(self, *actions):
        return {"FAKE_CLAUDE_PLAN": json.dumps(list(actions))}

    def state(self):
        return json.loads(self.run_script("issues_state.py", "show").stdout)

    def test_a_run_implements_every_issue_and_stops_at_the_pull_request(self):
        out = self.run_driver("--no-interview", "1", "2", check=True)
        self.assertEqual(self.state()["status"], {"1": "done", "2": "done"})
        self.assertIn("/issue-pilot:pr", out.stdout)
        # One pull request at the end means the driver must not open one itself.
        self.assertNotIn("pr create", out.stdout)

    def test_the_branch_is_named_after_the_issues_and_cut_from_the_base(self):
        self.run_driver("--no-interview", "1", "2", check=True)
        self.assertEqual(self.claude_branches(), ["issues-1-2", "issues-1-2"])
        self.assertEqual(self.git("merge-base", "issues-1-2", "main"),
                         self.git("rev-parse", "main"))
        self.assertEqual(self.state()["base_branch"], "main")

    def test_a_finished_run_stays_on_the_run_branch_for_review(self):
        # The next step is reviewing the work, and it is on the run branch.
        out = self.run_driver("--no-interview", "1", "2", check=True)
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD"), "issues-1-2")
        self.assertNotIn("back on main", out.stdout)
        self.assertIn("branch issues-1-2", out.stdout.splitlines()[-1])
        self.assertIn("/issue-pilot:pr", out.stdout.splitlines()[-1])
        # The work is all on the run branch, and the base branch was not moved.
        self.assertEqual(self.git("rev-list", "--count", "main..issues-1-2"), "2")
        self.assertEqual(self.git("rev-parse", "main"), self.git("rev-parse", "origin/main"))
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_the_pull_request_step_runs_on_the_run_branch_and_ends_on_the_base(self):
        self.run_driver("--pr", "--no-interview", "1", check=True)
        # issue #1, then the pull request session -- both with the work checked out.
        self.assertEqual(self.claude_branches(), ["issues-1", "issues-1"])
        self.assertIn("/issue-pilot:pr", self.claude_calls()[-1][1])
        self.assertIn("pull_request", self.state())
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD"), "main")

    def test_a_pull_request_session_that_records_nothing_leaves_the_work_checked_out(self):
        out = self.run_driver("--pr", "--no-interview", "1",
                              env=self.plan("done", "nopr"), check=True)
        self.assertNotIn("pull_request", self.state())
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD"), "issues-1")
        self.assertNotIn("back on main", out.stdout)

    def test_a_run_that_stops_early_stays_where_the_unfinished_work_is(self):
        self.run_driver("--no-interview", "1", "3", env=self.plan("block"))
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD"), "issues-1-3")

    def test_a_resumed_run_also_ends_on_the_run_branch(self):
        self.run_driver("--no-interview", "1", "3", env=self.plan("block"))
        self.run_driver("--resume", check=True)
        self.assertEqual(self.state()["status"], {"1": "done", "3": "done"})
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD"), "issues-1-3")

    @staticmethod
    def session_of(call):
        """(flag, id) for how a call addressed its conversation."""
        for flag in ("--session-id", "--resume"):
            if flag in call:
                return flag, call[call.index(flag) + 1]
        return None, None

    def test_an_independent_issue_starts_a_fresh_conversation(self):
        self.run_driver("--no-interview", "1", "2", check=True)
        first, second = self.claude_calls()
        # #1 has no history worth keeping; #2 names #1, so it must keep it --
        # by id, never as "the most recent conversation in this directory".
        self.assertEqual(self.session_of(first)[0], "--session-id")
        self.assertEqual(self.session_of(second)[0], "--resume")
        self.assertEqual(self.session_of(first)[1], self.session_of(second)[1])
        for call in (first, second):
            self.assertNotIn("--continue", call)

    def test_unrelated_issues_each_start_clean(self):
        self.run_driver("--no-interview", "1", "3", check=True)
        first, second = self.claude_calls()
        self.assertEqual(self.session_of(first)[0], "--session-id")
        self.assertEqual(self.session_of(second)[0], "--session-id")
        self.assertNotEqual(self.session_of(first)[1], self.session_of(second)[1])

    def test_the_current_conversation_is_kept_in_the_state(self):
        self.run_driver("--no-interview", "1", check=True)
        self.assertEqual(self.state()["session"],
                         self.session_of(self.claude_calls()[0])[1])

    def test_every_session_runs_on_the_configured_model(self):
        # Not on whatever model the caller happens to be using.
        self.write_config({"test_command": "true", "model": "opus", "effort": "low"})
        self._git("push", "-q", "origin", "main")
        self.run_driver("--no-interview", "1", check=True)
        call = self.claude_calls()[0]
        self.assertEqual(call[call.index("--model") + 1], "opus")
        self.assertEqual(call[call.index("--effort") + 1], "low")

    def test_the_state_records_the_model_the_run_is_using(self):
        # The same value the sessions were actually launched on, so the two
        # cannot drift apart.
        self.write_config({"test_command": "true", "model": "opus", "effort": "low"})
        self._git("push", "-q", "origin", "main")
        self.run_driver("--no-interview", "1", check=True)
        self.assertEqual(self.state()["model"], "opus")
        self.assertEqual(self.state()["effort"], "low")

    def test_a_resumed_run_re_records_the_model_from_the_current_configuration(self):
        self.run_driver("--no-interview", "1", "3", env=self.plan("block"))
        self.write_config({"test_command": "true", "model": "opus", "effort": "low"})
        self.run_driver("--resume", check=True)
        self.assertEqual(self.state()["model"], "opus")
        self.assertEqual(self.state()["effort"], "low")

    def test_the_autonomy_rules_reach_every_session(self):
        self.run_driver("--no-interview", "1", check=True)
        call = self.claude_calls()[0]
        rules = call[call.index("--append-system-prompt") + 1]
        self.assertIn("if you end your turn, the process ends", rules.lower())

    def test_an_unconfigured_repository_stops_the_run(self):
        # The one thing a run cannot work out for itself is what green means.
        (self.repo / ".issue-pilot.json").unlink()
        out = self.run_driver("--no-interview", "1")
        self.assertEqual(out.returncode, 78)
        self.assertIn("not configured", out.stderr)
        self.assertIn("/issue-pilot:init", out.stderr)
        self.assertEqual(self.claude_calls(), [])

    def keychain_run(self, uname="Darwin", found="0"):
        """Run the driver with no credentials anywhere but, maybe, a Keychain.

        macOS is simulated: the suite runs on Linux, so `uname` prints Darwin
        and `security` is a stub.  HOME is empty and both token variables are
        gone, or the developer's own credentials would leak in.  Both stubs are
        mandatory: on a real Mac they shadow the real tools, and the suite must
        never consult the real Keychain.
        """
        self.install_stub("uname")
        self.install_stub("security")
        home = pathlib.Path(self.tmp.name) / "empty-home"
        home.mkdir(exist_ok=True)
        self.security_log = pathlib.Path(self.tmp.name) / "security.log"
        env = dict(self.env)
        for key in ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY"):
            env.pop(key, None)
        env.update({"HOME": str(home), "FAKE_UNAME": uname,
                    "FAKE_SECURITY_FOUND": found,
                    "FAKE_SECURITY_LOG": str(self.security_log)})
        self.env = env
        return self.run_driver("--no-interview", "1")

    def security_calls(self):
        return (self.security_log.read_text().splitlines()
                if self.security_log.exists() else [])

    def test_a_keychain_item_counts_as_credentials_on_macos(self):
        out = self.keychain_run(found="1")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertNotIn("no credentials", out.stderr)
        self.assertEqual(len(self.claude_calls()), 1)

    def test_the_keychain_is_probed_by_service_name_and_never_read(self):
        self.keychain_run(found="1")
        calls = self.security_calls()
        self.assertEqual(len(calls), 1)
        self.assertIn("find-generic-password", calls[0])
        self.assertIn("Claude Code-credentials", calls[0])
        # -w would print the secret: existence is all the driver may ask for.
        self.assertNotIn("-w", calls[0].split())

    def test_no_keychain_item_on_macos_is_still_exit_78_and_names_the_way_out(self):
        out = self.keychain_run(found="0")
        self.assertEqual(out.returncode, 78)
        self.assertIn("no credentials", out.stderr)
        self.assertIn("Keychain", out.stderr)
        self.assertIn("claude login", out.stderr)
        self.assertIn("claude setup-token", out.stderr)
        self.assertEqual(self.claude_calls(), [])

    def test_the_keychain_is_never_probed_outside_macos(self):
        out = self.keychain_run(uname="Linux", found="1")
        self.assertEqual(out.returncode, 78)
        self.assertEqual(self.security_calls(), [])
        self.assertEqual(self.claude_calls(), [])

    def test_a_token_variable_wins_without_asking_the_keychain(self):
        self.install_stub("uname")
        self.install_stub("security")
        log = pathlib.Path(self.tmp.name) / "security.log"
        out = self.run_driver("--no-interview", "1", env={
            "FAKE_UNAME": "Darwin", "FAKE_SECURITY_LOG": str(log)})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertFalse(log.exists())

    def test_a_dirty_tree_stops_the_run_before_anything_happens(self):
        (self.repo / "README.md").write_text("modified\n")
        out = self.run_driver("--no-interview", "1")
        self.assertEqual(out.returncode, 2)
        self.assertIn("not clean", out.stderr)
        self.assertIn("README.md", out.stderr)
        self.assertEqual(self.claude_calls(), [])

    def test_untracked_files_count_as_dirty_and_the_way_out_is_named(self):
        # The run's commits must contain only the run's work; a stray notebook
        # swept into "implement issue #1" is worse than the stash it costs.
        (self.repo / "scratch.ipynb").write_text("{}\n")
        out = self.run_driver("--no-interview", "1")
        self.assertEqual(out.returncode, 2)
        self.assertIn("scratch.ipynb", out.stderr)
        self.assertIn("git stash -u", out.stderr)
        self.assertEqual(self.claude_calls(), [])

    def land_on_origin(self, name):
        """A commit on origin/main that the local clone does not have."""
        import pathlib, subprocess
        other = pathlib.Path(self.tmp.name) / ("other-" + name)
        subprocess.run(["git", "clone", "-q", str(self.origin), str(other)],
                       check=True, capture_output=True)
        (other / name).write_text("landed on origin\n")
        for cmd in (["git", "-c", "user.email=o@x", "-c", "user.name=o", "add", name],
                    ["git", "-c", "user.email=o@x", "-c", "user.name=o", "commit", "-qm", name],
                    ["git", "push", "-q", "origin", "HEAD:main"]):
            subprocess.run(cmd, cwd=other, check=True, capture_output=True)

    def test_the_run_branch_is_cut_from_origin_and_the_local_base_is_brought_up_to_it(self):
        self._git("push", "-q", "origin", "main")
        self.land_on_origin("upstream.txt")               # local main is now stale
        self.run_driver("--no-interview", "1", check=True)
        self.assertIn("upstream.txt", self.git("ls-tree", "--name-only", "issues-1"))
        self.assertEqual(self.git("merge-base", "issues-1", "origin/main"),
                         self.git("rev-parse", "origin/main"))
        # The local base branch was fast-forwarded on the way, not left behind.
        self.assertEqual(self.git("rev-parse", "main"), self.git("rev-parse", "origin/main"))
        self.assertEqual(self.state()["base_commit"], self.git("rev-parse", "origin/main"))

    def test_the_run_starts_from_origin_even_when_checked_out_elsewhere(self):
        self._git("push", "-q", "origin", "main")
        self._git("checkout", "-q", "-b", "feat/elsewhere")
        (self.repo / "elsewhere.txt").write_text("feature work\n")
        self._git("add", "elsewhere.txt")
        self._git("commit", "-qm", "feature work")
        self.run_driver("--no-interview", "1", check=True)
        self.assertNotIn("elsewhere.txt", self.git("ls-tree", "--name-only", "issues-1"))
        # The feature branch is left as it was; the tree ends on the run branch.
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD"), "issues-1")
        self.assertIn("elsewhere.txt", self.git("ls-tree", "--name-only", "feat/elsewhere"))
        self.assertEqual(self.git("merge-base", "issues-1", "origin/main"),
                         self.git("rev-parse", "origin/main"))

    def test_unpushed_commits_on_the_base_stop_the_run_and_are_kept(self):
        # The run must neither include the commit silently nor destroy it.
        (self.repo / "unpushed.txt").write_text("not on origin\n")
        self._git("add", "unpushed.txt")
        self._git("commit", "-qm", "unpushed work")
        out = self.run_driver("--no-interview", "1")
        self.assertEqual(out.returncode, 1)
        self.assertIn("ahead of origin/main", out.stderr)
        self.assertIn("unpushed work", out.stderr)
        self.assertIn("--from-head", out.stderr)
        self.assertFalse(self.git("branch", "--list", "issues-1"))
        self.assertEqual(self.git("rev-list", "--count", "origin/main..main"), "1")
        self.assertEqual(self.claude_calls(), [])

    def test_from_head_is_the_deliberate_exception(self):
        (self.repo / "unpushed.txt").write_text("not on origin\n")
        self._git("add", "unpushed.txt")
        self._git("commit", "-qm", "unpushed work")
        out = self.run_driver("--from-head", "--no-interview", "1", check=True)
        self.assertIn("off HEAD", out.stdout)
        self.assertIn("unpushed.txt", self.git("ls-tree", "--name-only", "issues-1"))

    def test_an_unreachable_origin_stops_the_run_instead_of_guessing(self):
        self._git("remote", "set-url", "origin", str(self.repo.parent / "gone.git"))
        out = self.run_driver("--no-interview", "1")
        self.assertEqual(out.returncode, 1)
        self.assertIn("could not fetch origin/main", out.stderr)
        self.assertIn("--from-head", out.stderr)
        self.assertEqual(self.claude_calls(), [])

    def test_plan_only_shows_the_plan_and_touches_nothing(self):
        out = self.run_driver("--plan-only", "1", "2", "3", check=True)
        self.assertIn("#1", out.stdout)
        self.assertIn("fresh conversation", out.stdout)
        self.assertIn("continues the previous one", out.stdout)
        self.assertIn("depends on #1", out.stdout)
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD"), "main")
        self.assertEqual(self.git("branch", "--list", "issues-1-2-3"), "")
        self.assertFalse(list(self.home.glob("state/issues-run-*.json")))
        self.assertEqual(self.claude_calls(), [])

    def prompt_of(self, call):
        return call[call.index("-p") + 1]

    def test_the_first_attempt_prompt_is_the_driver_owned_one_filled_in(self):
        # The per-issue prompt is a file of the driver's, not a slash command:
        # it must name the item, carry no placeholder Claude Code would have
        # expanded, and point at scripts that exist.
        self.run_driver("--no-interview", "1", check=True)
        prompt = self.prompt_of(self.claude_calls()[0])
        self.assertFalse(prompt.startswith("/"))
        self.assertEqual(prompt.splitlines()[0], "issue-pilot item: 1")
        self.assertNotIn("{{", prompt)
        self.assertNotIn("$ARGUMENTS", prompt)
        self.assertNotIn("${CLAUDE_PLUGIN_ROOT}", prompt)
        state_py = pathlib.Path(SCRIPTS / "issues_state.py")
        self.assertIn('python3 "%s"' % state_py, prompt)
        self.assertTrue(state_py.exists())

    def test_the_root_is_substituted_literally_even_with_special_characters(self):
        # A copy of the toolkit under a path with characters that are special
        # to sed (and to bash 5.2 replacements): `&` and `|`.
        plugin = self.repo.parent / "we&ird|dir"
        shutil.copytree(SCRIPTS, plugin / "scripts",
                        ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(SCRIPTS.parent / "hooks", plugin / "hooks")
        out = subprocess.run(
            ["bash", str(plugin / "scripts" / "issues_run.sh"), "--no-interview", "1"],
            cwd=self.repo, capture_output=True, text=True, env=self.env)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        prompt = self.prompt_of(self.claude_calls()[0])
        self.assertIn('python3 "%s/scripts/issues_state.py"' % plugin, prompt)
        self.assertNotIn("{{", prompt)

    def test_every_per_issue_invocation_pre_approves_the_tools(self):
        # What the command's frontmatter used to grant -- on first attempts and
        # on retries, which never went through the command.
        self.run_driver("--no-interview", "1", env=self.plan("touch", "done"),
                        check=True)
        first, second = self.claude_calls()
        for call in (first, second):
            tools = call[call.index("--allowedTools") + 1]
            self.assertEqual(sorted(tools.split()),
                             ["Bash", "Edit", "Glob", "Grep", "Read", "Write"])
        self.assertNotEqual(self.prompt_of(first), self.prompt_of(second))
        self.assertFalse(self.prompt_of(second).startswith("issue-pilot item:"))

    def test_a_missing_prompt_file_stops_the_driver_before_the_state_exists(self):
        plugin = self.repo.parent / "plugin-without-prompt"
        shutil.copytree(SCRIPTS, plugin / "scripts",
                        ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(SCRIPTS.parent / "hooks", plugin / "hooks")
        (plugin / "scripts" / "prompts" / "one.md").unlink()
        for args in (["--no-interview", "1"], ["--resume"], ["--fix"]):
            out = subprocess.run(
                ["bash", str(plugin / "scripts" / "issues_run.sh"), *args],
                cwd=self.repo, capture_output=True, text=True, env=self.env)
            self.assertNotEqual(out.returncode, 0, args)
            self.assertIn("one.md", out.stderr)
            self.assertFalse(list(self.home.glob("state/issues-run-*.json")), args)
            self.assertEqual(self.claude_calls(), [])
        # --plan-only starts no session and does not need the file.
        out = subprocess.run(
            ["bash", str(plugin / "scripts" / "issues_run.sh"), "--plan-only", "1"],
            cwd=self.repo, capture_output=True, text=True, env=self.env)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)

    def test_the_answers_gathered_beforehand_reach_the_run(self):
        notes = self.repo.parent / "notes.txt"
        notes.write_text("do not touch the parser\n")
        self.run_driver("--notes-file", str(notes), "1", check=True)
        self.assertIn("do not touch the parser", self.state()["notes"])

    def test_an_empty_notes_file_is_refused(self):
        notes = self.repo.parent / "empty.txt"
        notes.write_text("")
        out = self.run_driver("--notes-file", str(notes), "1")
        self.assertEqual(out.returncode, 2)
        self.assertIn("missing or empty", out.stderr)

    def test_a_session_that_died_mid_task_is_continued(self):
        # "touch" commits work but never marks the issue done -- the shape of a
        # session that ended its turn while work was in flight.
        out = self.run_driver("--no-interview", "1", env=self.plan("touch", "done"),
                              check=True)
        self.assertEqual(self.state()["status"]["1"], "done")
        self.assertEqual(self.state()["attempts"]["1"], 2)
        first, second = self.claude_calls()
        self.assertEqual(self.session_of(second),
                         ("--resume", self.session_of(first)[1]))
        self.assertIn("attempt 2/3", out.stdout)

    def test_a_declared_blocker_stops_the_run_without_retrying(self):
        out = self.run_driver("--no-interview", "1", "3", env=self.plan("block"))
        self.assertEqual(out.returncode, 1)
        self.assertEqual(self.state()["blocked"]["issue"], 1)
        # One attempt on #1, and #3 never started.
        self.assertEqual(len(self.claude_calls()), 1)
        self.assertEqual(self.state()["status"]["3"], "pending")

    def test_two_attempts_that_change_nothing_give_up_early(self):
        # Sessions dying before they can do anything will not be fixed by more
        # of them, so the driver stops without using its third attempt.
        out = self.run_driver("--no-interview", "1",
                              env=self.plan("nothing", "nothing", "nothing"))
        self.assertEqual(out.returncode, 1)
        self.assertEqual(len(self.claude_calls()), 2)
        self.assertIn("without changing anything",
                      self.state()["blocked"]["reason"])

    def test_a_halted_usage_guard_stops_the_run_between_issues(self):
        self.home.mkdir(parents=True, exist_ok=True)
        (self.home / "usage-guard.halt").write_text("7d window at 95%\n")
        out = self.run_driver("--no-interview", "1")
        self.assertEqual(out.returncode, 1)
        self.assertIn("usage guard halted", out.stderr)
        self.assertEqual(self.claude_calls(), [])

    def test_every_attempt_is_logged(self):
        self.run_driver("--no-interview", "1", env=self.plan("touch", "done"),
                        check=True)
        logs = sorted((self.home / "logs" / "issues-1").glob("issue-1-attempt-*.log"))
        self.assertEqual([p.name for p in logs],
                         ["issue-1-attempt-1.log", "issue-1-attempt-2.log"])
        self.assertIn("claude exited with status", logs[0].read_text())

    def test_detaching_without_answers_is_refused(self):
        # A detached run has nobody to interview, so it must be told up front.
        out = self.run_driver("--detach", "1")
        self.assertEqual(out.returncode, 2)
        self.assertIn("nobody to ask", out.stderr)
        self.assertEqual(self.claude_calls(), [])

    def wait_for_exit(self, pid, logdir, what="the detached run"):
        deadline = time.time() + 60
        while time.time() < deadline:
            try:
                os.kill(pid, 0)
            except OSError:
                return
            time.sleep(0.5)
        self.fail(f"{what} never finished:\n" + (logdir / "driver.log").read_text())

    def pointer(self):
        return json.loads(self.run_script("issues_state.py", "driver-pointer").stdout)

    def test_a_detached_run_returns_once_it_is_initialised_and_keeps_going(self):
        started = time.time()
        out = self.run_driver("--detach", "--no-interview", "1", "2", check=True)
        self.assertLess(time.time() - started, 20)
        self.assertIn("background", out.stdout)
        # By the time it returns, the state is this run's and the pointer names it.
        self.assertEqual(self.state()["branch"], "issues-1-2")

        logdir = self.home / "logs" / "issues-1-2"
        self.assertTrue((logdir / "driver.pid").exists())
        pid = int((logdir / "driver.pid").read_text().strip())
        pointer = self.pointer()
        self.assertEqual(pointer["branch"], "issues-1-2")
        self.assertEqual(pointer["pid"], pid)
        self.assertEqual(pointer["log"], str(logdir / "driver.log"))
        self.assertIn("started_at", pointer)

        self.wait_for_exit(pid, logdir)
        self.assertEqual(self.state()["status"], {"1": "done", "2": "done"})
        self.assertIn("/issue-pilot:pr", (logdir / "driver.log").read_text())

    def test_wait_started_after_a_stale_state_reports_the_new_run(self):
        # A finished run on another branch, its driver long dead.
        self.run_script("issues_state.py", "init", "3", "--branch", "issues-9")
        self.run_script("issues_state.py", "done", "3")
        old = self.home / "logs" / "issues-9"
        old.mkdir(parents=True)
        dead = subprocess.Popen(["true"])
        dead.wait()
        (old / "driver.pid").write_text(f"{dead.pid}\n")

        # Slow enough that the run is still going when we look at it.
        self.run_driver("--detach", "--no-interview", "1", "2", check=True,
                        env=self.plan("touch", "touch", "done", "done"))
        self.assertEqual(self.state()["branch"], "issues-1-2")
        report = self.run_script("issues_state.py", "report").stdout
        self.assertNotIn("issues-9", report)

        out = subprocess.run(
            [sys.executable, str(SCRIPTS / "issues_state.py"), "wait", "--interval", "0.2"],
            cwd=self.repo, capture_output=True, text=True, env=self.env, timeout=90)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("report     : full", out.stdout)
        self.assertIn("branch     : issues-1-2", out.stdout)
        self.assertNotIn("issues-9", out.stdout)

    def test_a_stale_state_never_shows_through_right_after_detaching(self):
        self.run_script("issues_state.py", "init", "3", "--branch", "issues-9")
        self.run_script("issues_state.py", "done", "3")
        self.run_driver("--detach", "--no-interview", "1", "2", check=True)
        # Whether the driver is still going or already done, it is issues-1-2.
        report = self.run_script("issues_state.py", "report").stdout
        self.assertIn("issues-1-2", report)
        self.assertNotIn("issues-9", report)
        # The driver may still be going.  Let it finish before the temporary
        # repository is removed: a driver still writing git objects under it
        # makes the cleanup fail with "Directory not empty" every so often.
        self.wait_for_exit(self.pointer()["pid"], self.home / "logs" / "issues-1-2")

    def test_a_detach_whose_driver_dies_before_initialising_fails(self):
        self._git("remote", "set-url", "origin", "/nonexistent")
        out = self.run_driver("--detach", "--no-interview", "1", "2")
        self.assertNotEqual(out.returncode, 0)
        self.assertNotIn("run started", out.stdout)
        self.assertIn("exited before initialising the run", out.stderr)
        self.assertIn("driver.log", out.stderr)
        # ...and the tail of the log, which carries the base sync error.
        self.assertIn("origin", out.stderr.split("last 20 lines")[-1])
        # The pointer and pid stay, so wait and report describe the failure.
        self.assertEqual(self.pointer()["branch"], "issues-1-2")
        self.assertTrue((self.home / "logs" / "issues-1-2" / "driver.pid").exists())

    def test_a_zero_timeout_returns_at_once_and_the_run_still_completes(self):
        out = self.run_driver("--detach", "--no-interview", "1", "2", check=True,
                              env={"ISSUE_PILOT_DETACH_TIMEOUT": "0"})
        logdir = self.home / "logs" / "issues-1-2"
        self.assertIn("still starting", out.stdout)
        self.assertIn(str(logdir / "driver.log"), out.stdout)
        self.assertNotIn("run started", out.stdout)
        pid = int((logdir / "driver.pid").read_text().strip())
        self.assertEqual(self.pointer()["pid"], pid)
        self.wait_for_exit(pid, logdir)
        self.assertEqual(self.state()["status"], {"1": "done", "2": "done"})

    def test_a_non_detached_run_writes_no_pointer(self):
        self.run_driver("--no-interview", "1", check=True)
        self.assertEqual(self.run_script("issues_state.py", "driver-pointer",
                                         check=False).returncode, 1)

    def test_plan_only_writes_no_pointer(self):
        self.run_driver("--plan-only", "--detach", "--no-interview", "1", check=True)
        self.assertEqual(self.run_script("issues_state.py", "driver-pointer",
                                         check=False).returncode, 1)


@unittest.skipUnless(hasattr(os, "killpg") and hasattr(os, "getsid"),
                     "needs POSIX process groups")
class DetachedRun(PilotTestCase):
    def setUp(self):
        super().setUp()
        root = pathlib.Path(self.tmp.name)
        self.toolkit = root / "issue pilot ; $literal"
        shutil.copytree(SCRIPTS, self.toolkit / "scripts")
        shutil.copytree(SCRIPTS.parent / "hooks", self.toolkit / "hooks")
        self.home = root / "pilot home ; $literal"
        self.env["ISSUE_PILOT_HOME"] = str(self.home)
        self.env["ISSUE_PILOT_DETACH_TIMEOUT"] = "45"
        self.tools = root / "tools"
        self.tools.mkdir()
        # Do not rely on the platform having (or lacking) a setsid executable.
        for name in ("git", "python3", "bash", "env", "dirname", "basename", "cat",
                     "sed", "grep", "awk", "uname", "date", "tr", "head", "tail",
                     "cut", "readlink", "mktemp", "rm", "tee", "md5sum", "md5", "wc",
                     "sleep", "mkdir", "touch", "sort", "uniq", "ln", "cp", "mv",
                     "chmod", "ls", "find", "xargs", "stat", "id", "kill", "diff", "perl"):
            found = shutil.which(name)
            if found:
                (self.tools / name).symlink_to(found)
        self.env["PATH"] = os.pathsep.join(map(str, (self.bindir, self.tools)))
        self.install_stub("curl")
        self.install_stub("codex")
        for engine in ("claude", "codex"):
            path = self.bindir / engine
            path.rename(path.with_suffix(".fake"))
            self.executable(path, """
import json, os, pathlib, sys, time
gate = pathlib.Path(os.environ["DETACH_GATE"])
if sys.argv[1:2] != ["app-server"]:
    print("fixture engine stderr", file=sys.stderr, flush=True)
    marker = gate / "engine.tmp"
    marker.write_text(json.dumps([os.getpid(), os.getpgrp(), os.getsid(0)]))
    marker.replace(gate / "engine")
    deadline = time.monotonic() + 75
    while not (gate / "release").exists():
        if time.monotonic() >= deadline:
            sys.exit("fake engine gate timed out")
        time.sleep(0.05)
os.execv(__file__ + ".fake", [__file__ + ".fake", *sys.argv[1:]])
""")
        self.executable(self.tools / "nohup", rf"""
import os, pathlib, sys
with (pathlib.Path(os.environ["DETACH_GATE"]) / "launch").open("a") as trace:
    trace.write("nohup\n")
os.execv({shutil.which("nohup")!r}, ["nohup", *sys.argv[1:]])
""")
        self.write_config({"test_command": "true"})
        self._git("push", "-q", "origin", "main")

    @staticmethod
    def executable(path, script):
        path.write_text("#!/usr/bin/env python3\n" + script)
        path.chmod(0o755)

    def state(self):
        return json.loads(self.run_script("issues_state.py", "show").stdout)

    def driver_command(self, *args):
        return ["bash", str(self.toolkit / "scripts" / "issues_run.sh"), *args]

    def wait_for_file(self, path):
        deadline = time.monotonic() + 50
        while not path.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(path.exists(), f"timed out waiting for {path}")
        return path.read_text()

    def stop_caller(self, caller):
        if caller.poll() is None:
            # The still-live group leader is our own child, started below.
            self.assertEqual(os.getpgid(caller.pid), caller.pid)
            os.killpg(caller.pid, signal.SIGKILL)
            caller.wait(timeout=10)
        caller.stdin.close()

    def release_driver(self, gate, pid_file):
        (gate / "release").touch()
        if pid_file.exists():
            pid = int(pid_file.read_text())
            deadline = time.monotonic() + 40
            while time.monotonic() < deadline:
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    return
                # A killed orphan can remain a zombie under a container's PID 1.
                if sys.platform == "linux":
                    try:
                        stat = pathlib.Path(f"/proc/{pid}/stat").read_text()
                    except FileNotFoundError:
                        return
                    except OSError:
                        pass
                    else:
                        if stat.rsplit(") ", 1)[-1].startswith("Z "):
                            return
                time.sleep(0.1)
            self.fail(f"fixture driver {pid} did not exit after release")

    def launch(self, branch, *args, markers=None, shell="bash"):
        gate = pathlib.Path(tempfile.mkdtemp(prefix=f"{branch}-gate-", dir=self.tmp.name))
        logdir = self.home / "logs" / branch
        pid_file = logdir / "driver.pid"
        self.addCleanup(self.release_driver, gate, pid_file)
        invoke = ["-c", "exec $argv"] if shell == "fish" else [
            "-c", 'exec "$@"', "pilot-detach"]
        cmd = [shutil.which(shell), *invoke, *self.driver_command("--detach", *args)]
        # Keep an anchor alive in the launcher's private group after Bash returns,
        # so its group can be killed without ever targeting the test runner.
        caller = subprocess.Popen([sys.executable, "-c", """
import json, pathlib, subprocess, sys
receipt = pathlib.Path(sys.argv[1])
out = subprocess.run(sys.argv[2:], capture_output=True, text=True, timeout=55)
tmp = receipt.with_suffix(".tmp")
tmp.write_text(json.dumps([out.returncode, out.stdout, out.stderr]))
tmp.replace(receipt)
sys.stdin.read()
""", str(gate / "receipt"), *cmd], cwd=self.repo, start_new_session=True,
            stdin=subprocess.PIPE, env={**self.env, **(markers or {}), "DETACH_GATE": str(gate)})
        self.addCleanup(self.stop_caller, caller)
        code, stdout, stderr = json.loads(self.wait_for_file(gate / "receipt"))
        return caller, gate, logdir, subprocess.CompletedProcess(cmd, code, stdout, stderr)

    def check_started(self, gate, logdir, out):
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("run started in the background", out.stdout)
        pid = int((logdir / "driver.pid").read_text())
        pointer = json.loads(self.run_script("issues_state.py", "driver-pointer").stdout)
        self.assertEqual((pointer["pid"], pointer["branch"], pointer["log"]),
                         (pid, logdir.name, str(logdir / "driver.log")))
        self.assertIn(f"(pid {pid})", out.stdout)
        engine_pid, engine_group, engine_session = json.loads(self.wait_for_file(gate / "engine"))
        self.assertNotEqual(engine_pid, pid)
        self.assertEqual(os.getpgid(pid), engine_group)
        self.assertEqual(os.getsid(pid), engine_session)
        status = self.run_script("issues_state.py", "status").stdout
        self.assertIn(f"running (pid {pid})", status)
        return pid

    def release_and_wait(self, gate):
        (gate / "release").touch()
        out = subprocess.run(
            [sys.executable, str(SCRIPTS / "issues_state.py"), "wait", "--interval", "0.2"],
            cwd=self.repo, capture_output=True, text=True, env=self.env, timeout=45)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("report     : full", out.stdout)

    def capture_completion(self):
        observer = self.toolkit / "scripts" / "codex_watch.py"
        observer.write_text(observer.read_text().replace("INTERVAL = 60", "INTERVAL = 0.1"))
        script = """
import json, os, pathlib, sys
if "DETACH_GATE" in os.environ:
    gate = pathlib.Path(os.environ["DETACH_GATE"])
    args = sys.argv[-2:]
    if pathlib.Path(sys.argv[0]).name == "osascript":
        args.reverse()
    with (gate / "notices").open("a") as log:
        log.write(json.dumps(args) + "\\n")
"""
        for command in ("osascript", "notify-send"):
            self.executable(self.bindir / command, script)

    def completion(self, gate):
        self.wait_for_file(gate / "notices")
        state_dir = self.home / "state"

        def registrations():
            return [p for p in state_dir.glob("*.watch-*") if p.suffix != ".json"]

        deadline = time.monotonic() + 5
        while registrations() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(registrations(), [])
        notices = (gate / "notices").read_text()
        self.assertEqual(len(notices.splitlines()), 1, notices)
        return json.loads(notices)[1]

    def test_codex_without_setsid_survives_caller_cleanup(self):
        self.capture_completion()
        self.write_issues({1: issue(1), 2: issue(2)})
        notes = 'literal $HOME; `touch surprise` "$(touch surprise)"'
        caller, gate, logdir, out = self.launch(
            "issues-1-2", "--engine", "claude", "--notes", notes, "1", "2",
            markers={"CODEX_THREAD_ID": "fixture"})
        pid = self.check_started(gate, logdir, out)
        self.assertEqual(os.getsid(pid), pid)
        self.assertFalse((gate / "launch").exists())
        self.assertEqual(self.state()["notes"], notes)
        self.assertEqual(self.state()["status"], {"1": "pending", "2": "pending"})
        self.assertIn("Completion mode: desktop alert", out.stdout)
        self.assertFalse((gate / "notices").exists())
        intervening = self.run_script("issues_state.py", "quick")
        self.assertIn(f"running (pid {pid})", intervening.stdout)
        self.stop_caller(caller)
        self.release_and_wait(gate)
        self.assertIn("Finished: every issue is done", self.completion(gate))
        self.assertEqual(self.state()["status"], {"1": "done", "2": "done"},
                         (logdir / "driver.log").read_text())
        self.assertEqual(self.state()["attempts"], {"1": 1, "2": 1})
        self.assertIn("fixture engine stderr", (logdir / "driver.log").read_text())
        self.assertFalse((self.repo / "surprise").exists())

    def install_setsid(self):
        installed = shutil.which("setsid")
        command = (f"os.execv({installed!r}, ['setsid', *sys.argv[1:]])"
                   if installed else "os.setsid()\nos.execvp(sys.argv[1], sys.argv[1:])")
        self.executable(self.tools / "setsid", r"""
import os, pathlib, sys
with (pathlib.Path(os.environ["DETACH_GATE"]) / "launch").open("a") as trace:
    trace.write("setsid\n")
""" + command + "\n")

    def test_non_codex_hosts_keep_the_legacy_launcher_even_with_the_codex_engine(self):
        hosts = {
            "claude": {"CLAUDECODE": "1"},
            "opencode": {"OPENCODE": "1"},
            "copilot": {"COPILOT_CLI": "1"},
            "none": {},
            "ambiguous": {"CODEX_THREAD_ID": "fixture", "COPILOT_CLI": "1"},
            "detection error": {"CODEX_THREAD_ID": "fixture"},
        }
        self.write_issues({n: issue(n) for n in range(1, 2 * len(hosts) + 1)})
        for has_setsid in (False, True):
            if has_setsid:
                self.install_setsid()
            for offset, (name, markers) in enumerate(hosts.items(), 1):
                number = str(offset + has_setsid * len(hosts))
                with self.subTest(host=name, setsid=has_setsid):
                    detector = self.toolkit / "scripts" / "pilot_host.py"
                    if name == "detection error":
                        original = detector.read_text()
                        detector.write_text("print('codex')\nraise SystemExit(1)\n")
                    try:
                        caller, gate, logdir, out = self.launch(
                            f"issues-{number}", "--engine", "codex", "--no-interview",
                            number, markers=markers)
                        pid = self.check_started(gate, logdir, out)
                        expected = ["setsid", "nohup"] if has_setsid else ["nohup"]
                        self.assertEqual((gate / "launch").read_text().splitlines(), expected)
                        self.assertEqual(os.getsid(pid), pid if has_setsid else caller.pid)
                        self.assertEqual(self.state()["engine"], "codex")
                        self.release_and_wait(gate)
                        self.assertEqual(self.state()["status"], {number: "done"})
                        self.assertEqual(self.state()["attempts"], {number: 1})
                        self.stop_caller(caller)
                    finally:
                        if name == "detection error":
                            detector.write_text(original)

    def test_codex_keeps_using_setsid_when_it_is_installed(self):
        self.install_setsid()
        self.write_issues({1: issue(1)})
        caller, gate, logdir, out = self.launch(
            "issues-1", "--engine", "claude", "--no-interview", "1",
            markers={"CODEX_THREAD_ID": "fixture"})
        pid = self.check_started(gate, logdir, out)
        self.assertEqual((gate / "launch").read_text().splitlines(), ["setsid", "nohup"])
        self.assertEqual(os.getsid(pid), pid)
        self.stop_caller(caller)
        self.release_and_wait(gate)
        self.assertEqual(self.state()["attempts"], {"1": 1})
        self.assertEqual(self.state()["status"], {"1": "done"})

    def test_codex_resume_and_fix_survive_caller_cleanup(self):
        self.capture_completion()
        self.write_issues({1: issue(1)})
        gate = pathlib.Path(self.tmp.name) / "foreground-gate"
        gate.mkdir()
        (gate / "release").touch()
        out = subprocess.run(
            self.driver_command("--engine", "claude", "--no-interview", "1"),
            cwd=self.repo, capture_output=True, text=True, timeout=45,
            env={**self.env, "DETACH_GATE": str(gate), "FAKE_CLAUDE_PLAN": '["block"]',
                 "CODEX_THREAD_ID": "fixture"})
        self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
        self.assertEqual(self.state()["blocked"]["issue"], 1)
        self.assertEqual(self.run_script("issues_state.py", "driver-pointer",
                                         check=False).returncode, 1)
        for mode, item in (("--resume", "1"), ("--fix", "fix-1")):
            if mode == "--fix":
                desc = gate / "review.txt"
                desc.write_text("fixture review finding")
                self.run_script("issues_state.py", "fix-add", "--description-file",
                                str(desc), "--issues", "1")
            caller, stage, logdir, out = self.launch(
                "issues-1", mode, markers={"CODEX_THREAD_ID": "fixture"})
            pid = self.check_started(stage, logdir, out)
            self.assertEqual(self.state()["engine"], "claude")
            self.assertEqual(os.getsid(pid), pid)
            self.stop_caller(caller)
            self.release_and_wait(stage)
            self.assertIn("$issue-pilot-pr or $issue-pilot-fix", self.completion(stage))
            self.assertEqual(self.state()["status"][item], "done")
            # The blocked foreground attempt remains in the issue's history.
            self.assertEqual(self.state()["attempts"][item], 2 if item == "1" else 1)
        self.assertEqual(len(self.claude_calls()), 3)

    def test_codex_can_launch_from_other_shells(self):
        shells = ("sh", "zsh", "fish")
        self.write_issues({n: issue(n) for n in range(1, len(shells) + 1)})
        for n, shell in enumerate(shells, 1):
            with self.subTest(shell=shell):
                if not shutil.which(shell):
                    self.skipTest(f"{shell} is unavailable")
                caller, gate, logdir, out = self.launch(
                    f"issues-{n}", "--no-interview", str(n), shell=shell,
                    markers={"CODEX_THREAD_ID": "fixture"})
                pid = self.check_started(gate, logdir, out)
                self.assertEqual(self.state()["engine"], "codex")
                self.assertEqual(os.getsid(pid), pid)
                self.stop_caller(caller)
                self.release_and_wait(gate)
                self.assertEqual(self.state()["attempts"], {str(n): 1})
                self.assertEqual(self.state()["status"], {str(n): "done"})

    def simulate_python(self, code):
        root = pathlib.Path(self.tmp.name)
        (root / "sitecustomize.py").write_text(
            "import sys\nif sys.argv[0].endswith('/detach_driver.py'):\n"
            + "".join(f"    {line}\n" for line in code.splitlines()))
        self.env["PYTHONPATH"] = str(root)

    def test_codex_with_no_session_api_uses_legacy_nohup(self):
        self.simulate_python("import os\nos.setsid = None")
        self.write_issues({1: issue(1)})
        caller, gate, logdir, out = self.launch(
            "issues-1", "--engine", "claude", "--no-interview", "1",
            markers={"CODEX_THREAD_ID": "fixture"})
        pid = self.check_started(gate, logdir, out)
        self.assertEqual((gate / "launch").read_text().splitlines(), ["nohup"])
        self.assertEqual(os.getsid(pid), caller.pid)
        self.release_and_wait(gate)
        self.assertEqual(self.state()["status"], {"1": "done"})

    def test_codex_spawn_errors_do_not_launch_a_second_driver(self):
        self.simulate_python(
            'import subprocess\ndef fail(*args, **kwargs):\n'
            '    raise OSError("fixture spawn error")\nsubprocess.Popen = fail')
        self.write_issues({1: issue(1)})
        _, gate, logdir, out = self.launch(
            "issues-1", "--engine", "claude", "--no-interview", "1",
            markers={"CODEX_THREAD_ID": "fixture"})
        self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
        self.assertIn("could not launch the detached driver", out.stderr)
        self.assertIn("fixture spawn error", out.stderr)
        self.assertIn(str(logdir / "driver.log"), out.stderr)
        self.assertFalse((gate / "launch").exists())
        self.assertFalse((logdir / "driver.pid").exists())

    def test_codex_driver_that_exits_before_startup_reports_log_tail(self):
        self.capture_completion()
        self.write_issues({1: issue(1)})
        self._git("remote", "set-url", "origin", "/nonexistent")
        _, _, logdir, out = self.launch(
            "issues-1", "--engine", "claude", "--no-interview", "1",
            markers={"CODEX_THREAD_ID": "fixture"})
        self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
        self.assertIn("exited before initialising the run", out.stderr)
        self.assertIn(str(logdir / "driver.log"), out.stderr)
        self.assertIn("origin", out.stderr.split("last 20 lines")[-1])
        self.assertNotIn("Completion", out.stdout)
        self.assertEqual(list((self.home / "state").glob("*.watch-*")), [])
        pointer = json.loads(self.run_script("issues_state.py", "driver-pointer").stdout)
        self.assertEqual(pointer["pid"], int((logdir / "driver.pid").read_text()))

    def test_codex_timeout_watches_a_driver_that_fails_before_state_exists(self):
        self.capture_completion()
        self.write_issues({1: issue(1)})
        (self.toolkit / "scripts" / "base_sync.sh").write_text(
            'sleep 1\nprintf "fixture confidential log\\n" >&2\nexit 29\n')
        _, gate, _, out = self.launch(
            "issues-1", "--engine", "claude", "--no-interview", "1",
            markers={"CODEX_THREAD_ID": "fixture", "ISSUE_PILOT_DETACH_TIMEOUT": "0"})
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("still starting", out.stdout)
        self.assertIn("Completion mode: desktop alert", out.stdout)
        self.assertIn("before its run state was available (exit 1)", self.completion(gate))
        report = self.run_script("issues_state.py", "report").stdout
        self.assertIn("report     : full", report)
        self.assertIn("visibility unverified", report)
        self.assertNotIn("confidential log", report)


class DetachRuntime(unittest.TestCase):
    def test_session_support_and_pid_interoperability(self):
        for platform, name, has_api, same_pid, expected in (
            ("darwin", "posix", True, True, True),
            ("linux", "posix", True, True, True),
            ("linux", "posix", False, True, False),
            ("darwin", "posix", True, False, False),
            ("win32", "nt", False, False, False),
            ("msys", "posix", True, True, False),
            ("cygwin", "posix", True, True, False),
        ):
            with self.subTest(platform=platform, has_api=has_api, same_pid=same_pid):
                runtime = SimpleNamespace(name=name, getppid=mock.Mock(return_value=51),
                                          setsid=mock.Mock() if has_api else None)
                with mock.patch.object(detach_driver, "os", runtime), \
                        mock.patch.object(detach_driver, "sys", SimpleNamespace(platform=platform)), \
                        mock.patch.object(detach_driver, "signal", SimpleNamespace(SIGHUP=1)):
                    self.assertEqual(detach_driver.supports_session(51 if same_pid else 53),
                                     expected)
                    if platform in ("win32", "msys", "cygwin"):
                        runtime.getppid.assert_not_called()
                    if has_api:
                        runtime.setsid.assert_not_called()


class ClaudeRunIgnoresOpencode(PilotTestCase):
    """A run on the claude engine is what it was before the opencode plugin existed, even
    when the environment carries opencode's variables (they can be inherited).  Added by
    the review of the run that gave opencode its plugin (review fix-1)."""

    OPENCODE_ENV = {"ISSUE_PILOT_OPENCODE_PROVIDER": "claude-agent"}

    def setUp(self):
        super().setUp()
        self.write_issues({1: issue(1, "first"), 3: issue(3, "third")})
        self.write_config({"test_command": "true"})
        self._git("push", "-q", "origin", "main")

    def test_it_writes_no_opencode_marker_and_calls_claude_as_it_always_did(self):
        self.run_driver("--no-interview", "1", check=True)
        plain = self.claude_calls()
        self.assertEqual(len(plain), 1)
        self.assertFalse((self.home / "opencode-sessions").exists())
        # The same run with opencode's variables inherited: the same command line.
        self._git("checkout", "-q", "main")
        self._git("branch", "-D", "issues-1")
        shutil.rmtree(self.home / "state", ignore_errors=True)
        shutil.rmtree(self.home / "logs", ignore_errors=True)
        self.claude_log.unlink(missing_ok=True)
        self.run_driver("--no-interview", "1", check=True, env=self.OPENCODE_ENV)
        signalled = self.claude_calls()
        self.assertFalse((self.home / "opencode-sessions").exists())
        self.assertEqual(len(signalled), 1)
        self.assertEqual(sorted(flag for flag in signalled[0] if flag.startswith("--")),
                         sorted(flag for flag in plain[0] if flag.startswith("--")))

    def test_a_recorded_halt_still_stops_it_with_the_opencode_signal_inherited(self):
        self.home.mkdir(parents=True, exist_ok=True)
        (self.home / "usage-guard.halt").write_text("7d window at 95%\n")
        out = self.run_driver("--no-interview", "1", env=self.OPENCODE_ENV)
        self.assertEqual(out.returncode, 1)
        self.assertIn("usage guard halted", out.stderr)
        self.assertEqual(self.claude_calls(), [])


class FixRuns(Run):
    """--fix: applying a review finding to a run whose issues are all done."""

    def description_file(self, text="fix the thing\n"):
        path = self.repo.parent / "fix.txt"
        path.write_text(text)
        return path

    def fix_add(self, *, issues=None, check=True):
        args = ["fix-add", "--description-file", str(self.description_file())]
        if issues:
            args += ["--issues"] + [str(n) for n in issues]
        return self.run_script("issues_state.py", *args, check=check)

    def reset_claude_log(self):
        """So a `--fix` invocation's own calls and plan start counting from zero,
        instead of continuing where the run that finished the issues left off."""
        self.claude_log.unlink(missing_ok=True)
        self.claude_log.with_name(self.claude_log.name + ".branch").unlink(missing_ok=True)
        pathlib.Path(self.env["FAKE_CLAUDE_COUNTER"]).unlink(missing_ok=True)

    def test_a_fix_naming_an_issue_resumes_the_runs_session(self):
        self.run_driver("--no-interview", "1", check=True)
        session = self.session_of(self.claude_calls()[0])[1]
        self.fix_add(issues=[1])
        self.reset_claude_log()

        out = self.run_driver("--fix", check=True)
        calls = self.claude_calls()
        self.assertEqual(len(calls), 1)
        prompt = calls[0][calls[0].index("-p") + 1]
        self.assertEqual(prompt.splitlines()[0], "issue-pilot item: fix-1")
        self.assertEqual(self.session_of(calls[0]), ("--resume", session))
        self.assertEqual(self.state()["status"]["fix-1"], "done")
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD"), "issues-1")
        self.assertNotIn("back on main", out.stdout)

    def test_a_fix_naming_no_issue_starts_a_fresh_conversation(self):
        self.run_driver("--no-interview", "1", check=True)
        self.fix_add()
        self.reset_claude_log()

        self.run_driver("--fix", check=True)
        calls = self.claude_calls()
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.session_of(calls[0])[0], "--session-id")

    def test_a_fix_runs_on_the_run_branch(self):
        self.run_driver("--no-interview", "1", check=True)
        self.fix_add(issues=[1])
        self.reset_claude_log()

        self.run_driver("--fix", check=True)
        self.assertEqual(self.claude_branches(), ["issues-1"])

    def test_a_fix_that_dies_mid_task_is_retried_like_an_issue(self):
        self.run_driver("--no-interview", "1", check=True)
        self.fix_add()
        self.reset_claude_log()

        out = self.run_driver("--fix", env=self.plan("touch", "done"), check=True)
        self.assertEqual(self.state()["status"]["fix-1"], "done")
        self.assertEqual(self.state()["attempts"]["fix-1"], 2)
        self.assertIn("attempt 2", out.stdout)

    def test_a_fix_that_blocks_stops_the_driver_without_retrying(self):
        self.run_driver("--no-interview", "1", check=True)
        self.fix_add()
        self.reset_claude_log()

        out = self.run_driver("--fix", env=self.plan("block"))
        self.assertEqual(out.returncode, 1)
        self.assertEqual(self.state()["blocked"]["issue"], "fix-1")

    def test_a_detached_fix_returns_once_the_state_is_rewritten_and_keeps_going(self):
        self.run_driver("--no-interview", "1", check=True)
        self.fix_add()
        self.reset_claude_log()
        before = self.state()["updated_at"]
        # `updated_at` has one-second resolution: on a fast machine the driver
        # rewrites the state within the second `fix-add` wrote it in, and the
        # comparison below would see no change.
        time.sleep(1.1)

        started = time.time()
        out = self.run_driver("--fix", "--detach", check=True)
        self.assertLess(time.time() - started, 20)
        self.assertIn("background", out.stdout)
        # The new driver has rewritten the state (`engine`) by the time we return.
        self.assertNotEqual(self.state()["updated_at"], before)

        logdir = self.home / "logs" / "issues-1"
        pid = int((logdir / "driver.pid").read_text().strip())
        pointer = self.pointer()
        self.assertEqual((pointer["branch"], pointer["pid"]), ("issues-1", pid))
        self.wait_for_exit(pid, logdir, "the detached fix run")
        self.assertEqual(self.state()["status"]["fix-1"], "done")

    def test_a_detached_resume_records_the_pointer_too(self):
        self.run_driver("--no-interview", "1", "3", env=self.plan("block"))
        out = self.run_driver("--resume", "--detach", check=True)
        self.assertIn("background", out.stdout)
        logdir = self.home / "logs" / "issues-1-3"
        pid = int((logdir / "driver.pid").read_text().strip())
        self.assertEqual(self.pointer()["pid"], pid)
        self.wait_for_exit(pid, logdir, "the detached resumed run")
        self.assertEqual(self.state()["status"], {"1": "done", "3": "done"})

    def test_a_rerun_over_a_finished_run_is_refused(self):
        self.run_driver("--no-interview", "1", check=True)
        before = self.state()

        out = self.run_driver("--no-interview", "1")
        self.assertEqual(out.returncode, 2)
        self.assertIn("fix-add", out.stderr)
        self.assertIn("--fix", out.stderr)
        self.assertIn("git branch -D", out.stderr)
        self.assertEqual(self.state(), before)

    def test_fix_with_issue_numbers_is_refused(self):
        self.run_driver("--no-interview", "1", check=True)
        out = self.run_driver("--fix", "1")
        self.assertEqual(out.returncode, 2)

    def test_fix_with_resume_is_refused(self):
        self.run_driver("--no-interview", "1", check=True)
        out = self.run_driver("--fix", "--resume")
        self.assertEqual(out.returncode, 2)

    def test_fix_with_plan_only_is_refused(self):
        self.run_driver("--no-interview", "1", check=True)
        out = self.run_driver("--fix", "--plan-only")
        self.assertEqual(out.returncode, 2)


class StandaloneFixDriver(PilotTestCase):
    """--fix on a standalone fix run: the driver cuts the branch itself.

    A class of its own for the same reason as FixPublishesToPullRequest: Run
    brings every test of the driver along.
    """

    wait_for_exit = Run.wait_for_exit
    pointer = Run.pointer
    state = Run.state
    plan = Run.plan
    session_of = staticmethod(Run.session_of)

    def setUp(self):
        super().setUp()
        self.write_issues({1: issue(1, "first")})
        # A standalone run starts from notes: the marker, and a note on the base.
        self.write_config({"test_command": "true", "notes_marker": "\\COMMENT{"})
        (self.repo / "paper.tex").write_text("text \\COMMENT{shorten this}\n")
        self._git("add", "paper.tex")
        self._git("commit", "-qm", "a note")
        self._git("push", "-q", "origin", "main")

    def fix_add(self, text="change the thing\n", *, check=True, issues=None):
        path = self.repo.parent / "fix.txt"
        path.write_text(text)
        args = ["fix-add", "--notes", "--description-file", str(path)]
        if issues:
            args += ["--issues"] + [str(n) for n in issues]
        return self.run_script("issues_state.py", *args, check=check)

    def reset_claude_log(self):
        self.claude_log.unlink(missing_ok=True)
        self.claude_log.with_name(self.claude_log.name + ".branch").unlink(missing_ok=True)
        pathlib.Path(self.env["FAKE_CLAUDE_COUNTER"]).unlink(missing_ok=True)

    def test_the_branch_is_cut_at_the_recorded_base_commit_and_the_session_runs_on_it(self):
        self.fix_add()
        state = self.state()
        branch, base_commit = state["branch"], state["base_commit"]
        self.assertEqual(self.git("branch", "--list", branch), "")

        out = self.run_driver("--fix", check=True)
        self.assertIn(f"creating branch {branch}", out.stdout)
        self.assertEqual(self.claude_branches(), [branch])
        self.assertEqual(self.git("merge-base", branch, "main"), base_commit)
        self.assertEqual(self.git("rev-list", "--count", f"main..{branch}"), "1")
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD"), branch)
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual(self.state()["status"], {"fix-1": "done"})
        # A fresh conversation: there is no earlier work to resume.
        calls = self.claude_calls()
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.session_of(calls[0])[0], "--session-id")
        prompt = calls[0][calls[0].index("-p") + 1]
        self.assertEqual(prompt.splitlines()[0], "issue-pilot item: fix-1")
        # The run waits for /issue-pilot:pr: nothing was landed or opened.
        self.assertNotIn("pull_request", self.state())
        self.assertIn("/issue-pilot:pr", out.stdout)

    def test_the_closing_line_of_a_run_with_no_issues_does_not_mention_issues(self):
        # Corrects review fix-1: it used to say "all issues implemented".
        self.fix_add()
        out = self.run_driver("--fix", check=True)
        self.assertIn("every fix is applied; open the pull request with: /issue-pilot:pr",
                      out.stdout)
        self.assertNotIn("all issues implemented", out.stdout)
        # The run is not landed, so a second fix is in review mode, with its notes
        # read from the run branch, where the configuration is changed too.
        self.write_config({"test_command": "true", "landing": "merge", "tracker": "local",
                           "base_branch": "main", "notes_marker": "\\COMMENT{"})
        self.fix_add("second\n")
        out = self.run_driver("--fix", check=True)
        self.assertIn("every fix is applied; finish the run with: /issue-pilot:pr", out.stdout)

    def test_the_closing_line_of_a_run_with_issues_is_unchanged(self):
        out = self.run_driver("--no-interview", "1", check=True)
        self.assertIn("all issues implemented; open the pull request with: /issue-pilot:pr",
                      out.stdout)
        self.write_issues({1: issue(1, "first"), 2: issue(2, "second")})
        self._git("checkout", "-q", "main")
        self.write_config({"test_command": "true", "landing": "merge", "base_branch": "main"})
        self._git("push", "-q", "origin", "main")
        out = self.run_driver("--no-interview", "2", check=True)
        self.assertIn("all issues implemented; finish the run with: /issue-pilot:pr", out.stdout)

    def test_the_branch_starts_at_base_commit_even_if_the_base_moved_since(self):
        self.fix_add()
        base_commit = self.state()["base_commit"]
        (self.repo / "later.txt").write_text("later\n")
        self._git("add", "later.txt")
        self._git("commit", "-qm", "moved on")
        self.run_driver("--fix", check=True)
        self.assertEqual(self.git("merge-base", self.state()["branch"], "main"), base_commit)
        self.assertEqual(self.git("rev-list", "--count", "main..%s" % self.state()["branch"]), "1")

    def test_a_dirty_tree_is_refused_and_no_branch_is_created(self):
        self.fix_add()
        branch = self.state()["branch"]
        (self.repo / "stray.txt").write_text("x\n")
        out = self.run_driver("--fix")
        self.assertEqual(out.returncode, 2)
        self.assertEqual(self.git("branch", "--list", branch), "")
        self.assertEqual(self.claude_calls(), [])

    def test_a_detached_standalone_fix_returns_and_keeps_going(self):
        self.fix_add()
        branch = self.state()["branch"]
        time.sleep(1.1)   # updated_at has one-second resolution
        started = time.time()
        out = self.run_driver("--fix", "--detach", check=True)
        self.assertLess(time.time() - started, 20)
        self.assertIn("background", out.stdout)
        logdir = self.home / "logs" / branch
        pid = int((logdir / "driver.pid").read_text().strip())
        self.assertEqual(self.pointer()["branch"], branch)
        self.wait_for_exit(pid, logdir, "the detached standalone fix run")
        self.assertEqual(self.state()["status"], {"fix-1": "done"})
        self.assertEqual(self.git("rev-list", "--count", f"main..{branch}"), "1")

    def test_a_second_fix_accumulates_on_the_same_branch(self):
        self.fix_add("first\n")
        self.run_driver("--fix", check=True)
        branch = self.state()["branch"]
        self.reset_claude_log()
        gate = self.run_script("issues_state.py", "fix-gate")
        self.assertEqual(json.loads(gate.stdout), {"mode": "review"})
        self.assertEqual(self.fix_add("second\n").stdout.strip(), "fix-2")
        self.run_driver("--fix", check=True)
        self.assertEqual(self.state()["branch"], branch)
        self.assertEqual(self.state()["status"], {"fix-1": "done", "fix-2": "done"})
        self.assertEqual(self.git("rev-list", "--count", f"main..{branch}"), "2")
        self.assertEqual(self.claude_branches(), [branch])

    def test_the_branch_is_taken_as_it_is_when_it_exists_already(self):
        # The driver died after cutting it and before the session finished: a
        # second --fix must not try to cut it again.
        self.fix_add()
        state = self.state()
        self._git("branch", state["branch"], state["base_commit"])
        out = self.run_driver("--fix", check=True)
        self.assertNotIn("creating branch", out.stdout)
        self.assertEqual(self.state()["status"], {"fix-1": "done"})
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD"), state["branch"])

    def test_a_missing_branch_on_a_run_that_is_not_standalone_is_still_an_error(self):
        self.run_driver("--no-interview", "1", check=True)
        self.fix_add()
        self._git("checkout", "-q", "main")
        self._git("branch", "-D", "issues-1")
        out = self.run_driver("--fix")
        self.assertEqual(out.returncode, 1)
        self.assertIn("issues-1", out.stderr)
        self.assertIn("not a standalone fix run", out.stderr)
        self.assertEqual(self.git("branch", "--list", "issues-1"), "")


class FixPublishesToPullRequest(PilotTestCase):
    """--fix on a run with a pull request: push, comment once, back to the base.

    A class of its own rather than more tests in FixRuns, which inherits every
    test of Run and would run them all again.
    """

    description_file = FixRuns.description_file
    reset_claude_log = FixRuns.reset_claude_log
    plan = Run.plan
    state = Run.state

    def setUp(self):
        super().setUp()
        self.write_issues({1: issue(1, "first")})
        self.write_config({"test_command": "true"})
        self._git("push", "-q", "origin", "main")

    def failing_pull_request(self):
        """A finished run of issue #1 whose pull request fails a check, plus its fix."""
        self.run_driver("--no-interview", "1", check=True)
        self.run_script("issues_state.py", "pr", "https://github.com/o/r/pull/1",
                        "--number", "1", "--base", "main", "--closes-automatically")
        check = {"__typename": "CheckRun", "name": "tests (3.10)", "workflowName": "CI",
                 "status": "COMPLETED", "conclusion": "FAILURE",
                 "detailsUrl": "https://github.com/o/r/actions/runs/9/job/5"}
        self.env["FAKE_GH_PR_VIEW"] = json.dumps({"1": {
            "number": 1, "url": "https://github.com/o/r/pull/1", "state": "OPEN",
            "headRefOid": self.git("rev-parse", "issues-1"), "headRefName": "issues-1",
            "statusCheckRollup": [check]}})
        self.env["FAKE_GH_RUN_LOGS"] = json.dumps({"5": "FAILED test_x"})
        self.run_script("issues_state.py", "fix-add", "--description-file",
                        str(self.description_file()))
        self.reset_claude_log()

    def comments(self):
        path = pathlib.Path(self.env["FAKE_GH_PR_COMMENT_LOG"])
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def origin_tip(self):
        return subprocess.run(["git", "-C", str(self.origin), "rev-parse", "--verify", "-q",
                               "refs/heads/issues-1"], capture_output=True,
                              text=True).stdout.strip()

    def test_the_fix_is_pushed_commented_once_and_the_tree_returns_to_the_base(self):
        self.failing_pull_request()
        out = self.run_driver("--fix", check=True)
        fix_commit = self.state()["commits"]["fix-1"]
        self.assertEqual(self.origin_tip(), fix_commit)
        self.assertEqual(self.git("rev-parse", "issues-1"), fix_commit)
        comments = self.comments()
        self.assertEqual(len(comments), 1)
        self.assertEqual(comments[0]["args"][0], "1")
        self.assertIn("fix-1", comments[0]["body"])
        self.assertIn(fix_commit[:9], comments[0]["body"])
        self.assertIn("CI / tests (3.10)", comments[0]["body"])
        published = self.state()["plan"][-1]["fix"]["published"]
        self.assertEqual((published["head"], published["commented"]), (fix_commit, True))
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD"), "main")
        self.assertIn("back on main", out.stdout)
        self.assertNotIn("open the pull request", out.stdout)

    def test_the_session_prompt_tells_a_pull_request_fix_not_to_push_or_comment(self):
        prompt = " ".join((SCRIPTS / "prompts" / "one.md").read_text().split())
        self.assertIn("`pull_request`", prompt)
        self.assertIn("Do **not** push and do **not** comment on the pull request", prompt)

    def test_the_session_ran_on_the_run_branch(self):
        self.failing_pull_request()
        self.run_driver("--fix", check=True)
        self.assertEqual(self.claude_branches(), ["issues-1"])

    def test_run_again_it_publishes_nothing_more(self):
        self.failing_pull_request()
        self.run_driver("--fix", check=True)
        out = self.run_driver("--fix", check=True)
        self.assertEqual(len(self.comments()), 1)
        self.assertEqual(len(self.claude_calls()), 1)
        self.assertIn("nothing to publish", out.stdout)
        # Review fix-1: it must not claim a push that did not happen.
        self.assertNotIn("pushed and commented", out.stdout)
        self.assertIn("nothing needed publishing", out.stdout)
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD"), "main")

    def test_a_blocked_fix_finished_by_resume_is_published_too(self):
        # Review fix-1: --resume is the documented way out of a blocked fix.
        self.failing_pull_request()
        out = self.run_driver("--fix", env=self.plan("block"))
        self.assertEqual(out.returncode, 1)
        self.assertEqual(self.comments(), [])
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD"), "issues-1")

        out = self.run_driver("--resume", check=True)
        fix_commit = self.state()["commits"]["fix-1"]
        self.assertEqual(self.origin_tip(), fix_commit)
        self.assertEqual(len(self.comments()), 1)
        self.assertIn("fix-1", self.comments()[0]["body"])
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD"), "main")
        self.assertIn("pushed and commented", out.stdout)
        self.assertNotIn("open the pull request", out.stdout)

    def test_a_first_run_never_publishes(self):
        out = self.run_driver("--no-interview", "1", check=True)
        self.assertNotIn("publishing the fix", out.stdout)
        self.assertEqual(self.comments(), [])
        self.assertEqual(self.origin_tip(), "")

    def test_a_failed_comment_stops_on_the_run_branch_and_the_next_fix_completes_it(self):
        self.failing_pull_request()
        out = self.run_driver("--fix", env={"FAKE_GH_PR_COMMENT_FAIL": "1"})
        self.assertEqual(out.returncode, 1)
        self.assertIn("--fix retries", out.stderr)
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD"), "issues-1")
        self.assertEqual(self.origin_tip(), self.state()["commits"]["fix-1"])
        self.assertEqual(self.comments(), [])

        out = self.run_driver("--fix", check=True)
        self.assertEqual(len(self.comments()), 1)
        self.assertEqual(len(self.claude_calls()), 1)      # no second session
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD"), "main")

    def test_a_failed_push_stops_on_the_run_branch_and_records_nothing(self):
        self.failing_pull_request()
        self._git("remote", "set-url", "origin", str(self.origin.parent / "gone.git"))
        out = self.run_driver("--fix")
        self.assertEqual(out.returncode, 1)
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD"), "issues-1")
        self.assertNotIn("published", self.state()["plan"][-1]["fix"])
        self.assertEqual(self.comments(), [])

    def test_a_fix_with_no_pull_request_publishes_nothing(self):
        self.run_driver("--no-interview", "1", check=True)
        self.run_script("issues_state.py", "fix-add", "--description-file",
                        str(self.description_file()))
        self.reset_claude_log()
        self.run_driver("--fix", check=True)
        self.assertEqual(self.comments(), [])
        self.assertEqual(self.origin_tip(), "")
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD"), "issues-1")

    def test_a_fix_on_a_run_that_landed_another_way_publishes_nothing(self):
        self.run_driver("--no-interview", "1", check=True)
        self.run_script("issues_state.py", "pr", "merged locally", "--kind", "merge",
                        "--base", "main")
        self.assertEqual(self.run_driver("--fix").returncode, 0)
        self.assertEqual(self.comments(), [])
        self.assertEqual(self.origin_tip(), "")


class LocalTracker(PilotTestCase):
    """With `tracker: local` the driver never needs GitHub for the issues."""

    def setUp(self):
        super().setUp()
        # A `gh` that fails whenever it is called: any call the driver or the
        # prompts still make to GitHub shows up as a failure, not a pass.
        gh = self.bindir / "gh"
        gh.write_text("#!/bin/sh\necho 'gh must not be called with a local tracker' >&2\nexit 1\n")
        gh.chmod(0o755)
        issues = self.repo / "issues"
        issues.mkdir()
        (issues / "0001-first.md").write_text("# First\n\nIndependent.\n")
        (issues / "0002-second.md").write_text("# Second\n\nBuilds on #1.\n")
        # Local issues alone still land through a pull request, which is
        # GitHub's: `landing: merge` is what makes the project need no `gh`.
        self.write_config({"test_command": "true", "tracker": "local", "landing": "merge",
                           "base_branch": "main"})
        self._git("add", "issues")
        self._git("commit", "-qm", "add issues")
        self._git("push", "-q", "origin", "main")

    def state(self):
        return json.loads(self.run_script("issues_state.py", "show").stdout)

    def test_a_run_over_local_issues_completes_without_gh(self):
        self.run_driver("--no-interview", "1", "2", check=True)
        state = self.state()
        self.assertEqual(state["status"], {"1": "done", "2": "done"})
        deps = {p["issue"]: p["depends_on"] for p in state["plan"]}
        self.assertEqual(deps, {1: [], 2: [1]})

    def test_a_run_with_no_remote_is_cut_from_the_local_base(self):
        # Nothing to fetch and nobody to ask: the local base branch is the
        # reference, and the messages do not claim an origin.
        self._git("remote", "remove", "origin")
        out = self.run_driver("--no-interview", "1", "2", check=True)
        self.assertEqual(self.state()["status"], {"1": "done", "2": "done"})
        self.assertEqual(self.git("merge-base", "issues-1-2", "main"), self.git("rev-parse", "main"))
        self.assertIn("the local main", out.stdout)
        self.assertNotIn("origin", out.stdout)

    def test_a_failed_start_with_no_remote_does_not_blame_origin(self):
        self._git("remote", "remove", "origin")
        (self.repo / "scratch.txt").write_text("dirty\n")
        out = self.run_driver("--no-interview", "1")
        self.assertNotEqual(out.returncode, 0)
        self.assertNotIn("origin", out.stderr)

    def test_plan_only_works_over_local_issues(self):
        out = self.run_driver("--plan-only", "1", "2", check=True)
        self.assertIn("depends on #1", out.stdout)

    def test_the_session_prompt_reads_issues_through_the_tracker(self):
        self.run_driver("--no-interview", "1", check=True)
        call = self.claude_calls()[0]
        prompt = call[call.index("-p") + 1]
        self.assertIn('scripts/issues_tracker.py" view', prompt)
        self.assertNotIn("gh issue", prompt)


class GitHubPrerequisites(PilotTestCase):
    """`gh` stays mandatory, and checked first-hand, when the issues are on GitHub."""

    def setUp(self):
        super().setUp()
        self.write_issues({1: issue(1, "first")})
        self.write_config({"test_command": "true"})
        self._git("push", "-q", "origin", "main")

    def test_a_missing_gh_stops_the_run(self):
        # A PATH with the stubs, git, python3 and bash, and no gh.
        tools = self.repo.parent / "tools"
        tools.mkdir()
        for name in ("git", "python3", "bash", "env", "dirname", "sed", "grep", "cat",
                     "awk", "date", "tr", "head", "cut", "uname", "basename", "readlink"):
            found = shutil.which(name)
            if found:
                (tools / name).symlink_to(found)
        gh = self.bindir / "gh"
        gh.unlink()
        out = self.run_driver("--no-interview", "1", env={"PATH": "%s:%s" % (self.bindir, tools)})
        self.assertEqual(out.returncode, 78)
        self.assertIn("`gh` is not installed or not on PATH", out.stderr)
        self.assertEqual(self.claude_calls(), [])

    def test_an_unauthenticated_gh_stops_the_run(self):
        gh = self.bindir / "gh"
        gh.write_text("#!/bin/sh\n[ \"$1\" = auth ] && exit 1\nexit 0\n")
        gh.chmod(0o755)
        out = self.run_driver("--no-interview", "1")
        self.assertEqual(out.returncode, 78)
        self.assertIn("`gh` is not authenticated; run `gh auth login`.", out.stderr)
        self.assertEqual(self.claude_calls(), [])

    def test_a_project_that_uses_no_github_does_not_ask_for_gh_authentication(self):
        self.write_config({"test_command": "true", "tracker": "local", "landing": "merge",
                           "base_branch": "main"})
        self._git("push", "-q", "origin", "main")
        gh = self.bindir / "gh"
        gh.write_text("#!/bin/sh\n[ \"$1\" = auth ] && exit 1\nexit 0\n")
        gh.chmod(0o755)
        (self.repo / "issues").mkdir()
        (self.repo / "issues" / "0001-first.md").write_text("# first\n")
        self._git("add", "issues")
        self._git("commit", "-qm", "issue")
        self._git("push", "-q", "origin", "main")
        out = self.run_driver("--no-interview", "1")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)


if __name__ == "__main__":
    unittest.main()
