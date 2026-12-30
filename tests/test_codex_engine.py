"""The driver on its fourth engine, Codex CLI.

A new file beside tests/test_opencode_engine.py, tests/test_copilot_engine.py and
tests/test_claude_contract.py, which are not edited for Codex.  Nothing here starts
a real `codex`: tests/stubs/codex stands in, and records its own command lines,
which is how a test tells which binary was called.
"""
import json
import pathlib
import re
import shutil
import subprocess
import sys
import time
import unittest

from support import ROOT, SCRIPTS, PilotTestCase, issue

sys.path.insert(0, str(SCRIPTS))
import pilot_host  # noqa: E402

DANGEROUS = ("--dangerously-bypass-approvals-and-sandbox", "--dangerously-bypass-hook-trust",
             "--yolo")
# What a Codex session must never be given: those are the other engines'.
FOREIGN_FLAGS = ("--session-id", "--session", "--reasoning-effort", "--permission-mode",
                 "--allowedTools", "--append-system-prompt", "--allow-all", "-p",
                 "--no-ask-user", "--usage-output-file", "--auto")
THREAD = re.compile(r"\A[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")


def value_of(call, flag):
    """The value after the first `flag` of a command line, or None."""
    return call[call.index(flag) + 1] if flag in call else None


def values_of(call, flag):
    return [call[i + 1] for i, a in enumerate(call[:-1]) if a == flag]


class CodexCase(PilotTestCase):
    def setUp(self):
        super().setUp()
        self.install_stub("codex")
        self.write_issues({1: issue(1, "first"),
                           2: issue(2, "second", body="builds on #1"),
                           3: issue(3, "third")})
        self.configure({"engine": "codex"})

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

    def codex_calls(self):
        """The sessions the driver started: `codex app-server` (the usage reading the
        driver takes between sessions) is left out; every_codex_call has it."""
        return [call for call in super().codex_calls() if call[:1] != ["app-server"]]

    def every_codex_call(self):
        return super().codex_calls()

    def prompt_of(self, call):
        self.assertEqual(call[0], "exec")
        return call[-1]

    def logs(self):
        return sorted((self.home / "logs").glob("*/issue-*-attempt-*"))

    def without_codex(self):
        """A PATH with git and the stubs but no `codex`."""
        (self.bindir / "codex").unlink()
        tools = pathlib.Path(self.tmp.name) / "tools-without-codex"
        tools.mkdir(exist_ok=True)
        for name in ("git", "python3", "bash", "env", "dirname", "sed", "grep", "cat",
                     "awk", "date", "tr", "head", "tail", "cut", "uname", "basename",
                     "readlink", "mktemp", "rm", "tee", "md5sum", "md5", "wc", "sleep", "mkdir",
                     "touch", "sort", "uniq", "ln", "cp", "mv", "chmod", "ls", "find",
                     "xargs", "stat", "id", "kill", "nohup", "setsid", "diff", "perl"):
            found = shutil.which(name)
            if found and not (tools / name).exists():
                (tools / name).symlink_to(found)
        self.env["PATH"] = "%s:%s" % (self.bindir, tools)


