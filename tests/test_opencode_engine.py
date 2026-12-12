"""The driver on its third engine, opencode.

A new file beside tests/test_copilot_engine.py and tests/test_claude_contract.py,
which are not edited for opencode: what the other engines give stays pinned
there, and this file pins what is added next to it.  Nothing here calls a real
`opencode`, `copilot` or `claude`: tests/stubs/opencode and the others stand in,
and each records its own command lines, which is how a test tells which was
called.  (The real binary lives in ~/.opencode/bin on the maintainer's machine:
every test that removes it from PATH also gives the driver an empty HOME.)
"""
import json
import pathlib
import re
import shutil
import subprocess
import unittest

from support import ROOT, SCRIPTS, PilotTestCase, issue

# What an opencode session must never be given: those are Claude's or Copilot's.
FOREIGN_FLAGS = ("--session-id", "--resume", "--effort", "--reasoning-effort",
                 "--permission-mode", "--allowedTools", "--append-system-prompt",
                 "--allow-all", "-p", "--no-ask-user", "--usage-output-file")
SESSION_ID = re.compile(r"\Ases_[0-9a-f]{32}\Z")


def options(call):
    """{flag: value} for a command line; a flag with no value maps to True."""
    found, i = {}, 0
    while i < len(call):
        if call[i].startswith("--"):
            if i + 1 < len(call) and not call[i + 1].startswith("--"):
                found[call[i]] = call[i + 1]
                i += 2
                continue
            found[call[i]] = True
        i += 1
    return found


class OpencodeCase(PilotTestCase):
    def setUp(self):
        super().setUp()
        self.install_stub("opencode")
        self.write_issues({1: issue(1, "first"),
                           2: issue(2, "second", body="builds on #1"),
                           3: issue(3, "third")})
        self.configure({"engine": "opencode"})

    def configure(self, extra):
        self.write_config({"test_command": "true", **extra})
        self._git("push", "-q", "origin", "main")

    def plan(self, *actions):
        return {"FAKE_CLAUDE_PLAN": json.dumps(list(actions))}

    def state(self):
        return json.loads(self.run_script("issues_state.py", "show").stdout)

    def start_over(self, branch):
        self._git("checkout", "-q", "main")
        if self.git("branch", "--list", branch):
            self._git("branch", "-D", branch)
        shutil.rmtree(self.home / "state", ignore_errors=True)
        shutil.rmtree(self.home / "logs", ignore_errors=True)

    def prompt_of(self, call):
        self.assertEqual(call[0], "run")
        return call[1]

    def empty_home_without_opencode(self):
        """A PATH with git and the stubs but no `opencode`, and a HOME with none."""
        (self.bindir / "opencode").unlink()
        tools = pathlib.Path(self.tmp.name) / "tools-without-opencode"
        tools.mkdir(exist_ok=True)
        for name in ("git", "python3", "bash", "env", "dirname", "sed", "grep", "cat",
                     "awk", "date", "tr", "head", "tail", "cut", "uname", "basename",
                     "readlink", "mktemp", "rm", "tee", "md5sum", "md5", "wc", "sleep", "mkdir",
                     "touch", "sort", "uniq", "ln", "cp", "mv", "chmod", "ls", "find",
                     "xargs", "stat", "id", "kill", "nohup", "setsid", "diff"):
            found = shutil.which(name)
            if found and not (tools / name).exists():
                (tools / name).symlink_to(found)
        home = pathlib.Path(self.tmp.name) / "empty-home"
        home.mkdir(exist_ok=True)
        self.env["PATH"] = "%s:%s" % (self.bindir, tools)
        self.env["HOME"] = str(home)
        return home


