"""The driver on its second engine, GitHub Copilot CLI.

A new file beside tests/test_issues_run.py and tests/test_claude_contract.py,
which are not edited for Copilot: what a Claude Code user gets stays pinned
there, and this file pins what is added next to it.  Nothing here calls a real
`copilot` or `claude`: tests/stubs/copilot and tests/stubs/claude stand in, and
each records its own command lines, which is how a test tells which was called.
"""
import hashlib
import json
import pathlib
import re
import shutil
import subprocess
import unittest

from support import ROOT, SCRIPTS, PilotTestCase, issue

# What a Copilot session must never be given: those are Claude Code's.
CLAUDE_ONLY_FLAGS = ("--effort", "--permission-mode", "--allowedTools",
                     "--append-system-prompt")


def options(call):
    """{flag: value} for a command line; a flag with no value maps to True."""
    found, i = {}, 0
    while i < len(call):
        if call[i].startswith("-"):
            if i + 1 < len(call) and not call[i + 1].startswith("--"):
                found[call[i]] = call[i + 1]
                i += 2
                continue
            found[call[i]] = True
        i += 1
    return found


class CopilotCase(PilotTestCase):
    def setUp(self):
        super().setUp()
        self.install_stub("copilot")
        self.write_issues({1: issue(1, "first"),
                           2: issue(2, "second", body="builds on #1"),
                           3: issue(3, "third")})
        self.configure({})

    def configure(self, extra):
        self.write_config({"test_command": "true", **extra})
        self._git("push", "-q", "origin", "main")

    def plan(self, *actions):
        return {"FAKE_CLAUDE_PLAN": json.dumps(list(actions))}

    def state(self):
        return json.loads(self.run_script("issues_state.py", "show").stdout)

    def start_over(self, branch):
        """Forget the run on `branch`, to start another from the same repository."""
        self._git("checkout", "-q", "main")
        if self.git("branch", "--list", branch):
            self._git("branch", "-D", branch)
        shutil.rmtree(self.home / "state", ignore_errors=True)
        shutil.rmtree(self.home / "logs", ignore_errors=True)

    def path_without_real_copilot(self):
        """The stubs, then only the tools the driver needs: no real `copilot`."""
        tools = pathlib.Path(self.tmp.name) / "tools-without-copilot"
        tools.mkdir(exist_ok=True)
        for name in ("git", "python3", "bash", "env", "dirname", "sed", "grep", "cat",
                     "awk", "date", "tr", "head", "tail", "cut", "uname", "basename",
                     "readlink", "mktemp", "rm", "tee", "md5sum", "md5", "wc", "sleep", "mkdir",
                     "touch", "sort", "uniq", "ln", "cp", "mv", "chmod", "ls", "find",
                     "xargs", "stat", "id", "kill", "nohup", "setsid", "tail", "diff"):
            found = shutil.which(name)
            if found and not (tools / name).exists():
                (tools / name).symlink_to(found)
        return "%s:%s" % (self.bindir, tools)

    def copilot_run(self, *args, env=None, **kwargs):
        return self.run_driver(*args, env={"COPILOT_CLI": "1", **(env or {})}, **kwargs)

    def prompt_of(self, call):
        return call[call.index("-p") + 1]

    def assert_no_claude_flags(self, call):
        for flag in CLAUDE_ONLY_FLAGS:
            self.assertNotIn(flag, call)