class EngineChoice(CodexCase):
    def test_the_engine_setting_runs_only_codex(self):
        self.run_driver("--pr", "--no-interview", "1", "3", check=True)
        self.assertEqual(self.claude_calls() + self.copilot_calls() + self.opencode_calls(), [])
        self.assertEqual(len(self.codex_calls()), 3)      # 1, 3 and the pull request

    def test_the_environment_variable_and_the_option_select_it_too(self):
        self.configure({})
        self.run_driver("--no-interview", "1", env={"ISSUE_PILOT_ENGINE": "codex"}, check=True)
        self.assertEqual(len(self.codex_calls()), 1)
        self.start_over("issues-1")
        self.run_driver("--engine", "codex", "--no-interview", "1", check=True)
        self.assertEqual(len(self.codex_calls()), 2)
        self.assertEqual(self.claude_calls() + self.copilot_calls() + self.opencode_calls(), [])

    def test_the_option_beats_the_setting_and_the_environment(self):
        self.configure({"engine": "claude"})
        self.run_driver("--engine", "codex", "--no-interview", "1",
                        env={"ISSUE_PILOT_ENGINE": "claude"}, check=True)
        self.assertEqual(self.claude_calls(), [])
        self.assertEqual(len(self.codex_calls()), 1)

    def test_codex_thread_id_alone_selects_it(self):
        self.configure({})
        self.run_driver("--no-interview", "1", env={"CODEX_THREAD_ID": "abc"}, check=True)
        self.assertEqual(self.claude_calls(), [])
        self.assertEqual(len(self.codex_calls()), 1)

    def test_with_another_clis_marker_the_run_uses_claude_and_says_so(self):
        self.configure({})
        out = self.run_driver("--no-interview", "1",
                              env={"CODEX_THREAD_ID": "abc", "CLAUDECODE": "1"}, check=True)
        self.assertEqual(self.codex_calls(), [])
        self.assertEqual(len(self.claude_calls()), 1)
        self.assertIn("CODEX_THREAD_ID", out.stderr)
        self.assertIn("this run uses claude", out.stderr)

    def test_the_sessions_are_told_which_engine_they_are_on(self):
        self.run_driver("--no-interview", "1", check=True)
        seen = pathlib.Path(str(self.codex_log) + ".engine").read_text().split()
        self.assertEqual(set(seen), {"codex"})      # the session and the reading before it

    def test_resume_and_fix_stay_on_codex(self):
        self.run_driver("--no-interview", "1", env=self.plan("block"))
        self.assertEqual(self.state()["engine"], "codex")
        self.run_driver("--resume", check=True)
        description = pathlib.Path(self.tmp.name) / "fix.txt"
        description.write_text("fix the thing\n")
        self.run_script("issues_state.py", "fix-add", "--description-file",
                        str(description), "--issues", "1")
        self.run_driver("--fix", check=True)
        self.assertEqual(self.claude_calls() + self.copilot_calls() + self.opencode_calls(), [])
        self.assertEqual(len(self.codex_calls()), 3)

    def test_a_pinned_run_stays_on_codex_whatever_the_settings_say(self):
        self.configure({"engine": "claude"})
        self.run_driver("--engine", "codex", "--no-interview", "1", env=self.plan("block"))
        self.run_driver("--resume", check=True)
        self.assertEqual(self.claude_calls(), [])
        self.assertEqual(len(self.codex_calls()), 2)

    def test_an_unknown_engine_is_refused_naming_the_four(self):
        out = self.run_driver("--no-interview", "1", env={"ISSUE_PILOT_ENGINE": "gemini"})
        self.assertEqual(out.returncode, 78)
        for engine in ("claude", "copilot", "opencode", "codex"):
            self.assertIn(engine, out.stderr)
        out = self.run_driver("--engine", "gemini", "1")
        self.assertEqual(out.returncode, 2)
        for engine in ("claude", "copilot", "opencode", "codex"):
            self.assertIn(engine, out.stderr)
        self.assertFalse((self.home / "state").exists())

    def test_help_shows_the_codex_example(self):
        out = self.run_driver("--help", check=True)
        self.assertIn("issues_run.sh --engine codex 165 166", out.stdout)

    def test_the_other_engines_still_run_on_a_machine_that_has_codex(self):
        self.configure({})
        self.run_driver("--no-interview", "1", check=True)
        self.assertEqual(self.codex_calls(), [])
        self.assertEqual(len(self.claude_calls()), 1)


class Binary(CodexCase):
    def test_a_missing_binary_stops_the_run_before_creating_state(self):
        self.without_codex()
        out = self.run_driver("--no-interview", "1")
        self.assertEqual(out.returncode, 78)
        self.assertIn("`codex` is not installed", out.stderr)
        self.assertIn("https://developers.openai.com/codex/cli", out.stderr)
        self.assertFalse((self.home / "state").exists())

    def test_other_engines_do_not_look_for_codex(self):
        self.configure({})
        self.without_codex()
        self.run_driver("--no-interview", "1", check=True)
        self.assertEqual(len(self.claude_calls()), 1)


