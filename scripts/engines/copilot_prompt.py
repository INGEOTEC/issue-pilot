#!/usr/bin/env python3
"""Build the per-issue prompt of the Copilot engine from scripts/prompts/one.md.

Copilot CLI has no flag for an extra system prompt, so the rules every
autonomous session must follow travel in the prompt.  one.md is the Claude Code
prompt and is never edited for Copilot: this takes the text the driver already
rendered (or the raw file, to check) and replaces the section that begins at
the heading `## First of all: how NOT to kill the run` and ends just before
`## What to do` with the Copilot one in scripts/prompts/one-copilot-rules.md.

    copilot_prompt.py check <one.md>        exit 0, or 78 when it cannot be built
    copilot_prompt.py build <rules.md>      the rendered prompt on stdin, the
                                            Copilot prompt on stdout

Both headings have to be found exactly once, as whole lines: a future edit of
one.md must not silently give a Copilot session the Claude rules, or none.
"""
import pathlib
import sys

START = "## First of all: how NOT to kill the run"
END = "## What to do"
HERE = pathlib.Path(__file__).resolve().parent


def fail(message):
    sys.stderr.write("error: %s\n" % message)
    sys.exit(78)


def locate(lines):
    """Indexes of the two heading lines, or exit 78."""
    found = {}
    for heading in (START, END):
        at = [i for i, line in enumerate(lines) if line.rstrip() == heading]
        if len(at) != 1:
            fail("the per-issue prompt (scripts/prompts/one.md) must have the heading "
                 "'%s' exactly once, and has it %d times; the Copilot engine builds "
                 "its prompt by replacing the section it starts. Update "
                 "scripts/engines/copilot_prompt.py with the prompt." % (heading, len(at)))
        found[heading] = at[0]
    if found[START] >= found[END]:
        fail("in the per-issue prompt, '%s' must come before '%s'" % (START, END))
    return found[START], found[END]


def build(text, rules):
    lines = text.split("\n")
    start, end = locate(lines)
    section = rules.rstrip("\n").split("\n") + [""]
    return "\n".join(lines[:start] + section + lines[end:])


def main(argv):
    if len(argv) == 3 and argv[1] == "check":
        locate(pathlib.Path(argv[2]).read_text().split("\n"))
        return 0
    if len(argv) == 3 and argv[1] == "build":
        rules = pathlib.Path(argv[2]).read_text()
        if not rules.startswith(START + "\n"):
            fail("%s must start with the heading '%s'" % (argv[2], START))
        sys.stdout.write(build(sys.stdin.read(), rules))
        return 0
    sys.stderr.write("usage: copilot_prompt.py check <one.md> | build <rules.md> < prompt\n")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
