"""opencode/index.js, run under `node` with a fake `ctx`.

A small driver imports the plugin, calls `setup` with objects that record what the
plugin registers (`ctx.command.transform` / `editor.add`) and what it sends
(`ctx.session.prompt`), executes commands and prints what was recorded as JSON.
No opencode is involved: the real one is checked by hand, not by a test.

Node.js is a development requirement of this repository (CONTRIBUTING.md, "Ground
rules"): the tests that run the JavaScript *fail*, with one message per class, when
`node` is not on PATH or is older than `MIN_NODE`.  They are never skipped.  The
toolkit itself does not need node at run time.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import unittest

from support import ROOT, PilotTestCase

PLUGIN = ROOT / "opencode" / "index.js"
HOOK = ROOT / "hooks" / "require_request.py"
NAMES = ("bug", "close", "fix", "init", "plan", "pr", "run", "status", "usage")

DRIVER = r"""
import { pathToFileURL } from "node:url"

const [pluginPath, rawScenario] = process.argv.slice(2)
const scenario = JSON.parse(rawScenario)
const mod = await import(pathToFileURL(pluginPath).href)
const added = []
const prompts = []
const hooks = {}
const hook = (domain) => ({
  hook: async (name, callback) => {
    const registration = { callback, disposed: false }
    const key = domain + "." + name
    ;(hooks[key] = hooks[key] || []).push(registration)
    return { dispose: () => { registration.disposed = true } }
  },
})
const ctx = {
  location: { directory: scenario.directory },
  command: {
    transform: async (callback) => {
      callback({ add: (command) => added.push(command) })
    },
  },
  session: {
    ...hook("session"),
    prompt: async (message) => {
      prompts.push(message)
    },
  },
  permission: hook("permission"),
}
let thrown = null
let cleanup = null
try {
  cleanup = await mod.default.setup(ctx)
} catch (error) {
  thrown = String(error)
}
const registered = added.map((c) => ({ name: c.name, description: c.description, execute: typeof c.execute }))
for (const call of scenario.calls || []) {
  const command = added.find((c) => c.name === call.name)
  if (!command) throw new Error("not registered: " + call.name)
  await command.execute({ sessionID: call.sessionID, prompt: call.prompt, delivery: call.delivery })
}