class CommandLine(CodexCase):
    def test_a_new_session_has_exactly_the_sandbox_flags(self):
        self.run_driver("--no-interview", "1", check=True)
        call = self.codex_calls()[0]
        gitdir = str((self.repo / ".git").resolve())
        self.assertEqual(call[:2], ["exec", "--json"])
        self.assertTrue(value_of(call, "-o").endswith("issue-1-attempt-1.last.txt"))
        self.assertEqual(value_of(call, "-s"), "workspace-write")
        configs = values_of(call, "-c")
        self.assertIn("sandbox_workspace_write.network_access=true", configs)
        self.assertIn('approval_policy="never"', configs)
        added = values_of(call, "--add-dir")
        self.assertEqual(added, [str(self.home), gitdir])
        self.assertNotIn("resume", call)

    def test_no_flag_that_bypasses_the_sandbox_or_the_hook_trust(self):
        self.run_driver("--pr", "--no-interview", "1", "2",
                        env=self.plan("touch", "done", "done"), check=True)
        self.assertGreaterEqual(len(self.codex_calls()), 4)
        for call in self.codex_calls():
            for flag in DANGEROUS + FOREIGN_FLAGS:
                self.assertNotIn(flag, call[:-1])

    def test_no_model_or_effort_flag_when_nothing_is_set(self):
        self.run_driver("--no-interview", "1", check=True)
        call = self.codex_calls()[0]
        self.assertNotIn("-m", call)
        self.assertNotIn("--effort", call)

    def test_model_and_effort_are_passed_when_set(self):
        self.configure({"engine": "codex", "codex_model": "gpt-x", "codex_effort": "low"})
        self.run_driver("--no-interview", "1", "2", env=self.plan("touch", "done", "done"),
                        check=True)
        for call in self.codex_calls():
            self.assertEqual(value_of(call, "-m"), "gpt-x")
            self.assertEqual(value_of(call, "--effort"), "low")
        state = self.state()
        self.assertEqual((state["model"], state["effort"]), ("gpt-x", "low"))

    def test_the_state_says_default_when_nothing_is_set(self):
        self.run_driver("--no-interview", "1", check=True)
        state = self.state()
        self.assertEqual((state["model"], state["effort"]), ("default", "default"))

    def test_the_environment_sets_model_and_effort(self):
        self.run_driver("--no-interview", "1",
                        env={"ISSUE_PILOT_CODEX_MODEL": "gpt-env",
                             "ISSUE_PILOT_CODEX_EFFORT": "max"}, check=True)
        call = self.codex_calls()[0]
        self.assertEqual(value_of(call, "-m"), "gpt-env")
        self.assertEqual(value_of(call, "--effort"), "max")

    def test_the_claude_model_settings_are_not_read(self):
        self.configure({"engine": "codex", "model": "opus", "effort": "max"})
        self.run_driver("--no-interview", "1", check=True)
        call = self.codex_calls()[0]
        self.assertNotIn("opus", call[:-1])
        self.assertNotIn("-m", call)

    def test_stdin_is_closed(self):
        # A stub that fails when it can read anything from stdin would be a second
        # stub; the driver's line is what is pinned.
        text = (SCRIPTS / "engines" / "codex.sh").read_text()
        self.assertEqual(text.count("</dev/null 2>&1"), 2)

    def test_the_prompt_is_the_last_argument(self):
        self.run_driver("--no-interview", "1", check=True)
        self.assertTrue(self.prompt_of(self.codex_calls()[0]).startswith("issue-pilot item: 1\n"))

    def test_the_pull_request_session_is_a_new_one_with_the_same_flags(self):
        self.run_driver("--pr", "--no-interview", "1", check=True)
        issue_call, pr_call = self.codex_calls()
        # the same flags, except for the -o file, which is the log's own
        self.assertEqual(pr_call[:2] + pr_call[4:-1], issue_call[:2] + issue_call[4:-1])
        self.assertTrue(value_of(pr_call, "-o").endswith("pull-request.last.txt"))
        self.assertNotIn("resume", pr_call)
        self.assertIn("pull_request", self.state())

    def test_the_log_is_readable_text_and_the_raw_events_are_kept(self):
        self.run_driver("--no-interview", "1", check=True)
        names = [p.name for p in self.logs()]
        self.assertEqual(names, ["issue-1-attempt-1.codex.jsonl", "issue-1-attempt-1.last.txt",
                                 "issue-1-attempt-1.log"])
        directory = self.logs()[0].parent
        log = (directory / "issue-1-attempt-1.log").read_text()
        raw = (directory / "issue-1-attempt-1.codex.jsonl").read_text()
        self.assertIn("$ git commit", log)
        self.assertIn("(exit 0)", log)
        self.assertIn("stub finished 1 (done)", log)
        self.assertIn("--- codex exited with status 0", log)
        self.assertNotIn('"type"', log)
        self.assertIn('"type": "thread.started"', raw)
        self.assertIn('"type": "turn.completed"', raw)


class Sessions(CodexCase):
    def test_the_stored_session_is_the_thread_id_codex_reported(self):
        self.run_driver("--no-interview", "1", check=True)
        stored = self.state()["session"]
        self.assertRegex(stored, THREAD)
        raw = next(p for p in self.logs() if p.name.endswith(".codex.jsonl")).read_text()
        first = json.loads([l for l in raw.splitlines() if l.startswith("{")][0])
        self.assertEqual(stored, first["thread_id"])

    def test_the_exit_line_names_the_thread_id_and_not_the_id_the_driver_made_up(self):
        out = self.run_driver("--no-interview", "1", check=True)
        stored = self.state()["session"]
        self.assertIn("--- codex exited with status 0 (session %s)" % stored, out.stdout)

    def test_a_retry_resumes_that_thread_with_the_overrides_and_no_sandbox_flags(self):
        self.run_driver("--no-interview", "1", env=self.plan("touch", "done"), check=True)
        first, retry = self.codex_calls()
        thread = self.state()["session"]
        self.assertEqual(retry[:3], ["exec", "resume", thread])
        self.assertIn("--json", retry)
        gitdir = str((self.repo / ".git").resolve())
        configs = values_of(retry, "-c")
        self.assertIn('sandbox_mode="workspace-write"', configs)
        self.assertIn("sandbox_workspace_write.network_access=true", configs)
        self.assertIn('approval_policy="never"', configs)
        self.assertIn('sandbox_workspace_write.writable_roots=["%s","%s"]' % (self.home, gitdir),
                      configs)
        for flag in ("-s", "--sandbox", "--add-dir", "-C") + DANGEROUS:
            self.assertNotIn(flag, retry[:-1])
        # the id of the first conversation is what was resumed
        raw = next(p for p in self.logs() if p.name == "issue-1-attempt-1.codex.jsonl")
        self.assertIn(retry[2], raw.read_text())
        self.assertIn("resume", retry)
        self.assertNotIn("resume", first)

    def test_resume_gets_the_model_and_effort_too(self):
        self.configure({"engine": "codex", "codex_model": "gpt-x", "codex_effort": "high"})
        self.run_driver("--no-interview", "1", env=self.plan("touch", "done"), check=True)
        retry = self.codex_calls()[1]
        self.assertEqual(value_of(retry, "-m"), "gpt-x")
        self.assertEqual(value_of(retry, "--effort"), "high")

    def test_a_dependent_issue_resumes_the_conversation_of_the_previous_one(self):
        self.run_driver("--no-interview", "1", "2", check=True)
        first, dependent = self.codex_calls()
        self.assertNotIn("resume", first)
        self.assertEqual(dependent[1], "resume")
        self.assertRegex(dependent[2], THREAD)
        self.assertTrue(self.prompt_of(dependent[:1] + dependent[3:])
                        .startswith("issue-pilot item: 2\n"))

    def test_an_independent_issue_starts_a_new_conversation(self):
        self.run_driver("--no-interview", "1", "3", check=True)
        first, second = self.codex_calls()
        self.assertNotIn("resume", second)
        self.assertRegex(self.state()["session"], THREAD)

    def test_without_a_thread_id_the_next_attempt_starts_a_new_session(self):
        self.run_driver("--no-interview", "1", env={**self.plan("touch", "done"),
                                                    "FAKE_CODEX_NO_THREAD": "1"}, check=True)
        first, second = self.codex_calls()
        self.assertNotIn("resume", first)
        self.assertNotIn("resume", second)
        self.assertEqual(second[0], "exec")

    def test_an_unknown_thread_starts_a_new_session_the_attempt_after(self):
        # Attempt 1 touches; attempt 2 resumes a thread that does not exist (it
        # does nothing, so it takes no step of the stub's plan, and the stored id
        # is cleared because the session said so); attempt 3 starts afresh.
        self.run_driver("--no-interview", "1", env={**self.plan("touch", "done"),
                                                    "FAKE_CODEX_UNKNOWN_THREAD": "1"})
        calls = self.codex_calls()
        self.assertGreaterEqual(len(calls), 3)
        self.assertEqual(calls[1][1], "resume")
        self.assertNotIn("resume", calls[2])
        self.assertEqual(self.state()["status"]["1"], "done")

    def test_clearing_the_stored_session_is_what_the_driver_relies_on(self):
        self.run_driver("--no-interview", "1", check=True)
        self.assertRegex(self.state()["session"], THREAD)
        self.run_script("issues_state.py", "session", "--clear")
        self.assertIsNone(self.state()["session"])


