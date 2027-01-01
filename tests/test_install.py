"""install.sh, the plain-files route -- no coverage of it before this.

Confirms it ships `.claude-plugin/plugin.json` alongside `scripts/` and
`hooks/`, since a missing manifest is exactly what used to make the version
status line degrade to silence on this install path.
"""
import filecmp
import json
import os
import pathlib
import re
import shutil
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


class InstallIntoOpencode(unittest.TestCase):
    """`install.sh --opencode` (issue 70): the commands as plain files for opencode,
    which reads no Claude plugin and has no hooks.  Every path is a temporary one:
    nothing here may touch the real ~/.config/opencode or ~/.claude."""

    NAMES = ("bug", "close", "fix", "init", "plan", "pr", "run", "status", "usage")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = pathlib.Path(self.tmp.name)
        self.pilot_home = root / "pilot-home"
        self.claude = root / "claude-config"
        self.xdg = root / "xdg"
        self.lib = self.pilot_home / "lib"
        self.commands = self.xdg / "opencode" / "commands" / "issue-pilot"
        self.env = dict(os.environ)
        self.env.update({"CLAUDE_CONFIG_DIR": str(self.claude), "ISSUE_PILOT_HOME": str(self.pilot_home),
                         "XDG_CONFIG_HOME": str(self.xdg), "HOME": str(root / "home")})

    def run_install(self, *args, check=True):
        out = subprocess.run(["bash", str(INSTALL), *args], capture_output=True,
                             text=True, env=self.env)
        if check:
            self.assertEqual(out.returncode, 0, out.stderr)
        return out

    def text(self, name):
        return (self.commands / f"{name}.md").read_text()

    def frontmatter(self, text):
        lines = text.split("\n")
        self.assertEqual(lines[0], "---")
        return lines[1:lines.index("---", 1)]

    def test_each_command_is_installed_under_the_issue_pilot_directory_and_nowhere_else(self):
        self.run_install("--opencode")
        self.assertEqual(sorted(p.name for p in self.commands.iterdir()),
                         sorted(n + ".md" for n in self.NAMES))
        self.assertEqual(sorted(p.name for p in (ROOT / "commands").iterdir()),
                         sorted(n + ".md" for n in self.NAMES))
        self.assertFalse(self.claude.exists())          # nothing under the Claude directory
        self.assertTrue((self.lib / "hooks" / "require_request.py").is_file())

    def test_the_frontmatter_is_the_description_and_nothing_else(self):
        self.run_install("--opencode")
        for name in self.NAMES:
            with self.subTest(command=name):
                source = (ROOT / "commands" / f"{name}.md").read_text()
                wanted = [l for l in self.frontmatter(source) if l.startswith("description:")]
                self.assertEqual(self.frontmatter(self.text(name)), wanted)
                self.assertEqual(len(wanted), 1)

    def test_nothing_of_claude_or_the_plugin_system_is_left_in_a_command(self):
        self.run_install("--opencode")
        for name in self.NAMES:
            with self.subTest(command=name):
                text = self.text(name)
                for gone in ("${CLAUDE_PLUGIN_ROOT}", "allowed-tools", "argument-hint"):
                    self.assertNotIn(gone, text)
                source = (ROOT / "commands" / f"{name}.md").read_text()
                self.assertEqual(text.count("$ARGUMENTS"), source.count("$ARGUMENTS"))

    def test_every_command_carries_the_preamble_and_the_body_with_the_lib_path(self):
        self.run_install("--opencode")
        preamble = (ROOT / "scripts" / "prompts" / "opencode-preamble.md").read_text().strip()
        for name in self.NAMES:
            with self.subTest(command=name):
                text = self.text(name)
                self.assertIn(preamble, text)
                for needle in ("/issue-pilot/<name>", "`question`", "AskUserQuestion", "No hook runs"):
                    self.assertIn(needle, preamble)
                body = (ROOT / "commands" / f"{name}.md").read_text().split("\n---\n", 1)[1]
                self.assertTrue(text.endswith(body.lstrip("\n").replace("${CLAUDE_PLUGIN_ROOT}", str(self.lib))))

    def test_every_script_a_command_names_exists_under_the_installed_lib(self):
        self.run_install("--opencode")
        for name in self.NAMES:
            for path in re.findall(re.escape(str(self.lib)) + r"/[\w./-]+", self.text(name)):
                with self.subTest(command=name, path=path):
                    target = pathlib.Path(path.rstrip(".,)"))
                    self.assertTrue(target.exists(), target)

    def test_only_plan_and_fix_carry_the_gate_and_with_the_installed_path(self):
        self.run_install("--opencode")
        hook = '"%s/hooks/require_request.py" gate' % self.lib
        for name in self.NAMES:
            with self.subTest(command=name):
                if name in ("plan", "fix"):
                    self.assertIn(hook + " " + name, self.text(name))
                    self.assertIn("exits with status 2", self.text(name))
                else:
                    self.assertNotIn("require_request.py", self.text(name))
                    self.assertNotIn("exits with status 2", self.text(name))

    def test_the_gate_instruction_never_puts_the_request_on_the_command_line(self):
        self.run_install("--opencode")
        for name in ("plan", "fix"):
            text = self.text(name)
            gate = text[text.index("Before anything else"):text.index("go on with the instructions")]
            self.assertNotIn("$ARGUMENTS", gate)
            self.assertIn("Never put the text of the request", gate)

    def test_the_output_is_the_one_install_sh_wrote_before_the_renderer_existed(self):
        # tests/test_opencode_commands.py holds the reference implementation; here the
        # real installer is held to it, file by file.
        from test_opencode_commands import reference_install
        self.run_install("--opencode")
        for name in self.NAMES:
            with self.subTest(command=name):
                self.assertEqual(self.text(name), reference_install(ROOT / "commands" / f"{name}.md", str(self.lib)))

    def test_a_note_is_printed_when_the_opencode_configuration_names_the_plugin(self):
        config = self.xdg / "opencode"
        config.mkdir(parents=True)
        for name, text in (("opencode.json", '{"plugins": ["git+https://github.com/INGEOTEC/issue-pilot"]}'),
                           ("opencode.jsonc", '{\n  // plugins\n  "plugin": ["issue-pilot@git+https://x/issue-pilot"]\n}')):
            with self.subTest(file=name):
                (config / name).write_text(text)
                out = self.run_install("--opencode")
                self.assertIn("names an issue-pilot plugin", out.stdout)
                self.assertIn(str(config / name), out.stdout)
                self.assertIn("--opencode --uninstall", out.stdout)
                (config / name).unlink()
        for text in ('{"plugins": ["other"]}', ""):
            with self.subTest(unrelated=text):
                (config / "opencode.json").write_text(text)
                self.assertNotIn("names an issue-pilot plugin", self.run_install("--opencode").stdout)
        (config / "opencode.json").unlink()
        self.assertNotIn("names an issue-pilot plugin", self.run_install("--opencode").stdout)

    def test_the_note_is_not_printed_by_the_claude_install_or_the_uninstall(self):
        config = self.xdg / "opencode"
        config.mkdir(parents=True)
        (config / "opencode.json").write_text('{"plugins": ["issue-pilot"]}')
        for args in ((), ("--opencode", "--uninstall")):
            self.assertNotIn("names an issue-pilot plugin", self.run_install(*args).stdout)

    def test_the_installed_gate_runs(self):
        self.run_install("--opencode")
        repo = pathlib.Path(self.tmp.name) / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        out = subprocess.run([sys.executable, str(self.lib / "hooks" / "require_request.py"),
                              "gate", "plan"], cwd=repo, capture_output=True, text=True, env=self.env)
        self.assertEqual(out.returncode, 2)
        self.assertIn("needs to be told what to plan", out.stdout)

    def test_opencode_alone_installs_no_claude_commands_and_reinstalling_is_clean(self):
        self.run_install("--opencode")
        stale = self.commands / "old.md"
        stale.write_text("x")
        self.run_install("--opencode")
        self.assertFalse(stale.exists())
        self.assertEqual(len(list(self.commands.iterdir())), len(self.NAMES))

    def test_hook_with_opencode_is_refused_before_anything_is_installed(self):
        for args in (("--hook", "--opencode"), ("--opencode", "--hook")):
            with self.subTest(args=args):
                out = self.run_install(*args, check=False)
                self.assertEqual(out.returncode, 2)
                self.assertIn("no hooks", out.stderr)
                self.assertFalse(self.pilot_home.exists())
                self.assertFalse(self.claude.exists())
                self.assertFalse(self.xdg.exists())

    def test_the_tool_check_warns_about_opencode_not_claude(self):
        out = self.run_install("--opencode")
        self.assertNotIn("`claude`", out.stderr)
        # HOME is empty and opencode may be on the real PATH: only the wording is pinned.
        for line in out.stderr.splitlines():
            if "opencode" in line:
                self.assertIn(".opencode/bin", line)
        self.assertIn("/issue-pilot/plan <what you want built>", out.stdout)

    def test_a_binary_in_the_installers_directory_is_not_warned_about(self):
        binary = pathlib.Path(self.env["HOME"]) / ".opencode" / "bin" / "opencode"
        binary.parent.mkdir(parents=True)
        binary.write_text("#!/bin/sh\n")
        binary.chmod(0o755)
        out = self.run_install("--opencode")
        self.assertNotIn("opencode` is not on PATH", out.stderr)

    def test_the_default_install_is_what_it_was(self):
        out = self.run_install()
        commands = self.claude / "commands" / "issue-pilot"
        self.assertEqual(sorted(p.name for p in commands.iterdir()),
                         sorted(n + ".md" for n in self.NAMES))
        for name in self.NAMES:
            source = (ROOT / "commands" / f"{name}.md").read_text()
            self.assertEqual((commands / f"{name}.md").read_text(),
                             source.replace("${CLAUDE_PLUGIN_ROOT}", str(self.lib)))
        for part in ("scripts", "hooks"):
            self.assertEqual(filecmp.dircmp(ROOT / part, self.lib / part,
                                            ignore=["__pycache__"]).diff_files, [])
        self.assertFalse(self.xdg.exists())
        self.assertIn("  commands -> %s  (/issue-pilot:run, /issue-pilot:plan, ...)" % commands,
                      out.stdout)
        self.assertIn("Restart Claude Code, then try:  /issue-pilot:plan <what you want built>",
                      out.stdout)

    def test_uninstall_removes_the_commands_and_leaves_the_run_state(self):
        self.run_install("--opencode")
        state = self.pilot_home / "state" / "issues-run-x.json"
        state.parent.mkdir(parents=True)
        state.write_text("{}")
        out = self.run_install("--opencode", "--uninstall")
        self.assertFalse(self.commands.exists())
        self.assertFalse(self.lib.exists())            # no Claude commands use it
        self.assertTrue(state.exists())
        self.assertIn("removed %s" % self.commands, out.stdout)
        self.assertIn("left alone", out.stdout)

    def test_uninstall_keeps_the_toolkit_while_claude_commands_use_it(self):
        self.run_install()
        self.run_install("--opencode")
        out = self.run_install("--opencode", "--uninstall")
        self.assertFalse(self.commands.exists())
        self.assertTrue(self.lib.is_dir())
        self.assertTrue((self.claude / "commands" / "issue-pilot" / "run.md").is_file())
        self.assertIn("left %s" % self.lib, out.stdout)

    def test_the_claude_uninstall_keeps_the_toolkit_while_the_opencode_commands_use_it(self):
        # Review fix-1: the mirror of the --opencode --uninstall case above.
        self.run_install("--opencode")
        self.run_install()
        out = self.run_install("--uninstall")
        self.assertTrue((self.commands / "plan.md").is_file())
        self.assertTrue((self.lib / "hooks" / "require_request.py").is_file())
        self.assertFalse((self.claude / "commands" / "issue-pilot").exists())
        self.assertIn("left %s" % self.lib, out.stdout)
        self.assertIn(str(self.commands), out.stdout)

    def test_the_claude_uninstall_removes_the_toolkit_when_nothing_else_uses_it(self):
        self.run_install()
        out = self.run_install("--uninstall")
        self.assertFalse(self.lib.exists())
        self.assertFalse((self.claude / "commands" / "issue-pilot").exists())
        self.assertIn("removed %s and %s" % (self.lib, self.claude / "commands" / "issue-pilot"),
                      out.stdout)

    def test_uninstalling_both_leaves_nothing_behind(self):
        self.run_install("--opencode")
        self.run_install()
        self.run_install("--uninstall")
        self.run_install("--opencode", "--uninstall")
        self.assertFalse(self.lib.exists())
        self.assertFalse(self.commands.exists())

    def test_the_opencode_gate_texts_say_how_the_commands_are_typed_there(self):
        # The hook's messages say /issue-pilot:<name>; the gate instruction has the
        # model add that here it is /issue-pilot/<name> (review fix-1).
        for name in ("plan", "fix"):
            gate = (ROOT / "scripts" / "prompts" / ("opencode-gate-%s.md" % name)).read_text()
            with self.subTest(command=name):
                self.assertIn("exactly what it printed", gate)
                self.assertIn("`/issue-pilot/<name>`", gate)
                self.assertIn("typed", gate)