class EngineChoice(OpencodeCase):
    def test_the_engine_setting_runs_only_opencode(self):
        self.run_driver("--pr", "--no-interview", "1", "3", check=True)
        self.assertEqual(self.claude_calls() + self.copilot_calls(), [])
        self.assertEqual(len(self.opencode_calls()), 3)      # 1, 3 and the pull request

    def test_the_environment_variable_and_the_option_select_it_too(self):
        self.configure({})
        self.run_driver("--no-interview", "1", env={"ISSUE_PILOT_ENGINE": "opencode"},
                        check=True)
        self.assertEqual(len(self.opencode_calls()), 1)
        self.start_over("issues-1")
        self.run_driver("--engine", "opencode", "--no-interview", "1", check=True)
        self.assertEqual(len(self.opencode_calls()), 2)
        self.assertEqual(self.claude_calls() + self.copilot_calls(), [])

    def test_a_host_marker_alongside_another_cli_s_never_selects_opencode(self):
        # Host detection (issue 70): OPENCODE=1 alone selects opencode, and that is
        # pinned in tests/test_opencode_host.py; with another CLI's marker it is ambiguous.
        self.configure({})
        self.run_driver("--no-interview", "1", env={"OPENCODE": "1", "CLAUDECODE": "1"},
                        check=True)
        self.assertEqual(self.opencode_calls(), [])
        self.assertEqual(len(self.claude_calls()), 1)

    def test_the_sessions_are_told_which_engine_they_are_on(self):
        self.run_driver("--no-interview", "1", check=True)
        seen = pathlib.Path(str(self.opencode_log) + ".engine").read_text().split()
        self.assertEqual(seen, ["opencode"])

    def test_resume_and_fix_stay_on_opencode(self):
        self.run_driver("--no-interview", "1", env=self.plan("block"))
        self.assertEqual(self.state()["engine"], "opencode")
        self.run_driver("--resume", check=True)
        description = pathlib.Path(self.tmp.name) / "fix.txt"
        description.write_text("fix the thing\n")
        self.run_script("issues_state.py", "fix-add", "--description-file",
                        str(description), "--issues", "1")
        self.run_driver("--fix", check=True)
        self.assertEqual(self.claude_calls() + self.copilot_calls(), [])
        self.assertEqual(len(self.opencode_calls()), 3)

    def test_a_pinned_run_stays_on_opencode_whatever_the_settings_say(self):
        self.configure({"engine": "claude"})
        self.run_driver("--engine", "opencode", "--no-interview", "1", env=self.plan("block"))
        self.run_driver("--resume", check=True)
        self.assertEqual(self.claude_calls(), [])
        self.assertEqual(len(self.opencode_calls()), 2)

    def test_an_unknown_engine_is_refused_naming_the_three(self):
        out = self.run_driver("--no-interview", "1", env={"ISSUE_PILOT_ENGINE": "gemini"})
        self.assertEqual(out.returncode, 78)
        for engine in ("claude", "copilot", "opencode"):
            self.assertIn(engine, out.stderr)
        out = self.run_driver("--engine", "gemini", "1")
        self.assertEqual(out.returncode, 2)
        for engine in ("claude", "copilot", "opencode"):
            self.assertIn(engine, out.stderr)
        self.assertFalse((self.home / "state").exists())

    def test_the_other_engines_still_run_on_a_machine_that_has_opencode(self):
        self.configure({})
        self.install_stub("copilot")
        self.run_driver("--no-interview", "1", check=True)
        self.start_over("issues-1")
        self.run_driver("--engine", "copilot", "--no-interview", "1", check=True)
        self.assertEqual(self.opencode_calls(), [])


class Binary(OpencodeCase):
    def test_a_missing_binary_stops_the_run_before_creating_state(self):
        self.empty_home_without_opencode()
        out = self.run_driver("--no-interview", "1")
        self.assertEqual(out.returncode, 78)
        self.assertIn("`opencode` is not installed", out.stderr)
        self.assertIn(".opencode/bin/opencode", out.stderr)
        self.assertIn("PATH", out.stderr)
        self.assertFalse((self.home / "state").exists())

    def test_the_binary_in_the_installers_directory_is_used(self):
        home = self.empty_home_without_opencode()
        target = home / ".opencode" / "bin"
        target.mkdir(parents=True)
        shutil.copy(SCRIPTS.parent / "tests" / "stubs" / "opencode", target / "opencode")
        (target / "opencode").chmod(0o755)
        self.run_driver("--no-interview", "1", check=True)
        self.assertEqual(len(self.opencode_calls()), 1)

    def test_the_binary_on_the_path_wins_over_the_installers_directory(self):
        home = pathlib.Path(self.tmp.name) / "home-with-opencode"
        (home / ".opencode" / "bin").mkdir(parents=True)
        (home / ".opencode" / "bin" / "opencode").write_text("#!/bin/sh\nexit 99\n")
        (home / ".opencode" / "bin" / "opencode").chmod(0o755)
        self.env["HOME"] = str(home)
        self.run_driver("--no-interview", "1", check=True)
        self.assertEqual(len(self.opencode_calls()), 1)

    def test_other_engines_do_not_look_for_opencode(self):
        self.configure({})
        self.empty_home_without_opencode()
        self.run_driver("--no-interview", "1", check=True)
        self.assertEqual(len(self.claude_calls()), 1)