class EngineChoice(CopilotCase):
    def test_with_nothing_set_a_plain_terminal_runs_claude_exactly_as_before(self):
        self.run_driver("--no-interview", "1", check=True)
        self.assertEqual(self.copilot_calls(), [])
        call = self.claude_calls()[0]
        self.assertEqual(call[2:6], ["--model", "sonnet", "--effort", "high"])

    def test_with_copilot_cli_in_the_environment_every_session_is_a_copilot_one(self):
        self.copilot_run("--pr", "--no-interview", "1", "3", check=True)
        self.assertEqual(self.claude_calls(), [])
        self.assertEqual(len(self.copilot_calls()), 3)       # 1, 3 and the pull request

    def test_claude_alone_in_the_environment_runs_claude(self):
        self.run_driver("--no-interview", "1", env={"CLAUDECODE": "1"}, check=True)
        self.assertEqual(self.copilot_calls(), [])
        self.assertEqual(len(self.claude_calls()), 1)

    def test_the_setting_beats_the_cli_the_run_was_started_from(self):
        self.configure({"engine": "claude"})
        self.copilot_run("--no-interview", "1", check=True)
        self.assertEqual(self.copilot_calls(), [])
        self.assertEqual(len(self.claude_calls()), 1)

    def test_the_environment_beats_the_configuration_file(self):
        self.configure({"engine": "claude"})
        self.run_driver("--no-interview", "1", env={"ISSUE_PILOT_ENGINE": "copilot"},
                        check=True)
        self.assertEqual(self.claude_calls(), [])
        self.assertEqual(len(self.copilot_calls()), 1)

    def test_the_engine_setting_selects_copilot_from_a_plain_terminal(self):
        self.configure({"engine": "copilot"})
        self.run_driver("--no-interview", "1", check=True)
        self.assertEqual(self.claude_calls(), [])
        self.assertEqual(len(self.copilot_calls()), 1)

    def test_both_markers_without_a_setting_run_claude_and_say_so(self):
        out = self.run_driver("--no-interview", "1",
                              env={"COPILOT_CLI": "1", "CLAUDECODE": "1"}, check=True)
        self.assertEqual(self.copilot_calls(), [])
        self.assertEqual(len(self.claude_calls()), 1)
        notes = [line for line in out.stderr.splitlines() if "COPILOT_CLI" in line]
        self.assertEqual(len(notes), 1)
        self.assertIn("uses claude", notes[0])
        self.assertIn("ISSUE_PILOT_ENGINE", notes[0])
        self.assertNotIn("engine", self.state())

    def test_both_markers_are_fine_once_the_engine_is_said(self):
        for engine, expected in (("claude", self.claude_calls), ("copilot", self.copilot_calls)):
            with self.subTest(engine=engine):
                self.start_over("issues-1")
                self.run_driver("--no-interview", "1", check=True,
                                env={"COPILOT_CLI": "1", "CLAUDECODE": "1",
                                     "ISSUE_PILOT_ENGINE": engine})
                self.assertGreaterEqual(len(expected()), 1)

    def test_an_unknown_engine_is_refused(self):
        out = self.run_driver("--no-interview", "1", env={"ISSUE_PILOT_ENGINE": "gemini"})
        self.assertEqual(out.returncode, 78)
        self.assertIn("claude or copilot", out.stderr)
        self.assertFalse((self.home / "state").exists())

    def test_when_the_host_cannot_be_told_the_engine_is_claude(self):
        plugin = pathlib.Path(self.tmp.name) / "plugin"
        shutil.copytree(SCRIPTS, plugin / "scripts",
                        ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(ROOT / "hooks", plugin / "hooks")
        (plugin / "scripts" / "pilot_host.py").write_text("import sys\nsys.exit(3)\n")
        subprocess.run(["bash", str(plugin / "scripts" / "issues_run.sh"),
                        "--no-interview", "1"], cwd=self.repo, check=True,
                       capture_output=True, text=True,
                       env={**self.env, "COPILOT_CLI": "1"})
        self.assertEqual(self.copilot_calls(), [])
        self.assertEqual(len(self.claude_calls()), 1)

    def test_resume_and_fix_stay_on_the_engine_the_run_started_with(self):
        # Started on copilot, stopped at a blocker, continued from a plain terminal.
        self.copilot_run("--no-interview", "1", env=self.plan("block"))
        self.assertEqual(self.state()["engine"], "copilot")
        self.run_driver("--resume", check=True)
        self.assertEqual(self.claude_calls(), [])
        self.assertEqual(len(self.copilot_calls()), 2)
        # ...and a review fix on the finished run too.
        description = pathlib.Path(self.tmp.name) / "fix.txt"
        description.write_text("fix the thing\n")
        self.run_script("issues_state.py", "fix-add", "--description-file",
                        str(description), "--issues", "1")
        self.run_driver("--fix", check=True)
        self.assertEqual(self.claude_calls(), [])
        self.assertEqual(len(self.copilot_calls()), 3)

    def test_an_explicit_setting_beats_the_recorded_engine_on_resume(self):
        self.copilot_run("--no-interview", "1", env=self.plan("block"))
        self.run_driver("--resume", env={"ISSUE_PILOT_ENGINE": "claude"}, check=True)
        self.assertEqual(len(self.claude_calls()), 1)
        self.assertNotIn("engine", self.state())

    def test_a_run_on_claude_records_no_engine(self):
        self.run_driver("--no-interview", "1", check=True)
        self.assertNotIn("engine", self.state())

    def test_the_sessions_are_told_which_engine_they_are_on(self):
        self.copilot_run("--no-interview", "1", check=True)
        seen = pathlib.Path(str(self.copilot_log) + ".engine").read_text().split()
        self.assertEqual(seen, ["copilot"])

    def test_copilot_runs_on_a_machine_without_claude_or_its_credentials(self):
        (self.bindir / "claude").unlink()
        home = pathlib.Path(self.tmp.name) / "empty-home"
        home.mkdir()
        self.install_stub("uname")
        for key in ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY"):
            self.env.pop(key, None)
        self.env.update({"HOME": str(home), "FAKE_UNAME": "Linux"})
        self.configure({"engine": "copilot"})
        self.run_driver("--no-interview", "1", check=True)
        self.assertEqual(len(self.copilot_calls()), 1)

    def test_claude_runs_on_a_machine_without_copilot(self):
        (self.bindir / "copilot").unlink()
        self.env["PATH"] = self.path_without_real_copilot()
        self.run_driver("--no-interview", "1", check=True)
        self.assertEqual(len(self.claude_calls()), 1)

    def test_copilot_missing_stops_the_run_before_creating_state(self):
        (self.bindir / "copilot").unlink()
        self.env["PATH"] = self.path_without_real_copilot()
        out = self.copilot_run("--no-interview", "1")
        self.assertEqual(out.returncode, 78)
        self.assertIn("`copilot` is not installed", out.stderr)
        self.assertFalse((self.home / "state").exists())


class CopilotCommandLine(CopilotCase):
    def test_a_session_is_launched_with_exactly_the_copilot_flags(self):
        self.copilot_run("--no-interview", "1", check=True)
        call = self.copilot_calls()[0]
        found = options(call)
        self.assertEqual(call[0], "-p")
        self.assertEqual(found["--model"], "claude-sonnet-5.5")
        self.assertEqual(found["--reasoning-effort"], "high")
        self.assertIs(found["--allow-all"], True)
        self.assertIs(found["--no-ask-user"], True)
        self.assertIn("--session-id", found)
        self.assertNotIn("--resume", found)
        self.assert_no_claude_flags(call)
        self.assertEqual(set(found), {"-p", "--model", "--reasoning-effort", "--allow-all",
                                      "--no-ask-user", "--session-id"})

    def test_a_dependent_issue_and_a_retry_resume_the_conversation(self):
        self.copilot_run("--no-interview", "1", "2",
                         env=self.plan("touch", "done", "done"), check=True)
        first, retry, dependent = self.copilot_calls()
        session = options(first)["--session-id"]
        for call in (retry, dependent):
            found = options(call)
            self.assertEqual(found["--resume"], session)
            self.assertNotIn("--session-id", found)
            self.assert_no_claude_flags(call)
        self.assertTrue(self.prompt_of(dependent).startswith("issue-pilot item: 2\n"))

    def test_an_independent_issue_gets_a_conversation_of_its_own(self):
        self.copilot_run("--no-interview", "1", "3", check=True)
        first, second = self.copilot_calls()
        self.assertNotEqual(options(first)["--session-id"], options(second)["--session-id"])

    def test_effort_off_sends_no_effort(self):
        self.configure({"copilot_effort": "off"})
        self.copilot_run("--pr", "--no-interview", "1", check=True)
        for call in self.copilot_calls():
            self.assertNotIn("--reasoning-effort", call)
            self.assertEqual(options(call)["--model"], "claude-sonnet-5.5")

    def test_the_effort_is_high_whatever_effort_says(self):
        self.configure({"effort": "low"})
        self.copilot_run("--no-interview", "1", check=True)
        self.assertEqual(options(self.copilot_calls()[0])["--reasoning-effort"], "high")

    def test_a_claude_configuration_runs_on_copilot_without_being_edited(self):
        self.configure({"model": "opus", "effort": "low"})
        path = self.repo / ".issue-pilot.json"
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        self.copilot_run("--pr", "--no-interview", "1", check=True)
        for call in self.copilot_calls():
            found = options(call)
            self.assertEqual((found["--model"], found["--reasoning-effort"]),
                             ("claude-sonnet-5.5", "high"))
            self.assertNotIn("opus", call)
            self.assertNotIn("low", call)
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), before)

    def test_each_engine_reads_only_its_own_settings(self):
        self.configure({"model": "opus", "effort": "low",
                        "copilot_model": "gpt-6.2-sol", "copilot_effort": "medium"})
        self.assertEqual(self.run_script("pilot_config.py", "check", check=False).returncode, 0)
        self.run_driver("--no-interview", "1", check=True)
        found = options(self.claude_calls()[0])
        self.assertEqual((found["--model"], found["--effort"]), ("opus", "low"))
        self.assertEqual(self.copilot_calls(), [])
        self.start_over("issues-1")
        self.copilot_run("--no-interview", "1", check=True)
        found = options(self.copilot_calls()[0])
        self.assertEqual((found["--model"], found["--reasoning-effort"]),
                         ("gpt-6.2-sol", "medium"))

    def test_the_environment_overrides_belong_to_their_engine(self):
        self.copilot_run("--no-interview", "1",
                         env={"ISSUE_PILOT_MODEL": "haiku", "ISSUE_PILOT_EFFORT": "max"},
                         check=True)
        found = options(self.copilot_calls()[0])
        self.assertEqual((found["--model"], found["--reasoning-effort"]),
                         ("claude-sonnet-5.5", "high"))
        self.start_over("issues-1")
        self.run_driver("--no-interview", "1",
                        env={"ISSUE_PILOT_COPILOT_MODEL": "gpt-6.2-sol",
                             "ISSUE_PILOT_COPILOT_EFFORT": "off"}, check=True)
        found = options(self.claude_calls()[0])
        self.assertEqual((found["--model"], found["--effort"]), ("sonnet", "high"))
        self.start_over("issues-1")
        self.copilot_run("--no-interview", "1",
                         env={"ISSUE_PILOT_COPILOT_MODEL": "gpt-6.2-sol",
                              "ISSUE_PILOT_COPILOT_EFFORT": "off"}, check=True)
        call = self.copilot_calls()[-1]
        self.assertEqual(options(call)["--model"], "gpt-6.2-sol")
        self.assertNotIn("--reasoning-effort", call)

    def test_the_state_records_the_copilot_model_and_effort_and_status_shows_it(self):
        self.configure({"copilot_model": "gpt-6.2-sol", "copilot_effort": "medium"})
        self.copilot_run("--no-interview", "1", check=True)
        state = self.state()
        self.assertEqual((state["model"], state["effort"], state["engine"]),
                         ("gpt-6.2-sol", "medium", "copilot"))
        out = self.run_script("issues_state.py", "status").stdout
        self.assertIn("model      : gpt-6.2-sol, effort medium (copilot)", out)