class InstallIntoCodex(unittest.TestCase):
    """`install.sh --codex` (issue 101): the commands as skills for Codex CLI, written
    to ${CODEX_HOME:-$HOME/.codex}/skills and never to ~/.agents/skills (opencode reads
    that one too).  Every path is a temporary one: nothing here may touch the real
    ~/.codex, ~/.agents, ~/.config/opencode or ~/.claude."""

    NAMES = InstallIntoOpencode.NAMES

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = pathlib.Path(self.tmp.name)
        self.root = root
        self.pilot_home = root / "pilot-home"
        self.claude = root / "claude-config"
        self.xdg = root / "xdg"
        self.home = root / "home"
        self.codex_home = root / "codex-home"
        self.lib = self.pilot_home / "lib"
        self.skills = self.codex_home / "skills"
        self.opencode = self.xdg / "opencode" / "commands" / "issue-pilot"
        self.env = {k: v for k, v in os.environ.items() if k != "CODEX_HOME"}
        self.env.update({"CLAUDE_CONFIG_DIR": str(self.claude), "ISSUE_PILOT_HOME": str(self.pilot_home),
                         "XDG_CONFIG_HOME": str(self.xdg), "HOME": str(self.home),
                         "CODEX_HOME": str(self.codex_home)})

    def run_install(self, *args, check=True, env=None):
        out = subprocess.run(["bash", str(INSTALL), *args], capture_output=True, text=True,
                             env=env or self.env)
        if check:
            self.assertEqual(out.returncode, 0, out.stderr)
        return out

    def text(self, name):
        return (self.skills / f"issue-pilot-{name}" / "SKILL.md").read_text()

    def test_the_nine_skills_are_written_under_the_codex_skills_directory(self):
        self.run_install("--codex")
        self.assertEqual(sorted(p.name for p in self.skills.iterdir()),
                         ["issue-pilot-" + n for n in self.NAMES])
        for name in self.NAMES:
            with self.subTest(command=name):
                self.assertEqual([p.name for p in (self.skills / f"issue-pilot-{name}").iterdir()],
                                 ["SKILL.md"])
                lines = self.text(name).split("\n")
                self.assertEqual(lines[0], "---")
                self.assertEqual(lines[1], "name: issue-pilot-" + name)
                self.assertTrue(lines[2].startswith("description: "))
                self.assertEqual(lines[3], "---")

    def test_nothing_is_written_under_agents_or_to_the_other_hosts(self):
        self.run_install("--codex")
        self.assertFalse((self.home / ".agents").exists())
        self.assertFalse(self.home.exists())
        self.assertFalse(self.xdg.exists())
        self.assertFalse(self.claude.exists())
        self.assertTrue((self.lib / "scripts" / "codex_commands.py").is_file())

    def test_without_codex_home_the_skills_go_to_dot_codex_in_the_home(self):
        env = {k: v for k, v in self.env.items() if k != "CODEX_HOME"}
        self.run_install("--codex", env=env)
        self.assertEqual(len(list((self.home / ".codex" / "skills").glob("issue-pilot-*/SKILL.md"))),
                         len(self.NAMES))
        self.assertFalse((self.home / ".agents").exists())
        self.run_install("--codex", "--uninstall", env=env)
        self.assertEqual(list((self.home / ".codex" / "skills").iterdir()), [])

    def test_each_skill_has_the_installed_toolkit_path_and_no_placeholder(self):
        self.run_install("--codex")
        for name in self.NAMES:
            text = self.text(name)
            with self.subTest(command=name):
                for gone in ("<ISSUE_PILOT_ROOT>", "${CLAUDE_PLUGIN_ROOT}", "$ARGUMENTS",
                             "/issue-pilot:"):
                    self.assertNotIn(gone, text)
                if name in ("run", "fix"):
                    self.assertIn(f'"{self.lib}/scripts/issues_run.sh"', text)
                    self.assertIn("completion mode printed by the\ncommand", text)
                    self.assertNotIn("run_in_background", text)
                else:
                    source = (ROOT / "commands" / f"{name}.md").read_text()
                    self.assertGreaterEqual(text.count(str(self.lib)),
                                            source.count("${CLAUDE_PLUGIN_ROOT}"))

    def test_the_output_is_what_the_generator_renders_for_that_root(self):
        self.run_install("--codex")
        for name in self.NAMES:
            with self.subTest(command=name):
                out = subprocess.run([sys.executable, str(ROOT / "scripts" / "codex_commands.py"),
                                      "render", "--root", str(self.lib),
                                      str(ROOT / "commands" / f"{name}.md")],
                                     capture_output=True, text=True)
                self.assertEqual(self.text(name), out.stdout)

    def test_every_script_a_skill_names_exists_under_the_installed_lib(self):
        self.run_install("--codex")
        for name in self.NAMES:
            for path in re.findall(re.escape(str(self.lib)) + r"/[\w./-]+", self.text(name)):
                with self.subTest(command=name, path=path):
                    self.assertTrue(pathlib.Path(path.rstrip(".,)")).exists(), path)

    def test_only_plan_and_fix_carry_the_gate_and_with_the_installed_path(self):
        self.run_install("--codex")
        hook = '"%s/hooks/require_request.py" gate' % self.lib
        for name in self.NAMES:
            with self.subTest(command=name):
                if name in ("plan", "fix"):
                    self.assertIn(hook + " " + name, self.text(name))
                    self.assertIn("exits with status 2", self.text(name))
                    self.assertIn("in Codex these commands are typed `$issue-pilot-<name>`",
                                  self.text(name))
                else:
                    self.assertNotIn("require_request.py", self.text(name))
                    self.assertNotIn("exits with status 2", self.text(name))

    def test_the_gate_instruction_never_puts_the_request_on_the_command_line(self):
        self.run_install("--codex")
        for name in ("plan", "fix"):
            text = self.text(name)
            gate = text[text.index("Before anything else"):text.index("go on with the instructions")]
            self.assertNotIn("<the request>", gate)
            self.assertIn("Never put the text of the request", gate)

    def test_the_installed_gate_runs(self):
        self.run_install("--codex")
        repo = self.root / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        out = subprocess.run([sys.executable, str(self.lib / "hooks" / "require_request.py"),
                              "gate", "plan"], cwd=repo, capture_output=True, text=True, env=self.env)
        self.assertEqual(out.returncode, 2)
        self.assertIn("needs to be told what to plan", out.stdout)

    def test_reinstalling_is_clean_and_keeps_what_is_not_ours(self):
        self.run_install("--codex")
        stale = self.skills / "issue-pilot-old"
        stale.mkdir()
        (stale / "SKILL.md").write_text("x")
        other = self.skills / "someone-elses"
        other.mkdir()
        (other / "SKILL.md").write_text("theirs")
        self.run_install("--codex")
        self.assertFalse(stale.exists())
        self.assertEqual((other / "SKILL.md").read_text(), "theirs")
        self.assertEqual(len(list(self.skills.glob("issue-pilot-*"))), len(self.NAMES))

    def test_it_ends_with_how_to_start(self):
        out = self.run_install("--codex")
        self.assertIn("Open a new Codex session, then try:  $issue-pilot-plan <what you want built>",
                      out.stdout)
        self.assertIn("  toolkit  -> %s" % self.lib, out.stdout)
        self.assertIn("  skills   -> %s" % self.skills, out.stdout)

    def test_the_tool_check_warns_about_codex_not_claude_or_opencode(self):
        empty = self.root / "bin"
        empty.mkdir()
        for tool in ("git", "python3", "curl", "gh", "bash", "mkdir", "rm", "cp", "chmod", "find",
                     "dirname", "cat", "sed"):
            found = shutil.which(tool)
            if found:
                (empty / tool).symlink_to(found)
        env = dict(self.env, PATH=str(empty))
        out = self.run_install("--codex", env=env)
        self.assertIn("warning: `codex` is not on PATH; issue-pilot needs it", out.stderr)
        self.assertNotIn("`claude`", out.stderr)
        self.assertNotIn("`opencode`", out.stderr)
        self.assertTrue((self.skills / "issue-pilot-plan" / "SKILL.md").is_file())

    def test_no_warning_about_codex_when_it_is_on_the_path(self):
        bindir = self.root / "bin2"
        bindir.mkdir()
        binary = bindir / "codex"
        binary.write_text("#!/bin/sh\n")
        binary.chmod(0o755)
        out = self.run_install("--codex", env=dict(self.env, PATH=str(bindir) + ":" + self.env["PATH"]))
        self.assertNotIn("`codex` is not on PATH", out.stderr)

    def test_hook_with_codex_is_refused_before_anything_is_installed(self):
        for args in (("--hook", "--codex"), ("--codex", "--hook")):
            with self.subTest(args=args):
                out = self.run_install(*args, check=False)
                self.assertEqual(out.returncode, 2)
                self.assertIn("error: --hook and --codex do not go together: this route registers "
                              "no hooks in Codex (the Codex plugin has them).", out.stderr)
                self.assertFalse(self.pilot_home.exists())
                self.assertFalse(self.claude.exists())
                self.assertFalse(self.codex_home.exists())

    def test_codex_with_opencode_is_refused_before_anything_is_installed(self):
        for args in (("--codex", "--opencode"), ("--opencode", "--codex"),
                     ("--codex", "--opencode", "--uninstall")):
            with self.subTest(args=args):
                out = self.run_install(*args, check=False)
                self.assertEqual(out.returncode, 2)
                self.assertIn("--codex and --opencode do not go together", out.stderr)
                self.assertFalse(self.pilot_home.exists())
                self.assertFalse(self.codex_home.exists())
                self.assertFalse(self.xdg.exists())

    def test_the_help_lists_the_option(self):
        out = self.run_install("--help")
        self.assertIn("./install.sh --codex", out.stdout)
        self.assertIn("./install.sh --codex --uninstall", out.stdout)
        self.assertIn("$issue-pilot-<name>", out.stdout)

    def test_the_other_routes_are_what_they_were(self):
        self.run_install()
        self.assertFalse(self.codex_home.exists())
        self.run_install("--opencode")
        self.assertFalse(self.codex_home.exists())
        self.assertEqual(len(list(self.opencode.iterdir())), len(self.NAMES))

    def test_uninstall_removes_exactly_the_issue_pilot_skills_and_leaves_the_run_state(self):
        self.run_install("--codex")
        mine = [self.skills / f"issue-pilot-{n}" for n in self.NAMES]
        # things next to them that are not this script's
        (self.skills / "issue-pilot-no-skill-md").mkdir()
        (self.skills / "issue-pilot-no-skill-md" / "notes.txt").write_text("keep")
        (self.skills / "issue-pilot-a-file").write_text("keep")
        (self.skills / "other").mkdir()
        (self.skills / "other" / "SKILL.md").write_text("keep")
        state = self.pilot_home / "state" / "issues-run-x.json"
        state.parent.mkdir(parents=True)
        state.write_text("{}")
        out = self.run_install("--codex", "--uninstall")
        for path in mine:
            self.assertFalse(path.exists(), path)
        self.assertEqual(sorted(p.name for p in self.skills.iterdir()),
                         ["issue-pilot-a-file", "issue-pilot-no-skill-md", "other"])
        self.assertFalse(self.lib.exists())              # nothing else uses it
        self.assertTrue(state.exists())
        self.assertIn("removed 9 issue-pilot skills from %s" % self.skills, out.stdout)
        self.assertIn("left alone", out.stdout)

    def test_uninstall_with_nothing_installed_says_so_and_fails_not(self):
        out = self.run_install("--codex", "--uninstall")
        self.assertIn("removed 0 issue-pilot skills", out.stdout)

    def test_codex_uninstall_keeps_the_toolkit_while_claude_or_opencode_use_it(self):
        self.run_install()
        self.run_install("--codex")
        out = self.run_install("--codex", "--uninstall")
        self.assertTrue(self.lib.is_dir())
        self.assertIn("left %s: the Claude commands in" % self.lib, out.stdout)
        self.assertFalse(list(self.skills.glob("issue-pilot-*")))
        self.run_install("--uninstall")
        self.assertFalse(self.lib.exists())
        self.run_install("--opencode")
        self.run_install("--codex")
        out = self.run_install("--codex", "--uninstall")
        self.assertTrue(self.lib.is_dir())
        self.assertIn("the opencode commands in %s" % self.opencode, out.stdout)

    def test_the_other_two_uninstalls_keep_the_toolkit_while_the_codex_skills_use_it(self):
        self.run_install()
        self.run_install("--codex")
        out = self.run_install("--uninstall")
        self.assertTrue(self.lib.is_dir())
        self.assertTrue((self.skills / "issue-pilot-plan" / "SKILL.md").is_file())
        self.assertIn("left %s: the Codex skills in %s" % (self.lib, self.skills), out.stdout)
        self.run_install("--opencode")
        out = self.run_install("--opencode", "--uninstall")
        self.assertTrue(self.lib.is_dir())
        self.assertIn("the Codex skills in %s" % self.skills, out.stdout)
        self.assertTrue((self.lib / "hooks" / "require_request.py").is_file())

    def test_with_three_routes_installed_the_toolkit_goes_with_the_last_one(self):
        self.run_install()
        self.run_install("--opencode")
        self.run_install("--codex")
        out = self.run_install("--uninstall")
        self.assertIn("the opencode commands", out.stdout)
        self.assertIn("the Codex skills", out.stdout)
        self.run_install("--opencode", "--uninstall")
        self.assertTrue(self.lib.is_dir())
        self.run_install("--codex", "--uninstall")
        self.assertFalse(self.lib.exists())
        self.assertFalse(list(self.skills.glob("issue-pilot-*")))
        self.assertFalse(self.opencode.exists())

    def test_a_skills_directory_that_does_not_exist_is_no_error_to_uninstall(self):
        self.run_install()
        out = self.run_install("--codex", "--uninstall")
        self.assertEqual(out.returncode, 0)
        self.assertFalse(self.codex_home.exists())


if __name__ == "__main__":
    unittest.main()
