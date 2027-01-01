#!/usr/bin/env python3
"""Render the issue-pilot commands for Codex CLI as skills, from the one source: commands/*.md.

Codex has no plugin commands: a plugin's `commands/*.md` do not become commands
there.  What a plugin (or a user) can give it are skills, so each command is
rendered as `issue-pilot-<name>/SKILL.md` and typed `$issue-pilot-<name> <request>`.
The command files are never forked or edited for Codex; this script changes the
text on its way out, in the manner of `opencode_commands.py` (whose `split` and
`description_text` it uses):

* the frontmatter becomes `name` and `description` (the description says to use the
  skill only when invoked by name, because Codex lets a model pick a skill alone);
* a preamble says up front what differs there;
* for `plan` and `fix` the gate follows: the instruction to run
  `hooks/require_request.py gate` before anything else.  It goes into both modes,
  because Codex hooks run only once the user trusts them, so nothing may depend
  on one;
* for `run` and `fix`, the Codex handoff replaces the host's callback and report
  instructions. The detached launcher itself returns the delivery mode;
* in the body, `${CLAUDE_PLUGIN_ROOT}` becomes the root, `$ARGUMENTS` becomes
  `<the request>` and `/issue-pilot:<name>` becomes `$issue-pilot-<name>`.

The root is `<ISSUE_PILOT_ROOT>` in plugin mode (`--plugin`): nothing is expanded
inside a SKILL.md, and `codex plugin add` copies the whole repository, so the
preamble tells the model to work the root out from the absolute path of the
SKILL.md.  With `--root DIR` it is that absolute path (the plain-files route).

    codex_commands.py render (--plugin | --root DIR) FILE
        the SKILL.md for the command file FILE
    codex_commands.py write (--plugin | --root DIR) DEST
        write DEST/issue-pilot-<name>/SKILL.md for every command file, and remove
        any DEST/issue-pilot-* directory that no longer has a command
    codex_commands.py list
        the names of the skills, as JSON

What was measured with codex-cli 0.180.0 on macOS, 2026-12-30 (facts; do not
explore Codex again to rediscover them):

* Every `codex` command needs stdin closed and a time limit: `codex plugin list`
  with stdin open never returned.  Write it as
  `perl -e 'alarm 60; exec @ARGV' codex ... </dev/null`.
* `codex plugin marketplace add <path or owner/repo>` reads
  `.agents/plugins/marketplace.json` at the root and, when that is missing,
  `.claude-plugin/marketplace.json`; the first wins when both exist.  This
  repository ships neither file: the catalog is `INGEOTEC/plugins`, one for every
  host that uses one.
* `codex plugin add <plugin>@<marketplace> --json` copies the whole source
  directory (here the repository root) to
  `~/.codex/plugins/cache/<marketplace>/<plugin>/<version>/` and writes
  `[marketplaces.<name>]` and `[plugins."<plugin>@<marketplace>"]` into
  `~/.codex/config.toml`; `codex plugin remove` and `codex plugin marketplace
  remove` undo it.
* The manifest is `.codex-plugin/plugin.json`.  A `"skills": "./codex/skills/"`
  path that is not `./skills/` is honoured.  A `"hooks": "./codex/hooks.json"`
  path replaces the default `hooks/hooks.json`; without a `hooks` key Codex finds
  `hooks/hooks.json` by itself, and would run Claude's two hooks under Codex once
  the user trusts them.
* A skill is `<skills dir>/<skill name>/SKILL.md` with `name` and `description`
  in the frontmatter.  The user invokes it by writing `$<skill name>` in the
  prompt, followed by the request.  The model sees the skill of a plugin as
  `<plugin>:<skill name>`, opens the SKILL.md by its absolute path in the plugin
  cache and gets the whole prompt, so what follows the name is the request.  This
  works in `codex exec` too.
* Inside a SKILL.md nothing is expanded: `${CLAUDE_PLUGIN_ROOT}`, `${PLUGIN_ROOT}`
  and `$ARGUMENTS` reach the model as literal text.
* A model can invoke a skill on its own when the description fits.
* Not measured: what the interactive TUI shows, and whether the model has a tool
  to ask the user a question.

Standard library only.
"""
import argparse
import json
import pathlib
import re
import shutil
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from opencode_commands import CommandError, description_text, split  # noqa: E402

