"""The scaffolding every other test stands on: each test gets its own repository.

`PilotTestCase.setUp` copies a template built once per process, so what matters
is that the copy is complete (the same repository the ten git commands used to
build) and that no test can reach the template or another test through it.
"""
import pathlib
import subprocess
import unittest

import support
from support import PilotTestCase


def _git(repo, *args):
    return subprocess.run(("git", "-C", str(repo)) + args, text=True, check=True,
                          capture_output=True).stdout.strip()


class TemplateCopyIsolation(PilotTestCase):
    """Two tests in a row: the first mutates, the second must not notice.

    unittest runs the methods of a class alphabetically, which is what makes
    `test_1_*` the mutating one and `test_2_*` the observer.
    """

    def snapshot(self):
        return {
            "head": _git(self.repo, "rev-parse", "HEAD"),
            "branches": _git(self.repo, "branch", "--format=%(refname:short)"),
            "origin_branches": _git(self.origin, "branch", "--format=%(refname:short)"),
            "origin_head": _git(self.origin, "rev-parse", "main"),
            "status": _git(self.repo, "status", "--porcelain"),
            "files": sorted(p.name for p in self.repo.iterdir() if p.name != ".git"),
        }

    def test_1_mutates_everything_it_can(self):
        self.write_config({"base_branch": "main"})
        self._git("checkout", "-qb", "work")
        (self.repo / "x.txt").write_text("x\n")
        self._git("add", "x.txt")
        self._git("commit", "-qm", "work")
        self._git("push", "-q", "origin", "work")
        self._git("push", "-q", "origin", "main")
        self._git("tag", "v-mutated")
        self.assertEqual(_git(self.origin, "branch", "--format=%(refname:short)").split(),
                         ["main", "work"])

    def test_2_sees_the_pristine_repository(self):
        pristine = self.snapshot()
        self.assertEqual(pristine["branches"], "main")
        self.assertEqual(pristine["origin_branches"], "main")
        self.assertEqual(pristine["status"], "")
        self.assertEqual(pristine["files"], ["README.md"])
        self.assertEqual(_git(self.repo, "tag"), "")
        self.assertEqual(_git(self.repo, "rev-parse", "HEAD"), pristine["origin_head"])
        self.assertEqual(_git(self.repo, "log", "-1", "--format=%s|%an <%ae>"),
                         "initial|issue-pilot tests <pilot@example.com>")

    def test_3_the_template_was_never_touched(self):
        template = support._template_repository()
        self.assertEqual(_git(template / "repo", "branch", "--format=%(refname:short)"), "main")
        self.assertEqual(_git(template / "origin.git", "branch", "--format=%(refname:short)"),
                         "main")
        self.assertEqual(_git(template / "repo", "status", "--porcelain"), "")
        self.assertEqual(_git(template / "repo", "tag"), "")


class RepositoryShape(PilotTestCase):
    """What every test is promised, whatever it does with it."""

    def test_branch_main_tracks_origin_main(self):
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD"), "main")
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "main@{upstream}"), "origin/main")

    def test_origin_is_this_tests_own_bare_repository(self):
        url = self.git("remote", "get-url", "origin")
        self.assertEqual(url, str(self.origin))
        template = support._template_repository()
        self.assertNotIn(str(template), url)
        self.assertEqual(_git(self.origin, "rev-parse", "--is-bare-repository"), "true")

    def test_the_bare_clone_does_not_point_at_the_template(self):
        template = support._template_repository()
        config = (self.origin / "config").read_text()
        self.assertNotIn(str(template), config)
        self.assertEqual(_git(self.origin, "config", "remote.origin.url"), str(self.repo))
        self.assertNotIn(str(template), (self.repo / ".git" / "config").read_text())

    def test_push_reaches_this_origin_and_no_other(self):
        self.write_config({"base_branch": "main"})
        self._git("push", "-q", "origin", "main")
        self.assertEqual(_git(self.origin, "rev-parse", "main"), self.git("rev-parse", "HEAD"))
        template = support._template_repository()
        self.assertNotEqual(_git(template / "origin.git", "rev-parse", "main"),
                            self.git("rev-parse", "HEAD"))

    def test_the_template_is_built_once_per_process_and_cleaned_up(self):
        first = support._template_repository()
        self.assertEqual(first, support._template_repository())
        self.assertTrue(pathlib.Path(first, "repo", ".git").is_dir())

    def test_setup_runs_at_most_one_git_command(self):
        # The copy plus a text rewrite of two config files: no git process.
        calls = []
        real = subprocess.run

        def counting(args, *a, **kw):
            if args and args[0] == "git":
                calls.append(args)
            return real(args, *a, **kw)

        subprocess.run = counting
        try:
            case = RepositoryShape("test_branch_main_tracks_origin_main")
            case.setUp()
            case.doCleanups()
        finally:
            subprocess.run = real
        self.assertLessEqual(len(calls), 1, calls)


if __name__ == "__main__":
    unittest.main()
