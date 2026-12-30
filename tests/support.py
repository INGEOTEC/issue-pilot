"""Shared scaffolding for the tests: a throwaway git repository and fake tools.

issue-pilot's scripts only do anything inside a git repository, next to a GitHub
CLI, and -- for the driver -- next to `claude` itself.  None of that is mocked at
the Python level on purpose: the scripts shell out, and stubbing `subprocess`
would test the stub instead of the command lines that actually ship.  Instead,
`tests/stubs/` holds small real programs that are put on `PATH` ahead of the
real ones.
"""
import atexit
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
HOST_MARKERS = ("COPILOT_CLI", "CLAUDECODE", "OPENCODE", "CODEX_THREAD_ID")


_TEMPLATE = None


def _template_repository():
    """Build, once per process, the repository every test starts from.

    `repo/` is a working repository on `main` with `README.md` committed as
    `initial`, `origin.git/` is its bare clone, `origin` points at it and `main`
    tracks `origin/main`.  Building that takes about ten git processes, so it is
    done lazily the first time a test needs it, kept in a temporary directory
    that is removed at interpreter exit, and copied (never used) by each test.
    """
    global _TEMPLATE
    if _TEMPLATE is not None:
        return _TEMPLATE
    tmp = tempfile.TemporaryDirectory()
    atexit.register(tmp.cleanup)
    root = pathlib.Path(tmp.name)
    repo = root / "repo"
    origin = root / "origin.git"
    repo.mkdir()

    def git(*args, cwd=repo):
        subprocess.run(("git",) + args, cwd=cwd, check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.email", "pilot@example.com")
    git("config", "user.name", "issue-pilot tests")
    (repo / "README.md").write_text("test repo\n")
    git("add", "README.md")
    git("commit", "-qm", "initial")
    # Pin the branch name, so the fake `gh` can agree about the base branch
    # however old the git on this machine is.
    git("branch", "-m", "main")
    # A bare `origin`, so --sync has something to fetch from and reset to.
    git("clone", "-q", "--bare", str(repo), str(origin))
    git("remote", "add", "origin", str(origin))
    git("fetch", "-q", "origin")
    git("branch", "-u", "origin/main", "main")
    _TEMPLATE = root
    return root


class PilotTestCase(unittest.TestCase):
    """A temporary repository, a private ISSUE_PILOT_HOME, and fake tools."""

    issues = {}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

        # A copy of the template, not ten git commands per test.
        self.repo = root / "repo"
        self.origin = root / "origin.git"
        template = _template_repository()
        shutil.copytree(template / "repo", self.repo, symlinks=True)
        shutil.copytree(template / "origin.git", self.origin, symlinks=True)
        # What the copies hold that is an absolute path: the working repository's
        # `origin` URL, and the bare clone's record of where it was cloned from.
        # Both name the template, and must name this test's own directories.
        for config, old, new in ((self.repo / ".git" / "config", template / "origin.git", self.origin),
                                 (self.origin / "config", template / "repo", self.repo)):
            text = config.read_text()
            # Not an `assert`: under `python -O` it would vanish, and a copy
            # left pointing at the shared template is what this must prevent.
            if str(old) not in text:
                raise RuntimeError(f"{config} does not mention {old}")
            config.write_text(text.replace(str(old), str(new)))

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
        self.opencode_log = root / "opencode-invocations.jsonl"
        self.codex_log = root / "codex-invocations.jsonl"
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
            "FAKE_OPENCODE_LOG": str(self.opencode_log),
            "FAKE_CODEX_LOG": str(self.codex_log),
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
            if key in HOST_MARKERS or key.startswith(("COPILOT_", "OPENCODE", "CODEX_")):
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

    def opencode_calls(self):
        """Every `opencode` command line the driver ran, in order."""
        if not self.opencode_log.exists():
            return []
        return [json.loads(line) for line in
                self.opencode_log.read_text().splitlines() if line.strip()]

    def codex_calls(self):
        """Every `codex` command line the driver ran, in order."""
        if not self.codex_log.exists():
            return []
        return [json.loads(line) for line in
                self.codex_log.read_text().splitlines() if line.strip()]

    def claude_calls(self):
        """Every `claude` command line the driver ran, in order."""
        if not self.claude_log.exists():
            return []
        return [json.loads(line) for line in
                self.claude_log.read_text().splitlines() if line.strip()]


def issue(number, title="t", body="", comments=()):
    return {"number": number, "title": title, "body": body, "state": "OPEN",
            "comments": [{"body": c} for c in comments]}
