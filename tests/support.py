"""Shared scaffolding for the tests: a throwaway git repository and fake tools.

issue-pilot's scripts only do anything inside a git repository, next to a GitHub
CLI, and -- for the driver -- next to `claude` itself.  None of that is mocked at
the Python level on purpose: the scripts shell out, and stubbing `subprocess`
would test the stub instead of the command lines that actually ship.  Instead,
`tests/stubs/` holds small real programs that are put on `PATH` ahead of the
real ones.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
SCRIPTS = ROOT / "scripts"
STUBS = HERE / "stubs"

# What a host leaves in the environment of whatever it launches.
HOST_MARKERS = ("COPILOT_CLI", "CLAUDECODE")


class PilotTestCase(unittest.TestCase):
    """A temporary repository, a private ISSUE_PILOT_HOME, and fake tools."""

    issues = {}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

        self.repo = root / "repo"
        self.repo.mkdir()
        self._git("init", "-q")
        self._git("config", "user.email", "pilot@example.com")
        self._git("config", "user.name", "issue-pilot tests")
        (self.repo / "README.md").write_text("test repo\n")
        self._git("add", "README.md")
        self._git("commit", "-qm", "initial")
        # Pin the branch name, so the fake `gh` can agree about the base branch
        # however old the git on this machine is.
        self._git("branch", "-m", "main")
        # A bare `origin`, so --sync has something to fetch from and reset to.
        self.origin = root / "origin.git"
        subprocess.run(["git", "clone", "-q", "--bare", str(self.repo), str(self.origin)],
                       check=True, capture_output=True)
        self._git("remote", "add", "origin", str(self.origin))
        self._git("fetch", "-q", "origin")
        self._git("branch", "-u", "origin/main", "main")

        self.bindir = root / "bin"
        self.bindir.mkdir()
        self.install_stub("gh")
        self.install_stub("claude")
        # Always present, so no test can pop a real desktop notification on the
        # developer's machine through `issues_state.py wait`.
        self.install_stub("notify-send")

        self.issues_file = root / "issues.json"
        self.write_issues(self.issues)

        self.home = root / "pilot-home"
        self.claude_log = root / "claude-invocations.jsonl"
        self.copilot_log = root / "copilot-invocations.jsonl"
        self.env = dict(os.environ)
        self.env.update({
            "PATH": f"{self.bindir}{os.pathsep}{os.environ['PATH']}",
            "FAKE_GH_ISSUES": str(self.issues_file),
            "FAKE_GH_DEFAULT_BRANCH": "main",
            "FAKE_GH_PR_LOG": str(root / "gh-pr.jsonl"),
            "FAKE_GH_PR_COMMENT_LOG": str(root / "gh-pr-comments.jsonl"),
            "FAKE_GH_ISSUE_LOG": str(root / "gh-issues.jsonl"),
            "FAKE_GH_RELEASE_LOG": str(root / "gh-releases.jsonl"),
            "FAKE_CLAUDE_LOG": str(self.claude_log),
            "FAKE_COPILOT_LOG": str(self.copilot_log),
            "FAKE_CLAUDE_COUNTER": str(root / "claude-counter"),
            "FAKE_NOTIFY_LOG": str(root / "notify-send.log"),
            "FAKE_CLAUDE_STATE": str(SCRIPTS / "issues_state.py"),
            "CLAUDE_CODE_OAUTH_TOKEN": "test-token",
            "ISSUE_PILOT_HOME": str(self.home),
        })
        # A stray ISSUE_PILOT_* in the developer's own shell would quietly
        # override what the tests are asserting about precedence.
        for key in list(self.env):
            if key.startswith("ISSUE_PILOT_") and key != "ISSUE_PILOT_HOME":
                del self.env[key]
        # The suite may be started from inside a Claude Code or a Copilot CLI
        # session, which leaves its host markers (and the engine choice) in the
        # environment.  None of that may reach the scripts under test: a test
        # that wants a marker sets it explicitly.
        for key in list(self.env):
            if key in HOST_MARKERS or key.startswith("COPILOT_"):
                del self.env[key]
        self.env.pop("ISSUE_PILOT_ENGINE", None)

    def path_without_gh(self):
        """A PATH with the stubs, git, python3, bash and coreutils, and no `gh`."""
        tools = pathlib.Path(self.tmp.name) / "tools-without-gh"
        tools.mkdir(exist_ok=True)
        for name in ("git", "python3", "bash", "env", "dirname", "sed", "grep", "cat",
                     "awk", "date", "tr", "head", "cut", "uname", "basename", "readlink",
                     "mktemp", "rm"):
            found = shutil.which(name)
            if found and not (tools / name).exists():
                (tools / name).symlink_to(found)
        gh = self.bindir / "gh"
        if gh.exists():
            gh.unlink()
        return "%s%s%s" % (self.bindir, os.pathsep, tools)

    def install_stub(self, name):
        target = self.bindir / name
        shutil.copy(STUBS / name, target)
        target.chmod(0o755)
        return target

    def write_issues(self, issues):
        self.issues_file.write_text(json.dumps(
            {str(n): payload for n, payload in issues.items()}))

    def write_config(self, config):
        """Write the project's configuration, and commit it as a project would.

        Leaving it uncommitted would make the tree dirty, which the driver
        rightly refuses to start on.
        """
        (self.repo / ".issue-pilot.json").write_text(json.dumps(config))
        self._git("add", ".issue-pilot.json")
        self._git("commit", "-qm", "configure issue-pilot")

    def _git(self, *args):
        subprocess.run(("git",) + args, cwd=self.repo, check=True,
                       capture_output=True)

    def git(self, *args):
        return subprocess.run(("git",) + args, cwd=self.repo, text=True,
                              capture_output=True).stdout.strip()

    def run_script(self, script, *args, check=True, env=None):
        """Run one of the scripts inside the temporary repository."""
        out = subprocess.run(
            [sys.executable, str(SCRIPTS / script), *args],
            cwd=self.repo, capture_output=True, text=True,
            env={**self.env, **(env or {})})
        if check and out.returncode != 0:
            self.fail(f"{script} {' '.join(args)} failed "
                      f"({out.returncode}):\n{out.stderr}")
        return out

    def run_driver(self, *args, check=False, env=None, timeout=120):
        out = subprocess.run(
            ["bash", str(SCRIPTS / "issues_run.sh"), *args],
            cwd=self.repo, capture_output=True, text=True, timeout=timeout,
            env={**self.env, **(env or {})})
        if check and out.returncode != 0:
            self.fail(f"issues_run.sh {' '.join(args)} failed "
                      f"({out.returncode}):\n{out.stdout}\n{out.stderr}")
        return out

    def claude_branches(self):
        """The branch each `claude` invocation found checked out, in order."""
        log = self.claude_log.with_name(self.claude_log.name + ".branch")
        return log.read_text().split() if log.exists() else []

    def copilot_calls(self):
        """Every `copilot` command line the driver ran, in order."""
        if not self.copilot_log.exists():
            return []
        return [json.loads(line) for line in
                self.copilot_log.read_text().splitlines() if line.strip()]

    def claude_calls(self):
        """Every `claude` command line the driver ran, in order."""
        if not self.claude_log.exists():
            return []
        return [json.loads(line) for line in
                self.claude_log.read_text().splitlines() if line.strip()]


def issue(number, title="t", body="", comments=()):
    return {"number": number, "title": title, "body": body, "state": "OPEN",
            "comments": [{"body": c} for c in comments]}
