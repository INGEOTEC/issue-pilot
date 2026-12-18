"""The Claude contract: what a Claude Code user gets from this plugin today.

Every test here describes something a Claude Code user observes -- the command
lines the driver builds, the prompts it passes, what the hooks print and return,
what the commands and the installer ship -- asserted as exactly as is practical.
Together they are the list of guarantees that adding support for another host
(GitHub Copilot CLI) must leave alone.

THE RULE: these tests are changed only when Claude Code's own behaviour is
deliberately changed, never to make room for another host.  If a change for
another host turns one of them red, the change is wrong, not the test.  Where an
older test file already asserts a guarantee, it stays there; this file adds what
was missing and reads on its own.

Nothing here calls a real `claude` or `copilot`: the driver runs against the
stubs in tests/stubs, and the hooks against a stub `curl`.
"""
import json
import os
import pathlib
import pty
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

from support import HOST_MARKERS, ROOT, SCRIPTS, PilotTestCase, issue

sys.path.insert(0, str(SCRIPTS))
import pilot_host  # noqa: E402

HOOKS = ROOT / "hooks"
COMMANDS = ROOT / "commands"
INSTALL = ROOT / "install.sh"

# What a Claude session started from a shell that Copilot opened inherits.
NESTED = {"COPILOT_CLI": "1", "CLAUDECODE": "1"}
ENVIRONMENTS = (("clean environment", {}), ("nested in a Copilot shell", NESTED))

# A copy of today's text, on purpose: these are the instructions that keep an
# unattended Claude run alive, so any edit to them is a visible, deliberate diff
# in this file.
AUTONOMY_RULES = """\
You are in an autonomous, non-interactive run (`claude -p`). Nobody is watching,
nobody will answer a question, and nobody will restart this if it dies.

HARD RULE: if you end your turn, the process ends. The session dies and EVERY
process you started in the background is killed at that instant. So NEVER end
your turn in order to "wait" for something. In particular, do not finish a turn
saying "I'll wait for the notification", "waiting for it to finish" or "I'll
pick this up when it completes": that is not a pause, it is the end of the run.

To wait for a long command, in order of preference:
  1. Run it in the foreground with the Bash tool's `timeout` (up to 600000 ms).
  2. If you already started it with run_in_background, wait on it with
     TaskOutput(task_id, block=true, timeout=600000), calling it again as many
     times as it takes until the command finishes.
  3. If it runs longer than that, make it resumable (write to a log and a
     sentinel file with `nohup`) and keep making tool calls while you check the
     sentinel; do not stop making tool calls.
Foreground `sleep` is blocked by the harness: do not try to work around it, use
the options above.

Commit as soon as the tests for the issue are green, BEFORE any optional
polish, so that an unexpected death does not take finished work with it."""

RETRY_PROMPT = """\
The previous session on {label} ended WITHOUT marking it done and without
declaring it blocked, so it died mid-task. The usual cause is ending the turn to
wait for a background process: under `claude -p` that ends the session and
kills that process.

Pick {label} up where it was left. Before anything else find out what is
already done (`git status`, `git log --oneline`, the artifacts the issue
produces) instead of redoing it. If a long process died half-way, start it again
and WAIT for it without ending your turn (foreground Bash with a timeout, or
TaskOutput with block=true).

Finish the work: tests green, commit, comment on the issue, and
`python3 "{state}" done {issue} --commit "$(git rev-parse HEAD)"`.
If there really is a blocker you cannot resolve, mark it with
`python3 "{state}" block {issue} --reason '...'`
instead of just ending your turn."""

NO_CREDENTIALS = """\
error: no credentials for the `claude` subprocesses this driver launches.

  Found no CLAUDE_CODE_OAUTH_TOKEN, no ANTHROPIC_API_KEY, no
  ~/.claude/.credentials.json and, on macOS, no `Claude Code-credentials` item
  in the Keychain.  Being logged in inside a Claude Code session is not enough:
  that token is not exported to subprocesses.

  Fix it with one of:
    claude login
    claude setup-token
    export CLAUDE_CODE_OAUTH_TOKEN=...      (or put it in ~/.bashrc)
"""

