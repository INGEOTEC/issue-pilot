"""scripts/codex_commands.py: the commands rendered as Codex CLI skills, from commands/*.md.

Also the files of the Codex plugin (manifest, the hooks file; no catalog: it is in
INGEOTEC/plugins) and
the committed `codex/skills/`, which must be byte for byte what the generator
writes.  Nothing here starts a real `codex`.
"""
import filecmp
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
TOOL = ROOT / "scripts" / "codex_commands.py"
PROMPTS = ROOT / "scripts" / "prompts"
NAMES = ("bug", "close", "fix", "init", "plan", "pr", "run", "status", "usage")
LIB = "/some/where/lib"


def run(*args, check=True):
    out = subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True)
    if check and out.returncode != 0:
        raise AssertionError(out.stderr)
    return out


def command(name):
    return ROOT / "commands" / f"{name}.md"


def frontmatter(text):
    """(dict of the frontmatter's lines, the rest) of a rendered SKILL.md."""
    lines = text.split("\n")
    assert lines[0] == "---", text[:80]
    end = lines.index("---", 1)
    fields = {}
    for line in lines[1:end]:
        key, _, value = line.partition(": ")
        fields[key] = json.loads(value) if value.startswith('"') else value
    return fields, "\n".join(lines[end + 1:])


