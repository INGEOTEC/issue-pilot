#!/usr/bin/env python3
"""Per-repository configuration for issue-pilot.

Everything issue-pilot needs to know about a project -- which branch a run
starts from, how its tests are invoked, which model implements the issues --
lives in `.issue-pilot.json` at the root of the repository being worked on.

That file is required, and nothing starts without it.  An unattended run has
nobody to ask and no way to report that it guessed wrong: a session that infers
the test command from a Makefile it half understands can spend an hour being
confidently green about nothing.  Deciding it once, in writing, up front, is
cheap; discovering it was wrong three issues later is not.  `detect()` proposes
the answers and `/issue-pilot:init` confirms them with you.

Precedence, highest first:

  1. the environment (`ISSUE_PILOT_TEST_COMMAND`, `ISSUE_PILOT_MODEL`, ...),
     so a single run can override the project without editing it;
  2. `.issue-pilot.json` in the repository root;
  3. the built-in defaults below.

`base_branch` has one extra fallback the others do not: when nothing sets it,
`resolve_base_branch()` asks GitHub for the repository's default branch.  That
call is deliberately not made here -- reading configuration must not need a
network.  It is also not made at all when the project does not use GitHub
(`uses_github()`): there is nobody to ask, and `check` then insists on the
setting instead.

Usage from the shell, which is how the driver and the commands read it:

    python3 pilot_config.py get test_command
    python3 pilot_config.py show

What `/issue-pilot:init` keeps, proposes and writes is decided here, not by the
session that conducts it: `current` says what the file holds, `detect` proposes
starting from it, and `write` merges the answers over it.  A file rewritten by a
session keeps only what that session remembered to copy.
"""
import argparse
import datetime
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

CONFIG_FILENAME = ".issue-pilot.json"

# Keys, their defaults, and one line of documentation each -- `show --describe`
# and the README are both generated from this table, so it is the only place a
# new setting has to be added.
DEFAULTS = {
    "base_branch": (None, "Branch a run starts from. Default: the repository's default branch on GitHub, when it is on GitHub."),
    "branch_prefix": ("issues", "Prefix of the run branch; the issue numbers are appended (issues-165-166)."),
    "test_command": (None, "Shell command that runs the test suite. Default: let the session infer it from the project."),
    "engine": (None, "CLI that runs the autonomous sessions: claude, copilot, opencode or codex. Default: the CLI the run is started from (claude in a plain terminal)."),
    "model": ("sonnet", "Model every autonomous session runs on when the engine is claude, independent of your interactive default."),
    "effort": ("high", "Effort level of those sessions when the engine is claude."),
    "copilot_model": ("claude-sonnet-5.5", "Model of the autonomous sessions when the engine is copilot (a full id, see `copilot help config`); model is not read there."),
    "copilot_effort": ("high", "Reasoning effort of those sessions when the engine is copilot; `off` sends none (for a model that has no effort setting); effort is not read there."),
    "copilot_max_credits": (None, "Cap, in AI credits (30 or more), on each non-interactive session when the engine is copilot (--max-ai-credits). Default: no cap."),
    "opencode_model": (None, "Model of the autonomous sessions when the engine is opencode, as `provider/model` (`opencode models` lists them); model is not read there. Default: opencode's own."),
    "opencode_effort": (None, "Variant (effort) appended to that model as `#<variant>` when the engine is opencode; effort is not read there. Default: none."),
    "opencode_standalone": (False, "Run each opencode session with a private server (`--standalone`) instead of opencode's background service. Off by default: with the claude-agent provider a private server was measured not to see the Claude login."),
    "codex_model": (None, "Model of the autonomous sessions when the engine is codex (`python3 scripts/pilot_config.py codex-models` lists the ids); model is not read there. Default: Codex's own."),
    "codex_effort": (None, "Reasoning effort of those sessions when the engine is codex (low, medium, high, ...); effort is not read there. Default: Codex's own."),
    "max_attempts": (3, "Attempts on one issue before the run stops."),
    "pr_draft": (False, "Open the final pull request as a draft."),
    "issue_labels": ([], "Labels applied to issues opened by /issue-pilot:plan."),
    "tracker": ("github", "Where issues live: github, or local (markdown files under issues_dir)."),
    "issues_dir": ("issues", "Directory, relative to the repository root, that holds the issues when tracker is local."),
    "landing": ("pull_request", "How a finished run reaches the base branch: pull_request (GitHub), merge, push or branch."),
    "notes_marker": (None, "Literal text that marks a note left in a tracked file for /issue-pilot:fix to attend, e.g. \\COMMENT{. Default: none, and an empty /issue-pilot:fix is refused."),
    "watch": (True, "After /issue-pilot:run and /issue-pilot:fix detach the driver, wait in the background and report when it stops."),
}

ENGINES = ("claude", "copilot", "opencode", "codex")
MIN_COPILOT_CREDITS = 30
# The levels `copilot --reasoning-effort` takes, plus issue-pilot's own `off`
# (send none, for a model that has no effort setting).
COPILOT_EFFORTS = ("off", "none", "minimal", "low", "medium", "high", "xhigh", "max")
# The efforts Codex's service knows, plus the ones some models list on top of
# those (`ultra`, `persistent`): the service refuses an unknown one, and the
# engine reports that refusal; this list only catches a typo early.
CODEX_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra", "persistent")
TRACKERS = ("github", "local")
LANDINGS = ("pull_request", "merge", "push", "branch")


def issues_dir_problem(value):
    """Why `value` cannot be `issues_dir`, or None.

    The directory is created, written and `git add`ed by the tracker, so it has
    to stay inside the repository: an absolute path or a `..` would let a typo
    write (and commit) somewhere else.
    """
    if not isinstance(value, str) or not value.strip():
        return "must be a non-empty path relative to the repository root"
    path = pathlib.PurePosixPath(value.replace("\\", "/"))
    if path.is_absolute() or pathlib.PureWindowsPath(value).is_absolute():
        return "must be relative to the repository root, not absolute (%s)" % value
    if ".." in path.parts:
        return "must not contain a `..` component (%s)" % value
    return None