UUID = re.compile(r"\A[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")


def options(argv):
    """{flag: value} of a `claude` command line; every option takes one value.

    Order is not part of the contract, but the number of arguments is: a stray
    argument would leave an odd count or a non-flag in a flag's place.
    """
    if len(argv) % 2:
        raise AssertionError("odd number of arguments: %r" % (argv,))
    found = {}
    for flag, value in zip(argv[0::2], argv[1::2]):
        if not flag.startswith("-") or flag in found:
            raise AssertionError("unexpected argument %r in %r" % (flag, argv))
        found[flag] = value
    return found


def frontmatter(path):
    """{key: value} of a command file's frontmatter, YAML quotes removed.

    Quoting a value is not something a Claude Code user sees, so it is not part
    of the contract; the value is.
    """
    lines = path.read_text().split("\n")
    assert lines[0] == "---", path
    values = {}
    for line in lines[1:]:
        if line == "---":
            return values
        key, _, value = line.partition(":")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    raise AssertionError("frontmatter of %s is never closed" % path)


class DriverContract(PilotTestCase):
    """The `claude` command lines and the prompts the driver builds."""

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

    def assert_session_call(self, argv, *, flag, model="sonnet", effort="high"):
        """The per-issue call, whatever the prompt and the conversation id."""
        found = options(argv)
        self.assertEqual(set(found), {"-p", "--model", "--effort", "--permission-mode",
                                      "--allowedTools", flag, "--append-system-prompt"})
        self.assertEqual(found["--model"], model)
        self.assertEqual(found["--effort"], effort)
        self.assertEqual(found["--permission-mode"], "acceptEdits")
        self.assertEqual(found["--allowedTools"], "Bash Read Edit Write Glob Grep")
        self.assertEqual(found["--append-system-prompt"], AUTONOMY_RULES)
        self.assertRegex(found[flag], UUID)
        return found

    # ------------------------------------------------------ command lines

    def test_a_first_attempt_is_a_print_call_on_a_new_conversation(self):
        self.run_driver("--no-interview", "1", check=True)
        (call,) = self.claude_calls()
        self.assertEqual(call[0], "-p")
        found = self.assert_session_call(call, flag="--session-id")
        self.assertTrue(found["-p"].startswith("issue-pilot item: 1\n"))
        self.assertEqual(found["--session-id"], self.state()["session"])

    def test_a_retry_resumes_the_conversation_by_id_with_the_retry_prompt(self):
        out = self.run_driver("--no-interview", "1", env=self.plan("touch", "done"),
                              check=True)
        first, second = self.claude_calls()
        self.assert_session_call(first, flag="--session-id")
        found = self.assert_session_call(second, flag="--resume")
        self.assertEqual(found["--resume"], options(first)["--session-id"])
        state_path = SCRIPTS / "issues_state.py"
        self.assertEqual(found["-p"] + "\n", RETRY_PROMPT.format(
            label="issue #1", issue="1", state=state_path) + "\n")
        self.assertIn("--- claude exited with status 0 (session %s)"
                      % found["--resume"], out.stdout)

    def test_a_dependent_issue_resumes_the_conversation_of_the_one_it_builds_on(self):
        self.run_driver("--no-interview", "1", "2", check=True)
        first, second = self.claude_calls()
        self.assert_session_call(first, flag="--session-id")
        found = self.assert_session_call(second, flag="--resume")
        self.assertEqual(found["--resume"], options(first)["--session-id"])
        self.assertTrue(found["-p"].startswith("issue-pilot item: 2\n"))

    def test_an_independent_issue_gets_a_conversation_of_its_own(self):
        self.run_driver("--no-interview", "1", "3", check=True)
        first, second = self.claude_calls()
        self.assertNotEqual(self.assert_session_call(first, flag="--session-id")["--session-id"],
                            self.assert_session_call(second, flag="--session-id")["--session-id"])

    def test_the_configured_model_and_effort_are_what_every_session_runs_on(self):
        self.write_config({"test_command": "true", "model": "opus", "effort": "low"})
        self._git("push", "-q", "origin", "main")
        self.run_driver("--pr", "--no-interview", "1", check=True)
        session, pull_request = self.claude_calls()
        self.assert_session_call(session, flag="--session-id", model="opus", effort="low")
        found = options(pull_request)
        self.assertEqual((found["--model"], found["--effort"]), ("opus", "low"))

    def test_the_pull_request_session_is_exactly_this_call(self):
        self.run_driver("--pr", "--no-interview", "1", check=True)
        pull_request = self.claude_calls()[-1]
        self.assertEqual(pull_request[:2], ["-p", "/issue-pilot:pr"])
        found = options(pull_request)
        self.assertEqual(found["-p"], "/issue-pilot:pr")
        # No --allowedTools here, and nothing else outside this set.
        self.assertEqual(set(found), {"-p", "--model", "--effort", "--permission-mode",
                                      "--session-id", "--append-system-prompt"})
        self.assertEqual((found["--model"], found["--effort"]), ("sonnet", "high"))
        self.assertEqual(found["--permission-mode"], "acceptEdits")
        self.assertEqual(found["--append-system-prompt"], AUTONOMY_RULES)
        self.assertRegex(found["--session-id"], UUID)

    def test_the_interview_is_an_interactive_call_with_the_prompt_as_its_argument(self):
        # Phase 1 needs a terminal on stdin, so give it a pseudo-terminal.
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        try:
            out = subprocess.run(
                ["bash", str(SCRIPTS / "issues_run.sh"), "1", "2"], cwd=self.repo,
                stdin=slave, capture_output=True, text=True, timeout=120, env=self.env)
        finally:
            os.close(slave)
        # The stub writes no notes, so the driver refuses to go on blind; the
        # call it made is what matters here.
        self.assertEqual(out.returncode, 1, out.stderr)
        (call,) = self.claude_calls()
        self.assertEqual(call[:6], ["--model", "sonnet", "--effort", "high",
                                    "--permission-mode", "acceptEdits"])
        self.assertEqual(len(call), 7)
        prompt = call[6]
        self.assertNotIn("-p", call)
        self.assertTrue(prompt.startswith(
            "Phase 1 of an autonomous issue-pilot run over these issues: 1 2\n"))
        self.assertIn("with AskUserQuestion", prompt)
        self.assertIn("Do NOT implement anything, do not touch the repository, do not commit.",
                      prompt)

    # ------------------------------------------------------------ prompts

    def test_the_per_issue_prompt_is_filled_in(self):
        self.run_driver("--no-interview", "3", check=True)
        prompt = options(self.claude_calls()[0])["-p"]
        self.assertTrue(prompt.startswith("issue-pilot item: 3\n"))
        self.assertNotIn("{{", prompt)
        self.assertIn(str(ROOT), prompt)

    def test_the_autonomy_rules_are_exactly_today_s_text_in_every_session(self):
        self.run_driver("--pr", "--no-interview", "1", "3",
                        env=self.plan("touch", "done", "done"), check=True)
        calls = self.claude_calls()
        self.assertEqual(len(calls), 4)       # 1 twice, 3, and the pull request
        for call in calls:
            self.assertEqual(options(call)["--append-system-prompt"], AUTONOMY_RULES)

    def test_a_review_fix_is_one_more_session_of_the_same_shape(self):
        self.run_driver("--no-interview", "1", check=True)
        description = pathlib.Path(self.tmp.name) / "fix.txt"
        description.write_text("fix the thing\n")
        for issues, flag in ((["1"], "--resume"), ([], "--session-id")):
            with self.subTest(issues=issues):
                before = len(self.claude_calls())
                self.run_script("issues_state.py", "fix-add", "--description-file",
                                str(description), *(["--issues"] + issues if issues else []))
                self.run_driver("--fix", check=True)
                found = self.assert_session_call(self.claude_calls()[before], flag=flag)
                self.assertRegex(found["-p"], r"\Aissue-pilot item: fix-\d+\n")

    # ------------------------------------------------------ prerequisites

    def tools_without_claude(self):
        tools = pathlib.Path(self.tmp.name) / "tools-without-claude"
        tools.mkdir(exist_ok=True)
        for name in ("git", "python3", "bash", "env", "dirname", "sed", "grep", "cat",
                     "awk", "date", "tr", "head", "cut", "uname", "basename", "readlink",
                     "mktemp", "rm", "tee"):
            found = shutil.which(name)
            if found and not (tools / name).exists():
                (tools / name).symlink_to(found)
        return str(tools)

    def test_without_claude_on_the_path_the_driver_exits_78_before_creating_state(self):
        self.env["PATH"] = self.tools_without_claude()
        out = self.run_driver("--no-interview", "1")
        self.assertEqual(out.returncode, 78)
        self.assertIn("error: `claude` is not installed or not on PATH.", out.stderr)
        self.assertFalse((self.home / "state").exists())
        self.assertFalse((self.home / "logs").exists())

    def test_without_its_engine_file_the_driver_exits_78_before_touching_any_state(self):
        lib = pathlib.Path(self.tmp.name) / "lib"
        shutil.copytree(SCRIPTS, lib / "scripts",
                        ignore=shutil.ignore_patterns("__pycache__", "claude.sh"))
        out = subprocess.run(["bash", str(lib / "scripts" / "issues_run.sh"),
                              "--no-interview", "1"], cwd=self.repo, capture_output=True,
                             text=True, env=self.env)
        self.assertEqual(out.returncode, 78)
        self.assertIn("engine file", out.stderr)
        self.assertIn("reinstall issue-pilot", out.stderr)
        self.assertEqual(self.claude_calls(), [])
        self.assertFalse((self.home / "state").exists())
        self.assertFalse((self.home / "logs").exists())
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD"), "main")

    def test_without_any_credential_the_driver_exits_78_with_the_known_message(self):
        self.install_stub("uname")
        home = pathlib.Path(self.tmp.name) / "empty-home"
        home.mkdir(exist_ok=True)
        for key in ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY"):
            self.env.pop(key, None)
        self.env.update({"HOME": str(home), "FAKE_UNAME": "Linux"})
        out = self.run_driver("--no-interview", "1")
        self.assertEqual(out.returncode, 78)
        self.assertEqual(out.stderr, NO_CREDENTIALS)
        self.assertEqual(self.claude_calls(), [])
        self.assertFalse((self.home / "state").exists())

    def test_a_nested_copilot_shell_changes_none_of_it(self):
        self.env.update(NESTED)
        self.run_driver("--no-interview", "1", "2", check=True)
        first, second = self.claude_calls()
        self.assert_session_call(first, flag="--session-id")
        self.assert_session_call(second, flag="--resume")