class CommandLine(OpencodeCase):
    def assert_native(self, call):
        for flag in FOREIGN_FLAGS:
            self.assertNotIn(flag, call)

    def test_a_session_is_launched_with_exactly_the_opencode_flags(self):
        self.run_driver("--no-interview", "1", check=True)
        call = self.opencode_calls()[0]
        found = options(call)
        self.assertEqual(call[0], "run")
        self.assertIs(found["--auto"], True)
        self.assertRegex(found["--session"], SESSION_ID)
        self.assertEqual(set(found), {"--auto", "--session"})
        self.assert_native(call)

    def test_the_session_id_is_the_run_states_uuid_without_its_dashes(self):
        self.run_driver("--no-interview", "1", check=True)
        uuid = self.state()["session"]
        self.assertEqual(options(self.opencode_calls()[0])["--session"],
                         "ses_" + uuid.replace("-", ""))

    def test_a_dependent_issue_and_a_retry_continue_the_conversation(self):
        self.run_driver("--no-interview", "1", "2", env=self.plan("touch", "done", "done"),
                        check=True)
        first, retry, dependent = self.opencode_calls()
        for call in (retry, dependent):
            self.assertEqual(options(call)["--session"], options(first)["--session"])
            self.assert_native(call)
        self.assertTrue(self.prompt_of(dependent).startswith("issue-pilot item: 2\n"))

    def test_an_independent_issue_gets_a_conversation_of_its_own(self):
        self.run_driver("--no-interview", "1", "3", check=True)
        first, second = self.opencode_calls()
        self.assertNotEqual(options(first)["--session"], options(second)["--session"])
        self.assertRegex(options(second)["--session"], SESSION_ID)

    def test_the_pull_request_session_has_a_new_id_and_the_same_flags(self):
        self.run_driver("--pr", "--no-interview", "1", check=True)
        issue_call, pr_call = self.opencode_calls()
        self.assertRegex(options(pr_call)["--session"], SESSION_ID)
        self.assertNotEqual(options(pr_call)["--session"], options(issue_call)["--session"])
        self.assertEqual(set(options(pr_call)), {"--auto", "--session"})
        self.assert_native(pr_call)


class Standalone(OpencodeCase):
    """`--standalone` is opt-in (issue 73): with the claude-agent provider a private
    server was measured not to see the Claude login."""

    def every_call(self, *args, env=None):
        self.run_driver("--no-interview", *args, env=env, check=True)
        return self.opencode_calls()

    def test_no_session_of_a_run_is_given_it_by_default(self):
        calls = self.every_call("--pr", "1", "2", env=self.plan("touch", "done", "done"))
        self.assertGreaterEqual(len(calls), 4)   # attempt, retry, dependent, pull request
        for call in calls:
            self.assertNotIn("--standalone", call)

    def test_the_setting_puts_it_back_on_every_session(self):
        self.configure({"engine": "opencode", "opencode_standalone": True})
        calls = self.every_call("--pr", "1", "2", env=self.plan("touch", "done", "done"))
        self.assertGreaterEqual(len(calls), 4)
        for call in calls:
            self.assertIs(options(call)["--standalone"], True)
            self.assertEqual(call[0], "run")
            self.assertRegex(options(call)["--session"], SESSION_ID)
            self.assertIs(options(call)["--auto"], True)
            self.assertEqual(call.count("--standalone"), 1)

    def test_the_setting_set_to_false_changes_nothing(self):
        self.configure({"engine": "opencode", "opencode_standalone": False})
        for call in self.every_call("1"):
            self.assertNotIn("--standalone", call)

    def test_the_environment_overrides_in_both_directions(self):
        for value in ("true", "1", "yes", "True"):
            with self.subTest(value=value):
                self.start_over("issues-1")
                calls = self.every_call("1", env={"ISSUE_PILOT_OPENCODE_STANDALONE": value})
                self.assertIn("--standalone", calls[-1])
        self.start_over("issues-1")
        self.configure({"engine": "opencode", "opencode_standalone": True})
        calls = self.every_call("1", env={"ISSUE_PILOT_OPENCODE_STANDALONE": "false"})
        self.assertNotIn("--standalone", calls[-1])

    def test_the_other_flags_are_the_same_with_and_without_it(self):
        plain = self.every_call("1")[0]
        self.start_over("issues-1")
        self.configure({"engine": "opencode", "opencode_standalone": True})
        flagged = self.every_call("1")[-1]
        drop = lambda call: [a for a in call if a != "--standalone"]
        self.assertEqual(set(options(drop(flagged))), set(options(plain)))
        self.assertEqual(drop(flagged)[:2][0], plain[0])

    def test_the_setting_does_not_reach_the_other_engines(self):
        self.configure({"opencode_standalone": True})
        self.run_driver("--no-interview", "1", check=True)
        self.assertNotIn("--standalone", self.claude_calls()[0])
        self.assertEqual(self.opencode_calls(), [])