class RefusedByCopilot(CopilotCase):
    def refuse(self, line):
        out = self.copilot_run("--no-interview", "1", "3",
                               env={"FAKE_COPILOT_REFUSE": line})
        self.assertEqual(out.returncode, 78, out.stdout + out.stderr)
        state = self.state()
        self.assertEqual(state["status"]["1"], "pending")
        self.assertIsNone(state.get("blocked"))
        self.assertEqual(state["attempts"].get("1", 0), 0)
        self.assertEqual(len(self.copilot_calls()), 1)       # no second session
        return out.stderr

    def test_a_refused_model_names_the_setting_and_costs_no_attempt(self):
        stderr = self.refuse('Model "nope" is not available.')
        self.assertIn('Model "nope" is not available.', stderr)
        self.assertIn("copilot_model", stderr)
        self.assertIn("ISSUE_PILOT_COPILOT_MODEL", stderr)

    def test_a_refused_effort_names_the_setting_and_says_off(self):
        stderr = self.refuse('Model "claude-haiku-4.5" does not support reasoning '
                             'effort configuration (requested: "high").')
        self.assertIn("copilot_effort", stderr)
        self.assertIn("ISSUE_PILOT_COPILOT_EFFORT", stderr)
        self.assertIn("off", stderr)

    def test_resume_continues_once_the_setting_is_fixed(self):
        self.copilot_run("--no-interview", "1", env={"FAKE_COPILOT_REFUSE": 'Model "nope" is not available.'})
        self.run_driver("--resume", env={"ISSUE_PILOT_COPILOT_MODEL": "gpt-6.2-sol"},
                        check=True)
        self.assertEqual(self.state()["status"]["1"], "done")
        self.assertEqual(options(self.copilot_calls()[-1])["--model"], "gpt-6.2-sol")

    def test_a_claude_run_is_not_looking_for_those_messages(self):
        # The same words on a Claude session's output mean nothing to the driver.
        self.install_stub("claude")
        out = self.run_driver("--no-interview", "1", env=self.plan("touch", "done"),
                              check=True)
        self.assertEqual(out.returncode, 0)