class RefusedByCodex(CodexCase):
    MODEL = "The 'nope' model is not supported when using Codex with a ChatGPT account."
    EFFORT = ("Invalid value: 'ultra'. [reasoning.effort] Invalid value: 'ultra'. "
              "Supported values are: 'none', 'minimal', 'low', 'medium', 'high', 'xhigh', and 'max'.")

    def refuse(self, text):
        out = self.run_driver("--no-interview", "1", "3", env={"FAKE_CODEX_REFUSE": text})
        self.assertEqual(out.returncode, 78, out.stdout + out.stderr)
        state = self.state()
        self.assertEqual(state["status"]["1"], "pending")
        self.assertIsNone(state.get("blocked"))
        self.assertEqual(state["attempts"].get("1", 0), 0)
        self.assertEqual(len(self.codex_calls()), 1)       # no second session
        return out.stderr

    def test_a_refused_model_names_the_setting_and_the_variable(self):
        stderr = self.refuse(self.MODEL)
        self.assertIn(self.MODEL, stderr)
        self.assertIn("codex_model", stderr)
        self.assertIn("ISSUE_PILOT_CODEX_MODEL", stderr)
        self.assertIn("python3 scripts/pilot_config.py codex-models", stderr)

    def test_a_refused_effort_names_the_setting_and_the_variable(self):
        stderr = self.refuse(self.EFFORT)
        self.assertIn("codex_effort", stderr)
        self.assertIn("ISSUE_PILOT_CODEX_EFFORT", stderr)

    def test_resume_continues_once_the_setting_is_fixed(self):
        self.run_driver("--no-interview", "1", env={"FAKE_CODEX_REFUSE": self.MODEL})
        self.run_driver("--resume", env={"ISSUE_PILOT_CODEX_MODEL": "gpt-6.2-sol"}, check=True)
        self.assertEqual(self.state()["status"]["1"], "done")
        self.assertEqual(value_of(self.codex_calls()[-1], "-m"), "gpt-6.2-sol")
        # the refused session never gave a conversation: this one is a new session
        self.assertNotIn("resume", self.codex_calls()[-1][:2])

    def test_any_other_failure_is_not_taken_for_a_refusal(self):
        out = self.run_driver("--no-interview", "1",
                              env={"FAKE_CODEX_REFUSE": "something else went wrong"})
        self.assertNotEqual(out.returncode, 78)
        self.assertNotIn("codex_model", out.stderr)
        self.assertGreaterEqual(self.state()["attempts"].get("1", 0), 1)