# Where run state and logs live.  Not part of the per-repo config: it is a
# property of the machine, so only the environment moves it.
def home() -> pathlib.Path:
    explicit = os.environ.get("ISSUE_PILOT_HOME")
    if explicit:
        return pathlib.Path(explicit)
    claude_dir = os.environ.get("CLAUDE_CONFIG_DIR")
    base = pathlib.Path(claude_dir) if claude_dir else pathlib.Path.home() / ".claude"
    return base / "issue-pilot"


def state_dir() -> pathlib.Path:
    d = home() / "state"
    d.mkdir(parents=True, exist_ok=True)
    return d


def branch_name(issues, cfg=None) -> str:
    """The single branch a run lives on, derived from the issues it covers."""
    cfg = cfg if cfg is not None else load()
    return "%s-%s" % (cfg["branch_prefix"], "-".join(str(n) for n in issues))


def fix_branch_name(cfg=None, at=None) -> str:
    """The branch of a standalone fix run: it has no issue number to derive one from.

    `<branch_prefix>-fix-<UTC timestamp>`, e.g. `issues-fix-20261129-180255`.
    """
    cfg = cfg if cfg is not None else load()
    at = at or datetime.datetime.now(datetime.timezone.utc)
    return "%s-fix-%s" % (cfg["branch_prefix"], at.strftime("%Y%m%d-%H%M%S"))


def repo_slug(root=None) -> str:
    """The repository's path as one file-name-safe word (`/home/u/foo` -> `home-u-foo`).

    Also names the run state file: `issues_state.repo_slug()` calls this. It
    lives here because `issues_state` imports this module, not the other way.
    """
    root = root or repo_root()
    return root.strip("/").replace("/", "-")


def without_engine_option(argv):
    """`argv` without `--engine <name>` (or `--engine=<name>`), wherever it is.

    `/issue-pilot:run` hands its arguments whole to every command that takes
    the issue numbers, and `--engine` is among them when the user chose where
    the run executes; only issues_run.sh has any use for it.  Stripped here, by
    a parser, rather than left to whoever reads the command file to rewrite
    four command lines correctly.  The value is dropped with its flag.
    """
    kept, skip = [], False
    for arg in argv:
        if skip:
            skip = False
        elif arg == "--engine":
            skip = True
        elif not arg.startswith("--engine="):
            kept.append(arg)
    return kept


def notes_file(issues, cfg=None) -> pathlib.Path:
    """Where the answers gathered before a run are kept.

    They are written by whoever conducts the interview and read by the driver;
    both sides ask for the path here so they cannot disagree about it.

    The path is per repository (`state/notes/<slug>-<branch>.txt`): the branch
    name alone is the same in every repository that runs the same issue numbers.
    Only prints a path; see `fresh_notes_file()` for the one that clears it.
    """
    return state_dir() / "notes" / ("%s-%s.txt" % (repo_slug(), branch_name(issues, cfg)))