class Model(OpencodeCase):
    def model_of(self, *extra_args, env=None):
        self.run_driver("--no-interview", "1", *extra_args, env=env, check=True)
        return options(self.opencode_calls()[-1]).get("--model")

    def test_with_nothing_set_no_model_is_passed(self):
        self.assertIsNone(self.model_of())
        self.assertNotIn("--model", self.opencode_calls()[0])

    def test_the_model_alone(self):
        self.configure({"engine": "opencode", "opencode_model": "claude-agent/sonnet"})
        self.assertEqual(self.model_of(), "claude-agent/sonnet")

    def test_the_effort_is_appended_as_a_variant(self):
        self.configure({"engine": "opencode", "opencode_model": "claude-agent/sonnet",
                        "opencode_effort": "high"})
        self.assertEqual(self.model_of(), "claude-agent/sonnet#high")

    def test_a_variant_in_the_model_wins_over_the_effort(self):
        self.configure({"engine": "opencode", "opencode_model": "claude-agent/sonnet#low",
                        "opencode_effort": "high"})
        self.assertEqual(self.model_of(), "claude-agent/sonnet#low")

    def test_an_effort_without_a_model_is_ignored_and_says_so_once(self):
        self.configure({"engine": "opencode", "opencode_effort": "high"})
        out = self.run_driver("--no-interview", "1", check=True)
        self.assertNotIn("--model", self.opencode_calls()[0])
        self.assertNotIn("#high", " ".join(self.opencode_calls()[0][2:]))
        notes = [line for line in out.stderr.splitlines() if "opencode_effort" in line]
        self.assertEqual(len(notes), 1)

    def test_the_environment_overrides(self):
        self.assertEqual(self.model_of(env={"ISSUE_PILOT_OPENCODE_MODEL": "ollama/x",
                                            "ISSUE_PILOT_OPENCODE_EFFORT": "max"}),
                         "ollama/x#max")

    def test_every_session_of_the_run_gets_the_model(self):
        self.configure({"engine": "opencode", "opencode_model": "claude-agent/haiku"})
        self.run_driver("--pr", "--no-interview", "1", check=True)
        for call in self.opencode_calls():
            self.assertEqual(options(call)["--model"], "claude-agent/haiku")

    def test_the_settings_of_the_other_engines_never_reach_opencode(self):
        self.configure({"engine": "opencode", "model": "opus", "effort": "low",
                        "copilot_model": "gpt-6.2-sol", "copilot_effort": "medium"})
        self.run_driver("--pr", "--no-interview", "1",
                        env={"ISSUE_PILOT_MODEL": "haiku", "ISSUE_PILOT_EFFORT": "max",
                             "ISSUE_PILOT_COPILOT_MODEL": "gpt-x",
                             "ISSUE_PILOT_COPILOT_EFFORT": "off"}, check=True)
        for call in self.opencode_calls():
            self.assertNotIn("--model", call)
            for text in ("opus", "low", "haiku", "max", "gpt-6.2-sol", "gpt-x", "medium", "off"):
                self.assertNotIn(text, call)

    def test_the_opencode_settings_never_reach_the_other_engines(self):
        self.configure({"opencode_model": "claude-agent/sonnet", "opencode_effort": "high"})
        self.install_stub("copilot")
        env = {"ISSUE_PILOT_OPENCODE_MODEL": "ollama/x", "ISSUE_PILOT_OPENCODE_EFFORT": "max"}
        self.run_driver("--no-interview", "1", env=env, check=True)
        call = options(self.claude_calls()[0])
        self.assertEqual((call["--model"], call["--effort"]), ("sonnet", "high"))
        self.start_over("issues-1")
        self.run_driver("--engine", "copilot", "--no-interview", "1", env=env, check=True)
        call = options(self.copilot_calls()[0])
        self.assertEqual((call["--model"], call["--reasoning-effort"]),
                         ("claude-sonnet-5.5", "high"))
        self.assertEqual(self.opencode_calls(), [])

    def test_the_state_records_the_model_or_default(self):
        self.run_driver("--no-interview", "1", check=True)
        state = self.state()
        self.assertEqual((state["model"], state["effort"], state["engine"]),
                         ("default", "default", "opencode"))
        self.assertIn("(opencode)", self.run_script("issues_state.py", "status").stdout)
        self.start_over("issues-1")
        self.configure({"engine": "opencode", "opencode_model": "claude-agent/sonnet",
                        "opencode_effort": "high"})
        self.run_driver("--no-interview", "1", check=True)
        state = self.state()
        self.assertEqual((state["model"], state["effort"]),
                         ("claude-agent/sonnet#high", "high"))