class Prompts(CodexCase):
    FORBIDDEN = ("claude -p", "copilot -p", "TaskOutput", "run_in_background", "read_bash",
                 "`question`", "opencode run")

    def test_every_session_gets_the_rules_in_codexs_terms(self):
        self.run_driver("--pr", "--no-interview", "1", env=self.plan("touch", "done"), check=True)
        calls = self.codex_calls()
        self.assertEqual(len(calls), 3)          # attempt, retry, pull request
        for call in calls:
            prompt = self.prompt_of(call)
            with self.subTest(prompt=prompt[:40]):
                self.assertIn("codex exec", prompt)
                self.assertRegex(prompt, r"(?i)never end your turn")
                self.assertRegex(" ".join(prompt.split()), r"(?i)nobody will answer")
                for text in self.FORBIDDEN:
                    self.assertNotIn(text, prompt)

    def test_the_first_attempt_is_one_md_with_the_rules_section_replaced(self):
        self.run_driver("--no-interview", "3", check=True)
        prompt = self.prompt_of(self.codex_calls()[0])
        self.assertTrue(prompt.startswith("issue-pilot item: 3\n"))
        self.assertNotIn("{{", prompt)
        self.assertIn(str(ROOT), prompt)
        self.assertEqual(prompt.count("## First of all: how NOT to kill the run"), 1)
        self.assertIn("You are running inside `codex exec`", prompt)
        original = (SCRIPTS / "prompts" / "one.md").read_text()
        tail = original[original.index("## What to do"):]
        self.assertIn(tail.replace("{{ITEM}}", "3").replace("{{ROOT}}", str(ROOT)).strip(), prompt)

    def test_the_rules_file_starts_with_the_heading_the_builder_needs(self):
        text = (SCRIPTS / "prompts" / "one-codex-rules.md").read_text()
        self.assertTrue(text.startswith("## First of all: how NOT to kill the run\n"))

    def test_the_retry_prompt_names_the_issue_and_carries_the_rules(self):
        self.run_driver("--no-interview", "1", env=self.plan("touch", "done"), check=True)
        retry = self.prompt_of(self.codex_calls()[1])
        self.assertIn("issue #1", retry)
        self.assertIn("polling that same command", " ".join(retry.split()))
        self.assertIn("done 1 --commit", retry)

    def test_the_pull_request_session_gets_the_body_of_the_command(self):
        self.run_driver("--pr", "--no-interview", "1", check=True)
        prompt = self.prompt_of(self.codex_calls()[-1])
        self.assertNotIn("description:", prompt)
        self.assertNotIn("allowed-tools", prompt)
        self.assertNotIn("${CLAUDE_PLUGIN_ROOT}", prompt)
        self.assertNotEqual(prompt.strip(), "/issue-pilot:pr")
        self.assertIn('python3 "%s/scripts/issues_state.py" status' % ROOT, prompt)
        body = (ROOT / "commands" / "pr.md").read_text().split("---\n", 2)[2]
        self.assertIn(body.split("\n")[1].strip(), prompt)

    def test_a_one_md_without_the_headings_stops_the_run_before_anything_starts(self):
        copy = pathlib.Path(self.tmp.name) / "scripts-copy"
        shutil.copytree(ROOT, copy, ignore=shutil.ignore_patterns(".git", "quarto", "__pycache__",
                                                                  "node_modules", "tests"))
        one = copy / "scripts" / "prompts" / "one.md"
        one.write_text(one.read_text().replace("## What to do", "## Something else"))
        out = subprocess.run(["bash", str(copy / "scripts" / "issues_run.sh"), "--no-interview", "1"],
                             cwd=self.repo, capture_output=True, text=True, env=self.env)
        self.assertEqual(out.returncode, 78)
        self.assertIn("this engine builds its prompt", out.stderr)
        self.assertEqual(self.codex_calls(), [])

    def test_the_interview_runs_codex_with_plain_text_questions(self):
        # The interview is interactive; the stub only logs the command line.
        script = pathlib.Path(self.tmp.name) / "interview.sh"
        script.write_text(
            'set -euo pipefail\nSCRIPTS="%s"; ROOT="%s"; STATE="$SCRIPTS/issues_state.py"\n'
            'PILOT_HOME="%s"; CONFIG="$SCRIPTS/pilot_config.py"\n'
            'cfg() { python3 "$CONFIG" get "$1" 2>/dev/null || true; }\n'
            'source "$SCRIPTS/engines/codex.sh"\nengine_settings\n'
            'engine_session_interactive "ask with AskUserQuestion now"\n' % (SCRIPTS, ROOT, self.home))
        self.configure({"engine": "codex", "codex_model": "gpt-x", "codex_effort": "high"})
        subprocess.run(["bash", str(script)], cwd=self.repo, env=self.env, check=True,
                       capture_output=True, text=True)
        call = self.codex_calls()[0]
        self.assertEqual(call[:2], ["-m", "gpt-x"])
        self.assertNotIn("--effort", call)
        self.assertEqual(value_of(call, "-s"), "workspace-write")
        self.assertEqual(value_of(call, "--add-dir"), str(self.home))
        self.assertIn("a plain-text message with every question numbered", call[-1])
        self.assertNotIn("AskUserQuestion", call[-1])
        self.assertNotIn("exec", call[:1])


def rate_limits(five=(5, 3600), seven=(5, 200000)):
    """A `result` of account/rateLimits/read as a dict; a window of None is null."""
    def window(spec, minutes):
        return None if spec is None else {"usedPercent": spec[0], "windowDurationMins": minutes,
                                          "resetsAt": int(time.time()) + spec[1]}
    return {"rateLimits": {"primary": window(five, 300), "secondary": window(seven, 10080)}}


LIMIT_MESSAGE = "You've hit your usage limit. Try again at 3:00 PM."