def fresh_notes_file(issues, cfg=None) -> pathlib.Path:
    """`notes_file()`, with nothing at that path, ready for a brand-new file.

    A file left by an earlier run of the same issues would make the Write tool
    refuse to overwrite it (it has not read it) and let a stale answer sheet be
    taken for this run's. Also deletes the old-format notes, which lived
    directly in the state directory under a name that did not include the
    repository: `state/issues-notes-*.txt`, files only, and nothing else there.
    """
    path = notes_file(issues, cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    for legacy in state_dir().glob("issues-notes-*.txt"):
        if legacy.is_file() or legacy.is_symlink():
            legacy.unlink(missing_ok=True)
    return path


def running_copy():
    """The root and version of the copy of issue-pilot that is executing.

    Derived from `__file__`, not `CLAUDE_PLUGIN_ROOT`: the driver's
    subprocesses need not inherit that variable, and `__file__` is correct in
    every layout -- plugin cache, development checkout, and an `install.sh`
    lib alike.

    Never raises. A missing, unreadable or malformed manifest, or one with no
    `"version"` key, just means the version is unknown: `status` is what
    people run when something is already wrong, and may not fail because a
    manifest is absent.
    """
    root = pathlib.Path(__file__).resolve().parent.parent
    version = None
    try:
        data = json.loads((root / ".claude-plugin" / "plugin.json").read_text())
        if isinstance(data, dict):
            version = data.get("version")
    except (OSError, json.JSONDecodeError):
        pass
    return str(root), version


def repo_root(start=None) -> str:
    out = subprocess.run(["git", "rev-parse", "--show-toplevel"],
                         capture_output=True, text=True, cwd=start)
    if out.returncode != 0:
        sys.exit("not inside a git repository")
    return out.stdout.strip()


def _coerce(value, default):
    """Environment variables arrive as text; the config file is already typed."""
    if not isinstance(value, str) or default is None:
        return value
    if isinstance(default, bool):
        return value.strip().lower() in ("1", "true", "yes", "on")
    if isinstance(default, int):
        try:
            return int(value)
        except ValueError:
            return default
    if isinstance(default, list):
        return [part.strip() for part in value.split(",") if part.strip()]
    return value


def load(root=None) -> dict:
    """The effective configuration for the repository at `root`."""
    root = root or repo_root()
    cfg = {key: default for key, (default, _) in DEFAULTS.items()}

    path = pathlib.Path(root) / CONFIG_FILENAME
    if path.exists():
        try:
            from_file = json.loads(path.read_text())
        except json.JSONDecodeError as exc:
            sys.exit(f"{path}: not valid JSON ({exc})")
        if not isinstance(from_file, dict):
            sys.exit(f"{path}: expected a JSON object")
        unknown = sorted(set(from_file) - set(DEFAULTS))
        if unknown:
            # Loud, but not fatal: a typo that silently does nothing is the
            # worst outcome, and refusing to run over one is worse than saying so.
            print(f"warning: {path}: ignoring unknown key(s): {', '.join(unknown)}",
                  file=sys.stderr)
        cfg.update({k: v for k, v in from_file.items() if k in DEFAULTS})

    for key, (default, _) in DEFAULTS.items():
        env = os.environ.get("ISSUE_PILOT_" + key.upper())
        if env is not None and env != "":
            cfg[key] = _coerce(env, default)
    return cfg


def uses_github(cfg=None) -> bool:
    """Whether `gh` is needed at all: the issues or the landing are GitHub's.

    Derived rather than a third setting because there is nothing else `gh` is
    used for.  With the defaults it is true, so existing projects are unaffected.
    """
    cfg = cfg if cfg is not None else load()
    return cfg["tracker"] == "github" or cfg["landing"] == "pull_request"


def has_origin(root=None) -> bool:
    """Whether this repository has a remote called `origin`.

    Detected, not configured: the repository already knows.  Only `origin` is
    supported, here and everywhere else.
    """
    out = subprocess.run(["git", "remote", "get-url", "origin"],
                         capture_output=True, text=True, cwd=root)
    return out.returncode == 0


def hosting(root=None) -> dict:
    """Where this repository's remote is, judged offline from the URL of `origin`.

    `origin` is whether there is one; `github` whether its URL names github.com.
    No network and no `gh`: it only decides which option /issue-pilot:init
    offers first, and a wrong guess costs one different answer, not a failure.
    """
    out = subprocess.run(["git", "remote", "get-url", "origin"],
                         capture_output=True, text=True, cwd=root)
    origin = out.returncode == 0
    return {"origin": origin, "github": origin and "github.com" in out.stdout}


def _gh_default_branch(repo=None) -> str:
    """The default branch GitHub reports, or "" when gh cannot say.

    "Cannot say" includes gh not being installed: a machine that has never
    heard of GitHub must still get past base_sync.sh on its way to
    /issue-pilot:init, which is where it is told not to use GitHub.
    (Review fix-1: before this, a missing `gh` was a traceback.)
    """
    cmd = ["gh", "repo", "view", "--json", "defaultBranchRef",
           "--jq", ".defaultBranchRef.name"]
    if repo:
        cmd[3:3] = [repo]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True)
    except OSError:
        return ""
    return out.stdout.strip() if out.returncode == 0 else ""


def default_branch(repo=None) -> str:
    """The repository's default branch on GitHub.

    Worth keeping apart from `base_branch`: GitHub only closes the issues a pull
    request references when that pull request merges into *this* branch.  A
    project whose runs target `develop` therefore has to close them itself.
    """
    if not uses_github():
        return ""
    return _gh_default_branch(repo)


def resolve_base_branch(cfg=None, repo=None) -> str:
    """Configured base branch, or the repository's default branch on GitHub.

    Falls back to whatever git says HEAD is when `gh` cannot answer -- or is not
    to be asked, because the project does not use GitHub -- so a network outage
    degrades into "start from where you are" instead of failing.
    """
    cfg = cfg if cfg is not None else load()
    if cfg.get("base_branch"):
        return cfg["base_branch"]
    if uses_github(cfg):
        found = _gh_default_branch(repo)
        if found:
            return found
    head = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"],
                          capture_output=True, text=True)
    return head.stdout.strip() or "main"


# Ordered most specific first: a Makefile target is a choice the project made
# explicitly, and beats guessing from the presence of a manifest.
def detect_test_command(root):
    """The project's own way of running its tests, or None if it is not obvious."""
    root = pathlib.Path(root)

    makefile = root / "Makefile"
    if makefile.exists() and re.search(r"^tests?\s*:", makefile.read_text(errors="replace"),
                                       re.MULTILINE):
        return "make test"

    package = root / "package.json"
    if package.exists():
        try:
            scripts = (json.loads(package.read_text()) or {}).get("scripts") or {}
        except json.JSONDecodeError:
            scripts = {}
        if scripts.get("test"):
            return "npm test"

    if ((root / "pyproject.toml").exists() or (root / "setup.py").exists()
            or any(root.glob("tests/test_*.py")) or any(root.glob("test_*.py"))):
        return "pytest -q"

    if (root / "Cargo.toml").exists():
        return "cargo test"
    if (root / "go.mod").exists():
        return "go test ./..."
    return None


# Notes left in the files for /issue-pilot:fix.  What a note looks like is not tied
# to a language: it is a marker -- a literal string -- followed by the request,
# written wherever the file's own syntax allows text: in the prose of a LaTeX,
# Quarto or Markdown document, or inside a comment of a program.  The conventional
# marker, `\COMMENT{`, is only a suggestion.  Detection knows two signs of it, and
# nothing else (no syntax is parsed, no other convention is guessed):
#   - a LaTeX project that *defines* a macro for its notes (`\newcommand{\COMMENT}`);
#   - notes already *in use*: a literal `\NAME{` call in any tracked file.
NOTE_COMMANDS = ("COMMENT", "TODO", "NOTE", "FIXME")
NOTE_FILES = ("*.tex", "*.sty", "*.cls")
DEFAULT_NOTES_MARKER = "\\COMMENT{"
_DEFINITION = re.compile(
    r"\\(?:newcommand|renewcommand|providecommand|DeclareRobustCommand)\*?\s*\{?\s*"
    r"\\(%s)(?![A-Za-z])" % "|".join(NOTE_COMMANDS))
_USE = r"\\(%s)\{" % "|".join(NOTE_COMMANDS)      # an ERE for `git grep -E`


