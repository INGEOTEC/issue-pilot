"""opencode/index.js, run under `node` with a fake `ctx`.

A small driver imports the plugin, calls `setup` with objects that record what the
plugin registers (`ctx.command.transform` / `editor.add`) and what it sends
(`ctx.session.prompt`), executes commands and prints what was recorded as JSON.
No opencode is involved: the real one is checked by hand, not by a test.

The tests that run the JavaScript are skipped when `node` is not on PATH (it is
not on every developer's machine), and *fail* when `CI` is set: the workflow
installs node precisely so that the skip never happens there.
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
NAMES = ("close", "fix", "init", "plan", "pr", "run", "status", "usage")

DRIVER = r"""
import { pathToFileURL } from "node:url"

const [pluginPath, rawScenario] = process.argv.slice(2)
const scenario = JSON.parse(rawScenario)
const mod = await import(pathToFileURL(pluginPath).href)
const added = []
const prompts = []
const ctx = {
  location: { directory: scenario.directory },
  command: {
    transform: async (callback) => {
      callback({ add: (command) => added.push(command) })
    },
  },
  session: {
    prompt: async (message) => {
      prompts.push(message)
    },
  },
}
let thrown = null
try {
  await mod.default.setup(ctx)
} catch (error) {
  thrown = String(error)
}
const registered = added.map((c) => ({ name: c.name, description: c.description, execute: typeof c.execute }))
for (const call of scenario.calls || []) {
  const command = added.find((c) => c.name === call.name)
  if (!command) throw new Error("not registered: " + call.name)
  await command.execute({ sessionID: call.sessionID, prompt: call.prompt, delivery: call.delivery })
}
console.log(JSON.stringify({ id: mod.default.id, setup: typeof mod.default.setup, thrown, registered, prompts }))
"""


def node_available():
    return shutil.which("node") is not None


class PluginTest(PilotTestCase):

    @classmethod
    def setUpClass(cls):
        if not node_available():
            if os.environ.get("CI"):
                raise AssertionError("node is not on PATH, and in CI these tests must run: "
                                     "add actions/setup-node to the job")
            raise unittest.SkipTest("node is not on PATH")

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

    def drive(self, calls=(), plugin=None, directory=None, check=True):
        scenario = {"directory": str(directory or self.repo), "calls": list(calls)}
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

    def test_the_plugin_has_an_id_and_a_setup(self):
        out = self.drive()
        self.assertEqual(out.result["id"], "issue-pilot")
        self.assertEqual(out.result["setup"], "function")
        self.assertIsNone(out.result["thrown"])

    def test_it_registers_exactly_the_eight_commands_with_their_descriptions(self):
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


if __name__ == "__main__":
    unittest.main()