class Usage(CodexCase):
    def codex_halt(self):
        return self.home / "usage-guard-codex.halt"

    def test_a_halt_of_another_engine_does_not_stop_a_codex_run(self):
        self.home.mkdir(parents=True, exist_ok=True)
        (self.home / "usage-guard.halt").write_text("a Claude window is at 95%\n")
        self.run_driver("--no-interview", "1", "3", check=True)
        self.assertEqual(len(self.codex_calls()), 2)

    def test_the_same_halt_stops_a_claude_run(self):
        self.configure({})
        self.home.mkdir(parents=True, exist_ok=True)
        (self.home / "usage-guard.halt").write_text("a Claude window is at 95%\n")
        out = self.run_driver("--no-interview", "1")
        self.assertEqual(out.returncode, 1)
        self.assertEqual(self.claude_calls(), [])

    def test_a_codex_halt_never_stops_a_run_on_another_engine_nor_takes_the_codex_reading(self):
        self.home.mkdir(parents=True, exist_ok=True)
        self.codex_halt().write_text("codex 7d window at 95% (threshold 90%)\n")
        self.install_stub("copilot")
        self.install_stub("opencode")
        for engine, calls in (("claude", self.claude_calls), ("copilot", self.copilot_calls),
                              ("opencode", self.opencode_calls)):
            with self.subTest(engine=engine):
                self.start_over("issues-1")
                self.codex_halt().write_text("codex 7d window at 95% (threshold 90%)\n")
                self.run_driver("--engine", engine, "--no-interview", "1",
                                env={"FAKE_CODEX_RATE_LIMITS": json.dumps(rate_limits(seven=(99, 300000)))},
                                check=True)
                self.assertEqual(len(calls()), 1)
        self.assertEqual(self.every_codex_call(), [])      # not even the reading was asked for

    def test_a_quiet_reading_changes_nothing(self):
        out = self.run_driver("--no-interview", "1", "3",
                              env={"FAKE_CODEX_RATE_LIMITS": json.dumps(rate_limits())}, check=True)
        self.assertNotIn("waiting", out.stdout)
        self.assertEqual(len(self.codex_calls()), 2)
        self.assertFalse(self.codex_halt().exists())

    def test_no_reading_changes_nothing_either(self):
        # No FAKE_CODEX_RATE_LIMITS: the stub answers the request with an error.
        out = self.run_driver("--no-interview", "1", check=True)
        self.assertNotIn("waiting", out.stdout)

    def test_a_short_window_over_the_threshold_is_waited_out_before_the_next_session(self):
        out = self.run_driver("--no-interview", "1", "3", check=True, env={
            "FAKE_CODEX_RATE_LIMITS": json.dumps(rate_limits(five=(80, 2))),
            "USAGE_GUARD_MAX_WAIT": "3"})
        self.assertEqual(len(self.codex_calls()), 2)
        self.assertEqual(len(re.findall(r"=== codex 5h window at 80%: waiting 3s before the next session ===",
                                        out.stdout)), 2)           # before each of the two issues
        self.assertFalse(self.codex_halt().exists())

    def test_a_long_window_over_its_threshold_stops_the_run_cleanly_with_the_resume_hint(self):
        env = {"FAKE_CODEX_RATE_LIMITS": json.dumps(rate_limits(seven=(95, 300000)))}
        out = self.run_driver("--no-interview", "1", "3", env=env)
        self.assertEqual(out.returncode, 1)
        self.assertIn("the usage guard halted this run -- codex 7d window at 95% (threshold 90%)", out.stderr)
        self.assertIn("--resume", out.stderr)
        self.assertIn("usage-guard.sh --clear", out.stderr)
        self.assertEqual(self.codex_calls(), [])
        self.assertEqual(self.codex_halt().read_text().strip(), "codex 7d window at 95% (threshold 90%)")
        self.assertFalse((self.home / "usage-guard.halt").exists())
        # still on record, --resume stops at once...
        again = self.run_driver("--resume", env={"FAKE_CODEX_RATE_LIMITS": json.dumps(rate_limits())})
        self.assertEqual(again.returncode, 1)
        # ...and continues once the halt is cleared and the window is quiet
        cleared = subprocess.run(["bash", str(ROOT / "hooks" / "usage-guard.sh"), "--clear"],
                                 capture_output=True, text=True, env=self.env)
        self.assertEqual(cleared.returncode, 0)
        self.run_driver("--resume", env={"FAKE_CODEX_RATE_LIMITS": json.dumps(rate_limits())},
                        check=True)
        self.assertEqual(self.state()["status"], {"1": "done", "3": "done"})

    def test_a_halt_found_after_the_first_issue_stops_before_the_second(self):
        sequence = [rate_limits(), rate_limits(seven=(95, 300000))]   # before issue 1, before issue 3
        out = self.run_driver("--no-interview", "1", "3", env={
            "FAKE_CODEX_RATE_LIMITS_SEQ": json.dumps(sequence)})
        self.assertEqual(out.returncode, 1)
        self.assertEqual(self.state()["status"], {"1": "done", "3": "pending"})
        self.assertIn("codex 7d window at 95%", self.codex_halt().read_text())

    def limited(self, *says, readings=None, extra=None, plan=("done",)):
        env = {"FAKE_CODEX_SAY": json.dumps(list(says)), "ISSUE_PILOT_RATE_LIMIT_BUFFER": "0",
               "USAGE_GUARD_MAX_WAIT": "10", "ISSUE_PILOT_RATE_LIMIT_WAIT": "0",
               **self.plan(*plan), **(extra or {})}
        if readings is not None:
            env["FAKE_CODEX_RATE_LIMITS_SEQ"] = json.dumps(readings)
        return self.run_driver("--no-interview", "1", env=env)

    def test_the_usage_limit_message_waits_for_the_reset_and_resumes_the_same_conversation(self):
        out = self.limited(LIMIT_MESSAGE, None,
                           readings=[rate_limits(), rate_limits(five=(100, 3))])
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        first, second = self.codex_calls()
        self.assertNotIn("resume", first)
        self.assertEqual(second[1], "resume")
        self.assertEqual(second[2], self.state()["session"])
        self.assertRegex(out.stdout, r"=== codex usage limit on issue #1: .*waiting \d+s for the window to reset")
        self.assertEqual(self.state()["attempts"]["1"], 1)           # the limited one was taken back
        self.assertEqual(self.state()["status"]["1"], "done")
        self.assertFalse(self.codex_halt().exists())

    def test_the_wait_is_until_the_reset_plus_the_buffer(self):
        out = self.limited(LIMIT_MESSAGE, None, extra={"ISSUE_PILOT_RATE_LIMIT_BUFFER": "2"},
                           readings=[rate_limits(), rate_limits(five=(100, 3))])
        waited = int(re.search(r"waiting (\d+)s for the window", out.stdout).group(1))
        # The window resets 3 s after the test built it, less what the clock moved
        # since, and the buffer is 2: never less than the buffer, never more than 5.
        self.assertTrue(2 <= waited <= 5, waited)

    def test_a_window_the_guard_would_wait_on_is_waited_out_too(self):
        out = self.limited(LIMIT_MESSAGE, None,
                           readings=[rate_limits(), rate_limits(five=(75, 2))])
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(len(self.codex_calls()), 2)

    def test_a_limit_that_resets_beyond_the_longest_wait_halts(self):
        out = self.limited(LIMIT_MESSAGE, readings=[rate_limits(), rate_limits(seven=(100, 300000))])
        self.assertEqual(out.returncode, 1)
        self.assertIn("codex usage limit reached on issue #1: ", self.codex_halt().read_text())
        self.assertIn("You've hit your usage limit", self.codex_halt().read_text())
        state = self.state()
        self.assertEqual(state["status"]["1"], "pending")
        self.assertIsNone(state.get("blocked"))
        self.assertEqual(state["attempts"].get("1", 0), 0)
        self.assertEqual(len(self.codex_calls()), 1)
        self.assertIn("--resume", out.stderr)

    def test_a_limit_message_with_windows_below_every_threshold_halts(self):
        out = self.limited(LIMIT_MESSAGE, readings=[rate_limits(), rate_limits()])
        self.assertEqual(out.returncode, 1)
        self.assertTrue(self.codex_halt().exists())

    def test_with_no_reading_it_waits_a_fixed_time_and_resumes(self):
        out = self.limited(LIMIT_MESSAGE, None)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("no reading of the windows, waiting 0s", out.stdout)
        self.assertIn("(wait 1/4, not an attempt)", out.stdout)
        calls = self.codex_calls()
        self.assertEqual(calls[1][1], "resume")
        self.assertEqual(self.state()["attempts"]["1"], 1)

    def test_with_no_reading_it_gives_up_after_the_retries_for_the_same_issue(self):
        out = self.limited(LIMIT_MESSAGE, LIMIT_MESSAGE, LIMIT_MESSAGE, extra={
            "ISSUE_PILOT_RATE_LIMIT_RETRIES": "2"})
        self.assertEqual(out.returncode, 1)
        self.assertEqual(len(self.codex_calls()), 3)
        self.assertIn("after 2 waits of 0s", self.codex_halt().read_text())
        self.assertEqual(self.state()["attempts"].get("1", 0), 0)

    def test_a_claude_run_does_not_react_to_the_message(self):
        self.configure({})
        self.install_stub("claude")
        out = self.run_driver("--no-interview", "1", env={"FAKE_CLAUDE_PLAN": json.dumps(["done"])},
                              check=True)
        self.assertNotIn("codex", out.stdout)

    def test_the_guard_reads_the_codex_windows_for_a_codex_run(self):
        out = subprocess.run([str(ROOT / "hooks" / "usage-guard.sh"), "--check"],
                             capture_output=True, text=True,
                             env={**self.env, "ISSUE_PILOT_ENGINE": "codex",
                                  "FAKE_CODEX_RATE_LIMITS": json.dumps(rate_limits(five=(12, 3600)))})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout)["source"], "codex_rate_limits")