def notes_excluded_paths(cfg):
    """Paths whose lines quote the marker without being notes.

    Shared by the scan (`notes_scan.py`) and by the detection of notes in use:
    the configuration file holds the marker itself and, with the local tracker,
    the issue bodies quote notes.
    """
    paths = [CONFIG_FILENAME]
    if cfg.get("tracker") == "local":
        paths.append(str(cfg.get("issues_dir") or "issues").strip("/") + "/")
    return paths


def _git_grep(root, *args):
    """The stdout of a `git grep` in `root`, or None when it cannot run or finds nothing."""
    try:
        out = subprocess.run(["git", "grep", "-I", "-h", *args], capture_output=True,
                             text=True, errors="replace", cwd=root)
    except OSError:
        return None
    return out.stdout if out.returncode == 0 else None


def _notes_defined(root):
    """The marker of the note macro a LaTeX project defines, or None.

    Tracked `*.tex`, `*.sty` and `*.cls` files are searched for
    `\\newcommand{\\NAME}` or `\\newcommand\\NAME` (also `\\renewcommand`,
    `\\providecommand` and `\\DeclareRobustCommand`) with NAME one of COMMENT,
    TODO, NOTE, FIXME, upper case.
    """
    out = _git_grep(root, "-E", "newcommand|providecommand|DeclareRobustCommand",
                    "--", *NOTE_FILES)
    names = {name for line in (out or "").splitlines() for name in _DEFINITION.findall(line)}
    return "\\" + names.pop() + "{" if len(names) == 1 else None


def _notes_in_use(root, cfg=None):
    """The marker of notes already written in the tracked files, or None.

    Every tracked text file is searched, whatever its extension, for the literal
    calls `\\COMMENT{`, `\\TODO{`, `\\NOTE{` and `\\FIXME{`, leaving out the
    paths `notes_excluded_paths()` names.
    """
    excluded = [":(exclude,literal)" + path for path in notes_excluded_paths(cfg or {})]
    out = _git_grep(root, "-E", _USE, "--", ".", *excluded)
    names = set(re.findall(_USE, out or ""))
    return "\\" + names.pop() + "{" if len(names) == 1 else None


def find_notes(root, cfg=None):
    """`(marker, source)`: the notes marker the files point to, and how it was found.

    The source is `"definition"` (a LaTeX macro defined for the notes), else
    `"use"` (notes already written, in any tracked file), else `(None, None)`.
    Exactly one distinct NAME proposes `\\NAME{`; none, or several, propose
    nothing, because guessing which macro is the notes one is how a real macro
    gets deleted.  Another name, or another convention, is set by hand in
    `notes_marker`.

    Never fails: a `git grep` that cannot run, or a directory that is not a
    repository, propose nothing.
    """
    marker = _notes_defined(root)
    if marker:
        return marker, "definition"
    marker = _notes_in_use(root, cfg)
    return (marker, "use") if marker else (None, None)


def detect_notes_marker(root, cfg=None):
    """The notes marker the tracked files point to, or None; see `find_notes()`."""
    return find_notes(root, cfg)[0]


def _detected(root, existing=None):
    """What detection alone proposes, ignoring any `.issue-pilot.json`.

    Returns `(settings, notes)`; `existing` is only read for the tracker and
    the issues directory, which decide what the scan leaves out.
    """
    existing = existing or {}
    cfg = {key: default for key, (default, _) in DEFAULTS.items()}
    # Before the base branch is resolved: a repository that is not on GitHub is
    # never asked of `gh`, and the proposal is then the branch it is on.
    if not hosting(root)["github"]:
        cfg["tracker"], cfg["landing"] = "local", "merge"
    cfg["base_branch"] = resolve_base_branch(cfg)
    cfg["test_command"] = detect_test_command(root)
    scan_cfg = {key: existing.get(key, cfg[key]) for key in ("tracker", "issues_dir")}
    found, source = find_notes(root, scan_cfg)
    cfg["notes_marker"] = found
    return cfg, {"suggested": DEFAULT_NOTES_MARKER, "found": found, "source": source}


def read_settings(root=None):
    """`(settings, error)`: what this repository's own `.issue-pilot.json` holds.

    Not the effective configuration: no defaults and no environment overrides,
    so it is what the file itself says.  `({}, None)` when there is no file; the
    error is the message `load()` gives when the file is not a JSON object.
    """
    path = pathlib.Path(root or repo_root()) / CONFIG_FILENAME
    if not path.exists():
        return {}, None
    try:
        data = json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        return {}, f"{path}: not valid JSON ({exc})"
    if not isinstance(data, dict):
        return {}, f"{path}: expected a JSON object"
    return data, None


def current(root=None) -> dict:
    """The settings the repository's `.issue-pilot.json` contains; exits on a broken file."""
    data, error = read_settings(root)
    if error:
        sys.exit(error)
    return data


def detect(root=None) -> dict:
    """A proposed configuration for this repository, for a human to confirm.

    Per setting: the value in the existing `.issue-pilot.json` when it has one,
    else what is detected, else the default -- so a project that changed
    `test_command` by hand is not offered the detected one again.  The flat
    object has one entry per setting plus `"detected"`: what detection alone
    gives, for the settings where that differs from the proposal, so the
    detected value can still be shown as the alternative.  It is `{}` when
    there is no file.
    """
    root = root or repo_root()
    existing = current(root)
    detected, notes = _detected(root, existing)
    cfg = {key: existing[key] if key in existing else detected[key] for key in DEFAULTS}
    cfg["detected"] = {key: value for key, value in detected.items() if value != cfg[key]}
    cfg["notes"] = notes
    return cfg


