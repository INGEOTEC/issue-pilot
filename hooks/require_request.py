#!/usr/bin/env python3
"""Refuse /issue-pilot:plan or /issue-pilot:fix with nothing said,
/issue-pilot:fix with text when there is no run to fix, and /issue-pilot:plan
while the repository has a run that has not landed.

A UserPromptSubmit hook.  The command's own instructions say the same thing,
but an instruction can be argued with and a hook cannot: the prompt never
reaches the model, and the person is told why.  The whole point of writing the
issue -- or the review fix -- first is that the run is based on what was SAID;
one produced from an empty request is the model guessing what somebody might
have wanted, which is exactly the failure this workflow exists to prevent.

With text, a fix is recorded on a run that finished and has no pull request yet,
or whose pull request is failing its checks.  Typed with nothing of the sort
behind it -- no run state for the repository, or one that already landed (merge,
push or branch) -- it is nearly always /issue-pilot:plan that was meant, so the
refusal hands that command back with the same text: a fix with text never starts
a run of its own, there has to have been a plan and a run.  Whether the checks of
a recorded pull request are failing needs the network, so the hook lets that
case through: that decision belongs to `issues_state.py fix-gate`, which the
command runs first, not to a hook with a 10 second budget that must never get in
the way.  Any doubt about the repository or its state lets a fix with text
through.

/issue-pilot:plan checks out the base branch and writes the plan against code
that does not have the work of a run still waiting on its branch -- or, while a
driver is running, checks out another branch under it.  So a plan (with text or
`--update <n>`) is refused when a run state exists for the repository and
records no landing at all (no `pull_request` entry of any kind: a pull request,
merge, push or branch all mean `/issue-pilot:pr` already put the repository back
on the base branch).  The refusal says to use /issue-pilot:fix, /issue-pilot:pr
or /issue-pilot:status as the state calls for.  `/issue-pilot:plan --force ...`
goes through whatever the state: the way past it for planning something
unrelated on purpose, or when the state belongs to abandoned work.
`/issue-pilot:plan --aside ...` goes through too, and is the way that does not
disturb the run: the command then plans in a separate detached worktree of the
base branch (`scripts/plan_aside.sh`) instead of checking the base out in the
working tree, so there is nothing to refuse.  Both flags are accepted in either
order, and neither is part of the request.  The check reads one file: no
network, nothing created, and any doubt lets the plan pass.

Without text, the one thing that counts as saying it without typing it is a note
left in the files, recognised through the project's `notes_marker`
(.issue-pilot.json).  With the marker set, an empty /issue-pilot:fix is let
through WITHOUT looking for notes: the hook only reads the setting
(`pilot_config.py get notes_marker`, with a timeout, which also honours the
environment override).  Whether there are notes is decided afterwards by the
command, with `scripts/notes_scan.py`, once `base_sync.sh` has brought in what
is on the remote.  That order matters: the notes are typically written on
Overleaf, so when the prompt is typed they are still on the remote, not in the
local repository, and a hook that scanned the local files would refuse exactly
the case this exists for (and a hook must not fetch).  Without a marker, and
whenever the setting cannot be read (not a repository, a broken configuration,
a timeout), an empty fix is refused: for an empty request, unlike for every
other prompt this hook sees, doubt is a reason to block.  /issue-pilot:plan has
no such way in: an empty one is always refused.

Reads the hook payload on stdin and exits 2 -- block, show stderr -- when the
prompt is /issue-pilot:plan with nothing after it, /issue-pilot:fix with nothing
after it and no `notes_marker`, or /issue-pilot:fix with text in a repository
with no run waiting for one (no run, or one that landed with merge, push or
branch).  Anything else, including a payload it cannot parse and any doubt about
the repository or its state for a fix with text, exits 0: this hook must never
get in the way of any other prompt.

opencode launches no prompt hooks.  The commands installed as plain files run
`require_request.py gate <plan|fix> [--force] [--aside] [--update] [--text]` first (see
`gate`), which asks `verdict` the same question with the same messages.  The
opencode plugin runs this script as the hook, with the request's real text on
stdin, and on exit 2 asks `require_request.py opencode-refusal` (the message on
stdin) for the instruction to send instead of the command.  With no arguments
the script is the hook it has always been.

Under Codex CLI the plugin's `codex/hooks.json` runs `require_request.py --host
codex` as its UserPromptSubmit hook.  Codex sets no variable of its own for a hook
(codex-cli 0.180.0, 2026-12-30), so the host is said on the command line and
`pilot_host.py` is not asked.  The payload is the same JSON, with the prompt as the
person typed it: `$issue-pilot-plan <request>` or `$issue-pilot-fix <request>`.
That is turned into the `/issue-pilot:<name> <request>` that `verdict` understands,
and a refusal exits 2 (the turn does not run) with the message on stderr plus one
line on how the commands are typed there.  Any other prompt, broken input and any
exception exit 0 and print nothing.  Codex runs hooks only once the user trusts
them, so nothing depends on this: the skills of plan and fix run `gate` first.

Under GitHub Copilot CLI (recognised by `pilot_host.hook_host()`, that is by
COPILOT_HOOK_DEPTH, and only then) exit 2 does not block a prompt and the commands'
`${CLAUDE_PLUGIN_ROOT}` is not expanded, so `copilot_response` answers instead
with JSON on stdout, `{"additionalContext": ...}`, and exit 0: the plugin root
for an issue-pilot command, or -- where this hook would exit 2 -- an instruction
to refuse with the very same message.  That is one early branch of `main`; the
flow above it is the one that has always run, and it is what runs under Claude
Code and on any doubt about the host.
"""
import json
import os
import pathlib
import re
import subprocess
import sys

