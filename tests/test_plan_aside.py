"""Planning in a separate tree of the base branch (`plan_aside.sh`, /issue-pilot:plan --aside).

The tree must be at the tip of origin/<base>, detached, outside the way of the
main working tree (which may be on a run's branch and dirty), and cleaned up.
"""
import pathlib
import subprocess
import unittest

from support import SCRIPTS, PilotTestCase

HELPER = SCRIPTS / "plan_aside.sh"


class AsideCase(PilotTestCase):
    def setUp(self):
        super().setUp()
        self.write_config({"test_command": "true"})
        self._git("push", "-q", "origin", "main")
        self.tree = pathlib.Path(self.git("rev-parse", "--absolute-git-dir")) / "issue-pilot" / "plan-tree"

    def aside(self, command="create", check=True, cwd=None):
        out = subprocess.run(["bash", str(HELPER), command], cwd=cwd or self.repo,
                             capture_output=True, text=True, env=self.env)
        if check and out.returncode != 0:
            self.fail(f"plan_aside.sh {command} failed ({out.returncode}):\n{out.stderr}")
        return out

    def in_tree(self, *args):
        return subprocess.run(("git",) + args, cwd=self.tree, text=True,
                              capture_output=True).stdout.strip()

    def land_on_origin(self, name, body="only on origin\n"):
        other = pathlib.Path(self.tmp.name) / ("other-" + name)
        subprocess.run(["git", "clone", "-q", str(self.origin), str(other)],
                       check=True, capture_output=True)
        (other / name).write_text(body)
        for cmd in (["git", "-c", "user.email=o@x", "-c", "user.name=o", "add", name],
                    ["git", "-c", "user.email=o@x", "-c", "user.name=o", "commit", "-qm", name],
                    ["git", "push", "-q", "origin", "HEAD:main"]):
            subprocess.run(cmd, cwd=other, check=True, capture_output=True)

    def snapshot(self):
        """What the main working tree is, to compare before and after."""
        return {"head": self.git("rev-parse", "HEAD"),
                "branch": self.git("rev-parse", "--abbrev-ref", "HEAD"),
                "status": self.git("status", "--porcelain"),
                "stash": self.git("stash", "list"),
                "branches": self.git("branch", "--format=%(refname) %(objectname)")}

    def worktrees(self):
        return [line for line in self.git("worktree", "list", "--porcelain").splitlines()
                if line.startswith("worktree ")]


class Create(AsideCase):
    def test_from_a_dirty_feature_branch_the_main_tree_is_left_exactly_as_it_was(self):
        self.land_on_origin("upstream.txt")
        self._git("checkout", "-q", "-b", "issues-7-8")
        (self.repo / "run.txt").write_text("the run's work\n")
        self._git("add", "run.txt")
        self._git("commit", "-qm", "run work")
        (self.repo / "run.txt").write_text("edited, not committed\n")
        (self.repo / "scratch.txt").write_text("untracked\n")
        self._git("add", "-N", "scratch.txt")
        before = self.snapshot()
        content = (self.repo / "run.txt").read_text()

        out = self.aside()
        self.assertEqual(self.snapshot(), before)
        self.assertEqual((self.repo / "run.txt").read_text(), content)
        self.assertFalse((self.repo / "upstream.txt").exists())

        lines = out.stdout.splitlines()
        self.assertEqual(lines, [str(self.tree), self.git("rev-parse", "origin/main")])
        # origin's commit, which the local main lacks (create fetched it).
        self.assertNotEqual(self.git("rev-parse", "main"), lines[1])
        self.assertTrue((self.tree / "upstream.txt").exists())
        self.assertFalse((self.tree / "run.txt").exists())
        self.assertEqual(self.in_tree("rev-parse", "--abbrev-ref", "HEAD"), "HEAD")
        self.assertEqual(self.in_tree("rev-parse", "HEAD"), lines[1])
        self.assertIn("(aside, in %s)" % self.tree, out.stderr)
        self.assertIn(lines[1][:7], out.stderr)
        self.assertIn("on main at", out.stderr)

    def test_no_branch_is_locked_so_the_base_can_still_be_checked_out_in_the_main_tree(self):
        self._git("checkout", "-q", "-b", "issues-7-8")
        self.aside()
        self.assertTrue(self.tree.is_dir())
        self.assertEqual(self.git("branch", "--list", "main").strip().lstrip("* "), "main")
        self._git("checkout", "-q", "main")
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD"), "main")

    def test_the_tree_is_inside_the_git_directory_and_git_status_does_not_see_it(self):
        self.aside()
        self.assertTrue(str(self.tree).startswith(self.git("rev-parse", "--absolute-git-dir")))
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_an_unreachable_origin_is_an_error_and_makes_no_tree(self):
        self._git("remote", "set-url", "origin", str(self.repo.parent / "gone.git"))
        out = self.aside(check=False)
        self.assertEqual(out.returncode, 1)
        self.assertIn("could not fetch", out.stderr)
        self.assertFalse(self.tree.exists())

    def test_a_clean_leftover_tree_is_replaced(self):
        first = self.aside().stdout.splitlines()[1]
        ignored = self.tree / "build.log"
        self.land_on_origin("later.txt")
        out = self.aside()
        second = out.stdout.splitlines()[1]
        self.assertNotEqual(first, second)
        self.assertTrue((self.tree / "later.txt").exists())
        self.assertEqual(len(self.worktrees()), 2)    # the main tree and this one

    def test_a_dirty_leftover_tree_stops_with_exit_2_and_is_left_intact(self):
        self.aside()
        (self.tree / "issues").mkdir()
        (self.tree / "issues" / "0001-never-committed.md").write_text("# a plan\n")
        out = self.aside(check=False)
        self.assertEqual(out.returncode, 2)
        self.assertIn(str(self.tree), out.stderr)
        self.assertIn("0001-never-committed.md", out.stderr)
        self.assertTrue((self.tree / "issues" / "0001-never-committed.md").exists())

    def test_a_leftover_tree_with_a_commit_on_no_branch_is_not_discarded(self):
        self.aside()
        (self.tree / "note.txt").write_text("committed but never pushed\n")
        for cmd in (["add", "note.txt"], ["-c", "user.email=a@b", "-c", "user.name=a",
                                          "commit", "-qm", "never pushed"]):
            subprocess.run(["git"] + cmd, cwd=self.tree, check=True, capture_output=True)
        out = self.aside(check=False)
        self.assertEqual(out.returncode, 2)
        self.assertIn("never pushed", out.stderr)
        self.assertTrue((self.tree / "note.txt").exists())

    def test_a_leftover_that_git_forgot_is_pruned_and_replaced(self):
        self.aside()
        # The directory vanished behind git's back: a stale registration.
        subprocess.run(["rm", "-rf", str(self.tree)], check=True)
        self.aside()
        self.assertTrue(self.tree.is_dir())
        self.assertEqual(len(self.worktrees()), 2)