def _info_exclude(root):
    """The clone-local ignore file, wherever git keeps it (worktrees included)."""
    out = subprocess.run(["git", "rev-parse", "--git-path", "info/exclude"],
                         capture_output=True, text=True, cwd=root)
    if out.returncode != 0:
        sys.exit("not inside a git repository")
    return pathlib.Path(root) / out.stdout.strip()


def _repo_path(root, path):
    """`(name, is_directory)` for a path given relative to the repository root."""
    name = path.strip("/")
    problem = issues_dir_problem(name) if name else "is empty"
    if problem:
        sys.exit("cannot exclude %r: it %s" % (path, problem.replace("must be", "has to be")))
    return name, path.endswith("/") or (pathlib.Path(root) / name).is_dir()


def exclude(paths, root=None):
    """Keep `paths` out of git in this clone only, through `.git/info/exclude`.

    Not `.gitignore`: the point of ignoring is to leave the repository untouched,
    and `.gitignore` is itself a versioned file.  Patterns are anchored
    (`/issues/`), so they cannot catch a same-named path elsewhere.  Returns the
    lines to print; exits 2, changing nothing, when git already tracks something
    there -- an ignore pattern does not apply to a tracked file, so it would
    promise something it cannot deliver.
    """
    root = root or repo_root()
    wanted = []
    for path in paths:
        name, is_dir = _repo_path(root, path)
        tracked = subprocess.run(["git", "ls-files", "--", name], capture_output=True,
                                 text=True, cwd=root).stdout.strip()
        if tracked:
            print("error: git already tracks %s, so ignoring it would do nothing.\n"
                  "  To turn a versioned path into an ignored one:\n"
                  "    git rm -r --cached %s    # then commit\n"
                  "  and run this again." % (name, name), file=sys.stderr)
            sys.exit(2)
        wanted.append("/" + name + ("/" if is_dir else ""))

    target = _info_exclude(root)
    existing = target.read_text().splitlines() if target.exists() else []
    report, added = [], []
    for pattern in wanted:
        if pattern in (line.strip() for line in existing + added):
            report.append("already excluded " + pattern)
        else:
            added.append(pattern)
            report.append("excluded " + pattern)
    if added:
        target.parent.mkdir(parents=True, exist_ok=True)
        text = target.read_text() if target.exists() else ""
        if text and not text.endswith("\n"):
            text += "\n"
        target.write_text(text + "".join(p + "\n" for p in added))
    return report


def tracking(path, root=None) -> str:
    """`ignored` when git ignores `path` here, else `versioned`.

    Asked of git every time rather than remembered: an answer from memory can
    disagree with the repository, git cannot.  A directory is probed through a
    file that would live in it, which works before it exists.
    """
    root = root or repo_root()
    name, is_dir = _repo_path(root, path)
    probe = name + "/.probe" if is_dir else name
    out = subprocess.run(["git", "check-ignore", "-q", "--", probe], cwd=root)
    return "ignored" if out.returncode == 0 else "versioned"


def validate_data(data, path):
    """Everything wrong with a configuration given as a dict; `path` only names it in messages."""
    problems = []
    unknown = sorted(set(data) - set(DEFAULTS))
    if unknown:
        # Tolerated at runtime, refused here: a typo caught at setup time costs
        # nothing, and the same typo found mid-run costs the run.
        problems.append("%s: unknown setting(s) %s; known settings are %s"
                        % (path, ", ".join(unknown), ", ".join(sorted(DEFAULTS))))
    if "engine" in data and data["engine"] not in ENGINES:
        problems.append("%s: engine is %r; it must be one of %s"
                        % (path, data["engine"], ", ".join(ENGINES)))
    if "copilot_max_credits" in data:
        credits = data["copilot_max_credits"]
        if not isinstance(credits, int) or isinstance(credits, bool) or credits < MIN_COPILOT_CREDITS:
            problems.append("%s: copilot_max_credits is %r; it must be a whole number of AI credits, "
                            "%d or more (the least Copilot CLI accepts), or be left out for no cap"
                            % (path, credits, MIN_COPILOT_CREDITS))
    for key in ("copilot_model", "copilot_effort", "opencode_model", "opencode_effort",
                "codex_model", "codex_effort"):
        if key in data and (not isinstance(data[key], str) or not data[key].strip()):
            problems.append("%s: %s is %r; it must be a non-empty string"
                            % (path, key, data[key]))
    if "opencode_standalone" in data and not isinstance(data["opencode_standalone"], bool):
        problems.append("%s: opencode_standalone is %r; it must be true or false (a JSON boolean, "
                        "not a string)" % (path, data["opencode_standalone"]))
    if (isinstance(data.get("copilot_effort"), str) and data["copilot_effort"].strip()
            and data["copilot_effort"] not in COPILOT_EFFORTS):
        problems.append("%s: copilot_effort is %r; it must be one of %s"
                        % (path, data["copilot_effort"], ", ".join(COPILOT_EFFORTS)))
    if (isinstance(data.get("codex_effort"), str) and data["codex_effort"].strip()
            and data["codex_effort"] not in CODEX_EFFORTS):
        problems.append("%s: codex_effort is %r; it must be one of %s"
                        % (path, data["codex_effort"], ", ".join(CODEX_EFFORTS)))
    if "tracker" in data and data["tracker"] not in TRACKERS:
        problems.append("%s: tracker is %r; it must be one of %s"
                        % (path, data["tracker"], ", ".join(TRACKERS)))
    if "landing" in data and data["landing"] not in LANDINGS:
        problems.append("%s: landing is %r; it must be one of %s"
                        % (path, data["landing"], ", ".join(LANDINGS)))
    if "issues_dir" in data:
        problem = issues_dir_problem(data["issues_dir"])
        if problem:
            problems.append("%s: issues_dir %s" % (path, problem))
    if "notes_marker" in data:
        marker = data["notes_marker"]
        if not isinstance(marker, str) or not marker or "\n" in marker or "\r" in marker:
            problems.append("%s: notes_marker must be a non-empty string on a single line "
                            "(the literal text that marks a note), not %r" % (path, marker))
    effective = {key: data.get(key, default) for key, (default, _) in DEFAULTS.items()}
    if (not uses_github(effective)
            and not (isinstance(data.get("base_branch"), str) and data["base_branch"].strip())):
        problems.append("%s: base_branch is not set, and without GitHub there is nothing "
                        "to ask for a default" % path)
    if not str(data.get("test_command") or "").strip():
        problems.append(
            "%s: test_command is not set. An unattended session has to know what "
            "green means before it may commit. A project with no tests can set it "
            "to a command that exits 0." % path)
    return problems