class HostDetection(unittest.TestCase):
    """pilot_host.shell_host learns `codex` (marker CODEX_THREAD_ID); hook_host does not."""

    def test_codex_alone_is_codex(self):
        for env in ({"CODEX_THREAD_ID": "019b-uuid"},
                    {"CODEX_THREAD_ID": "x", "CODEX_SESSION_ID": "y", "CODEX_CI": "1",
                     "CODEX_SANDBOX": "seatbelt"},
                    {"CODEX_THREAD_ID": "x", "CLAUDECODE": "", "OPENCODE": "0",
                     "COPILOT_CLI": "0"}):
            with self.subTest(env=env):
                self.assertEqual(pilot_host.shell_host(env), "codex")

    def test_an_empty_or_blank_marker_is_nothing(self):
        for env, expected in (({"CODEX_THREAD_ID": ""}, "none"), ({"CODEX_THREAD_ID": "  "}, "none"),
                              ({"CODEX_SESSION_ID": "y"}, "none"), ({"CODEX_CI": "1"}, "none"),
                              ({"CODEX_THREAD_ID": "", "CLAUDECODE": "1"}, "claude")):
            with self.subTest(env=env):
                self.assertEqual(pilot_host.shell_host(env), expected)

    def test_with_another_clis_marker_it_is_ambiguous(self):
        for other in ({"CLAUDECODE": "1"}, {"COPILOT_CLI": "1"}, {"OPENCODE": "1"},
                      {"CLAUDECODE": "1", "OPENCODE": "1"}):
            with self.subTest(other=other):
                self.assertEqual(pilot_host.shell_host({"CODEX_THREAD_ID": "x", **other}),
                                 "ambiguous")

    def test_the_other_answers_are_what_they_were(self):
        for env, expected in (({}, "none"), ({"CLAUDECODE": "1"}, "claude"),
                              ({"COPILOT_CLI": "1"}, "copilot"), ({"OPENCODE": "1"}, "opencode"),
                              ({"OPENCODE": "1", "CLAUDECODE": "1"}, "ambiguous")):
            with self.subTest(env=env):
                self.assertEqual(pilot_host.shell_host(env), expected)

    def test_a_hook_never_answers_codex(self):
        for env, expected in (({"CODEX_THREAD_ID": "x"}, "claude"),
                              ({"CODEX_THREAD_ID": "x", "COPILOT_HOOK_DEPTH": "1"}, "copilot")):
            with self.subTest(env=env):
                self.assertEqual(pilot_host.hook_host(env), expected)

    def test_the_command_line_says_it_too(self):
        env = {k: v for k, v in __import__("os").environ.items()
               if k not in ("COPILOT_CLI", "CLAUDECODE", "OPENCODE", "CODEX_THREAD_ID")}
        out = subprocess.run([sys.executable, str(SCRIPTS / "pilot_host.py"), "shell"],
                             capture_output=True, text=True, env={**env, "CODEX_THREAD_ID": "x"})
        self.assertEqual(out.stdout.strip(), "codex")