class CopilotPrompts(CopilotCase):
    FORBIDDEN = ("claude -p", "TaskOutput", "run_in_background")

    def test_every_session_gets_the_rules_in_copilots_terms(self):
        self.copilot_run("--pr", "--no-interview", "1",
                         env=self.plan("touch", "done"), check=True)
        calls = self.copilot_calls()
        self.assertEqual(len(calls), 3)          # attempt, retry, pull request
        for call in calls:
            prompt = self.prompt_of(call)
            with self.subTest(prompt=prompt[:40]):
                self.assertIn("copilot -p", prompt)
                self.assertIn("read_bash", prompt)
                for text in self.FORBIDDEN:
                    self.assertNotIn(text, prompt)

    def test_the_first_attempt_is_one_md_with_the_rules_section_replaced(self):
        self.copilot_run("--no-interview", "3", check=True)
        prompt = self.prompt_of(self.copilot_calls()[0])
        self.assertTrue(prompt.startswith("issue-pilot item: 3\n"))
        self.assertNotIn("{{", prompt)
        self.assertIn(str(ROOT), prompt)
        self.assertEqual(prompt.count("## First of all: how NOT to kill the run"), 1)
        original = (SCRIPTS / "prompts" / "one.md").read_text()
        tail = original[original.index("## What to do"):]
        self.assertIn(tail.replace("{{ITEM}}", "3").replace("{{ROOT}}", str(ROOT)).strip(),
                      prompt)

    def test_the_retry_prompt_names_the_issue_and_carries_the_rules(self):
        self.copilot_run("--no-interview", "1", env=self.plan("touch", "done"), check=True)
        retry = self.prompt_of(self.copilot_calls()[1])
        self.assertIn("issue #1", retry)
        self.assertIn("read_bash", retry)
        self.assertIn('done 1 --commit', retry)

    def test_the_pull_request_session_gets_the_body_of_the_command(self):
        self.copilot_run("--pr", "--no-interview", "1", check=True)
        call = self.copilot_calls()[-1]
        prompt = self.prompt_of(call)
        self.assertNotIn("description:", prompt)
        self.assertNotIn("allowed-tools", prompt)
        self.assertNotIn("${CLAUDE_PLUGIN_ROOT}", prompt)
        self.assertNotEqual(prompt.strip(), "/issue-pilot:pr")
        self.assertIn('python3 "%s/scripts/issues_state.py" status' % ROOT, prompt)
        body = (ROOT / "commands" / "pr.md").read_text().split("---\n", 2)[2]
        self.assertIn(body.split("\n")[1].strip(), prompt)
        self.assertIn("--session-id", call)
        self.assert_no_claude_flags(call)
        self.assertIn("pull_request", self.state())

    def broken_copy(self):
        """A copy of the scripts whose one.md lacks the heading `## What to do`."""
        plugin = pathlib.Path(self.tmp.name) / "broken"
        shutil.copytree(SCRIPTS, plugin / "scripts",
                        ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(ROOT / "hooks", plugin / "hooks")
        shutil.copytree(ROOT / "commands", plugin / "commands")
        one = plugin / "scripts" / "prompts" / "one.md"
        one.write_text(one.read_text().replace("## What to do", "## What next"))
        return plugin / "scripts" / "issues_run.sh"

    def test_a_moved_heading_stops_a_copilot_run_before_state_and_not_a_claude_one(self):
        driver = self.broken_copy()
        for args in (["--no-interview", "1"], ["--resume"], ["--fix"]):
            out = subprocess.run(["bash", str(driver), *args], cwd=self.repo,
                                 capture_output=True, text=True,
                                 env={**self.env, "COPILOT_CLI": "1"})
            self.assertEqual(out.returncode, 78, args)
            self.assertIn("## What to do", out.stderr)
            self.assertFalse(list(self.home.glob("state/issues-run-*.json")), args)
            self.assertEqual(self.copilot_calls(), [])
        out = subprocess.run(["bash", str(driver), "--no-interview", "1"], cwd=self.repo,
                             capture_output=True, text=True, env=self.env)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(len(self.claude_calls()), 1)

    def test_a_heading_found_twice_is_as_bad_as_none(self):
        driver = self.broken_copy()
        one = driver.parent / "prompts" / "one.md"
        one.write_text(one.read_text() + "\n## What to do\n\n## What to do\n")
        out = subprocess.run(["bash", str(driver), "--no-interview", "1"], cwd=self.repo,
                             capture_output=True, text=True,
                             env={**self.env, "ISSUE_PILOT_ENGINE": "copilot"})
        self.assertEqual(out.returncode, 78)
        self.assertRegex(out.stderr, r"exactly once")

    def test_the_interview_is_a_copilot_session_that_may_ask(self):
        # --no-interview is the only way without a terminal; check the engine
        # function itself with a stub copilot that records its argv.
        script = ('SCRIPTS="$1"; ROOT="$2"; cfg() { :; }; '
                  'source "$1/engines/copilot.sh"; engine_settings; '
                  'engine_session_interactive "ask with AskUserQuestion"')
        out = subprocess.run(["bash", "-c", script, "x", str(SCRIPTS), str(ROOT)],
                             capture_output=True, text=True,
                             env={**self.env, "PATH": f"{self.bindir}:{self.env['PATH']}"})
        self.assertEqual(out.returncode, 0, out.stderr)
        call = self.copilot_calls()[0]
        self.assertEqual(call[0], "-i")
        self.assertEqual(call[1], "ask with ask_user")
        self.assertNotIn("--no-ask-user", call)
        self.assertIn("--allow-all", call)
        self.assert_no_claude_flags(call)


if __name__ == "__main__":
    unittest.main()