def validate(root=None):
    """Everything wrong with this repository's configuration, as messages."""
    root = pathlib.Path(root or repo_root())
    path = root / CONFIG_FILENAME

    if not path.exists():
        return ["%s is missing from %s" % (CONFIG_FILENAME, root)]
    data, error = read_settings(root)
    if error:
        return [error]
    return validate_data(data, path)


# Settings that are always written, even when they are the defaults: the file
# should say what the runs use, not leave it to the plugin's defaults, which can
# change between versions.
ALWAYS_WRITTEN = ("model", "effort", "tracker", "landing")


def write(values, root=None):
    """Merge `values` over the repository's `.issue-pilot.json` and write the result.

    The only thing that writes the file during `/issue-pilot:init`.  Starts from
    the settings the file holds, applies `values` on top (`None` removes a key),
    so whatever is not mentioned stays exactly as it was.  The result is
    validated with the rules of `check` before the file is touched; on any
    problem nothing is written and the problems are returned.  Returns
    `(problems, report)`; `report` has one line per setting that changed.
    """
    root = pathlib.Path(root or repo_root())
    path = root / CONFIG_FILENAME
    existing, error = read_settings(root)
    if error:
        return [error], []
    if not isinstance(values, dict):
        return ["the values must be a JSON object of settings"], []

    merged = dict(existing)
    for key, value in values.items():
        if value is None:
            merged.pop(key, None)
        else:
            merged[key] = value
    for key in ALWAYS_WRITTEN:
        merged.setdefault(key, DEFAULTS[key][0])
    if merged["tracker"] == "local":
        merged.setdefault("issues_dir", DEFAULTS["issues_dir"][0])

    problems = validate_data(merged, path)
    if problems:
        return problems, []

    result = {key: merged[key] for key in DEFAULTS if key in merged}
    report = []
    for key in result:
        if key not in existing:
            report.append("added %s: %s" % (key, json.dumps(result[key], ensure_ascii=False)))
        elif existing[key] != result[key]:
            report.append("changed %s: %s -> %s" % (
                key, json.dumps(existing[key], ensure_ascii=False),
                json.dumps(result[key], ensure_ascii=False)))
    for key in existing:
        if key not in result:
            report.append("removed %s (was %s)" % (key, json.dumps(existing[key], ensure_ascii=False)))

    text = json.dumps(result, indent=2, ensure_ascii=False) + "\n"
    if not path.exists() or path.read_text() != text:
        # Temporary file beside the target, then rename: an interrupted write
        # leaves the old file, never half of a new one.
        fd, tmp = tempfile.mkstemp(dir=root, prefix=CONFIG_FILENAME + ".")
        try:
            with os.fdopen(fd, "w") as handle:
                handle.write(text)
            if path.exists():
                os.chmod(tmp, path.stat().st_mode & 0o777)
            else:
                umask = os.umask(0)
                os.umask(umask)
                os.chmod(tmp, 0o666 & ~umask)
            os.replace(tmp, path)
        except BaseException:
            pathlib.Path(tmp).unlink(missing_ok=True)
            raise
    return [], report or ["unchanged"]


def _copilot_timeout():
    """Seconds one `copilot` query may take; ISSUE_PILOT_COPILOT_TIMEOUT overrides the 10."""
    try:
        value = float(os.environ.get("ISSUE_PILOT_COPILOT_TIMEOUT", ""))
    except ValueError:
        return 10.0
    return value if value > 0 else 10.0


def _copilot_query(*args):
    """The stripped stdout of `copilot <args>`, or None when it cannot say.

    None covers everything that can go wrong -- not installed, not executable,
    a non-zero exit, no answer within the timeout -- because the callers only
    decide what init asks, and a question not asked is the safe failure.  Never
    starts a session: only the read-only `help config` and `config <key>` are
    ever passed here.  Stdin is closed so nothing can wait for input.
    """
    try:
        out = subprocess.run(["copilot", *args], capture_output=True, text=True,
                             errors="replace", stdin=subprocess.DEVNULL,
                             timeout=_copilot_timeout())
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


_MODEL_ENTRY = re.compile(r"^\s*`model`:")
_NEXT_ENTRY = re.compile(r"^ {0,2}`")
_MODEL_ITEM = re.compile(r'^\s*-\s+"([^"\s]+)"\s*$')


def parse_copilot_models(text):
    """The model ids in the text of `copilot help config`, in the order it prints them.

    They are the `- "<id>"` lines under the entry that starts with `` `model`: ``,
    up to the next entry (a line of at most two spaces and a backtick) or the
    first line after the list that is not an item.  `[]` when the entry is not
    there.  No duplicates.
    """
    models, inside = [], False
    for line in (text or "").splitlines():
        if not inside:
            inside = bool(_MODEL_ENTRY.match(line))
            continue
        if _NEXT_ENTRY.match(line):
            break
        found = _MODEL_ITEM.match(line)
        if found:
            if found.group(1) not in models:
                models.append(found.group(1))
        elif models and line.strip():
            break
    return models


