r"""notes_scan.py: what counts as a note in the tracked files.

Real script, throwaway repository.  The marker is a literal string -- `\COMMENT{`
is one that a regular expression would choke on -- and the scan is line-based.
"""
import json
import unittest

from support import PilotTestCase

MARKER = "\\COMMENT{"
DOCUMENT = (
    "\\documentclass{article}\n"
    "\\newcommand{\\COMMENT}[1]{\\textcolor{red}{[#1]}}\n"
    "\\begin{document}\n"
    "First paragraph. \\COMMENT{split this paragraph in two}\n"
    "Second paragraph.\n"
    "\\COMMENT{rewrite the\n  conclusion}\n"
    "\\end{document}\n")


class NotesScan(PilotTestCase):
    def setUp(self):
        super().setUp()
        self.configure()

    def configure(self, **extra):
        cfg = {"test_command": "true", "base_branch": "main", "notes_marker": MARKER}
        cfg.update(extra)
        self.write_config(cfg)

    def commit(self, name, text, binary=False):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if binary:
            path.write_bytes(text)
        else:
            path.write_text(text)
        self._git("add", name)
        self._git("commit", "-qm", "add " + name)

    def scan(self, *args, check=True):
        return self.run_script("notes_scan.py", "list", *args, check=check)

    def notes(self, *args):
        return json.loads(self.scan(*args).stdout)

    def test_it_lists_every_occurrence_with_path_line_and_text(self):
        self.commit("paper.tex", DOCUMENT)
        self.assertEqual(self.notes(), [
            {"path": "paper.tex", "line": 4,
             "text": "First paragraph. \\COMMENT{split this paragraph in two}"},
            {"path": "paper.tex", "line": 6, "text": "\\COMMENT{rewrite the"},
        ])

    def test_the_definition_of_the_marker_is_not_a_note(self):
        self.commit("preamble.tex", "\\newcommand{\\COMMENT}[1]{\\textcolor{red}{[#1]}}\n")
        self.assertEqual(self.notes(), [])
        self.assertEqual(self.scan().returncode, 0)

    def test_no_notes_is_an_empty_array_and_exit_0(self):
        out = self.scan()
        self.assertEqual((out.returncode, json.loads(out.stdout)), (0, []))

    def test_order_is_by_path_then_line(self):
        self.commit("b.tex", "x\n\\COMMENT{b2}\n\\COMMENT{b3}\n")
        self.commit("a/z.tex", "\\COMMENT{a}\n")
        self.assertEqual([(n["path"], n["line"]) for n in self.notes()],
                         [("a/z.tex", 1), ("b.tex", 2), ("b.tex", 3)])

    def test_the_configuration_file_and_the_local_issues_are_not_scanned(self):
        # setUp committed the configuration, which quotes the marker: it must not count.
        self.assertIn(".issue-pilot.json", self.git("ls-files"))
        self.commit("issues/0001-first.md", "Attend the `\\COMMENT{x}` notes.\n")
        # With the github tracker only the configuration is out, so the issue counts.
        self.assertEqual([n["path"] for n in self.notes()], ["issues/0001-first.md"])
        self.configure(tracker="local")
        self.assertEqual(self.notes(), [])
        self.commit("elsewhere/notes.md", "\\COMMENT{kept}\n")
        self.assertEqual([n["path"] for n in self.notes()], ["elsewhere/notes.md"])

    def test_with_the_github_tracker_issues_dir_is_an_ordinary_directory(self):
        self.commit("issues/0001-first.md", "\\COMMENT{x}\n")
        self.assertEqual([n["path"] for n in self.notes()], ["issues/0001-first.md"])

    def test_a_custom_issues_dir_is_excluded(self):
        self.configure(tracker="local", issues_dir="docs/tickets")
        self.commit("docs/tickets/0001-a.md", "\\COMMENT{x}\n")
        self.commit("issues/0001-a.md", "\\COMMENT{y}\n")
        self.assertEqual([n["path"] for n in self.notes()], ["issues/0001-a.md"])

    def test_untracked_and_binary_files_yield_nothing(self):
        (self.repo / "untracked.tex").write_text("\\COMMENT{x}\n")
        self.commit("blob.bin", b"\x00\x01\\COMMENT{x}\x00\n", binary=True)
        self.assertEqual(self.notes(), [])

    def test_a_ref_is_read_without_checking_it_out(self):
        self._git("branch", "work")
        self._git("checkout", "-q", "work")
        self.commit("paper.tex", DOCUMENT)
        self._git("checkout", "-q", "main")
        self.assertEqual(self.notes(), [])
        self.assertEqual(len(self.notes("--ref", "work")), 2)
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD"), "main")
        self.assertFalse((self.repo / "paper.tex").exists())

    def test_an_unknown_ref_fails_with_a_message(self):
        out = self.scan("--ref", "nope", check=False)
        self.assertEqual(out.returncode, 1)
        self.assertIn("notes_scan", out.stderr)

    def test_without_a_marker_it_exits_3_and_says_so(self):
        self.write_config({"test_command": "true", "base_branch": "main"})
        out = self.scan(check=False)
        self.assertEqual(out.returncode, 3)
        self.assertIn("notes_marker is not set", out.stderr)

    def test_a_marker_with_regular_expression_characters_is_literal(self):
        self.configure(notes_marker="a.c(")
        self.commit("t.txt", "abc(\na.c( here\nxa.c(\n")
        self.assertEqual([n["line"] for n in self.notes()], [2, 3])

    def test_a_marker_starting_with_a_dash_is_not_an_option(self):
        self.configure(notes_marker="--note")
        self.commit("t.txt", "nothing\n--note: fix this\n")
        self.assertEqual([n["line"] for n in self.notes()], [2])

    def test_a_broken_configuration_is_a_failure_not_a_pass(self):
        (self.repo / ".issue-pilot.json").write_text("{not json")
        self.assertEqual(self.scan(check=False).returncode, 1)

    def test_text_with_colons_and_unicode_survives(self):
        self.commit("a:b.tex", "x\n\\COMMENT{añade: 12:30 aquí}\n")
        self.assertEqual(self.notes(), [{"path": "a:b.tex", "line": 2,
                                          "text": "\\COMMENT{añade: 12:30 aquí}"}])


if __name__ == "__main__":
    unittest.main()