class HooksManifest(unittest.TestCase):
    def test_hooks_json_has_exactly_the_two_hooks(self):
        manifest = json.loads((HOOKS / "hooks.json").read_text())
        self.assertEqual(set(manifest["hooks"]), {"PreToolUse", "UserPromptSubmit"})
        (pre,) = manifest["hooks"]["PreToolUse"]
        self.assertEqual(pre["matcher"], "*")
        self.assertEqual(pre["hooks"], [{
            "type": "command",
            "command": 'bash "${CLAUDE_PLUGIN_ROOT}/hooks/usage-guard.sh"',
            "timeout": 21600}])
        (submit,) = manifest["hooks"]["UserPromptSubmit"]
        self.assertNotIn("matcher", submit)
        self.assertEqual(submit["hooks"], [{
            "type": "command",
            "command": 'python3 "${CLAUDE_PLUGIN_ROOT}/hooks/require_request.py"',
            "timeout": 10}])


class RequireRequestContract(PilotTestCase):
    """The refusals of hooks/require_request.py, as Claude Code receives them."""

    def hook(self, prompt, extra=None):
        payload = json.dumps({"prompt": prompt, "cwd": str(self.repo)})
        return subprocess.run([sys.executable, str(HOOKS / "require_request.py")],
                              input=payload, capture_output=True, text=True,
                              env={**self.env, **(extra or {})})

    def test_a_refusal_exits_2_with_the_reason_on_stderr_and_nothing_on_stdout(self):
        cases = (
            ("/issue-pilot:plan", "needs to be told what to plan"),
            ("/issue-pilot:fix", "needs to be told what the review found"),
            ("/issue-pilot:fix the export flag is ignored",
             "has no finished run to fix here"),
        )
        for name, extra in ENVIRONMENTS:
            for prompt, message in cases:
                with self.subTest(environment=name, prompt=prompt):
                    out = self.hook(prompt, extra)
                    self.assertEqual(out.returncode, 2)
                    self.assertEqual(out.stdout, "")
                    self.assertIn("issue-pilot: /issue-pilot:", out.stderr)
                    self.assertIn(message, out.stderr)

    def test_the_fix_refusal_hands_back_the_plan_command_with_the_same_text(self):
        out = self.hook("/issue-pilot:fix the export flag is ignored")
        self.assertIn("/issue-pilot:plan the export flag is ignored", out.stderr)

    def test_any_other_prompt_goes_through_silently(self):
        for name, extra in ENVIRONMENTS:
            for prompt in ("hello", "", "/issue-pilot:run 1 2", "/issue-pilot:status",
                           "/issue-pilot:plan add a --format flag",
                           "/issue-pilot:plan --update 42"):
                with self.subTest(environment=name, prompt=prompt):
                    out = self.hook(prompt, extra)
                    self.assertEqual(out.returncode, 0)
                    self.assertEqual(out.stdout, "")
                    self.assertEqual(out.stderr, "")

    def test_a_payload_it_cannot_read_goes_through_silently(self):
        for name, extra in ENVIRONMENTS:
            with self.subTest(environment=name):
                out = subprocess.run([sys.executable, str(HOOKS / "require_request.py")],
                                     input="not json", capture_output=True, text=True,
                                     env={**self.env, **extra})
                self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", ""))