PROMPTS = pathlib.Path(__file__).resolve().parent / "prompts"
COMMANDS = pathlib.Path(__file__).resolve().parent.parent / "commands"
PREAMBLE = "codex-preamble.md"
PLUGIN_PREAMBLE = "codex-plugin-preamble.md"
PLUGIN_ROOT = "<ISSUE_PILOT_ROOT>"
PREFIX = "issue-pilot-"
SKILL = "SKILL.md"
USE_ONLY_BY_NAME = "An issue-pilot command: use it only when the user invokes $%s by name."


def skill_name(path):
    return PREFIX + pathlib.Path(path).stem


def command_files(directory=COMMANDS):
    if not pathlib.Path(directory).is_dir():
        raise CommandError(f"{directory} is not a directory of commands")
    return sorted(pathlib.Path(directory).glob("*.md"))


def body_text(body, root):
    body = body.replace("${CLAUDE_PLUGIN_ROOT}", root).replace("$ARGUMENTS", "<the request>")
    return re.sub(r"/issue-pilot:([a-z]+)", r"$issue-pilot-\1", body)


def detached_handoff(body, command):
    handoff = (PROMPTS / "codex-detached.md").read_text().strip()
    if command == "run":
        before, rest = body.split("It can also fail:", 1)
        _, sync = rest.split("The driver syncs", 1)
        sync, rest = sync.split("### Wait for it, unless `watch` is off", 1)
        _, reference = rest.split("## What the driver does", 1)
        return (before + "The driver syncs" + sync + handoff
                + "\n\n## What the driver does" + reference)
    if command == "fix":
        before, _ = body.split("If it exits non-zero, the driver died", 1)
        return before + handoff + "\n"
    return body


def render(path, root=None):
    """The SKILL.md of a command; `root` is None in plugin mode."""
    plugin = root is None
    root = PLUGIN_ROOT if plugin else root
    name = skill_name(path)
    line, body = split(pathlib.Path(path))
    body = detached_handoff(body, pathlib.Path(path).stem)
    description = description_text(line).rstrip()
    if not description.endswith("."):
        description += "."
    description = "%s %s" % (description, USE_ONLY_BY_NAME % name)
    parts = [(PROMPTS / (PLUGIN_PREAMBLE if plugin else PREAMBLE)).read_text().strip("\n")]
    gate = PROMPTS / f"codex-gate-{pathlib.Path(path).stem}.md"
    if gate.exists():
        parts.append(gate.read_text().strip("\n").replace("{{LIB}}", root))
    return "---\nname: %s\ndescription: %s\n---\n\n%s\n\n%s" % (
        name, json.dumps(description), "\n\n".join(parts), body_text(body, root))


def write(directory, dest, root=None):
    """Write every skill under dest and drop the issue-pilot-* directories of gone commands."""
    files = command_files(directory)
    dest = pathlib.Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    wanted = {skill_name(p) for p in files}
    for old in dest.glob(PREFIX + "*"):
        if old.is_dir() and old.name not in wanted:
            shutil.rmtree(old)
    for path in files:
        target = dest / skill_name(path)
        target.mkdir(exist_ok=True)
        (target / SKILL).write_text(render(path, root))
    return sorted(wanted)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="mode", required=True)
    for mode in ("render", "write"):
        p = sub.add_parser(mode)
        where = p.add_mutually_exclusive_group(required=True)
        where.add_argument("--plugin", action="store_true",
                           help="plugin mode: the root is worked out from the SKILL.md's own path")
        where.add_argument("--root", help="the toolkit directory written for ${CLAUDE_PLUGIN_ROOT}")
        p.add_argument("target", help="a command file" if mode == "render" else "the directory to write")
    sub.add_parser("list")
    args = parser.parse_args(argv)
    try:
        if args.mode == "list":
            json.dump([skill_name(p) for p in command_files()], sys.stdout)
            sys.stdout.write("\n")
        elif args.mode == "render":
            sys.stdout.write(render(pathlib.Path(args.target), None if args.plugin else args.root))
        else:
            write(COMMANDS, args.target, None if args.plugin else args.root)
    except (CommandError, OSError) as exc:
        sys.stderr.write(f"{exc}\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