def copilot_models():
    """What Copilot CLI offers and what the user set in it, as a dict; never raises.

    `installed`: whether `copilot` is on PATH.  `models`: the ids it accepts
    (`[]` when it cannot be read).  `configured_model` / `configured_effort`:
    what the user set with `copilot config`, `None` when nothing is set.
    Copilot's own default model is not exposed anywhere, so it is not here.
    """
    result = {"installed": shutil.which("copilot") is not None, "models": [],
              "configured_model": None, "configured_effort": None}
    if not result["installed"]:
        return result
    result["models"] = parse_copilot_models(_copilot_query("help", "config"))
    result["configured_model"] = _copilot_query("config", "model") or None
    result["configured_effort"] = _copilot_query("config", "effortLevel") or None
    return result


def _opencode_timeout():
    """Seconds one `opencode` query may take; ISSUE_PILOT_OPENCODE_TIMEOUT overrides the 10."""
    try:
        value = float(os.environ.get("ISSUE_PILOT_OPENCODE_TIMEOUT", ""))
    except ValueError:
        return 10.0
    return value if value > 0 else 10.0


def opencode_binary():
    """The `opencode` binary, or None: on PATH, else where opencode's installer puts it.

    The same lookup as `engine_prerequisites` in scripts/engines/opencode.sh (a
    shell function and a Python one cannot share code cheaply, so the two are
    kept in step by tests/test_pilot_config.py and tests/test_opencode_engine.py):
    ~/.opencode/bin is on the PATH of interactive shells only.
    """
    found = shutil.which("opencode")
    if found:
        return found
    installed = pathlib.Path.home() / ".opencode" / "bin" / "opencode"
    return str(installed) if os.access(installed, os.X_OK) and installed.is_file() else None


_OPENCODE_MODEL = re.compile(r"^[^\s/#]+/\S+$")


def parse_opencode_models(text):
    """The `provider/model` lines of the text of `opencode models`, in order, no duplicates."""
    models = []
    for line in (text or "").splitlines():
        line = line.strip()
        if _OPENCODE_MODEL.match(line) and line not in models:
            models.append(line)
    return models


def opencode_models():
    """What opencode offers, as a dict; never raises and never starts a session.

    `installed`: whether the binary was found (see `opencode_binary`).  `models`:
    the ids `opencode models` prints (it costs nothing and starts no session),
    `[]` when it cannot be read: a non-zero exit, no answer within the timeout.
    """
    binary = opencode_binary()
    result = {"installed": binary is not None, "models": []}
    if binary is None:
        return result
    try:
        out = subprocess.run([binary, "models"], capture_output=True, text=True,
                             errors="replace", stdin=subprocess.DEVNULL,
                             timeout=_opencode_timeout())
    except (OSError, subprocess.SubprocessError):
        return result
    if out.returncode == 0:
        result["models"] = parse_opencode_models(out.stdout)
    return result


def codex_models():
    """What Codex CLI offers, as a dict; never raises and spends no usage.

    `installed`: whether `codex` is on PATH.  `models`: the ids of the entries of
    `model/list` that are not hidden, `[]` when they cannot be read (no answer
    within the timeout, a failing server).  `default_model`: the id of the entry
    marked `isDefault`, or None.  Asked of `codex app-server` through
    scripts/codex_rpc.py, the one place that talks to it.
    """
    result = {"installed": shutil.which("codex") is not None, "models": [],
              "default_model": None}
    if not result["installed"]:
        return result
    try:
        here = str(pathlib.Path(__file__).resolve().parent)
        if here not in sys.path:
            sys.path.insert(0, here)
        import codex_rpc
        answer = codex_rpc.models()
        entries = answer.get("data") if isinstance(answer, dict) else None
        for entry in entries if isinstance(entries, list) else []:
            if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
                continue
            if entry.get("isDefault") and result["default_model"] is None:
                result["default_model"] = entry["id"]
            if not entry.get("hidden") and entry["id"] not in result["models"]:
                result["models"].append(entry["id"])
    except Exception:
        result["models"] = []
        result["default_model"] = None
    return result