PLAN_MESSAGE = """issue-pilot: /issue-pilot:plan needs to be told what to plan.

  The plan is written from what you say, not from a guess at what you might
  want.  Give it the request in a sentence or two:

    /issue-pilot:plan add a --format flag to the export command
    /issue-pilot:plan --update 42     (rewrite an existing issue instead)
"""

FIX_MESSAGE = """issue-pilot: /issue-pilot:fix needs to be told what the review found.

  A review fix is recorded from what you say, not from a guess at what might
  be wrong.  Give it the finding in a sentence or two:

    /issue-pilot:fix the export flag is ignored when --quiet is set
"""

FIX_NO_RUN_MESSAGE = """issue-pilot: /issue-pilot:fix has no finished run to fix here.

  A review fix corrects the branch of a run that has finished and has no pull
  request yet, or whose pull request is failing its checks.  This repository
  has no such run.  If you meant to plan new work, that is /issue-pilot:plan:

    /issue-pilot:plan {text}
"""

FIX_LANDED_LINE = """
  This run already landed (merged, pushed or kept as a branch), so a finding
  on it goes in by hand, not through this command.
"""

# Review fix-2 of this run: a plan typed while a run is open was accepted.
PLAN_OPEN_RUN_MESSAGE = """issue-pilot: /issue-pilot:plan is refused while a run is open here.

  {situation}
  Planning checks out the base branch and writes the plan against code that does
  not have this run's work, and that is not what you want.
{way}    /issue-pilot:plan --aside {text}
                        plan now, in a separate tree of the base branch,
                        without touching the run

  To plan something unrelated on purpose, or if that run was abandoned, say so:

    /issue-pilot:plan --force {text}
"""

PLAN_FINISHED_RUN_WAY = """
    /issue-pilot:fix <what you found>   add a finding to this run
    /issue-pilot:pr                     land it; plan afterwards
"""

PLAN_UNDER_WAY_WAY = """
    /issue-pilot:status                 see where the run stands
"""

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent / "scripts"
# Well inside the hook's 10 second budget.
CONFIG_TIMEOUT = 4

