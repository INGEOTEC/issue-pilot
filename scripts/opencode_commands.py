#!/usr/bin/env python3
"""Render the issue-pilot commands for opencode, from the one source: commands/*.md.

opencode reads no Claude Code plugin, so its commands are made from the same
files: the frontmatter is reduced to its `description`, `${CLAUDE_PLUGIN_ROOT}` is
replaced by the toolkit's directory, and a preamble says up front what differs
there (the `/issue-pilot/<name>` spelling, the `question` tool, which checks no
hook makes).  For `plan` and `fix` a gate text may follow: the instruction to ask
`hooks/require_request.py gate` before doing anything.

Two routes use this and must never drift apart, which is why the code is here and
nowhere else:

* `./install.sh --opencode` writes the files `render` prints (the plain-files
  route; its output is pinned byte for byte by the tests);
* the opencode plugin (`opencode/index.js`) runs `list --plugin`, which gives the
  descriptions and the bodies to register as commands.  The plugin has already
  made the check of the request before the prompt is sent, so it takes no gate
  and a preamble that says so.

    opencode_commands.py render --root DIR [--no-gate] [--plugin] FILE
        the markdown file to install for the command FILE (frontmatter included)
    opencode_commands.py list --root DIR [--no-gate] [--plugin] [COMMANDS_DIR]
        JSON: [{"name", "description", "body"}, ...], one per command file; the
        default COMMANDS_DIR is commands/ next to this script's directory

`--plugin` selects the preamble of the plugin and implies `--no-gate`.
Standard library only.
"""
import argparse
import json
import pathlib
import sys

PROMPTS = pathlib.Path(__file__).resolve().parent / "prompts"
COMMANDS = pathlib.Path(__file__).resolve().parent.parent / "commands"
PREAMBLE = "opencode-preamble.md"
PLUGIN_PREAMBLE = "opencode-plugin-preamble.md"


class CommandError(Exception):
    pass


def split(path):
    """(description line, body) of a command file; the body has no frontmatter."""
    lines = path.read_text().split("\n")
    if lines[0] != "---" or "---" not in lines[1:]:
        raise CommandError(f"{path} has no frontmatter")
    end = lines.index("---", 1)
    description = [l for l in lines[1:end] if l.startswith("description:")]
    if len(description) != 1:
        raise CommandError(f"{path} needs exactly one description line")
    return description[0], "\n".join(lines[end + 1:]).lstrip("\n")


def description_text(line):
    """The value of a `description: ...` line, unquoted as YAML would."""
    value = line[len("description:"):].strip()
    if len(value) >= 2 and value[0] == value[-1] == '"':
        try:
            return json.loads(value)
        except ValueError:
            return value[1:-1]
    if len(value) >= 2 and value[0] == value[-1] == "'":
        return value[1:-1].replace("''", "'")
    return value


def instructions(path, root, gate=True, plugin=False):
    """What goes between the frontmatter and the body, and the body, for a command."""
    preamble = (PROMPTS / (PLUGIN_PREAMBLE if plugin else PREAMBLE)).read_text().strip("\n")
    parts = [preamble]
    gate_file = PROMPTS / f"opencode-gate-{path.stem}.md"
    if gate and not plugin and gate_file.exists():
        parts.append(gate_file.read_text().strip("\n").replace("{{LIB}}", root))
    description, body = split(path)
    return description, "\n\n".join(parts), body.replace("${CLAUDE_PLUGIN_ROOT}", root)


def render(path, root, gate=True, plugin=False):
    description, head, body = instructions(path, root, gate, plugin)
    return "---\n%s\n---\n\n%s\n\n%s" % (description, head, body)


def listing(directory, root, gate=True, plugin=False):
    if not pathlib.Path(directory).is_dir():
        raise CommandError(f"{directory} is not a directory of commands")
    out = []
    for path in sorted(pathlib.Path(directory).glob("*.md")):
        description, head, body = instructions(path, root, gate, plugin)
        out.append({"name": path.stem, "description": description_text(description),
                    "body": "%s\n\n%s" % (head, body)})
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="mode", required=True)
    for mode in ("render", "list"):
        p = sub.add_parser(mode)
        p.add_argument("--root", required=True, help="the toolkit directory written for ${CLAUDE_PLUGIN_ROOT}")
        p.add_argument("--no-gate", action="store_true", help="leave the gate instruction of plan and fix out")
        p.add_argument("--plugin", action="store_true", help="the plugin's preamble; implies --no-gate")
        p.add_argument("target", nargs="?" if mode == "list" else None)
    args = parser.parse_args(argv)
    gate = not (args.no_gate or args.plugin)
    try:
        if args.mode == "render":
            sys.stdout.write(render(pathlib.Path(args.target), args.root, gate, args.plugin))
        else:
            json.dump(listing(args.target or COMMANDS, args.root, gate, args.plugin), sys.stdout)
            sys.stdout.write("\n")
    except (CommandError, OSError) as exc:
        sys.stderr.write(f"{exc}\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