class Config(AsideCase):
    def test_an_untracked_settings_file_is_copied_and_check_passes_inside(self):
        self._git("rm", "-q", "--cached", ".issue-pilot.json")
        self._git("commit", "-qm", "stop tracking the settings")
        self._git("push", "-q", "origin", "main")
        (self.repo / ".issue-pilot.json").write_text('{"test_command": "make check"}')
        self.aside()
        self.assertEqual((self.tree / ".issue-pilot.json").read_text(),
                         '{"test_command": "make check"}')
        out = subprocess.run(["python3", str(SCRIPTS / "pilot_config.py"), "get", "test_command"],
                             cwd=self.tree, capture_output=True, text=True, env=self.env)
        self.assertEqual(out.stdout.strip(), "make check")
        out = subprocess.run(["python3", str(SCRIPTS / "pilot_config.py"), "check"],
                             cwd=self.tree, capture_output=True, text=True, env=self.env)
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_a_leftover_with_only_the_copied_settings_counts_as_clean(self):
        self._git("rm", "-q", "--cached", ".issue-pilot.json")
        self._git("commit", "-qm", "stop tracking the settings")
        self._git("push", "-q", "origin", "main")
        self.aside()
        self.assertTrue((self.tree / ".issue-pilot.json").exists())
        self.assertEqual(self.aside(check=False).returncode, 0)

    def test_a_tracked_settings_file_is_the_base_branchs_own(self):
        # Edit the main tree's copy; the tree must keep what the base commits.
        (self.repo / ".issue-pilot.json").write_text('{"test_command": "edited locally"}')
        self.aside()
        self.assertEqual((self.tree / ".issue-pilot.json").read_text(), '{"test_command": "true"}')

    def test_stamp_inside_the_tree_is_for_its_commit(self):
        self._git("checkout", "-q", "-b", "issues-7-8")
        sha = self.aside().stdout.splitlines()[1]
        out = subprocess.run(["python3", str(SCRIPTS / "issue_base.py"), "stamp"],
                             cwd=self.tree, capture_output=True, text=True, env=self.env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn(sha, out.stdout)
        self.assertIn("main", out.stdout)


class Tracker(AsideCase):
    """With a versioned local tracker the issue is numbered and committed from the tree."""

    def setUp(self):
        super().setUp()
        self.write_config({"test_command": "true", "tracker": "local"})
        (self.repo / "issues").mkdir()
        (self.repo / "issues" / "0001-existing.md").write_text(
            "---\nnumber: 1\ntitle: Existing\nstate: open\ncreated: 2026-01-01\nclosed:\nlabels:\n---\n\nBody\n")
        self._git("add", "issues")
        self._git("commit", "-qm", "Add issue 1")
        self._git("push", "-q", "origin", "main")
        self.body = self.repo.parent / "body.md"
        self.body.write_text("Body.\n")

    def tracker(self, *args, check=True):
        out = subprocess.run(["python3", str(SCRIPTS / "issues_tracker.py"), *args],
                             cwd=self.tree, capture_output=True, text=True, env=self.env)
        if check and out.returncode != 0:
            self.fail(f"issues_tracker.py {' '.join(args)} failed:\n{out.stderr}")
        return out

    def test_the_issue_is_numbered_from_the_base_and_lands_on_origin(self):
        self._git("checkout", "-q", "-b", "issues-7-8")
        self.aside()
        out = self.tracker("create", "--title", "Two", "--body-file", str(self.body))
        self.assertEqual(out.stdout.splitlines()[0], "2")
        self.tracker("commit", "--push", "--onto", "main", "-m", "Add issue 2: Two")
        self.assertEqual(self.git("-C", str(self.origin), "rev-parse", "main"),
                         self.in_tree("rev-parse", "HEAD"))
        self.assertIn("0002-two.md", self.git("-C", str(self.origin), "ls-tree", "--name-only",
                                              "main", "issues/"))
        # The run's branch and the working tree know nothing of it.
        self.assertFalse((self.repo / "issues" / "0002-two.md").exists())
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD"), "issues-7-8")

    def test_without_a_remote_the_local_base_is_fast_forwarded(self):
        self._git("remote", "remove", "origin")
        self._git("checkout", "-q", "-b", "issues-7-8")
        out = self.aside()
        self.assertEqual(out.stdout.splitlines()[1], self.git("rev-parse", "main"))
        self.assertIn("no remote", out.stderr)
        self.tracker("create", "--title", "Two", "--body-file", str(self.body))
        self.tracker("commit", "--push", "--onto", "main", "-m", "Add issue 2: Two")
        self.assertEqual(self.git("rev-parse", "main"), self.in_tree("rev-parse", "HEAD"))

    def test_without_a_remote_and_with_the_base_checked_out_it_is_refused_up_front(self):
        self._git("remote", "remove", "origin")
        before = self.snapshot()
        out = self.aside(check=False)
        self.assertEqual(out.returncode, 2)
        self.assertIn("without --aside", out.stderr)
        self.assertFalse(self.tree.exists())
        self.assertEqual(self.snapshot(), before)

    def test_without_a_remote_and_a_tracker_that_is_not_versioned_the_base_may_be_checked_out(self):
        self._git("remote", "remove", "origin")
        with open(self.repo / ".git" / "info" / "exclude", "a") as out:
            out.write("issues/\n")
        self.assertEqual(self.aside(check=False).returncode, 0)


class NoRemote(AsideCase):
    def setUp(self):
        super().setUp()
        self._git("remote", "remove", "origin")

    def test_the_tree_is_at_the_local_base(self):
        (self.repo / "more.txt").write_text("x\n")
        self._git("add", "more.txt")
        self._git("commit", "-qm", "more")
        self._git("checkout", "-q", "-b", "issues-7-8")
        out = self.aside()
        self.assertEqual(out.stdout.splitlines(), [str(self.tree), self.git("rev-parse", "main")])
        self.assertTrue((self.tree / "more.txt").exists())
        self.assertEqual(self.in_tree("rev-parse", "--abbrev-ref", "HEAD"), "HEAD")

    def test_a_base_branch_that_does_not_exist_is_an_error(self):
        self.write_config({"test_command": "true", "base_branch": "develop"})
        out = self.aside(check=False)
        self.assertEqual(out.returncode, 2)
        self.assertIn("there is no branch develop here and no remote", out.stderr)
        self.assertFalse(self.tree.exists())


class Remove(AsideCase):
    def test_removes_the_directory_and_the_registration(self):
        self.aside()
        self.assertEqual(len(self.worktrees()), 2)
        out = self.aside("remove")
        self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", ""))
        self.assertFalse(self.tree.exists())
        self.assertEqual(len(self.worktrees()), 1)

    def test_removes_a_tree_that_has_the_copied_settings_in_it(self):
        self._git("rm", "-q", "--cached", ".issue-pilot.json")
        self._git("commit", "-qm", "stop tracking the settings")
        self._git("push", "-q", "origin", "main")
        self.aside()
        self.assertTrue((self.tree / ".issue-pilot.json").exists())
        self.assertEqual(self.aside("remove").returncode, 0)
        self.assertFalse(self.tree.exists())

    def test_with_nothing_to_remove_it_succeeds_silently(self):
        out = self.aside("remove")
        self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", ""))

    def test_a_bad_subcommand_is_a_usage_error(self):
        out = self.aside("bogus", check=False)
        self.assertEqual(out.returncode, 64)
        self.assertIn("usage", out.stderr)


if __name__ == "__main__":
    unittest.main()