# Installed as a plugin the commands are /issue-pilot:plan and /issue-pilot:fix;
# installed by hand they have the same names, so one pattern covers both.
COMMAND = re.compile(r"^/issue-pilot:(plan|fix)\b(.*)$", re.DOTALL)
# `--force` and `--aside` are for the hook and the command, not part of the
# request text; they come first, in either order.
FORCE = re.compile(r"^--force(?=\s|$)\s*")
ASIDE = re.compile(r"^--aside(?=\s|$)\s*")
# `--update <n>` is a complete request on its own: the issue supplies the text.
# Only /issue-pilot:plan has an --update form; a fix has no issue to reread.
UPDATE = re.compile(r"^--update\s+#?\d+\b")


def state_file(cwd):
    """The run state file of the repository at `cwd`, or None when unsure.

    Resolved like pilot_config.home() and issues_state.repo_slug(), but without
    pilot_config.state_dir(): that creates the directory, and a hook must not
    leave anything behind.
    """
    if not cwd or not os.path.isdir(cwd):
        return None
    try:
        out = subprocess.run(["git", "-C", cwd, "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, timeout=5)
    except Exception:
        return None
    root = out.stdout.strip()
    if out.returncode != 0 or not root:
        return None
    explicit = os.environ.get("ISSUE_PILOT_HOME")
    if explicit:
        home = pathlib.Path(explicit)
    else:
        claude_dir = os.environ.get("CLAUDE_CONFIG_DIR")
        base = pathlib.Path(claude_dir) if claude_dir else pathlib.Path.home() / ".claude"
        home = base / "issue-pilot"
    slug = root.strip("/").replace("/", "-")
    return home / "state" / f"issues-run-{slug}.json"


def fix_without_run(cwd, text):
    """The refusal for a fix with no run waiting for it, or None to let it pass."""
    try:
        path = state_file(cwd)
        if path is None:
            return None
        if not path.exists():
            return FIX_NO_RUN_MESSAGE.format(text=text)
        state = json.loads(path.read_text())
        pull_request = state.get("pull_request") if isinstance(state, dict) else None
        # A record with no `kind` is a pull request; for those the network
        # decides (fix-gate), not this hook.
        if pull_request and pull_request.get("kind", "pull_request") != "pull_request":
            return FIX_NO_RUN_MESSAGE.format(text=text) + FIX_LANDED_LINE
    except Exception:
        pass
    return None


def plan_with_open_run(cwd, text):
    """The refusal for a plan while a run has not landed, or None to let it pass."""
    try:
        path = state_file(cwd)
        if path is None or not path.exists():
            return None
        state = json.loads(path.read_text())
        if not isinstance(state, dict) or state.get("pull_request"):
            return None
        branch = state.get("branch") or "the run branch"
        status = state.get("status")
        finished = (isinstance(status, dict) and status
                    and all(v == "done" for v in status.values())
                    and not state.get("blocked"))
        if finished:
            situation = (f"The run on branch {branch} is finished and waiting: "
                         "every item is done and nothing has landed yet.")
            way = PLAN_FINISHED_RUN_WAY
        else:
            situation = f"A run is under way on branch {branch}."
            way = PLAN_UNDER_WAY_WAY
        return PLAN_OPEN_RUN_MESSAGE.format(situation=situation, way=way, text=text)
    except Exception:
        return None


def notes_marker_is_set(cwd):
    """Whether the project at `cwd` sets `notes_marker`; False on any doubt."""
    if not cwd or not os.path.isdir(cwd):
        return False
    try:
        got = subprocess.run([sys.executable, str(SCRIPTS / "pilot_config.py"),
                              "get", "notes_marker"], cwd=cwd, capture_output=True,
                             text=True, timeout=CONFIG_TIMEOUT)
    except Exception:
        return False
    return got.returncode == 0 and bool(got.stdout.strip())


def verdict(prompt, cwd=None):
    """(exit code, message to print) -- 0 and None let the prompt through."""
    match = COMMAND.match((prompt or "").strip())
    if not match:
        return 0, None
    command, rest = match.group(1), match.group(2).strip()
    if command == "fix":
        if not rest:
            # With a marker the command decides, after syncing the base.
            return (0, None) if notes_marker_is_set(cwd) else (2, FIX_MESSAGE)
        # With text a fix corrects a run, so there has to be one: see
        # fix_without_run.  Whether that run is in a state to be fixed (a
        # pull request's checks, say) is `issues_state.py fix-gate`'s decision.
        message = fix_without_run(cwd, rest)
        return (2, message) if message else (0, None)
    force = aside = False
    while True:
        for flag, pattern in (("force", FORCE), ("aside", ASIDE)):
            match = pattern.match(rest)
            if match:
                force, aside = force or flag == "force", aside or flag == "aside"
                rest = rest[match.end():].strip()
                break
        else:
            break
    if not (UPDATE.match(rest) or (rest and rest != "--update")):
        return 2, PLAN_MESSAGE
    if not (force or aside):
        message = plan_with_open_run(cwd, rest)
        if message:
            return 2, message
    return 0, None


def is_copilot_hook():
    """Whether Copilot CLI launched this hook; False on any doubt."""
    try:
        sys.path.insert(0, str(SCRIPTS))
        try:
            import pilot_host
            return pilot_host.hook_host() == "copilot"
        finally:
            sys.path.remove(str(SCRIPTS))
    except Exception:
        return False


ISSUE_PILOT_COMMAND = re.compile(r"^/issue-pilot:")

COPILOT_ROOT_CONTEXT = """\
The issue-pilot command files write ${CLAUDE_PLUGIN_ROOT} for the directory of
the issue-pilot plugin. Here that directory is {root} . Wherever the
instructions of this command contain ${CLAUDE_PLUGIN_ROOT}, read it as that
path (for example python3 "${CLAUDE_PLUGIN_ROOT}/scripts/pilot_config.py" is
python3 "{root}/scripts/pilot_config.py"); the variable is not set in your
shell, so write the path out in full when you run a command.
"""

COPILOT_REFUSAL_CONTEXT = """\
STOP. This issue-pilot request is refused and must not be carried out. Do not
run the command, do not read or explore the repository, do not run any tool and
do not ask questions. Reply with the message between the lines below, exactly as
written, and then stop.

-----
{message}
-----
"""


def copilot_response(prompt, cwd):
    """The JSON to print under Copilot CLI, or None to print nothing.

    Reuses `verdict` for which prompts are refused and with what text: exit 2 is
    not honoured there, so the refusal travels as an instruction instead.
    """
    if not ISSUE_PILOT_COMMAND.match((prompt or "").strip()):
        return None
    code, message = verdict(prompt, cwd)
    if code == 2 and message:
        text = COPILOT_REFUSAL_CONTEXT.format(message=message.rstrip("\n"))
    else:
        root = os.environ.get("CLAUDE_PLUGIN_ROOT") or str(SCRIPTS.parent)
        text = COPILOT_ROOT_CONTEXT.replace("{root}", root)
    return json.dumps({"additionalContext": text})


# The one line opencode adds to every refusal: the messages say /issue-pilot:<name>.
OPENCODE_REFUSAL_NOTE = "In opencode these commands are typed `/issue-pilot/<name>`."


def opencode_refusal(message):
    """The instruction the opencode plugin sends in place of a refused command.

    Like Copilot, opencode runs no prompt hook whose refusal reaches the person,
    so the refusal travels as an instruction to the model: the same text as
    COPILOT_REFUSAL_CONTEXT, with the message (which `verdict` wrote for the
    `/issue-pilot:<name>` spelling) followed, inside the block that is to be
    repeated, by how the commands are typed in opencode.
    """
    return COPILOT_REFUSAL_CONTEXT.format(
        message=message.rstrip("\n") + "\n" + OPENCODE_REFUSAL_NOTE)


# What stands for the request's text in the prompt `gate` builds: it appears in
# the messages that suggest a command ("/issue-pilot:plan --force <...>"), where
# a template reads better than a made-up request.
GATE_TEXT = "<what you want built>"


def gate(argv):
    """`gate <plan|fix> [--force] [--aside] [--update] [--text]`: the verdict, for a host with no prompt hook.

    opencode's plain-files commands have no hooks, so the installed /issue-pilot/plan and /issue-pilot/fix
    ask for the verdict as the first thing they do.  The facts arrive as flags and
    are turned into the prompt `verdict` expects (`/issue-pilot:<command>`, then
    `--force`, `--aside`, `--update 1`, GATE_TEXT for `--text`): the text of the
    request itself never travels through the shell, the model only says whether
    there was any.  Prints the refusal on stdout and returns 2, or prints nothing
    and returns 0.
    """
    flags = {"--force", "--aside", "--update", "--text"}
    if not argv or argv[0] not in ("plan", "fix") or set(argv[1:]) - flags:
        sys.stderr.write("usage: require_request.py gate <plan|fix> [--force] [--aside] [--update] [--text]\n")
        return 64
    command, given = argv[0], set(argv[1:])
    words = ["/issue-pilot:" + command]
    # Only a plan has the --force, --aside and --update forms; for a fix they
    # would be read as the text of the request, so they are not passed on.
    if command == "plan" and "--force" in given:
        words.append("--force")
    if command == "plan" and "--aside" in given:
        words.append("--aside")
    if command == "plan" and "--update" in given:
        words += ["--update", "1"]
    if "--text" in given:
        words.append(GATE_TEXT)
    code, message = verdict(" ".join(words), os.getcwd())
    if message:
        sys.stdout.write(message)
    return code


# The one line the Codex hook adds to every refusal: the messages say /issue-pilot:<name>.
CODEX_REFUSAL_NOTE = "In Codex these commands are typed `$issue-pilot-<name>`."
# How a Codex prompt names the two commands this hook looks at (a skill is typed
# `$<skill name>`, followed by the request).
CODEX_COMMAND = re.compile(r"^\$issue-pilot-(plan|fix)(?=\s|$)(.*)$", re.DOTALL)


def codex_hook():
    """The `--host codex` hook: 2 with the refusal on stderr, or 0 and silence."""
    try:
        payload = json.load(sys.stdin)
        prompt, cwd = payload.get("prompt"), payload.get("cwd")
        match = CODEX_COMMAND.match(prompt.strip())
        if not match:
            return 0
        code, message = verdict("/issue-pilot:%s %s" % (match.group(1), match.group(2).strip()), cwd)
        if code == 2 and message:
            sys.stderr.write(message.rstrip("\n") + "\n\n" + CODEX_REFUSAL_NOTE + "\n")
            return 2
    except Exception:
        pass
    return 0


def main():
    if sys.argv[1:3] == ["--host", "codex"]:
        return codex_hook()
    if len(sys.argv) > 1 and sys.argv[1] == "gate":
        return gate(sys.argv[2:])
    if len(sys.argv) > 1 and sys.argv[1] == "opencode-refusal":
        # The message (what hook mode printed on stderr) on stdin; the opencode
        # plugin asks for the wrapped text here and does not copy it.
        sys.stdout.write(opencode_refusal(sys.stdin.read()))
        return 0
    try:
        payload = json.load(sys.stdin)
        prompt, cwd = payload.get("prompt"), payload.get("cwd")
    except Exception:
        return 0
    if is_copilot_hook():
        try:
            answer = copilot_response(prompt, cwd)
        except Exception:
            answer = None
        if answer:
            sys.stdout.write(answer + "\n")
            return 0
    code, message = verdict(prompt, cwd)
    if message:
        sys.stderr.write(message)
    return code


if __name__ == "__main__":
    sys.exit(main())