class UsageGuardContract(PilotTestCase):
    """hooks/usage-guard.sh: what it stops, how it says so, what --check reports."""

    def setUp(self):
        super().setUp()
        self.install_stub("curl")
        self.env["USAGE_GUARD_INTERVAL"] = "0"
        self.home.mkdir(parents=True, exist_ok=True)
        self.curl_log = self.home / "curl.log"

    def guard(self, *args, extra=None, **env):
        return subprocess.run(
            ["bash", str(HOOKS / "usage-guard.sh"), *args], capture_output=True,
            text=True, stdin=subprocess.DEVNULL,
            env={**self.env, "FAKE_CURL_LOG": str(self.curl_log), **(extra or {}), **env})

    @staticmethod
    def headers(**windows):
        import time
        lines = ["HTTP/1.1 200 OK"]
        for window, (utilization, reset_in) in windows.items():
            lines.append(f"anthropic-ratelimit-unified-{window}-utilization: {utilization}")
            lines.append(f"anthropic-ratelimit-unified-{window}-reset: "
                         f"{int(time.time()) + reset_in}")
        return "\r\n".join(lines) + "\r\n\r\n"

    @staticmethod
    def iso(seconds_from_now):
        import datetime
        return (datetime.datetime.now(datetime.timezone.utc)
                + datetime.timedelta(seconds=seconds_from_now)).isoformat()

    def oauth_body(self):
        return json.dumps({
            "five_hour": {"utilization": 12.0, "resets_at": self.iso(3600)},
            "seven_day": {"utilization": 4.0, "resets_at": self.iso(500000)},
            "limits": [
                {"kind": "session", "group": "session", "percent": 12,
                 "resets_at": self.iso(3600), "scope": None, "is_active": True},
                {"kind": "weekly_all", "group": "weekly", "percent": 4,
                 "resets_at": self.iso(500000), "scope": None, "is_active": False},
                {"kind": "weekly_scoped", "group": "weekly", "percent": 3,
                 "resets_at": self.iso(500000),
                 "scope": {"model": {"id": None, "display_name": "Fable"},
                           "surface": None}, "is_active": False},
            ]})

    def test_a_halt_on_record_stops_an_autonomous_session_and_says_why(self):
        for name, extra in ENVIRONMENTS:
            with self.subTest(environment=name):
                (self.home / "usage-guard.halt").write_text("7d window at 95%\n")
                out = self.guard(extra=extra, ISSUE_PILOT_RUN="1", FAKE_CODE="500")
                self.assertEqual(out.returncode, 2)
                self.assertEqual(out.stdout, "")
                self.assertIn("issue-pilot usage guard: this run is halted", out.stderr)
                self.assertIn("7d window at 95%", out.stderr)
                self.assertIn("--clear", out.stderr)

    def test_a_long_window_over_threshold_halts_with_exit_2_and_a_quiet_stdout(self):
        for name, extra in ENVIRONMENTS:
            with self.subTest(environment=name):
                out = self.guard(extra=extra, FAKE_HEADERS=self.headers(
                    **{"5h": (0.1, 3600), "7d": (0.95, 300000)}))
                self.assertEqual(out.returncode, 2)
                self.assertEqual(out.stdout, "")
                self.assertIn("7d", out.stderr)
                self.assertIn("7d", (self.home / "usage-guard.halt").read_text())
                (self.home / "usage-guard.halt").unlink()

    def test_a_quiet_window_lets_the_call_through_silently(self):
        for name, extra in ENVIRONMENTS:
            with self.subTest(environment=name):
                out = self.guard(extra=extra, FAKE_HEADERS=self.headers(
                    **{"5h": (0.1, 3600), "7d": (0.2, 200000)}))
                self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", ""))

    def test_check_reads_oauth_usage_and_names_its_windows(self):
        for name, extra in ENVIRONMENTS:
            with self.subTest(environment=name):
                out = self.guard("--check", extra=extra, FAKE_OAUTH_CODE="200",
                                 FAKE_OAUTH_BODY=self.oauth_body())
                self.assertEqual(out.returncode, 0)
                report = json.loads(out.stdout)
                self.assertEqual(report["source"], "oauth_usage")
                self.assertEqual({w["window"] for w in report["windows"]},
                                 {"5h", "7d", "7d_fable"})
                self.assertEqual({w["verdict"] for w in report["windows"]}, {"ok"})

    def test_check_falls_back_to_the_response_headers_and_names_the_windows(self):
        for name, extra in ENVIRONMENTS:
            with self.subTest(environment=name):
                out = self.guard("--check", extra=extra, FAKE_HEADERS=self.headers(
                    **{"5h": (0.1, 3600), "7d": (0.42, 200000)}))
                self.assertEqual(out.returncode, 0)
                report = json.loads(out.stdout)
                self.assertEqual(report["source"], "headers")
                self.assertEqual({w["window"] for w in report["windows"]}, {"5h", "7d"})

    def test_every_request_goes_to_the_anthropic_api(self):
        for name, extra in ENVIRONMENTS:
            with self.subTest(environment=name):
                self.curl_log.unlink(missing_ok=True)
                self.guard("--check", extra=extra, FAKE_OAUTH_CODE="200",
                           FAKE_OAUTH_BODY=self.oauth_body())
                self.guard("--check", extra=extra, FAKE_HEADERS=self.headers(
                    **{"5h": (0.1, 3600)}))
                requests = self.curl_log.read_text().splitlines()
                self.assertTrue(requests)
                for request in requests:
                    self.assertIn("https://api.anthropic.com/", request)


