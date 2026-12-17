"""scripts/opencode_commands.py: the commands rendered for opencode, from commands/*.md.

Both routes use it -- `./install.sh --opencode` (plain files) and the opencode
plugin -- so what each transformation does, and that the plain-files output is
what it was before the code moved out of install.sh, are pinned here.
"""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
TOOL = ROOT / "scripts" / "opencode_commands.py"
PROMPTS = ROOT / "scripts" / "prompts"
NAMES = ("bug", "close", "fix", "init", "plan", "pr", "run", "status", "usage")
LIB = "/some/where/lib"


def reference_install(path, lib):
    """What install.sh --opencode wrote, before the code moved to the script.

    A copy of the inline Python that used to live in install.sh, kept here as the
    reference the new code is compared with: if this ever has to change, so does
    what users' installed commands look like, and that is a decision.
    """
    prompts = ROOT / "scripts" / "prompts"
    preamble = (prompts / "opencode-preamble.md").read_text().strip("\n")
    lines = path.read_text().split("\n")
    end = lines.index("---", 1)
    description = [l for l in lines[1:end] if l.startswith("description:")]
    body = "\n".join(lines[end + 1:]).lstrip("\n").replace("${CLAUDE_PLUGIN_ROOT}", lib)
    parts = [preamble]
    gate = prompts / f"opencode-gate-{path.stem}.md"
    if gate.exists():
        parts.append(gate.read_text().strip("\n").replace("{{LIB}}", lib))
    return "---\n%s\n---\n\n%s\n\n%s" % (description[0], "\n\n".join(parts), body)


def run(*args, check=True):
    out = subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True)
    if check and out.returncode != 0:
        raise AssertionError(out.stderr)
    return out


class Render(unittest.TestCase):

    def command(self, name):
        return ROOT / "commands" / f"{name}.md"

    def test_the_plain_files_output_is_what_install_sh_always_wrote(self):
        for name in NAMES:
            with self.subTest(command=name):
                self.assertEqual(run("render", "--root", LIB, str(self.command(name))).stdout,
                                 reference_install(self.command(name), LIB))

    def test_the_frontmatter_is_reduced_to_the_description(self):
        for name in NAMES:
            with self.subTest(command=name):
                text = run("render", "--root", LIB, str(self.command(name))).stdout
                lines = text.split("\n")
                self.assertEqual(lines[0], "---")
                self.assertTrue(lines[1].startswith("description: "))
                self.assertEqual(lines[2], "---")
                for gone in ("allowed-tools", "argument-hint"):
                    self.assertNotIn(gone, text)

    def test_the_plugin_root_is_replaced_everywhere(self):
        for name in NAMES:
            with self.subTest(command=name):
                text = run("render", "--root", LIB, str(self.command(name))).stdout
                self.assertNotIn("${CLAUDE_PLUGIN_ROOT}", text)
                source = self.command(name).read_text()
                self.assertGreaterEqual(text.count(LIB), source.count("${CLAUDE_PLUGIN_ROOT}"))

    def test_the_gate_is_in_plan_and_fix_only_and_no_gate_leaves_it_out(self):
        for name in NAMES:
            gated = run("render", "--root", LIB, str(self.command(name))).stdout
            plain = run("render", "--root", LIB, "--no-gate", str(self.command(name))).stdout
            with self.subTest(command=name):
                self.assertNotIn("require_request.py", plain)
                self.assertNotIn("exits with status 2", plain)
                if name in ("plan", "fix"):
                    self.assertIn('"%s/hooks/require_request.py" gate %s' % (LIB, name), gated)
                    self.assertNotEqual(gated, plain)
                else:
                    self.assertEqual(gated, plain)

    def test_no_gate_keeps_the_files_preamble(self):
        preamble = (PROMPTS / "opencode-preamble.md").read_text().strip()
        text = run("render", "--root", LIB, "--no-gate", str(self.command("plan"))).stdout
        self.assertIn(preamble, text)
        self.assertIn("No hook runs in opencode", text)

    def test_the_plugin_has_its_own_preamble_and_never_a_gate(self):
        files = (PROMPTS / "opencode-preamble.md").read_text().strip()
        plugin = (PROMPTS / "opencode-plugin-preamble.md").read_text().strip()
        self.assertNotEqual(files, plugin)
        for name in NAMES:
            with self.subTest(command=name):
                text = run("render", "--root", LIB, "--plugin", str(self.command(name))).stdout
                self.assertIn(plugin, text)
                self.assertNotIn(files, text)
                self.assertNotIn("No hook runs", text)
                self.assertNotIn("require_request.py", text)
                self.assertNotIn("exits with status 2", text)

    def test_the_plugin_preamble_says_the_check_was_already_made(self):
        plugin = (PROMPTS / "opencode-plugin-preamble.md").read_text()
        for needle in ("/issue-pilot/<name>", "`question`", "AskUserQuestion", "already made"):
            self.assertIn(needle, plugin)

    def test_the_body_follows_the_preamble_and_arguments_are_left_for_the_caller(self):
        text = run("render", "--root", LIB, "--plugin", str(self.command("run"))).stdout
        body = self.command("run").read_text().split("\n---\n", 1)[1].lstrip("\n")
        self.assertTrue(text.endswith(body.replace("${CLAUDE_PLUGIN_ROOT}", LIB)))
        self.assertIn("$ARGUMENTS", text)

    def test_a_file_with_no_frontmatter_or_no_description_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            bare = pathlib.Path(tmp) / "bare.md"
            bare.write_text("no frontmatter\n")
            out = run("render", "--root", LIB, str(bare), check=False)
            self.assertEqual(out.returncode, 1)
            self.assertIn("no frontmatter", out.stderr)
            empty = pathlib.Path(tmp) / "empty.md"
            empty.write_text("---\nargument-hint: x\n---\nbody\n")
            out = run("render", "--root", LIB, str(empty), check=False)
            self.assertEqual(out.returncode, 1)
            self.assertIn("exactly one description", out.stderr)


