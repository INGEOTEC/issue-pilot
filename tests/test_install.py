"""install.sh, the plain-files route -- no coverage of it before this.

Confirms it ships `.claude-plugin/plugin.json` alongside `scripts/` and
`hooks/`, since a missing manifest is exactly what used to make the version
status line degrade to silence on this install path.
"""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
INSTALL = ROOT / "install.sh"


class Install(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = pathlib.Path(self.tmp.name)
        self.pilot_home = root / "pilot-home"
        self.env = dict(os.environ)
        self.env.update({
            "CLAUDE_CONFIG_DIR": str(root / "claude-config"),
            "ISSUE_PILOT_HOME": str(self.pilot_home),
        })

    def install(self):
        # --hook is deliberately not passed: writing into settings.json is not
        # what this test is about, and the installer backs up and rewrites it.
        out = subprocess.run(["bash", str(INSTALL)], capture_output=True,
                             text=True, env=self.env)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out

    def test_install_ships_the_manifest_next_to_scripts_and_hooks(self):
        self.install()
        lib = self.pilot_home / "lib"
        self.assertTrue((lib / "scripts").is_dir())
        self.assertTrue((lib / "hooks").is_dir())
        manifest = lib / ".claude-plugin" / "plugin.json"
        self.assertTrue(manifest.exists())

        source_version = json.loads(
            (ROOT / ".claude-plugin" / "plugin.json").read_text())["version"]
        self.assertEqual(json.loads(manifest.read_text())["version"], source_version)

        out = subprocess.run(
            [sys.executable, str(lib / "scripts" / "pilot_config.py"), "version"],
            capture_output=True, text=True)
        self.assertEqual(out.stdout.splitlines()[0], source_version)
        # pilot_config.py prints a realpath; on macOS the temp dir sits behind
        # the /var -> /private/var symlink, so resolve the expected side too.
        self.assertEqual(out.stdout.splitlines()[1], str(lib.resolve()))

    def test_the_per_issue_prompt_ships_in_lib_and_is_not_a_command(self):
        # The per-issue prompt is not a command any more: the driver reads its
        # prompt from scripts/prompts/, which the installer copies with scripts/.
        self.install()
        self.assertTrue((self.pilot_home / "lib" / "scripts" / "prompts" / "one.md").is_file())
        commands = pathlib.Path(self.env["CLAUDE_CONFIG_DIR"]) / "commands" / "issue-pilot"
        self.assertTrue((commands / "run.md").is_file())
        self.assertFalse((commands / "one.md").exists())

    def test_the_notes_scanner_ships_next_to_the_hook_that_calls_it(self):
        # hooks/require_request.py finds scripts/notes_scan.py as ../scripts from
        # itself, which holds in lib/ as in the plugin directory.
        self.install()
        lib = self.pilot_home / "lib"
        self.assertTrue((lib / "scripts" / "notes_scan.py").is_file())
        self.assertTrue(os.access(lib / "scripts" / "notes_scan.py", os.X_OK))
        self.assertTrue((lib / "hooks" / "require_request.py").is_file())

    def test_reinstalling_leaves_exactly_one_manifest(self):
        self.install()
        self.install()
        manifests = list((self.pilot_home / "lib").rglob("plugin.json"))
        self.assertEqual(len(manifests), 1)
        self.assertEqual(
            json.loads(manifests[0].read_text())["version"],
            json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())["version"])


if __name__ == "__main__":
    unittest.main()
