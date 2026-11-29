#!/usr/bin/env python3
"""Refuse /issue-pilot:plan or /issue-pilot:fix with nothing said.

A UserPromptSubmit hook.  The command's own instructions say the same thing,
but an instruction can be argued with and a hook cannot: the prompt never
reaches the model, and the person is told why.  The whole point of writing the
issue -- or the review fix -- first is that the run is based on what was SAID;
one produced from an empty request is the model guessing what somebody might
have wanted, which is exactly the failure this workflow exists to prevent.

The one thing that counts as saying it without typing it is a note left in the
files: when the project sets `notes_marker` (.issue-pilot.json) and at least one
tracked file carries it, an empty /issue-pilot:fix is let through, and the notes
are the request.  The scan is scripts/notes_scan.py, run with a timeout.  When
it cannot be carried out (not a repository, a broken configuration, a timeout)
an empty fix is refused: for an empty request, unlike for every other prompt
this hook sees, doubt is a reason to block.  /issue-pilot:plan has no such way
in: an empty one is always refused.

This hook does not decide anything about runs.  /issue-pilot:fix with text
works whether or not a run is open (with none, it starts a standalone fix run
of its own), and which of its modes applies -- including whether the checks of a
recorded pull request are failing, which needs the network -- is decided by
`issues_state.py fix-gate`, which the command runs first, not by a hook with a
10 second budget that must never get in the way.

Reads the hook payload on stdin and exits 2 -- block, show stderr -- when the
prompt is /issue-pilot:plan with nothing after it, or /issue-pilot:fix with
nothing after it and no note in the files.  Anything else, including a payload
it cannot parse, exits 0: this hook must never get in the way of any other
prompt.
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

FIX_NO_NOTES_MESSAGE = """issue-pilot: /issue-pilot:fix was given no text, and no note was found.

  This project marks notes with `{marker}` (notes_marker in .issue-pilot.json),
  and no tracked file contains it.  Either give the finding in a sentence or two:

    /issue-pilot:fix the export flag is ignored when --quiet is set

  or leave a note in a file, commit it, and run /issue-pilot:fix again.
"""

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent / "scripts"
# Well inside the hook's 10 second budget, with room for the two interpreters.
SCAN_TIMEOUT = 4

# Installed as a plugin the commands are /issue-pilot:plan and /issue-pilot:fix;
# installed by hand they have the same names, so one pattern covers both.
COMMAND = re.compile(r"^/issue-pilot:(plan|fix)\b(.*)$", re.DOTALL)
# `--update <n>` is a complete request on its own: the issue supplies the text.
# Only /issue-pilot:plan has an --update form; a fix has no issue to reread.
UPDATE = re.compile(r"^--update\s+#?\d+\b")


def run_script(name, args, cwd):
    return subprocess.run([sys.executable, str(SCRIPTS / name), *args], cwd=cwd,
                          capture_output=True, text=True, timeout=SCAN_TIMEOUT)


def notes_in_files(cwd):
    """`(count, marker)` of the notes in the tracked files at `cwd`, or None.

    None whenever the answer is not a clean one -- no marker, no directory, a
    broken configuration, a timeout -- and the caller refuses the empty fix.
    `marker` is only for the message and may be None.
    """
    if not cwd or not os.path.isdir(cwd):
        return None
    try:
        scan = run_script("notes_scan.py", ["list"], cwd)
        if scan.returncode != 0:
            return None
        count = len(json.loads(scan.stdout))
        marker = None
        if count == 0:
            got = run_script("pilot_config.py", ["get", "notes_marker"], cwd)
            marker = got.stdout.strip() or None if got.returncode == 0 else None
        return count, marker
    except Exception:
        return None


def verdict(prompt, cwd=None):
    """(exit code, message to print) -- 0 and None let the prompt through."""
    match = COMMAND.match((prompt or "").strip())
    if not match:
        return 0, None
    command, rest = match.group(1), match.group(2).strip()
    if command == "fix":
        if not rest:
            found = notes_in_files(cwd)
            if found is None:
                return 2, FIX_MESSAGE
            count, marker = found
            if count:
                return 0, None
            return 2, FIX_NO_NOTES_MESSAGE.format(marker=marker) if marker else FIX_MESSAGE
        # With text it always reaches the command: whether there is a run to
        # correct, or a standalone one to start, is `issues_state.py fix-gate`'s
        # decision (it may need GitHub), not this hook's.
        return 0, None
    if UPDATE.match(rest) or (rest and rest != "--update"):
        return 0, None
    return 2, PLAN_MESSAGE


def main():
    try:
        payload = json.load(sys.stdin)
        prompt, cwd = payload.get("prompt"), payload.get("cwd")
    except Exception:
        return 0
    code, message = verdict(prompt, cwd)
    if message:
        sys.stderr.write(message)
    return code


if __name__ == "__main__":
    sys.exit(main())