class Prompts(OpencodeCase):
    FORBIDDEN = ("claude -p", "TaskOutput", "run_in_background", "copilot -p", "read_bash")

    def test_every_session_gets_the_rules_in_opencodes_terms(self):
        self.run_driver("--pr", "--no-interview", "1", env=self.plan("touch", "done"),
                        check=True)
        calls = self.opencode_calls()
        self.assertEqual(len(calls), 3)          # attempt, retry, pull request
        for call in calls:
            prompt = self.prompt_of(call)
            with self.subTest(prompt=prompt[:40]):
                self.assertIn("opencode run", prompt)
                self.assertIn("`question`", prompt)
                self.assertIn("`shell`", prompt)
                for text in self.FORBIDDEN:
                    self.assertNotIn(text, prompt)

    def test_the_first_attempt_is_one_md_with_the_rules_section_replaced(self):
        self.run_driver("--no-interview", "3", check=True)
        prompt = self.prompt_of(self.opencode_calls()[0])
        self.assertTrue(prompt.startswith("issue-pilot item: 3\n"))
        self.assertNotIn("{{", prompt)
        self.assertIn(str(ROOT), prompt)
        self.assertEqual(prompt.count("## First of all: how NOT to kill the run"), 1)
        self.assertIn("Never call the `question` tool", prompt)
        original = (SCRIPTS / "prompts" / "one.md").read_text()
        tail = original[original.index("## What to do"):]
        self.assertIn(tail.replace("{{ITEM}}", "3").replace("{{ROOT}}", str(ROOT)).strip(),
                      prompt)

    def test_the_retry_prompt_names_the_issue_and_carries_the_rules(self):
        self.run_driver("--no-interview", "1", env=self.plan("touch", "done"), check=True)
        retry = self.prompt_of(self.opencode_calls()[1])
        self.assertIn("issue #1", retry)
        self.assertIn("opencode run", retry)
        self.assertIn("`question`", retry)
        self.assertIn('done 1 --commit', retry)

    def test_the_pull_request_session_gets_the_body_of_the_command(self):
        self.run_driver("--pr", "--no-interview", "1", check=True)
        prompt = self.prompt_of(self.opencode_calls()[-1])
        self.assertFalse(prompt.startswith("/"))
        self.assertNotIn("description:", prompt)
        self.assertNotIn("allowed-tools", prompt)
        self.assertNotIn("${CLAUDE_PLUGIN_ROOT}", prompt)
        self.assertNotEqual(prompt.strip(), "/issue-pilot:pr")
        self.assertIn('python3 "%s/scripts/issues_state.py" status' % ROOT, prompt)
        body = (ROOT / "commands" / "pr.md").read_text().split("---\n", 2)[2]
        self.assertIn(body.split("\n")[1].strip(), prompt)
        self.assertIn("pull_request", self.state())

    def test_a_moved_heading_stops_an_opencode_run_before_state(self):
        plugin = pathlib.Path(self.tmp.name) / "broken"
        shutil.copytree(SCRIPTS, plugin / "scripts",
                        ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(ROOT / "hooks", plugin / "hooks")
        shutil.copytree(ROOT / "commands", plugin / "commands")
        one = plugin / "scripts" / "prompts" / "one.md"
        one.write_text(one.read_text().replace("## What to do", "## What next"))
        out = subprocess.run(["bash", str(plugin / "scripts" / "issues_run.sh"),
                              "--no-interview", "1"], cwd=self.repo, capture_output=True,
                             text=True, env=self.env)
        self.assertEqual(out.returncode, 78)
        self.assertIn("## What to do", out.stderr)
        self.assertEqual(self.opencode_calls(), [])
        self.assertFalse((self.home / "state").exists())

    def test_the_rules_file_has_the_heading_the_builder_needs(self):
        text = (SCRIPTS / "prompts" / "one-opencode-rules.md").read_text()
        self.assertTrue(text.startswith("## First of all: how NOT to kill the run\n"))
        self.assertNotIn("## What to do", text)

    def test_the_interview_is_a_tui_that_may_ask_and_has_no_model(self):
        script = ('SCRIPTS="$1"; ROOT="$2"; cfg() { case "$1" in opencode_model) '
                  'echo claude-agent/sonnet;; esac; }; '
                  'source "$1/engines/opencode.sh"; engine_settings; engine_prerequisites; '
                  'engine_session_interactive "ask with AskUserQuestion"')
        out = subprocess.run(["bash", "-c", script, "x", str(SCRIPTS), str(ROOT)],
                             capture_output=True, text=True,
                             env={**self.env, "PATH": f"{self.bindir}:{self.env['PATH']}"})
        self.assertEqual(out.returncode, 0, out.stderr)
        call = self.opencode_calls()[0]
        self.assertEqual(call[:2], ["--prompt", "ask with question"])
        self.assertIn("--auto", call)
        self.assertNotIn("--model", call)
        self.assertNotIn("run", call)

    def test_the_interview_never_gets_standalone_even_when_the_setting_is_on(self):
        script = ('SCRIPTS="$1"; ROOT="$2"; cfg() { case "$1" in opencode_standalone) '
                  'echo True;; esac; }; '
                  'source "$1/engines/opencode.sh"; engine_settings; engine_prerequisites; '
                  'engine_session_interactive "ask"')
        out = subprocess.run(["bash", "-c", script, "x", str(SCRIPTS), str(ROOT)],
                             capture_output=True, text=True,
                             env={**self.env, "PATH": f"{self.bindir}:{self.env['PATH']}"})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertNotIn("--standalone", self.opencode_calls()[0])


class RefusedModel(OpencodeCase):
    LINE = "Error: Model unavailable: claude-agent/nope"

    def refuse(self, line=None, **env):
        out = self.run_driver("--no-interview", "1", "3",
                              env={"FAKE_OPENCODE_REFUSE": line or self.LINE, **env})
        self.assertEqual(out.returncode, 78, out.stdout + out.stderr)
        state = self.state()
        self.assertEqual(state["status"]["1"], "pending")
        self.assertIsNone(state.get("blocked"))
        self.assertEqual(state["attempts"].get("1", 0), 0)
        self.assertEqual(len(self.opencode_calls()), 1)       # no second session
        return out.stderr

    def test_a_refused_model_names_the_setting_and_costs_no_attempt(self):
        stderr = self.refuse()
        self.assertIn("Model unavailable: claude-agent/nope", stderr)
        self.assertIn("opencode_model", stderr)
        self.assertIn("ISSUE_PILOT_OPENCODE_MODEL", stderr)
        self.assertIn("opencode models", stderr)

    def test_the_line_is_found_through_the_colour_codes_opencode_prints(self):
        stderr = self.refuse("\x1b[0m\n\x1b[91m\x1b[1mError: \x1b[0mModel unavailable: x/y")
        self.assertIn("Model unavailable: x/y", stderr)
        self.assertNotIn("\x1b", stderr)

    def test_resume_continues_once_the_setting_is_fixed(self):
        self.refuse()
        self.run_driver("--resume", env={"ISSUE_PILOT_OPENCODE_MODEL": "claude-agent/haiku"},
                        check=True)
        self.assertEqual(self.state()["status"]["1"], "done")
        self.assertEqual(options(self.opencode_calls()[-1])["--model"], "claude-agent/haiku")

    def test_any_other_failure_is_just_a_session_that_changed_nothing(self):
        out = self.run_driver("--no-interview", "1",
                              env={"FAKE_OPENCODE_REFUSE": "Error: Free usage limit reached"})
        self.assertNotEqual(out.returncode, 0)
        self.assertNotIn("opencode_model", out.stderr)
        self.assertGreaterEqual(self.state()["attempts"].get("1", 0), 1)

    def test_a_claude_run_is_not_looking_for_that_message(self):
        self.configure({})
        out = self.run_driver("--no-interview", "1", env=self.plan("touch", "done"), check=True)
        self.assertEqual(out.returncode, 0)


class Usage(OpencodeCase):
    def test_a_halt_recorded_for_another_engine_does_not_stop_an_opencode_run(self):
        self.home.mkdir(parents=True, exist_ok=True)
        (self.home / "usage-guard.halt").write_text("a Claude window is at 95%\n")
        self.run_driver("--no-interview", "1", "3", check=True)
        self.assertEqual(len(self.opencode_calls()), 2)

    def test_the_same_halt_stops_a_claude_run(self):
        self.configure({})
        self.home.mkdir(parents=True, exist_ok=True)
        (self.home / "usage-guard.halt").write_text("a Claude window is at 95%\n")
        out = self.run_driver("--no-interview", "1")
        self.assertEqual(out.returncode, 1)
        self.assertEqual(self.claude_calls(), [])

    def test_the_usage_section_of_the_report_takes_no_reading_for_opencode(self):
        out = subprocess.run(
            ["python3", "-c", "import issues_state, sys; print(issues_state.guard_check(%r))"
             % {"engine": "opencode"}], cwd=SCRIPTS, capture_output=True, text=True,
            env={**self.env, "FAKE_CURL_LOG": str(self.home / "curl.log")})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("no usage reading for the opencode engine", out.stdout)
        self.assertFalse((self.home / "curl.log").exists())


class Markers(OpencodeCase):
    """The files that tell the plugin a session belongs to a run (issue 75): written
    by the engine before each non-interactive session, never for the interview."""

    def markers_dir(self):
        return self.home / "opencode-sessions"

    def launches(self):
        return [json.loads(l) for l in pathlib.Path(str(self.opencode_log) + ".marker").read_text().splitlines()]

    def test_each_session_has_its_marker_when_it_starts_named_as_the_session_flag(self):
        self.run_driver("--pr", "--no-interview", "1", env=self.plan("touch", "done"), check=True)
        calls = self.opencode_calls()
        launches = self.launches()
        self.assertEqual(len(launches), 3)               # attempt, retry, pull request
        for call, launch in zip(calls, launches):
            with self.subTest(session=launch["session"]):
                self.assertEqual(launch["session"], options(call)["--session"])
                self.assertRegex(launch["session"], SESSION_ID)
                self.assertIsNotNone(launch["marker"])    # it was there before opencode started

    def test_the_marker_holds_the_provider_of_the_model_or_nothing(self):
        for model, provider in (("claude-agent/sonnet", "claude-agent"), ("ollama/x#high", "ollama"), (None, "")):
            with self.subTest(model=model):
                self.start_over("issues-1")
                self.opencode_log.unlink(missing_ok=True)
                pathlib.Path(str(self.opencode_log) + ".marker").unlink(missing_ok=True)
                self.configure({"engine": "opencode", **({"opencode_model": model} if model else {})})
                self.run_driver("--no-interview", "1", check=True)
                self.assertEqual(self.launches()[0]["marker"], provider + "\n")

    def test_the_interview_leaves_no_marker(self):
        script = ('SCRIPTS="$1"; ROOT="$2"; PILOT_HOME="$3"; cfg() { case "$1" in opencode_model) '
                  'echo claude-agent/sonnet;; esac; }; '
                  'source "$1/engines/opencode.sh"; engine_settings; engine_prerequisites; '
                  'engine_session_interactive "ask"')
        out = subprocess.run(["bash", "-c", script, "x", str(SCRIPTS), str(ROOT), str(self.home)],
                             capture_output=True, text=True,
                             env={**self.env, "PATH": f"{self.bindir}:{self.env['PATH']}"})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertFalse(self.markers_dir().exists())
        self.assertEqual(self.launches()[0]["session"], None)

    def test_a_run_that_ends_normally_removes_its_markers(self):
        self.run_driver("--pr", "--no-interview", "1", "3", check=True)
        self.assertEqual(len(self.opencode_calls()), 3)
        self.assertEqual(list(self.markers_dir().iterdir()) if self.markers_dir().exists() else [], [])

    def test_a_run_that_stops_leaves_them_for_the_next_one_to_prune(self):
        self.run_driver("--no-interview", "1", env=self.plan("block"))
        self.assertEqual(len(list(self.markers_dir().iterdir())), 1)

    def test_markers_older_than_thirty_days_are_pruned_when_one_is_written(self):
        old, recent, other = (self.markers_dir() / ("ses_" + c * 32) for c in "abc")
        self.markers_dir().mkdir(parents=True)
        for path in (old, recent):
            path.write_text("\n")
        other = self.markers_dir() / "notes.txt"
        other.write_text("x")
        import os, time
        long_ago = time.time() - 31 * 86400
        os.utime(old, (long_ago, long_ago))
        os.utime(other, (long_ago, long_ago))
        self.run_driver("--no-interview", "1", env=self.plan("block"))
        self.assertFalse(old.exists())
        self.assertTrue(recent.exists())
        self.assertTrue(other.exists())             # only session markers are pruned


class UsageOnClaudeAgent(OpencodeCase):
    """The usage guard reaches an opencode run whose model is served by claude-agent."""

    def halt(self):
        self.home.mkdir(parents=True, exist_ok=True)
        (self.home / "usage-guard.halt").write_text("the 7d window is at 95%\n")

    def test_a_halt_stops_a_run_on_a_claude_agent_model_between_issues(self):
        self.configure({"engine": "opencode", "opencode_model": "claude-agent/sonnet"})
        self.halt()
        out = self.run_driver("--no-interview", "1", "3")
        self.assertEqual(out.returncode, 1)
        self.assertIn("the usage guard halted this run", out.stderr)
        self.assertEqual(self.opencode_calls(), [])

    def test_any_other_model_or_none_is_not_stopped_as_before(self):
        for extra in ({"opencode_model": "ollama/x"}, {"opencode_model": "opencode/big-pickle"}, {}):
            with self.subTest(extra=extra):
                self.start_over("issues-1-3")
                self.opencode_log.unlink(missing_ok=True)
                self.configure({"engine": "opencode", **extra})
                self.halt()
                self.run_driver("--no-interview", "1", "3", check=True)
                self.assertEqual(len(self.opencode_calls()), 2)

    def test_the_sessions_are_given_the_signal_only_for_claude_agent(self):
        self.configure({"engine": "opencode", "opencode_model": "claude-agent/sonnet"})
        self.run_driver("--no-interview", "1", check=True)
        self.assertEqual(self.launches_provider(), ["claude-agent"])
        self.start_over("issues-1")
        pathlib.Path(str(self.opencode_log) + ".marker").unlink()
        self.configure({"engine": "opencode", "opencode_model": "ollama/x"})
        self.env["ISSUE_PILOT_OPENCODE_PROVIDER"] = "claude-agent"     # somebody's own: never decides
        self.run_driver("--no-interview", "1", check=True)
        self.assertEqual(self.launches_provider(), [None])

    def launches_provider(self):
        return [json.loads(l)["provider"]
                for l in pathlib.Path(str(self.opencode_log) + ".marker").read_text().splitlines()]

    def test_the_report_reads_the_claude_windows_for_a_claude_agent_run_and_nothing_otherwise(self):
        self.install_stub("curl")
        def report(state):
            out = subprocess.run(
                ["python3", "-c", "import issues_state; print(issues_state.guard_check(%r))" % state],
                cwd=SCRIPTS, capture_output=True, text=True,
                env={**self.env, "FAKE_CURL_LOG": str(self.home / "curl.log"), "USAGE_GUARD_INTERVAL": "0",
                     "FAKE_CODE": "200", "ISSUE_PILOT_OPENCODE_PROVIDER": "claude-agent"})
            self.assertEqual(out.returncode, 0, out.stderr)
            return out.stdout
        self.home.mkdir(parents=True, exist_ok=True)
        self.assertIn("no usage reading for the opencode engine", report({"engine": "opencode", "model": "ollama/x"}))
        self.assertIn("no usage reading for the opencode engine", report({"engine": "opencode", "model": "default"}))
        self.assertFalse((self.home / "curl.log").exists())
        self.assertNotIn("no usage reading", report({"engine": "opencode", "model": "claude-agent/sonnet#high"}))
        self.assertTrue((self.home / "curl.log").exists())


if __name__ == "__main__":
    unittest.main()