class CommandsContract(unittest.TestCase):
    NAMES = {"bug", "close", "fix", "init", "plan", "pr", "run", "status", "usage"}

    def test_the_commands_are_the_nine_of_today(self):
        self.assertEqual({p.stem for p in COMMANDS.glob("*.md")}, self.NAMES)

    def test_every_command_has_a_description(self):
        for path in sorted(COMMANDS.glob("*.md")):
            with self.subTest(command=path.stem):
                self.assertTrue(frontmatter(path).get("description"))

    def test_every_script_a_command_runs_is_found_through_the_plugin_root(self):
        # The path is what Claude Code defines CLAUDE_PLUGIN_ROOT for, and what
        # install.sh rewrites; a bare scripts/ or hooks/ path would not resolve.
        script = re.compile(r"(?<![\w.-])((?:\$\{CLAUDE_PLUGIN_ROOT\}/)?"
                            r"(?:scripts|hooks)/[\w./-]+\.(?:py|sh))")
        ran = 0
        for path in sorted(COMMANDS.glob("*.md")):
            body = path.read_text().split("\n---\n", 1)[1]
            for match in script.finditer(body):
                ran += 1
                with self.subTest(command=path.stem, script=match.group(1)):
                    # fix.md names the scanner in prose once, as `scripts/notes_scan.py`,
                    # to say what it is; every place a command RUNS one has the root.
                    if not match.group(1).startswith("${CLAUDE_PLUGIN_ROOT}/"):
                        line = body[:match.start()].count("\n")
                        self.assertNotIn("python3", body.split("\n")[line])
                        self.assertNotIn("bash ", body.split("\n")[line])
        self.assertGreater(ran, 20)

    def test_the_frontmatter_values_are_compared_without_their_quotes(self):
        # The helper itself: quoting a value must not be a contract change.
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "c.md"
            path.write_text('---\ndescription: "Finish a run: open it"\n'
                            "argument-hint: 'x'\nallowed-tools: Bash\n---\nbody\n")
            self.assertEqual(frontmatter(path), {
                "description": "Finish a run: open it", "argument-hint": "x",
                "allowed-tools": "Bash"})