// Steps for the hooks: {type: "context", sessionID, providerID},
// {type: "permission", label, sessionID, action}, {type: "parallel", steps}, {type: "dispose"}.
const started = Date.now()
const events = []
const completed = []
const fire = async (domain, name, event) => {
  for (const registration of hooks[domain + "." + name] || []) {
    if (!registration.disposed) await registration.callback(event)
  }
}
const run = async (step) => {
  if (step.type === "context") {
    await fire("session", "context", { sessionID: step.sessionID, model: { id: "m", providerID: step.providerID } })
  } else if (step.type === "permission") {
    const event = { sessionID: step.sessionID, action: step.action, resources: ["*"], effect: "allow" }
    await fire("permission", "evaluate", event)
    events.push({ label: step.label, event, ms: Date.now() - started })
    completed.push(step.label)
  } else if (step.type === "parallel") {
    await Promise.all(step.steps.map(run))
  } else if (step.type === "dispose") {
    cleanup()
  }
}
for (const step of scenario.steps || []) await run(step)
console.log(JSON.stringify({
  id: mod.default.id,
  setup: typeof mod.default.setup,
  cleanup: typeof cleanup,
  thrown,
  registered,
  prompts,
  events,
  completed,
  hooks: Object.fromEntries(Object.entries(hooks).map(([key, list]) => [key, list.length])),
}))
"""


# The lowest major version that runs opencode/index.js and the driver above: ES
# modules, `node:` imports and top-level await.  CI runs 22, which is what
# CONTRIBUTING.md asks developers for.
MIN_NODE = 18


def node_problem(which=shutil.which, run=subprocess.run):
    """Why the node-driven tests cannot run here, or None when they can.

    `which` and `run` are parameters so a test can stand in for the machine."""
    how = ("These tests run opencode/index.js under Node.js, and Node.js %d or newer (22 is what "
           "CI runs) is a development requirement of this repository; see \"Running the tests\" "
           "in CONTRIBUTING.md." % MIN_NODE)
    node = which("node")
    if node is None:
        return "node is not on PATH. " + how
    try:
        out = run([node, "--version"], capture_output=True, text=True, timeout=30)
        version = out.stdout.strip()
        major = int(version.lstrip("v").split(".")[0])
    except (OSError, ValueError, subprocess.SubprocessError):
        return "`node --version` did not print a version. " + how
    if major < MIN_NODE:
        return "node %s is too old. %s" % (version, how)
    return None


class PluginBase(PilotTestCase):

    @classmethod
    def setUpClass(cls):
        problem = node_problem()
        if problem:
            raise AssertionError(problem)

    def setUp(self):
        super().setUp()
        self.driver_dir = pathlib.Path(self.tmp.name) / "driver"
        self.driver_dir.mkdir()
        self.driver = self.driver_dir / "driver.mjs"
        self.driver.write_text(DRIVER)
        self.xdg = pathlib.Path(self.tmp.name) / "xdg"
        self.env["XDG_CONFIG_HOME"] = str(self.xdg)
        self.env["HOME"] = str(pathlib.Path(self.tmp.name) / "home")
        self.package = self.package_copy(name="whole")
        self.plugin = self.package / "opencode" / "index.js"

    def package_copy(self, hooks=True, commands=True, scripts=True, hook_source=None, name="package"):
        """A copy of the package in a temporary directory, with parts left out.

        Every test runs a copy, never the checkout: `setup` makes the toolkit's
        scripts executable, and that must not rewrite the modes of the files in
        the working tree."""
        copy = pathlib.Path(self.tmp.name) / name
        shutil.rmtree(copy, ignore_errors=True)
        shutil.copytree(ROOT / "opencode", copy / "opencode")
        shutil.copy(ROOT / "package.json", copy / "package.json")
        ignore = shutil.ignore_patterns("__pycache__")
        if scripts:
            shutil.copytree(ROOT / "scripts", copy / "scripts", ignore=ignore)
        if commands:
            shutil.copytree(ROOT / "commands", copy / "commands")
        if hooks:
            shutil.copytree(ROOT / "hooks", copy / "hooks", ignore=ignore)
            if hook_source is not None:
                (copy / "hooks" / "require_request.py").write_text(hook_source)
        return copy

    def drive(self, calls=(), plugin=None, directory=None, check=True, steps=()):
        scenario = {"directory": str(directory or self.repo), "calls": list(calls), "steps": list(steps)}
        out = subprocess.run(["node", str(self.driver), str(plugin or self.plugin), json.dumps(scenario)],
                             capture_output=True, text=True, env=self.env, cwd=self.driver_dir)
        if check and out.returncode != 0:
            self.fail("the driver failed (%d):\n%s\n%s" % (out.returncode, out.stdout, out.stderr))
        out.result = json.loads(out.stdout) if out.returncode == 0 and out.stdout.strip() else None
        return out

    def run_command(self, name, text="", **kwargs):
        out = self.drive([{"name": "issue-pilot/" + name, "sessionID": "ses_1",
                           "prompt": {"text": text}, "delivery": "queue"}], **kwargs)
        self.assertEqual(len(out.result["prompts"]), 1, out.stderr)
        return out.result["prompts"][0]

    def refusal_for(self, prompt, cwd=None):
        out = subprocess.run([sys.executable, str(HOOK)], input=json.dumps({"prompt": prompt, "cwd": str(cwd or self.repo)}),
                             capture_output=True, text=True, env=self.env)
        self.assertEqual(out.returncode, 2, out.stderr)
        return out.stderr.rstrip("\n")


class PluginTest(PluginBase):

    def test_the_plugin_has_an_id_and_a_setup(self):
        out = self.drive()
        self.assertEqual(out.result["id"], "issue-pilot")
        self.assertEqual(out.result["setup"], "function")
        self.assertIsNone(out.result["thrown"])

    def test_it_registers_exactly_the_nine_commands_with_their_descriptions(self):
        out = self.drive()
        registered = out.result["registered"]
        self.assertEqual([c["name"] for c in registered], ["issue-pilot/" + n for n in NAMES])
        listing = json.loads(subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "opencode_commands.py"), "list", "--root", str(ROOT), "--plugin"],
            capture_output=True, text=True, check=True).stdout)
        self.assertEqual([c["description"] for c in registered], [c["description"] for c in listing])
        for command in registered:
            self.assertEqual(command["execute"], "function")
            self.assertTrue(command["description"])

    def test_a_command_sends_its_body_with_the_arguments_the_root_and_the_preamble(self):
        prompt = self.run_command("run", "12 13")
        text = prompt["text"]
        source = (ROOT / "commands" / "run.md").read_text().split("\n---\n", 1)[1].lstrip("\n")
        self.assertIn(source.replace("${CLAUDE_PLUGIN_ROOT}", str(self.package)).replace("$ARGUMENTS", "12 13"), text)
        self.assertNotIn("$ARGUMENTS", text)
        self.assertNotIn("${CLAUDE_PLUGIN_ROOT}", text)
        self.assertEqual(text.count("12 13"), source.count("$ARGUMENTS") + source.count("12 13"))
        self.assertIn((ROOT / "scripts" / "prompts" / "opencode-plugin-preamble.md").read_text().strip(), text)
        self.assertNotIn("allowed-tools", text)
        self.assertFalse(text.startswith("---"))

    def test_the_session_and_the_delivery_are_passed_through(self):
        out = self.drive([{"name": "issue-pilot/status", "sessionID": "ses_42",
                           "prompt": {"text": "", "files": ["x"]}, "delivery": "steer"}])
        prompt = out.result["prompts"][0]
        self.assertEqual(prompt["sessionID"], "ses_42")
        self.assertEqual(prompt["delivery"], "steer")
        self.assertEqual(prompt["files"], ["x"])        # the rest of `prompt` goes along

    def test_a_body_without_arguments_gets_the_text_after_a_blank_line(self):
        source = (ROOT / "commands" / "status.md").read_text()
        self.assertNotIn("$ARGUMENTS", source)
        with_text = self.run_command("status", "--verbose please")["text"]
        without = self.run_command("status", "")["text"]
        self.assertEqual(with_text, without + "\n\n--verbose please")
        self.assertTrue(without.endswith("\n"))

    def test_every_occurrence_of_arguments_is_replaced_and_dollar_signs_are_literal(self):
        source = (ROOT / "commands" / "fix.md").read_text()
        self.assertGreater(source.count("$ARGUMENTS"), 1)
        # A run exists for the fix to be recorded on, so it is not refused.
        slug = str(self.repo).strip("/").replace("/", "-")
        state = self.home / "state" / f"issues-run-{slug}.json"
        state.parent.mkdir(parents=True)
        state.write_text(json.dumps({"branch": "b", "status": {"1": "done"}}))
        text = self.run_command("fix", "cost is $& and $1")["text"]
        self.assertNotIn("$ARGUMENTS", text)
        self.assertEqual(text.count("cost is $& and $1"), source.count("$ARGUMENTS"))

    def test_an_empty_plan_is_refused_with_the_message_of_require_request(self):
        message = self.refusal_for("/issue-pilot:plan")
        text = self.run_command("plan", "")["text"]
        self.assertIn(message, text)
        self.assertIn("STOP. This issue-pilot request is refused", text)
        self.assertIn("/issue-pilot/<name>", text)
        self.assertNotIn("require_request.py", text)
        body = (ROOT / "commands" / "plan.md").read_text().split("\n---\n", 1)[1].lstrip("\n")
        self.assertNotIn(body[:200], text)

    def test_a_plan_with_text_in_a_repository_with_no_run_sends_the_body(self):
        text = self.run_command("plan", "add a --format flag")["text"]
        self.assertNotIn("STOP. This issue-pilot request is refused", text)
        self.assertIn("add a --format flag", text)
        self.assertIn((ROOT / "scripts" / "prompts" / "opencode-plugin-preamble.md").read_text().strip(), text)
        self.assertNotIn("require_request.py", text)       # the plugin rendered it without the gate
        self.assertNotIn("exits with status 2", text)

    def test_a_fix_with_text_and_no_run_is_refused_and_an_empty_fix_too(self):
        for given in ("the retry is wrong", ""):
            with self.subTest(text=given):
                message = self.refusal_for("/issue-pilot:fix " + given)
                text = self.run_command("fix", given)["text"]
                self.assertIn(message, text)
                self.assertIn("STOP. This issue-pilot request is refused", text)

    def test_the_request_the_hook_sees_is_the_real_text_not_a_flag(self):
        # A plan is judged on what was written: `--update 7` is a request of its own.
        text = self.run_command("plan", "--update 7")["text"]
        self.assertNotIn("STOP. This issue-pilot request is refused", text)

    def test_other_commands_are_never_asked_about(self):
        for name in ("status", "usage", "close", "init", "pr", "run"):
            with self.subTest(command=name):
                self.assertNotIn("STOP. This issue-pilot request is refused", self.run_command(name, "")["text"])

    def test_when_require_request_cannot_be_run_the_body_is_sent(self):
        for label, kwargs in (("missing", {"hooks": False}),
                              ("failing", {"hook_source": "import sys\nsys.exit(1)\n"}),
                              ("crashing", {"hook_source": "raise RuntimeError('x')\n"})):
            with self.subTest(hook=label):
                package = self.package_copy(**kwargs)
                text = self.run_command("plan", "", plugin=package / "opencode" / "index.js")["text"]
                self.assertNotIn("STOP. This issue-pilot request is refused", text)
                body = (ROOT / "commands" / "plan.md").read_text().split("\n---\n", 1)[1].lstrip("\n")
                # (the first line of the body holds $ARGUMENTS, so it is left out)
                self.assertIn(body.split("\n", 1)[1][:200].replace("${CLAUDE_PLUGIN_ROOT}", str(package)), text)

    def test_the_toolkit_root_is_the_package_the_plugin_is_in(self):
        package = self.package_copy()
        text = self.run_command("run", "1", plugin=package / "opencode" / "index.js")["text"]
        self.assertIn(str(package), text)
        self.assertNotIn(str(ROOT), text)

    def test_the_scripts_are_made_executable(self):
        package = self.package_copy()
        targets = [package / "scripts" / "issues_run.sh", package / "scripts" / "issues_state.py",
                   package / "scripts" / "engines" / "claude.sh", package / "hooks" / "usage-guard.sh",
                   package / "hooks" / "require_request.py"]
        for target in targets:
            target.chmod(0o644)
        self.drive(plugin=package / "opencode" / "index.js")
        for target in targets:
            with self.subTest(file=target.name):
                self.assertTrue(os.access(target, os.X_OK))

    def test_with_the_plain_files_installed_it_registers_nothing_and_says_why(self):
        commands = self.xdg / "opencode" / "commands" / "issue-pilot"
        commands.mkdir(parents=True)
        out = self.drive()
        self.assertEqual(out.result["registered"], [])
        self.assertIsNone(out.result["thrown"])
        self.assertIn("./install.sh --opencode --uninstall", out.stderr)
        self.assertEqual(out.stderr.count("registers no command"), 1)

    def test_the_plain_files_are_found_under_home_when_xdg_is_not_set(self):
        del self.env["XDG_CONFIG_HOME"]
        (pathlib.Path(self.env["HOME"]) / ".config" / "opencode" / "commands" / "issue-pilot").mkdir(parents=True)
        self.assertEqual(self.drive().result["registered"], [])

    def test_a_setup_that_fails_does_not_propagate(self):
        for label, kwargs in (("no commands", {"commands": False}), ("no scripts", {"scripts": False})):
            with self.subTest(case=label):
                package = self.package_copy(**kwargs)
                out = self.drive(plugin=package / "opencode" / "index.js")
                self.assertIsNone(out.result["thrown"])
                self.assertEqual(out.result["registered"], [])
                self.assertIn("issue-pilot: the plugin could not set itself up", out.stderr)


class HooksTest(PluginBase):
    """The permission and context hooks: the question tool in a run, and the usage guard."""

    SID = "ses_" + "a" * 32

    def setUp(self):
        super().setUp()
        self.guard_log = pathlib.Path(self.tmp.name) / "guard.log"
        self.env["GUARD_LOG"] = str(self.guard_log)
        self.env["COPILOT_HOOK_DEPTH"] = "1"      # must not reach the guard
        self.markers = self.home / "opencode-sessions"

    def mark(self, session=None, provider=""):
        self.markers.mkdir(parents=True, exist_ok=True)
        (self.markers / (session or self.SID)).write_text(provider + "\n")

    def guard_script(self, body, package=None):
        """Replace the guard of the package copy by a stub: `body` is its shell text."""
        target = (package or self.package) / "hooks" / "usage-guard.sh"
        target.write_text("#!/usr/bin/env bash\n" + body + "\n")

    def guard_calls(self):
        return self.guard_log.read_text().splitlines() if self.guard_log.exists() else []

    def context(self, provider="claude-agent", session=None):
        return {"type": "context", "sessionID": session or self.SID, "providerID": provider}

    def ask(self, *steps):
        return self.drive(steps=steps).result

    def perm(self, label="p", session=None, action="shell"):
        return {"type": "permission", "label": label, "sessionID": self.SID if session is None else session, "action": action}

    def effect(self, result, label="p"):
        event = [e for e in result["events"] if e["label"] == label][0]["event"]
        return event["effect"], event.get("message")

    # ------------------------------------------------------------ the question tool
    def test_the_question_is_denied_in_a_session_of_a_run_and_says_nobody_will_answer(self):
        self.mark()
        effect, message = self.effect(self.ask(self.perm(action="question")))
        self.assertEqual(effect, "deny")
        self.assertIn("nobody will answer", message)
        self.assertIn("decide with a sensible default", message)
        self.assertIn("issue comment", message)

    def test_the_question_is_left_alone_in_a_session_that_is_not_a_run(self):
        self.mark(session="ses_" + "b" * 32)          # another session's marker
        effect, message = self.effect(self.ask(self.perm(action="question")))
        self.assertEqual((effect, message), ("allow", None))
        effect, message = self.effect(self.ask(self.context(), self.perm(action="question")))
        self.assertEqual((effect, message), ("allow", None))
        self.assertEqual(self.guard_calls(), [])

    def test_a_marker_is_found_through_the_pilot_home_the_python_resolves(self):
        other = pathlib.Path(self.tmp.name) / "elsewhere"
        self.env["ISSUE_PILOT_HOME"] = str(other)
        self.mark()                                   # under the old home: not the plugin's
        self.assertEqual(self.effect(self.ask(self.perm(action="question")))[0], "allow")
        (other / "opencode-sessions").mkdir(parents=True)
        (other / "opencode-sessions" / self.SID).write_text("\n")
        self.assertEqual(self.effect(self.ask(self.perm(action="question")))[0], "deny")

    def test_a_session_id_that_is_a_path_is_never_a_marker(self):
        self.mark()
        for sid in ("../opencode-sessions/" + self.SID, "", self.SID + "/.."):
            with self.subTest(session=sid):
                self.assertEqual(self.effect(self.ask(self.perm(session=sid, action="question")))[0], "allow")

    # ---------------------------------------------------------------- the usage guard
    def test_a_guard_that_halts_denies_the_call_with_its_message(self):
        self.guard_script('echo ran >> "$GUARD_LOG"\necho HALT-TEXT >&2\nexit 2')
        for marked in (False, True):
            with self.subTest(in_a_run=marked):
                if marked:
                    self.mark()
                effect, message = self.effect(self.ask(self.context(), self.perm()))
                self.assertEqual(effect, "deny")
                self.assertIn("HALT-TEXT", message)

    def test_a_guard_that_lets_the_call_through_leaves_the_event_as_it_was(self):
        self.guard_script('echo ran >> "$GUARD_LOG"\nexit 0')
        self.assertEqual(self.effect(self.ask(self.context(), self.perm())), ("allow", None))
        self.assertEqual(self.guard_calls(), ["ran"])

    def test_every_other_way_the_guard_can_end_leaves_the_event_as_it_was(self):
        cases = {"exit 1": "exit 1", "exit 3 with text": "echo nope >&2\nexit 3",
                 "garbage and 0": "echo '!!! {' ; echo '<<<' >&2\nexit 0", "killed": "kill -9 $$"}
        for label, body in cases.items():
            with self.subTest(guard=label):
                self.guard_script(body)
                self.assertEqual(self.effect(self.ask(self.context(), self.perm())), ("allow", None))
        with self.subTest(guard="missing"):
            (self.package / "hooks" / "usage-guard.sh").unlink()
            self.assertEqual(self.effect(self.ask(self.context(), self.perm())), ("allow", None))
        with self.subTest(guard="no bash"):
            self.guard_script("exit 2")
            tools = pathlib.Path(self.tmp.name) / "tools-without-bash"
            tools.mkdir()
            (tools / "node").symlink_to(shutil.which("node"))
            (tools / "python3").symlink_to(shutil.which("python3"))
            env = dict(self.env)
            self.env["PATH"] = str(tools)
            try:
                self.assertEqual(self.effect(self.ask(self.context(), self.perm())), ("allow", None))
            finally:
                self.env.clear()
                self.env.update(env)

    def test_the_guard_runs_for_a_session_served_by_claude_and_for_no_other(self):
        self.guard_script('echo ran >> "$GUARD_LOG"\nexit 0')
        self.ask(self.context("ollama"), self.perm())
        self.ask(self.perm())                                   # no provider known, no marker
        self.ask(self.context("anthropic"), self.perm())
        self.assertEqual(self.guard_calls(), [])
        self.ask(self.context("claude-agent"), self.perm())
        self.assertEqual(self.guard_calls(), ["ran"])

    def test_a_session_whose_provider_was_not_seen_has_the_one_its_marker_says(self):
        self.guard_script('echo ran >> "$GUARD_LOG"\nexit 2')
        self.mark(provider="ollama")
        self.assertEqual(self.effect(self.ask(self.perm()))[0], "allow")
        self.mark(provider="claude-agent")
        self.assertEqual(self.effect(self.ask(self.perm()))[0], "deny")
        # What the context hook saw wins over the marker.
        self.assertEqual(self.effect(self.ask(self.context("ollama"), self.perm()))[0], "allow")

    def test_the_guard_is_told_it_is_opencode_on_claude_and_whether_this_is_a_run(self):
        self.guard_script('echo "$ISSUE_PILOT_ENGINE $ISSUE_PILOT_OPENCODE_PROVIDER run=${ISSUE_PILOT_RUN:-} '
                          'copilot=${COPILOT_HOOK_DEPTH:-}" >> "$GUARD_LOG"\nexit 0')
        self.ask(self.context(session="ses_" + "c" * 32), self.perm(session="ses_" + "c" * 32))
        self.mark()
        self.ask(self.context(), self.perm())
        self.assertEqual(self.guard_calls(), ["opencode claude-agent run= copilot=",
                                              "opencode claude-agent run=1 copilot="])

    def test_the_guard_is_asked_with_its_own_script_through_bash(self):
        self.guard_script('echo "$0" >> "$GUARD_LOG"\nexit 0')
        self.ask(self.context(), self.perm())
        self.assertEqual(self.guard_calls(), [str(self.package / "hooks" / "usage-guard.sh")])

    def test_a_slow_guard_delays_only_its_own_call_and_does_not_block_the_event_loop(self):
        self.guard_script("sleep 2\nexit 0")
        self.mark(session="ses_" + "d" * 32)
        result = self.ask(self.context(),
                          {"type": "parallel", "steps": [
                              self.perm("slow"),
                              self.perm("other", session="ses_" + "d" * 32, action="question")]})
        self.assertEqual(result["completed"][0], "other")
        slow = [e for e in result["events"] if e["label"] == "slow"][0]
        self.assertGreaterEqual(slow["ms"], 1800)
        self.assertLess([e for e in result["events"] if e["label"] == "other"][0]["ms"], 1500)

    def test_parallel_calls_of_one_session_share_one_run_of_the_guard(self):
        self.guard_script('echo ran >> "$GUARD_LOG"\nsleep 1\necho HALT-TEXT >&2\nexit 2')
        result = self.ask(self.context(), {"type": "parallel", "steps": [self.perm("a"), self.perm("b")]})
        self.assertEqual(self.guard_calls(), ["ran"])
        for label in ("a", "b"):
            self.assertEqual(self.effect(result, label)[0], "deny")

    def test_after_an_answer_of_zero_the_next_event_does_not_start_the_guard_again(self):
        self.guard_script('echo ran >> "$GUARD_LOG"\nexit 0')
        self.ask(self.context(), self.perm("a"), self.perm("b"), self.perm("c", action="read"))
        self.assertEqual(self.guard_calls(), ["ran"])

    def test_a_denial_is_never_remembered(self):
        self.guard_script('echo ran >> "$GUARD_LOG"\necho HALT-TEXT >&2\nexit 2')
        result = self.ask(self.context(), self.perm("a"), self.perm("b"), self.perm("c"))
        self.assertEqual(self.guard_calls(), ["ran"] * 3)
        for label in ("a", "b", "c"):
            self.assertEqual(self.effect(result, label)[0], "deny")

    def test_a_run_is_not_let_through_on_a_persons_answer(self):
        # The guard refuses a halted run at once and a person's session never: so an
        # answer of 0 for one kind of session says nothing about the other.
        self.guard_script('echo ran >> "$GUARD_LOG"\nexit 0')
        self.mark()
        self.ask(self.context(session="ses_" + "e" * 32), self.perm(session="ses_" + "e" * 32),
                 self.context(), self.perm())
        self.assertEqual(len(self.guard_calls()), 2)

    # ------------------------------------------------------------ registration and cleanup
    def test_setup_returns_a_function_that_disposes_every_hook(self):
        out = self.drive()
        self.assertEqual(out.result["cleanup"], "function")
        self.assertEqual(out.result["hooks"], {"session.context": 1, "permission.evaluate": 1})
        self.mark()
        self.guard_script("exit 2")
        result = self.ask(self.perm("before", action="question"), {"type": "dispose"},
                          self.perm("after", action="question"), self.context(), self.perm("after-guard"))
        self.assertEqual(self.effect(result, "before")[0], "deny")
        self.assertEqual(self.effect(result, "after")[0], "allow")
        self.assertEqual(self.effect(result, "after-guard")[0], "allow")

    def test_a_ctx_without_hooks_still_registers_the_commands_and_says_so(self):
        # What an opencode without ctx.permission.hook would give.
        shutil.copy(self.driver, self.driver_dir / "keep.mjs")
        self.driver.write_text(DRIVER.replace("permission: hook(\"permission\"),", "permission: {},"))
        out = self.drive()
        self.assertEqual(len(out.result["registered"]), 9)
        self.assertIn("could not register the permission evaluate hook", out.stderr)
        self.assertEqual(out.result["cleanup"], "function")

    def test_a_failing_setup_still_returns_the_cleanup_function(self):
        package = self.package_copy(commands=False, name="nocommands")
        out = self.drive(plugin=package / "opencode" / "index.js")
        self.assertEqual(out.result["cleanup"], "function")
        self.assertEqual(out.result["registered"], [])

    def test_a_marker_with_the_plain_files_installed_still_gets_the_hooks(self):
        (self.xdg / "opencode" / "commands" / "issue-pilot").mkdir(parents=True)
        self.mark()
        result = self.ask(self.perm(action="question"))
        self.assertEqual(self.effect(result)[0], "deny")


class PluginFiles(unittest.TestCase):
    """What needs no node: the shape of the files."""

    def test_it_imports_nothing_but_node_builtins(self):
        import re
        source = PLUGIN.read_text()
        imports = re.findall(r"^\s*import\b[^\n]*?\bfrom\s+[\"']([^\"']+)[\"']", source, re.M)
        self.assertTrue(imports)
        for module in imports:
            self.assertTrue(module.startswith("node:"), module)
        self.assertNotIn("require(", source)
        self.assertNotRegex(source, r"\bimport\s*\(")
        self.assertIn('id: "issue-pilot"', source)
        self.assertRegex(source, r"export default \{")
        self.assertRegex(source, r"async setup\(ctx\)")

    def test_the_package_is_what_opencode_needs_and_nothing_more(self):
        package = json.loads((ROOT / "package.json").read_text())
        self.assertEqual(package["name"], "issue-pilot")
        self.assertEqual(package["type"], "module")
        self.assertTrue(package["private"])
        self.assertEqual(package["version"],
                         json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())["version"])
        self.assertTrue((ROOT / package["exports"]["."]).is_file())
        self.assertEqual(package["exports"]["."], "./opencode/index.js")
        for key in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies", "scripts"):
            self.assertNotIn(key, package)
        if "files" in package:      # if a list is used, the toolkit is in it
            for needed in ("scripts", "hooks", "commands", ".claude-plugin/plugin.json", "opencode"):
                self.assertTrue(any(f.rstrip("/") == needed for f in package["files"]), needed)

    def test_no_node_modules_lock_file_or_typescript_is_shipped(self):
        for name in ("package-lock.json", "yarn.lock", "pnpm-lock.yaml", "bun.lock", "bun.lockb", "tsconfig.json"):
            self.assertFalse((ROOT / name).exists(), name)
        self.assertFalse((ROOT / "node_modules").exists())
        self.assertEqual(sorted(p.name for p in (ROOT / "opencode").iterdir()), ["index.js"])

    def test_the_ci_installs_node_for_the_tests(self):
        workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
        self.assertIn("actions/setup-node", workflow)


class NodeRequirement(unittest.TestCase):
    """The message the node-driven tests fail with, decided without node."""

    @staticmethod
    def printing(text):
        return lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=text, stderr="")

    def test_a_missing_node_is_a_failure_that_names_the_requirement(self):
        message = node_problem(which=lambda name: None)
        self.assertIn("node is not on PATH", message)
        self.assertIn("development requirement", message)
        self.assertIn("CONTRIBUTING.md", message)

    def test_a_node_older_than_the_floor_is_a_failure(self):
        message = node_problem(which=lambda name: "/x/node", run=self.printing("v16.20.2\n"))
        self.assertIn("v16.20.2 is too old", message)
        self.assertIn("CONTRIBUTING.md", message)

    def test_the_floor_and_newer_versions_pass(self):
        for version in ("v%d.0.0\n" % MIN_NODE, "v22.24.0\n"):
            self.assertIsNone(node_problem(which=lambda name: "/x/node", run=self.printing(version)))

    def test_an_unreadable_version_is_a_failure(self):
        self.assertIn("did not print a version",
                      node_problem(which=lambda name: "/x/node", run=self.printing("nonsense")))


if __name__ == "__main__":
    unittest.main()
