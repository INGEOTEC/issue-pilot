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
import os
import subprocess
import time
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
                                      "--no-ask-user", "--session-id", "--usage-output-file"})
        self.assertNotIn("--max-ai-credits", found)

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


class CopilotUsage(CopilotCase):
    """The cap, what each session spent, and the limits that are recognised when hit."""

    WEEKLY = "You've reached your weekly rate limit. Your limit resets on Monday."
    SESSION = "You've hit your session rate limit. Try again in 4 hours."

    def setUp(self):
        super().setUp()
        self.halt_file = self.home / "usage-guard.halt"

    def attempts(self, number="1"):
        return self.state()["attempts"].get(number, 0)

    def say(self, *lines):
        return {"FAKE_COPILOT_SAY": json.dumps(list(lines))}

    # ---- the cap

    def test_the_cap_goes_to_every_non_interactive_session(self):
        self.configure({"copilot_max_credits": 200})
        self.copilot_run("--pr", "--no-interview", "1", check=True)
        calls = self.copilot_calls()
        self.assertEqual(len(calls), 2)
        for call in calls:
            self.assertEqual(options(call)["--max-ai-credits"], "200")

    def test_without_a_cap_there_is_no_flag(self):
        self.copilot_run("--pr", "--no-interview", "1", check=True)
        for call in self.copilot_calls():
            self.assertNotIn("--max-ai-credits", call)

    def test_a_cap_below_the_least_copilot_accepts_is_refused(self):
        for value in (29, 0, "50", True, 12.5):
            with self.subTest(value=value):
                self.write_config({"test_command": "true", "copilot_max_credits": value})
                out = self.run_script("pilot_config.py", "check", check=False)
                self.assertNotEqual(out.returncode, 0)
                self.assertIn("copilot_max_credits", out.stdout + out.stderr)
        self.write_config({"test_command": "true", "copilot_max_credits": 30})
        self.assertEqual(self.run_script("pilot_config.py", "check", check=False).returncode, 0)

    def test_the_cap_has_no_effect_on_a_claude_run(self):
        self.configure({"copilot_max_credits": 200})
        self.run_driver("--no-interview", "1", check=True)
        self.assertNotIn("--max-ai-credits", self.claude_calls()[0])
        self.assertNotIn("--usage-output-file", self.claude_calls()[0])

    # ---- what a session spent

    def test_every_session_writes_its_usage_next_to_its_log(self):
        self.copilot_run("--pr", "--no-interview", "1", env=self.plan("touch", "done"),
                         check=True)
        logs = self.home / "logs" / "issues-1"
        calls = self.copilot_calls()
        self.assertEqual(len(calls), 3)
        files = [options(call)["--usage-output-file"] for call in calls]
        self.assertEqual(files, [str(logs / "issue-1-attempt-1.usage.json"),
                                 str(logs / "issue-1-attempt-2.usage.json"),
                                 str(logs / "pull-request.usage.json")])

    def test_the_credits_spent_are_in_the_log_the_output_and_status(self):
        out = self.copilot_run("--no-interview", "1", check=True,
                               env={"FAKE_COPILOT_NANO": json.dumps([2499750000])})
        self.assertIn("2.50 AI credits", out.stdout)
        log = (self.home / "logs" / "issues-1" / "issue-1-attempt-1.log").read_text()
        self.assertIn("2.50 AI credits", log)
        status = self.run_script("issues_state.py", "status").stdout
        self.assertIn("credits    : 2.50 AI credits spent so far", status)

    def test_status_adds_up_the_sessions_of_the_run(self):
        self.copilot_run("--no-interview", "1", "3", check=True,
                         env={"FAKE_COPILOT_NANO": json.dumps([2000000000, 1250000000])})
        self.assertIn("3.25 AI credits", self.run_script("issues_state.py", "status").stdout)

    def test_a_missing_usage_file_is_not_an_error_and_says_nothing(self):
        out = self.copilot_run("--no-interview", "1", check=True,
                               env={"FAKE_COPILOT_NO_USAGE": "1"})
        self.assertNotIn("AI credits", out.stdout)
        self.assertNotIn("credits", self.run_script("issues_state.py", "status").stdout)

    def test_a_claude_run_reports_no_credits(self):
        out = self.run_driver("--no-interview", "1", check=True)
        self.assertNotIn("AI credits", out.stdout)
        self.assertNotIn("credits", self.run_script("issues_state.py", "status").stdout)

    # ---- limits

    def test_a_weekly_limit_halts_the_run_without_blocking_or_counting_an_attempt(self):
        out = self.copilot_run("--no-interview", "1", "3",
                               env={**self.plan("nothing"), **self.say(self.WEEKLY)})
        self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
        self.assertEqual(len(self.copilot_calls()), 1)
        state = self.state()
        self.assertEqual(state["status"]["1"], "pending")
        self.assertIsNone(state.get("blocked"))
        self.assertEqual(self.attempts(), 0)
        self.assertIn("weekly rate limit", self.halt_file.read_text())
        self.assertIn("halted this run", out.stderr)
        self.assertIn("--resume", out.stderr)

    def test_an_exhausted_plan_halts_too(self):
        for line in ("Plan: 100% used, resets 2027-01-01", "Error: premium request quota exceeded",
                     "Your monthly quota has been exhausted."):
            with self.subTest(line=line):
                self.start_over("issues-1")
                self.halt_file.unlink(missing_ok=True)
                self.copilot_log.unlink(missing_ok=True)
                pathlib.Path(self.env["FAKE_CLAUDE_COUNTER"]).unlink(missing_ok=True)
                out = self.copilot_run("--no-interview", "1",
                                       env={**self.plan("nothing"), **self.say(line)})
                self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
                self.assertTrue(self.halt_file.exists())
                self.assertEqual(self.state()["status"]["1"], "pending")

    def test_after_a_halt_resume_goes_on_once_it_is_cleared(self):
        self.copilot_run("--no-interview", "1", env={**self.plan("nothing"), **self.say(self.WEEKLY)})
        out = self.run_driver("--resume", env={"ISSUE_PILOT_ENGINE": "copilot"})
        self.assertEqual(out.returncode, 1)          # still halted: nothing launched
        self.assertEqual(len(self.copilot_calls()), 1)
        self.halt_file.unlink()
        self.run_driver("--resume", check=True)
        self.assertEqual(self.state()["status"]["1"], "done")

    def test_a_session_limit_waits_and_resumes_the_same_conversation(self):
        out = self.copilot_run("--no-interview", "1", check=True,
                               env={**self.plan("nothing", "done"), **self.say(self.SESSION),
                                    "ISSUE_PILOT_RATE_LIMIT_WAIT": "0"})
        first, second = self.copilot_calls()
        self.assertEqual(options(second)["--resume"], options(first)["--session-id"])
        self.assertTrue(self.prompt_of(first).startswith("issue-pilot item: 1\n"))
        self.assertFalse(self.prompt_of(second).startswith("issue-pilot item:"))
        self.assertEqual(self.state()["status"]["1"], "done")
        self.assertEqual(self.attempts(), 1)             # the wait was not an attempt
        self.assertIn("session rate limit", out.stdout)
        self.assertIn("not an attempt", out.stdout)
        self.assertTrue((self.home / "logs" / "issues-1" / "issue-1-attempt-1-wait1.log").exists())
        self.assertFalse(self.halt_file.exists())

    def test_the_wait_is_the_configured_number_of_seconds(self):
        # Observable through the message, since nothing may sleep in a test.
        out = self.copilot_run("--no-interview", "1", check=True,
                               env={**self.plan("nothing", "done"), **self.say(self.SESSION),
                                    "ISSUE_PILOT_RATE_LIMIT_WAIT": "0"})
        self.assertIn("waiting 0s", out.stdout)

    def test_a_wait_is_not_a_stale_attempt(self):
        # Three sessions that changed nothing, each for a limit, are not "no progress".
        self.copilot_run("--no-interview", "1", check=True,
                         env={**self.plan("nothing", "nothing", "nothing", "done"),
                              **self.say(*[self.SESSION] * 3),
                              "ISSUE_PILOT_RATE_LIMIT_WAIT": "0"})
        self.assertEqual(self.state()["status"]["1"], "done")
        self.assertEqual(len(self.copilot_calls()), 4)

    def test_after_the_allowed_waits_the_run_halts(self):
        out = self.copilot_run("--no-interview", "1",
                               env={**self.plan(*["nothing"] * 10), **self.say(*[self.SESSION] * 10),
                                    "ISSUE_PILOT_RATE_LIMIT_WAIT": "0",
                                    "ISSUE_PILOT_RATE_LIMIT_RETRIES": "2"})
        self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
        self.assertEqual(len(self.copilot_calls()), 3)        # the first, and two waits
        self.assertTrue(self.halt_file.exists())
        self.assertEqual(self.state()["status"]["1"], "pending")
        self.assertIsNone(self.state().get("blocked"))
        self.assertEqual(self.attempts(), 0)

    def test_a_limit_quoted_early_in_a_long_transcript_is_not_one(self):
        filler = "\n".join("working %d" % i for i in range(300))
        out = self.copilot_run("--no-interview", "1", check=True,
                               env={**self.plan("touch", "done"),
                                    **self.say(self.WEEKLY + "\n" + filler),
                                    "ISSUE_PILOT_RATE_LIMIT_WAIT": "0"})
        self.assertFalse(self.halt_file.exists())
        self.assertEqual(len(self.copilot_calls()), 2)
        self.assertNotIn("rate limit on", out.stdout)

    def test_a_finished_issue_is_never_taken_for_a_limit(self):
        self.copilot_run("--no-interview", "1", check=True,
                         env={**self.plan("done"), **self.say(self.WEEKLY)})
        self.assertFalse(self.halt_file.exists())
        self.assertEqual(self.state()["status"]["1"], "done")

    def test_none_of_it_happens_on_the_claude_engine(self):
        # A `claude` that prints the very words: the driver does not look for them.
        real = self.bindir / "claude"
        real.rename(self.bindir / "claude-real")
        real.write_text('#!/bin/sh\necho "%s"\nexec "%s/claude-real" "$@"\n'
                        % (self.WEEKLY, self.bindir))
        real.chmod(0o755)
        out = self.run_driver("--no-interview", "1", env=self.plan("touch", "done"),
                              check=True)
        self.assertFalse(self.halt_file.exists())
        self.assertEqual(len(self.claude_calls()), 2)
        self.assertNotIn("rate limit on", out.stdout)
        self.assertEqual(self.copilot_calls(), [])


UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def same_shape(call):
    """A command line with the conversation ids, which differ per run, blanked."""
    return [UUID.sub("<id>", part) for part in call]


class EngineOption(CopilotCase):
    """`--engine <name>`: the engine of one run, from whichever CLI it is typed in.

    It beats the environment, the file and the CLI the driver was started from;
    a run started with it stays on it on --resume and --fix.
    """

    def fix_of(self, text="fix the thing\n"):
        description = pathlib.Path(self.tmp.name) / "fix.txt"
        description.write_text(text)
        self.run_script("issues_state.py", "fix-add", "--description-file",
                        str(description), "--issues", "1")

    def nothing_was_created(self):
        self.assertFalse((self.home / "state").exists())
        self.assertFalse((self.home / "logs").exists())
        self.assertEqual(self.git("branch", "--list", "issues-1"), "")

    def test_the_option_beats_the_file_and_the_cli_it_was_started_from(self):
        self.configure({"engine": "claude"})
        out = self.run_driver("--engine", "copilot", "--no-interview", "1", "3",
                              env={"CLAUDECODE": "1"}, check=True)
        self.assertEqual(self.claude_calls(), [])
        self.assertEqual(len(self.copilot_calls()), 2)
        status = self.run_script("issues_state.py", "status").stdout
        self.assertIn("(copilot)", status)
        self.assertEqual(self.state()["engine"], "copilot")
        self.assertNotIn("this run stays", out.stderr)

    def test_the_option_beats_the_environment_variable_the_other_way_round(self):
        self.run_driver("--engine", "claude", "--no-interview", "1", "3",
                        env={"COPILOT_CLI": "1", "ISSUE_PILOT_ENGINE": "copilot"}, check=True)
        self.assertEqual(self.copilot_calls(), [])
        self.assertEqual(len(self.claude_calls()), 2)
        self.assertIn("(claude)", self.run_script("issues_state.py", "status").stdout)

    def test_the_option_beats_the_cli_alone_in_both_directions(self):
        for engine, env, expected in (
                ("copilot", {"CLAUDECODE": "1"}, self.copilot_calls),
                ("claude", {"COPILOT_CLI": "1"}, self.claude_calls),
                ("copilot", {}, self.copilot_calls),
                ("claude", {"COPILOT_CLI": "1", "CLAUDECODE": "1"}, self.claude_calls)):
            with self.subTest(engine=engine, env=env):
                self.start_over("issues-1")
                for log in (self.claude_log, self.copilot_log):
                    log.unlink(missing_ok=True)
                self.run_driver("--engine", engine, "--no-interview", "1", env=env, check=True)
                self.assertEqual(len(expected()), 1)
                other = self.claude_calls if engine == "copilot" else self.copilot_calls
                self.assertEqual(other(), [])

    def test_the_option_is_accepted_after_the_issue_numbers(self):
        self.run_driver("--no-interview", "1", "--engine", "copilot", check=True)
        self.assertEqual(self.claude_calls(), [])
        self.assertEqual(len(self.copilot_calls()), 1)

    def test_a_session_started_from_inside_the_other_cli_is_the_same_command(self):
        # --engine copilot typed in Claude Code (CLAUDECODE=1, no COPILOT_CLI) is the
        # command line of a Copilot run from a plain Copilot terminal...
        self.run_driver("--engine", "copilot", "--no-interview", "1",
                        env={"CLAUDECODE": "1"}, check=True)
        crossed = same_shape(self.copilot_calls()[0])
        self.start_over("issues-1")
        self.copilot_log.unlink()
        self.copilot_run("--no-interview", "1", check=True)
        self.assertEqual(crossed, same_shape(self.copilot_calls()[0]))
        self.assert_no_claude_flags(crossed)
        # ...and --engine claude typed in Copilot is the one a plain terminal gets.
        self.start_over("issues-1")
        self.run_driver("--engine", "claude", "--no-interview", "1",
                        env={"COPILOT_CLI": "1"}, check=True)
        crossed = same_shape(self.claude_calls()[0])
        self.start_over("issues-1")
        self.claude_log.unlink()
        self.run_driver("--no-interview", "1", check=True)
        self.assertEqual(crossed, same_shape(self.claude_calls()[0]))
        self.assertEqual(self.claude_calls()[0][2:6], ["--model", "sonnet", "--effort", "high"])

    def test_the_sessions_of_either_engine_are_told_which_one_they_are_on(self):
        self.run_driver("--engine", "copilot", "--no-interview", "1",
                        env={"CLAUDECODE": "1"}, check=True)
        seen = pathlib.Path(str(self.copilot_log) + ".engine").read_text().split()
        self.assertEqual(seen, ["copilot"])

    def test_an_invalid_value_is_refused_before_anything_is_created(self):
        for args in (("--engine", "nope", "1"), ("--engine",), ("--engine", "--no-interview", "1"),
                     ("1", "--engine"), ("--engine", "1")):
            with self.subTest(args=args):
                out = self.run_driver(*args)
                self.assertEqual(out.returncode, 2, out.stderr)
                self.assertIn("claude or copilot", out.stderr)
                self.nothing_was_created()
        self.assertEqual(self.claude_calls() + self.copilot_calls(), [])

    def test_a_detached_run_runs_on_the_engine_of_the_option(self):
        out = self.run_driver("--detach", "--engine", "copilot", "--no-interview", "1",
                              env={"CLAUDECODE": "1"}, check=True)
        self.assertIn("background", out.stdout)
        logdir = self.home / "logs" / "issues-1"
        pid = int((logdir / "driver.pid").read_text().strip())
        deadline = time.time() + 60
        while time.time() < deadline:
            try:
                os.kill(pid, 0)
            except OSError:
                break
            time.sleep(0.5)
        else:
            self.fail("the detached run never finished:\n" + (logdir / "driver.log").read_text())
        self.assertEqual(self.claude_calls(), [])
        self.assertEqual(len(self.copilot_calls()), 1)
        self.assertEqual(self.state()["engine"], "copilot")

    def test_plan_only_accepts_the_option_and_touches_nothing(self):
        out = self.run_driver("--plan-only", "--engine", "copilot", "1", "2", check=True)
        self.assertIn("branch: issues-1-2", out.stdout)
        self.assertIn("#2", out.stdout)
        self.assertEqual(self.claude_calls() + self.copilot_calls(), [])
        self.assertFalse((self.home / "state").exists())
        self.assertEqual(self.git("branch", "--list", "issues-1-2"), "")

    def test_a_pinned_copilot_run_stays_on_copilot_on_resume_and_fix(self):
        self.configure({"engine": "claude"})
        self.run_driver("--engine", "copilot", "--no-interview", "1", env=self.plan("block"))
        self.assertTrue(self.state()["engine_pinned"])
        out = self.run_driver("--resume", env={"ISSUE_PILOT_ENGINE": "claude"}, check=True)
        self.assertEqual(self.claude_calls(), [])
        self.assertEqual(len(self.copilot_calls()), 2)
        lines = [l for l in out.stderr.splitlines() if "stays on copilot" in l]
        self.assertEqual(len(lines), 1)
        self.assertIn("--engine", lines[0])
        self.assertEqual(self.state()["engine"], "copilot")
        self.fix_of()
        out = self.run_driver("--fix", check=True)
        self.assertEqual(self.claude_calls(), [])
        self.assertEqual(len(self.copilot_calls()), 3)
        self.assertEqual(len([l for l in out.stderr.splitlines() if "stays on copilot" in l]), 1)

    def test_a_pinned_claude_run_stays_on_claude_on_resume_and_fix(self):
        self.configure({"engine": "copilot"})
        self.run_driver("--engine", "claude", "--no-interview", "1", env=self.plan("block"))
        # Claude is recorded out loud when it was pinned: no engine at all would let
        # the setting move the run to the other CLI.
        self.assertEqual(self.state()["engine"], "claude")
        out = self.run_driver("--resume", env={"COPILOT_CLI": "1"}, check=True)
        self.assertEqual(self.copilot_calls(), [])
        self.assertEqual(len(self.claude_calls()), 2)
        self.assertIn("stays on claude", out.stderr)
        self.fix_of()
        self.run_driver("--fix", check=True)
        self.assertEqual(self.copilot_calls(), [])
        self.assertEqual(len(self.claude_calls()), 3)

    def test_a_pinned_run_says_nothing_when_no_setting_disagrees(self):
        self.run_driver("--engine", "copilot", "--no-interview", "1", env=self.plan("block"))
        out = self.run_driver("--resume", check=True)
        self.assertNotIn("stays on", out.stderr)
        self.assertEqual(len(self.copilot_calls()), 2)

    def test_the_option_on_resume_wins_and_becomes_the_pinned_engine(self):
        self.run_driver("--engine", "copilot", "--no-interview", "1", env=self.plan("block"))
        self.run_driver("--engine", "claude", "--resume", check=True)
        self.assertEqual(len(self.claude_calls()), 1)
        self.assertEqual(self.state()["engine"], "claude")
        self.assertTrue(self.state()["engine_pinned"])

    def test_a_run_started_without_the_option_is_not_pinned(self):
        self.run_driver("--no-interview", "1", check=True)
        state = self.state()
        self.assertNotIn("engine", state)
        self.assertNotIn("engine_pinned", state)
        self.start_over("issues-1")
        self.copilot_run("--no-interview", "1", env=self.plan("block"))
        self.assertEqual(self.state()["engine"], "copilot")
        self.assertNotIn("engine_pinned", self.state())

    def test_an_unpinned_run_keeps_the_old_rule_on_resume(self):
        self.copilot_run("--no-interview", "1", env=self.plan("block"))
        out = self.run_driver("--resume", env={"ISSUE_PILOT_ENGINE": "claude"}, check=True)
        self.assertEqual(len(self.claude_calls()), 1)
        self.assertNotIn("stays on", out.stderr)
        self.assertNotIn("engine", self.state())
        self.assertNotIn("engine_pinned", self.state())

    def test_the_option_never_makes_a_run_call_the_other_cli(self):
        self.run_driver("--engine", "copilot", "--no-interview", "1", "2", "3",
                        env={"CLAUDECODE": "1"}, check=True)
        self.assertEqual(self.claude_calls(), [])
        self.start_over("issues-1-2-3")
        self.copilot_log.unlink()
        self.run_driver("--engine", "claude", "--pr", "--no-interview", "1", "2", "3",
                        env={"COPILOT_CLI": "1"}, check=True)
        self.assertEqual(self.copilot_calls(), [])


if __name__ == "__main__":
    unittest.main()