class InstallContract(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = pathlib.Path(self.tmp.name)
        self.config = root / "claude-config"
        self.pilot_home = root / "pilot-home"
        self.lib = self.pilot_home / "lib"
        self.env = {k: v for k, v in os.environ.items()
                    if k not in HOST_MARKERS and not k.startswith("COPILOT_")}
        self.env.update({"CLAUDE_CONFIG_DIR": str(self.config),
                         "ISSUE_PILOT_HOME": str(self.pilot_home)})

    def install(self, *args):
        out = subprocess.run(["bash", str(INSTALL), *args], capture_output=True,
                             text=True, env=self.env)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out

    def test_installed_commands_point_at_the_installed_toolkit(self):
        self.install()
        installed = sorted((self.config / "commands" / "issue-pilot").glob("*.md"))
        self.assertEqual({p.stem for p in installed}, CommandsContract.NAMES)
        for path in installed:
            with self.subTest(command=path.stem):
                text = path.read_text()
                self.assertNotIn("${CLAUDE_PLUGIN_ROOT}", text)
                source = (COMMANDS / path.name).read_text()
                self.assertEqual(text, source.replace("${CLAUDE_PLUGIN_ROOT}", str(self.lib)))
        self.assertIn('python3 "%s/scripts/issues_state.py"' % self.lib,
                      (self.config / "commands" / "issue-pilot" / "close.md").read_text())

    def test_the_driver_and_its_engine_are_installed_together(self):
        self.install()
        self.assertTrue((self.lib / "scripts" / "issues_run.sh").is_file())
        self.assertTrue((self.lib / "scripts" / "engines" / "claude.sh").is_file())
        self.assertTrue((self.lib / "scripts" / "pilot_host.py").is_file())

    def test_hook_registers_the_two_hooks_in_settings(self):
        self.install("--hook")
        settings = json.loads((self.config / "settings.json").read_text())
        self.assertEqual(set(settings["hooks"]), {"PreToolUse", "UserPromptSubmit"})
        (pre,) = settings["hooks"]["PreToolUse"]
        self.assertEqual(pre["matcher"], "*")
        self.assertEqual(pre["hooks"], [{
            "type": "command", "command": 'bash "%s/hooks/usage-guard.sh"' % self.lib,
            "timeout": 21600}])
        (submit,) = settings["hooks"]["UserPromptSubmit"]
        self.assertEqual(submit["hooks"], [{
            "type": "command",
            "command": 'python3 "%s/hooks/require_request.py"' % self.lib, "timeout": 10}])

    def test_hook_twice_leaves_one_entry_of_each(self):
        self.install("--hook")
        self.install("--hook")
        settings = json.loads((self.config / "settings.json").read_text())
        self.assertEqual([len(settings["hooks"][e]) for e in ("PreToolUse", "UserPromptSubmit")],
                         [1, 1])


class HostDetection(unittest.TestCase):
    """scripts/pilot_host.py: Claude is the default, Copilot needs a positive answer."""

    def test_a_hook_is_copilot_only_when_copilot_set_the_hook_depth(self):
        for env, expected in (
                ({}, "claude"),
                ({"CLAUDECODE": "1"}, "claude"),
                # Inherited by a Claude session started from a Copilot shell.
                ({"COPILOT_CLI": "1"}, "claude"),
                ({"COPILOT_CLI": "1", "CLAUDECODE": "1"}, "claude"),
                ({"COPILOT_HOOK_DEPTH": ""}, "claude"),
                ({"COPILOT_HOOK_DEPTH": "1"}, "copilot"),
                ({"COPILOT_CLI": "1", "COPILOT_HOOK_DEPTH": "1"}, "copilot")):
            with self.subTest(env=env):
                self.assertEqual(pilot_host.hook_host(env), expected)

    def test_a_shell_is_copilot_only_with_copilot_s_marker_alone(self):
        for env, expected in (
                ({}, "none"),
                ({"CLAUDECODE": "1"}, "claude"),
                ({"COPILOT_CLI": "1"}, "copilot"),
                ({"COPILOT_CLI": "1", "CLAUDECODE": ""}, "copilot"),
                ({"COPILOT_CLI": "1", "CLAUDECODE": "1"}, "ambiguous"),
                ({"COPILOT_CLI": "0", "CLAUDECODE": "1"}, "claude"),
                ({"COPILOT_CLI": "0"}, "none"),
                ({"COPILOT_CLI": "", "CLAUDECODE": ""}, "none")):
            with self.subTest(env=env):
                self.assertEqual(pilot_host.shell_host(env), expected)

    def test_the_command_line_gives_the_same_answers(self):
        base = {k: v for k, v in os.environ.items()
                if k not in HOST_MARKERS and not k.startswith("COPILOT_")}
        for question, extra, expected in (
                ("hook", {"COPILOT_CLI": "1"}, "claude"),
                ("hook", {"COPILOT_HOOK_DEPTH": "1"}, "copilot"),
                ("shell", {}, "none"),
                ("shell", {"COPILOT_CLI": "1"}, "copilot"),
                ("shell", {"CLAUDECODE": "1"}, "claude"),
                ("shell", NESTED, "ambiguous")):
            with self.subTest(question=question, extra=extra):
                out = subprocess.run(
                    [sys.executable, str(SCRIPTS / "pilot_host.py"), question],
                    capture_output=True, text=True, env={**base, **extra})
                self.assertEqual((out.returncode, out.stdout), (0, expected + "\n"))


if __name__ == "__main__":
    unittest.main()