class CodexEvents(unittest.TestCase):
    """scripts/engines/codex_events.py on a fixed input."""

    INPUT = "\n".join([
        "Reading additional input from stdin. Close stdin to start the turn.",
        json.dumps({"type": "thread.started", "thread_id": "t-1"}),
        json.dumps({"type": "turn.started"}),
        json.dumps({"type": "item.started", "item": {"type": "command_execution",
                                                       "command": "ls", "status": "in_progress"}}),
        json.dumps({"type": "item.completed", "item": {"type": "command_execution",
                                                         "command": "ls -la",
                                                         "aggregated_output": "a\nb\n",
                                                         "exit_code": 0, "status": "completed"}}),
        json.dumps({"type": "item.completed", "item": {"type": "command_execution",
                                                         "command": "false",
                                                         "aggregated_output": "",
                                                         "exit_code": 1, "status": "failed"}}),
        json.dumps({"type": "item.completed", "item": {"type": "tool_call", "tool": "exec"}}),
        json.dumps({"type": "item.completed", "item": {"type": "agent_message",
                                                         "text": "All done.", "phase": "final_answer"}}),
        json.dumps({"type": "item.completed", "item": {"type": "error", "message": "careful",
                                                         "severity": "warning"}}),
        json.dumps({"type": "error", "message": "it broke"}),
        json.dumps({"type": "turn.failed", "error": {"message": "it broke"}}),
        "{this is not json",
        "[1, 2]",
        json.dumps({"type": "item.completed", "item": "strange"}),
        json.dumps({"type": "turn.completed", "usage": {"input_tokens": 1}}),
        ""])

    def run_events(self, text):
        out = subprocess.run([sys.executable, str(SCRIPTS / "engines" / "codex_events.py")],
                             input=text, capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout.splitlines()

    def test_messages_commands_errors_and_plain_lines(self):
        self.assertEqual(self.run_events(self.INPUT), [
            "Reading additional input from stdin. Close stdin to start the turn.",
            "$ ls -la", "a", "b", "(exit 0)",
            "$ false", "(exit 1)",
            "All done.",
            "error: careful",
            "error: it broke",
            "turn failed: it broke",
            "{this is not json",
            "[1, 2]",
        ])

    def test_nothing_for_the_events_it_does_not_show(self):
        quiet = "\n".join(json.dumps(e) for e in (
            {"type": "thread.started", "thread_id": "t"}, {"type": "turn.started"},
            {"type": "turn.completed", "usage": {}}, {"type": "something.new"},
            {"no": "type"}))
        self.assertEqual(self.run_events(quiet), [])

    def test_it_never_raises_on_a_strange_line(self):
        for line in ('{"type": "item.completed"}', '{"type": "item.completed", "item": null}',
                     '{"type": "turn.failed"}', '{"type": "turn.failed", "error": 5}',
                     '{"type": "error"}', '"just a string"', "null", "\x00\x01",
                     '{"type": "item.completed", "item": {"type": "command_execution"}}'):
            with self.subTest(line=line):
                self.run_events(line + "\n")


if __name__ == "__main__":
    unittest.main()