class Render(unittest.TestCase):

    def plugin(self, name):
        return run("render", "--plugin", str(command(name))).stdout

    def files(self, name):
        return run("render", "--root", LIB, str(command(name))).stdout

    def test_the_frontmatter_is_the_name_and_the_description_only(self):
        for name in NAMES:
            for text in (self.plugin(name), self.files(name)):
                with self.subTest(command=name):
                    fields, _ = frontmatter(text)
                    self.assertEqual(list(fields), ["name", "description"])
                    self.assertEqual(fields["name"], "issue-pilot-" + name)
                    for gone in ("allowed-tools", "argument-hint"):
                        self.assertNotIn(gone, text.split("\n---\n", 1)[0])

    def test_the_description_is_the_commands_and_says_to_use_it_by_name_only(self):
        for name in NAMES:
            with self.subTest(command=name):
                fields, _ = frontmatter(self.plugin(name))
                source = command(name).read_text()
                line = [l for l in source.split("\n") if l.startswith("description:")][0]
                original = line[len("description:"):].strip().strip('"').rstrip(".")
                self.assertTrue(fields["description"].startswith(original))
                self.assertTrue(fields["description"].endswith(
                    "An issue-pilot command: use it only when the user invokes "
                    "$issue-pilot-%s by name." % name))
                self.assertNotIn("..", fields["description"])

    def test_the_description_is_quoted_so_a_colon_or_a_quote_survives(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "odd.md"
            path.write_text('---\ndescription: say "hi": now.\n---\nbody\n')
            text = run("render", "--plugin", str(path)).stdout
            fields, _ = frontmatter(text)
            self.assertEqual(fields["description"],
                             'say "hi": now. An issue-pilot command: use it only when the '
                             'user invokes $issue-pilot-odd by name.')

    def test_the_three_replacements(self):
        for name in NAMES:
            for text in (self.plugin(name), self.files(name)):
                with self.subTest(command=name):
                    self.assertNotIn("${CLAUDE_PLUGIN_ROOT}", text)
                    self.assertNotIn("$ARGUMENTS", text)
                    self.assertNotIn("/issue-pilot:", text)
        source = command("fix").read_text()
        text = self.plugin("fix")
        self.assertIn("`/issue-pilot:plan $ARGUMENTS`", source)
        self.assertIn("`$issue-pilot-plan <the request>`", text)
        self.assertEqual(text.count("<the request>") - self.preamble_mentions("plugin"),
                         source.count("$ARGUMENTS"))

    def preamble_mentions(self, mode):
        name = "codex-plugin-preamble.md" if mode == "plugin" else "codex-preamble.md"
        return (PROMPTS / name).read_text().count("<the request>")

    def test_the_root_is_a_placeholder_in_plugin_mode_and_the_path_given_otherwise(self):
        preamble = (PROMPTS / "codex-plugin-preamble.md").read_text()
        for name in NAMES:
            source = command(name).read_text()
            with self.subTest(command=name):
                plugin, files = self.plugin(name), self.files(name)
                self.assertNotIn(LIB, plugin)
                self.assertNotIn("<ISSUE_PILOT_ROOT>", files)
                uses = source.count("${CLAUDE_PLUGIN_ROOT}")
                if name in ("run", "fix"):
                    self.assertEqual(files.count(LIB), plugin.count("<ISSUE_PILOT_ROOT>")
                                     - preamble.count("<ISSUE_PILOT_ROOT>"))
                else:
                    self.assertGreaterEqual(files.count(LIB), uses)
                if uses:
                    self.assertIn("<ISSUE_PILOT_ROOT>/scripts/", plugin)

    def test_the_two_preambles_and_where_they_go(self):
        files = (PROMPTS / "codex-preamble.md").read_text().strip()
        plugin = (PROMPTS / "codex-plugin-preamble.md").read_text().strip()
        self.assertNotEqual(files, plugin)
        for name in NAMES:
            with self.subTest(command=name):
                _, text = frontmatter(self.plugin(name))
                self.assertTrue(text.lstrip("\n").startswith(plugin))
                self.assertNotIn(files, text)
                _, text = frontmatter(self.files(name))
                self.assertTrue(text.lstrip("\n").startswith(files))
                self.assertNotIn(plugin, text)

    def test_the_preambles_say_what_differs_in_codex(self):
        for name in ("codex-preamble.md", "codex-plugin-preamble.md"):
            text = (PROMPTS / name).read_text()
            for needle in ("Codex CLI", "`$issue-pilot-<name>`", "AskUserQuestion",
                           "plain-text message", "<the request>", "hook"):
                self.assertIn(needle, text, name)
            self.assertNotIn("opencode", text)
            # The preamble must not carry the very spelling it tells the model to replace.
            self.assertNotIn("/issue-pilot:", text)
            self.assertNotIn("$ARGUMENTS", text)
            self.assertNotIn("${CLAUDE_PLUGIN_ROOT}", text)

    def test_the_plugin_preamble_tells_how_to_find_the_toolkit(self):
        text = (PROMPTS / "codex-plugin-preamble.md").read_text()
        for needle in ("<ISSUE_PILOT_ROOT>", "absolute path of this `SKILL.md`",
                       'test -f "<ISSUE_PILOT_ROOT>/scripts/pilot_config.py"'):
            self.assertIn(needle, text)
        self.assertNotIn("<ISSUE_PILOT_ROOT>", (PROMPTS / "codex-preamble.md").read_text())

    def test_the_gate_is_in_plan_and_fix_only_in_both_modes(self):
        for name in NAMES:
            for mode, text, root in (("plugin", self.plugin(name), "<ISSUE_PILOT_ROOT>"),
                                     ("files", self.files(name), LIB)):
                with self.subTest(command=name, mode=mode):
                    if name in ("plan", "fix"):
                        self.assertIn('python3 "%s/hooks/require_request.py" gate %s'
                                      % (root, name), text)
                        self.assertIn("exits with status 2", text)
                        self.assertIn("in Codex these commands are typed `$issue-pilot-<name>`",
                                      text)
                        self.assertNotIn("{{LIB}}", text)
                        self.assertNotIn("opencode", text)
                    else:
                        self.assertNotIn("require_request.py", text)
                        self.assertNotIn("exits with status 2", text)

    def test_the_gate_comes_after_the_preamble_and_before_the_body(self):
        for name in ("plan", "fix"):
            text = self.plugin(name)
            self.assertLess(text.index("This command runs in Codex CLI"),
                            text.index("Before anything else, run this check"))
            self.assertLess(text.index("Before anything else, run this check"),
                            text.index("%s: <the request>" % ("Write the implementation issue for"
                                                              if name == "plan"
                                                              else "Record a review fix for")))

    def test_the_gate_never_puts_the_requests_text_on_a_command_line(self):
        for name in ("plan", "fix"):
            gate = (PROMPTS / f"codex-gate-{name}.md").read_text()
            self.assertIn("Never put the text of the request on that command line", gate)
            for block in re.findall(r"```\n(.*?)\n```", gate, re.S):
                self.assertNotIn("<the request>", block)
                self.assertNotIn("$ARGUMENTS", block)
                self.assertTrue(block.startswith("python3 "))

    def test_the_gate_flags_are_those_of_the_commands(self):
        plan = (PROMPTS / "codex-gate-plan.md").read_text()
        for flag in ("--force", "--aside", "--update", "--text"):
            self.assertIn(flag, plan)
        self.assertIn("gate fix [--text]", (PROMPTS / "codex-gate-fix.md").read_text())

    def test_in_plain_files_mode_every_script_a_skill_names_exists_under_the_root(self):
        for name in NAMES:
            text = self.files(name)
            with self.subTest(command=name):
                for relative in re.findall(re.escape(LIB) + r"/([A-Za-z0-9_./-]+)", text):
                    relative = relative.rstrip(".")
                    self.assertTrue((ROOT / relative).is_file(), relative)

    def test_in_plugin_mode_every_script_a_skill_names_exists_in_the_repository(self):
        for name in NAMES:
            text = self.plugin(name)
            with self.subTest(command=name):
                for relative in re.findall(r"<ISSUE_PILOT_ROOT>/([A-Za-z0-9_./-]+)", text):
                    relative = relative.rstrip(".")
                    self.assertTrue((ROOT / relative).is_file(), relative)

    def test_the_body_comes_last_and_is_the_command_without_its_frontmatter(self):
        text = self.plugin("status")
        body = command("status").read_text().split("\n---\n", 1)[1].lstrip("\n")
        body = body.replace("${CLAUDE_PLUGIN_ROOT}", "<ISSUE_PILOT_ROOT>")
        body = body.replace("$ARGUMENTS", "<the request>")
        body = re.sub(r"/issue-pilot:([a-z]+)", r"$issue-pilot-\1", body)
        self.assertTrue(text.endswith(body))

    def test_detached_skills_relay_the_launchers_completion_mode(self):
        for name in ("run", "fix"):
            for render in (self.plugin, self.files):
                with self.subTest(name=name, render=render.__name__):
                    text = render(name)
                    self.assertIn("issues_run.sh", text)
                    self.assertIn("--detach", text)
                    self.assertIn("completion mode printed by the\ncommand", text)
                    self.assertIn("$issue-pilot-status", text)
                    for obsolete in ("run_in_background", "issues_state.py\" wait",
                                     "get watch", "When the wait was", "harness wakes"):
                        self.assertNotIn(obsolete, text)

    def test_a_file_with_no_frontmatter_or_no_description_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            bare = pathlib.Path(tmp) / "bare.md"
            bare.write_text("no frontmatter\n")
            out = run("render", "--plugin", str(bare), check=False)
            self.assertEqual(out.returncode, 1)
            self.assertIn("no frontmatter", out.stderr)
            self.assertEqual(out.stdout, "")
            empty = pathlib.Path(tmp) / "empty.md"
            empty.write_text("---\nargument-hint: x\n---\nbody\n")
            out = run("render", "--root", LIB, str(empty), check=False)
            self.assertEqual(out.returncode, 1)
            self.assertIn("exactly one description", out.stderr)

    def test_a_mode_is_required_and_the_two_are_exclusive(self):
        self.assertNotEqual(run("render", str(command("plan")), check=False).returncode, 0)
        self.assertNotEqual(run("render", "--plugin", "--root", LIB, str(command("plan")),
                                check=False).returncode, 0)


class Write(unittest.TestCase):

    def test_nine_skills_named_issue_pilot_dash_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            run("write", "--plugin", tmp)
            self.assertEqual(sorted(os.listdir(tmp)), ["issue-pilot-" + n for n in NAMES])
            for name in NAMES:
                skill = pathlib.Path(tmp) / ("issue-pilot-" + name) / "SKILL.md"
                self.assertEqual(skill.read_text(), run("render", "--plugin",
                                                        str(command(name))).stdout)
                fields, _ = frontmatter(skill.read_text())
                self.assertEqual(fields["name"], "issue-pilot-" + name)
                self.assertTrue(fields["description"])

    def test_it_creates_the_destination_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = pathlib.Path(tmp) / "a" / "b"
            run("write", "--root", LIB, str(dest))
            first = {p: p.read_text() for p in dest.rglob("SKILL.md")}
            run("write", "--root", LIB, str(dest))
            self.assertEqual({p: p.read_text() for p in dest.rglob("SKILL.md")}, first)
            self.assertEqual(len(first), len(NAMES))

    def test_a_skill_whose_command_is_gone_is_removed_and_other_things_are_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = pathlib.Path(tmp)
            (dest / "issue-pilot-old").mkdir()
            (dest / "issue-pilot-old" / "SKILL.md").write_text("stale")
            (dest / "other-skill").mkdir()
            (dest / "other-skill" / "SKILL.md").write_text("not ours")
            (dest / "issue-pilot-notes.txt").write_text("a file, not a skill")
            run("write", "--plugin", tmp)
            self.assertFalse((dest / "issue-pilot-old").exists())
            self.assertEqual((dest / "other-skill" / "SKILL.md").read_text(), "not ours")
            self.assertTrue((dest / "issue-pilot-notes.txt").exists())
            self.assertTrue((dest / "issue-pilot-plan" / "SKILL.md").exists())

    def test_list_gives_the_nine_names(self):
        self.assertEqual(json.loads(run("list").stdout), ["issue-pilot-" + n for n in NAMES])

    def test_a_missing_destination_argument_is_an_error(self):
        self.assertNotEqual(run("write", "--plugin", check=False).returncode, 0)


class CommittedSkills(unittest.TestCase):

    def test_codex_skills_is_what_the_generator_writes(self):
        committed = ROOT / "codex" / "skills"
        with tempfile.TemporaryDirectory() as tmp:
            run("write", "--plugin", tmp)
            fresh = sorted(str(p.relative_to(tmp)) for p in pathlib.Path(tmp).rglob("*")
                           if p.is_file())
            have = sorted(str(p.relative_to(committed)) for p in committed.rglob("*")
                          if p.is_file())
            self.assertEqual(have, fresh, "run: python3 scripts/codex_commands.py write "
                                          "--plugin codex/skills")
            self.assertEqual(len(fresh), len(NAMES))
            for relative in fresh:
                self.assertTrue(filecmp.cmp(committed / relative, pathlib.Path(tmp) / relative,
                                            shallow=False),
                                "%s is stale: run python3 scripts/codex_commands.py write "
                                "--plugin codex/skills" % relative)


class PluginFiles(unittest.TestCase):

    def load(self, relative):
        return json.loads((ROOT / relative).read_text())

    def test_the_two_json_files_parse(self):
        for relative in (".codex-plugin/plugin.json", "codex/hooks.json"):
            with self.subTest(file=relative):
                self.assertIsInstance(self.load(relative), dict)

    def test_the_manifest_repeats_the_claude_manifest(self):
        claude, codex = self.load(".claude-plugin/plugin.json"), self.load(".codex-plugin/plugin.json")
        for key in ("name", "version", "description", "author", "homepage", "repository",
                    "license", "keywords"):
            with self.subTest(key=key):
                self.assertEqual(codex[key], claude[key])

    def test_the_manifest_names_the_skills_and_the_empty_hooks_and_they_exist(self):
        codex = self.load(".codex-plugin/plugin.json")
        self.assertEqual(codex["skills"], "./codex/skills/")
        self.assertEqual(codex["hooks"], "./codex/hooks.json")
        self.assertTrue((ROOT / codex["skills"]).is_dir())
        self.assertTrue((ROOT / codex["hooks"]).is_file())
        self.assertEqual(codex["interface"], {
            "displayName": "issue-pilot",
            "shortDescription": "Implements your issues one by one, unattended",
            "category": "Developer Tools"})

    def test_codex_hooks_are_the_two_commands_and_not_claudes(self):
        # codex/hooks.json is what the manifest's "hooks" names, so Codex does not pick up
        # hooks/hooks.json (Claude's) by itself.  Issue 98 shipped it empty; issue 101
        # fills it.  Codex sets no variable for a hook, so each command says on its
        # own line that Codex launched it.
        hooks = self.load("codex/hooks.json")["hooks"]
        self.assertEqual(sorted(hooks), ["PreToolUse", "UserPromptSubmit"])
        (guard,), (prompt,) = hooks["PreToolUse"], hooks["UserPromptSubmit"]
        self.assertEqual(guard["matcher"], "*")
        (guard_hook,), (prompt_hook,) = guard["hooks"], prompt["hooks"]
        self.assertEqual(guard_hook["type"], "command")
        self.assertEqual(guard_hook["command"],
                         'ISSUE_PILOT_ENGINE=codex bash "${PLUGIN_ROOT}/hooks/usage-guard.sh"')
        self.assertEqual(guard_hook["timeout"], 21600)
        self.assertEqual(prompt_hook["type"], "command")
        self.assertEqual(prompt_hook["command"],
                         'python3 "${PLUGIN_ROOT}/hooks/require_request.py" --host codex')
        self.assertEqual(prompt_hook["timeout"], 10)
        text = (ROOT / "codex" / "hooks.json").read_text()
        self.assertNotIn("CLAUDE_PLUGIN_ROOT", text)
        for command in (guard_hook["command"], prompt_hook["command"]):
            script = re.search(r'\$\{PLUGIN_ROOT\}/(hooks/[\w.-]+)', command).group(1)
            self.assertTrue((ROOT / script).is_file(), script)
        self.assertTrue(self.load("hooks/hooks.json")["hooks"], "Claude's hooks are not this file")

    def test_the_other_hosts_are_untouched(self):
        self.assertEqual(sorted(self.load("hooks/hooks.json")["hooks"]),
                         ["PreToolUse", "UserPromptSubmit"])
        self.assertFalse((ROOT / "skills").exists(), "a root skills/ would change Claude Code")

    def test_this_repository_holds_no_catalog_of_any_host(self):
        # The catalog lives in INGEOTEC/plugins, one for every host that uses one (0.16.1
        # removed the one 0.16.0 had put here for Codex, and the old one of Claude Code and
        # Copilot CLI); two catalogs named alike cannot be added at once.
        message = "the catalog lives in INGEOTEC/plugins, not in this repository"
        for name in (".agents/plugins/marketplace.json", ".claude-plugin/marketplace.json"):
            self.assertFalse((ROOT / name).exists(), f"{name}: {message}")
        self.assertFalse((ROOT / ".agents").exists(), f"no .agents/ here: {message}")
        found = []
        for folder, subfolders, files in os.walk(ROOT):
            subfolders[:] = [name for name in subfolders if name not in (".git", "node_modules")]
            found += [os.path.join(folder, name) for name in files if name == "marketplace.json"]
        self.assertEqual(found, [], f"{message}: {found}")


if __name__ == "__main__":
    unittest.main()