def engines():
    """What a shell can learn about the four engines, as a dict; never raises, starts no session."""
    return {"claude": {"installed": shutil.which("claude") is not None},
            "copilot": copilot_models(),
            "opencode": opencode_models(),
            "codex": codex_models()}


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("get", help="print one setting, empty if unset")
    p.add_argument("key")

    p = sub.add_parser("show", help="print the effective configuration as JSON")
    p.add_argument("--describe", action="store_true",
                   help="document every setting instead of printing values")

    sub.add_parser("base-branch", help="resolve the base branch, asking GitHub if needed")
    sub.add_parser("path", help="print where run state is kept")
    sub.add_parser("home", help="print the directory run state, logs and the opencode session markers live under")
    sub.add_parser("version", help="print the running version and the path it runs from")

    p = sub.add_parser("copilot-models",
                       help="print as JSON whether Copilot CLI is installed, the models it accepts "
                            "and the model and effort set in it")
    p.add_argument("--check", metavar="ID",
                   help="exit 0 when ID is one of the models, 2 when it is not")

    p = sub.add_parser("opencode-models",
                       help="print as JSON whether opencode is installed and the models it lists")
    p.add_argument("--check", metavar="ID",
                   help="exit 0 when ID (a `#variant` suffix is ignored) is one of the models, "
                        "2 when it is not")

    p = sub.add_parser("codex-models",
                       help="print as JSON whether Codex CLI is installed, the models it lists "
                            "(`codex app-server`, no usage spent) and its default")
    p.add_argument("--check", metavar="ID",
                   help="exit 0 when ID is one of the models, 2 when it is not")

    sub.add_parser("engines",
                   help="print as JSON, for claude, copilot, opencode and codex, whether each is "
                        "installed and the models it offers")

    sub.add_parser("uses-github", help="print yes when gh is needed (tracker or landing is GitHub's), else no")
    sub.add_parser("remote", help="print origin when that remote exists, nothing otherwise")
    sub.add_parser("hosting", help="print as JSON whether origin exists and whether it is on GitHub")
    p = sub.add_parser("exclude", help="keep paths out of git in this clone (.git/info/exclude)")
    p.add_argument("paths", nargs="+")
    p = sub.add_parser("tracking", help="print ignored or versioned for a path")
    p.add_argument("path")
    sub.add_parser("default-branch", help="print the repository's default branch on GitHub")
    sub.add_parser("check", help="fail unless this repository is configured")
    sub.add_parser("detect", help="propose a configuration for this repository, starting from the existing file")
    sub.add_parser("current", help="print as JSON the settings .issue-pilot.json itself contains ({} when there is none)")
    p = sub.add_parser("write", help="merge settings from a JSON file over .issue-pilot.json, validate, and write it")
    p.add_argument("--values-file", required=True,
                   help="JSON object with the settings to set; a null value removes the key")

    p = sub.add_parser("branch-name", help="print the branch a run over these issues uses")
    p.add_argument("issues", nargs="+", type=int)

    p = sub.add_parser("notes-file", help="print where a run over these issues keeps its answers")
    p.add_argument("--fresh", action="store_true",
                   help="first remove any file already at that path, and the old-format "
                        "notes (state/issues-notes-*.txt), so the caller writes a new one")
    p.add_argument("issues", nargs="+", type=int)

    argv = sys.argv[1:]
    if argv[:1] in (["branch-name"], ["notes-file"]):
        argv = without_engine_option(argv)
    args = ap.parse_args(argv)

    if args.cmd == "get":
        if args.key not in DEFAULTS:
            sys.exit(f"unknown setting {args.key!r}; known: {', '.join(sorted(DEFAULTS))}")
        value = load()[args.key]
        if value is None or value == []:
            return
        print(",".join(str(v) for v in value) if isinstance(value, list) else value)
    elif args.cmd == "show":
        if args.describe:
            for key, (default, doc) in DEFAULTS.items():
                print(f"{key}\n    {doc}\n    default: {json.dumps(default)}\n")
        else:
            print(json.dumps(load(), indent=2))
    elif args.cmd == "base-branch":
        print(resolve_base_branch())
    elif args.cmd == "path":
        print(state_dir())
    elif args.cmd == "home":
        # Creates nothing: the opencode plugin asks once, to find the session
        # markers the driver writes under it (opencode-sessions/).
        print(home())
    elif args.cmd == "version":
        root, version = running_copy()
        print(version or "unknown")
        print(root)
    elif args.cmd == "uses-github":
        print("yes" if uses_github() else "no")
    elif args.cmd == "remote":
        if has_origin():
            print("origin")
    elif args.cmd == "hosting":
        print(json.dumps(hosting()))
    elif args.cmd == "copilot-models":
        info = copilot_models()
        if args.check is None:
            print(json.dumps(info))
        elif not info["models"]:
            print("note: the list of Copilot models is not available (see `copilot help config`); "
                  "%s was not checked" % args.check, file=sys.stderr)
        elif args.check not in info["models"]:
            print("%s is not a model Copilot CLI accepts; `copilot help config` lists them"
                  % args.check, file=sys.stderr)
            sys.exit(2)
    elif args.cmd == "opencode-models":
        info = opencode_models()
        if args.check is None:
            print(json.dumps(info))
        elif not info["models"]:
            print("note: the list of opencode models is not available (see `opencode models`); "
                  "%s was not checked" % args.check, file=sys.stderr)
        elif args.check.split("#", 1)[0] not in info["models"]:
            print("%s is not a model opencode lists; `opencode models` lists them"
                  % args.check, file=sys.stderr)
            sys.exit(2)
    elif args.cmd == "codex-models":
        info = codex_models()
        if args.check is None:
            print(json.dumps(info))
        elif not info["models"]:
            print("note: the list of Codex models is not available (see `codex app-server`, "
                  "or ask in a Codex session); %s was not checked" % args.check, file=sys.stderr)
        elif args.check not in info["models"]:
            print("%s is not a model Codex CLI lists; `python3 scripts/pilot_config.py codex-models` "
                  "lists them" % args.check, file=sys.stderr)
            sys.exit(2)
    elif args.cmd == "engines":
        print(json.dumps(engines()))
    elif args.cmd == "exclude":
        print("\n".join(exclude(args.paths)))
    elif args.cmd == "tracking":
        print(tracking(args.path))
    elif args.cmd == "default-branch":
        print(default_branch())
    elif args.cmd == "check":
        problems = validate()
        if problems:
            print("issue-pilot is not configured for this repository.\n", file=sys.stderr)
            for problem in problems:
                print("  " + problem, file=sys.stderr)
            print("\nRun /issue-pilot:init to set it up.", file=sys.stderr)
            sys.exit(1)
        print("ok: %s" % (pathlib.Path(repo_root()) / CONFIG_FILENAME))
    elif args.cmd == "detect":
        print(json.dumps(detect(), indent=2))
    elif args.cmd == "current":
        print(json.dumps(current(), indent=2))
    elif args.cmd == "write":
        try:
            values = json.loads(pathlib.Path(args.values_file).read_text())
        except (OSError, json.JSONDecodeError) as exc:
            print("error: %s: %s" % (args.values_file, exc), file=sys.stderr)
            sys.exit(2)
        problems, report = write(values)
        if problems:
            print("nothing was written:", file=sys.stderr)
            for problem in problems:
                print("  " + problem, file=sys.stderr)
            sys.exit(2)
        print("\n".join(report))
    elif args.cmd == "branch-name":
        print(branch_name(args.issues))
    elif args.cmd == "notes-file":
        print(fresh_notes_file(args.issues) if args.fresh else notes_file(args.issues))


if __name__ == "__main__":
    main()