class Listing(unittest.TestCase):

    def listing(self, *args):
        return json.loads(run("list", "--root", LIB, *args).stdout)

    def test_one_entry_per_command_file_with_its_description(self):
        entries = self.listing("--plugin")
        self.assertEqual([e["name"] for e in entries], list(NAMES))
        for entry in entries:
            with self.subTest(command=entry["name"]):
                source = (ROOT / "commands" / (entry["name"] + ".md")).read_text()
                line = [l for l in source.split("\n") if l.startswith("description:")][0]
                value = line[len("description:"):].strip().strip('"')
                self.assertEqual(entry["description"], value)
                self.assertTrue(entry["description"])

    def test_a_quoted_description_is_unquoted(self):
        pr = [e for e in self.listing("--plugin") if e["name"] == "pr"][0]
        self.assertFalse(pr["description"].startswith('"'))
        self.assertFalse(pr["description"].endswith('"'))
        with tempfile.TemporaryDirectory() as tmp:
            for text, wanted in (('"a \\"b\\": c"', 'a "b": c'), ("'it''s'", "it's"), ("plain: yes", "plain: yes")):
                (pathlib.Path(tmp) / "x.md").write_text("---\ndescription: %s\n---\nbody\n" % text)
                self.assertEqual(self.listing("--plugin", tmp)[0]["description"], wanted)

    def test_the_body_is_the_preamble_and_the_command_without_frontmatter(self):
        plugin = (PROMPTS / "opencode-plugin-preamble.md").read_text().strip("\n")
        for entry in self.listing("--plugin"):
            with self.subTest(command=entry["name"]):
                self.assertTrue(entry["body"].startswith(plugin + "\n\n"))
                self.assertFalse(entry["body"].startswith("---"))
                self.assertNotIn("${CLAUDE_PLUGIN_ROOT}", entry["body"])
                self.assertNotIn("allowed-tools", entry["body"])

    def test_without_plugin_the_gate_is_there_and_with_no_gate_it_is_not(self):
        gated = {e["name"]: e["body"] for e in self.listing()}
        plain = {e["name"]: e["body"] for e in self.listing("--no-gate")}
        self.assertIn("require_request.py", gated["plan"])
        self.assertNotIn("require_request.py", plain["plan"])

    def test_the_commands_directory_is_the_one_next_to_the_script_by_default(self):
        self.assertEqual(self.listing(), self.listing(str(ROOT / "commands")))

    def test_a_missing_directory_is_an_error_and_an_empty_one_an_empty_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self.listing("--plugin", tmp), [])
            out = run("list", "--root", LIB, "--plugin", os.path.join(tmp, "nope"), check=False)
            self.assertEqual(out.returncode, 1)
            self.assertIn("nope", out.stderr)
            self.assertEqual(out.stdout, "")


if __name__ == "__main__":
    unittest.main()
