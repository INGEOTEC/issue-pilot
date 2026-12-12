#!/usr/bin/env bash
# Install issue-pilot without the plugin system.
#
# The plugin is the supported way to install this (see the README); use this
# script when you would rather have plain files under ~/.claude, or when you are
# on a Claude Code old enough not to have `/plugin`.
#
# It copies the toolkit to ~/.claude/issue-pilot/lib and writes the commands to
# ~/.claude/commands/issue-pilot/, so they are invoked exactly as they are under
# the plugin: /issue-pilot:run, /issue-pilot:plan, and so on.  The
# ${CLAUDE_PLUGIN_ROOT} the commands refer to is rewritten to that lib path,
# since outside a plugin nothing would define it.
#
#   ./install.sh              install or update
#   ./install.sh --hook       also register the hooks in settings.json
#   ./install.sh --uninstall  remove everything this script installed (the toolkit
#                             stays while the opencode commands still use it)
#
#   ./install.sh --opencode              install into opencode instead: the toolkit,
#                                        and the commands as /issue-pilot/<name> in
#                                        ~/.config/opencode/commands/issue-pilot/
#   ./install.sh --opencode --uninstall  remove those commands (and the toolkit,
#                                        when no Claude commands are left using it)
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CLAUDE_DIR="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
LIB="${ISSUE_PILOT_HOME:-$CLAUDE_DIR/issue-pilot}/lib"
COMMANDS="$CLAUDE_DIR/commands/issue-pilot"
SETTINGS="$CLAUDE_DIR/settings.json"
OPENCODE_COMMANDS="${XDG_CONFIG_HOME:-$HOME/.config}/opencode/commands/issue-pilot"

WITH_HOOK=0; UNINSTALL=0; WITH_OPENCODE=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --hook) WITH_HOOK=1; shift;;
    --uninstall) UNINSTALL=1; shift;;
    --opencode) WITH_OPENCODE=1; shift;;
    -h|--help) sed -n '2,23p' "$0" | sed 's/^# \?//'; exit 0;;
    *) echo "unknown option: $1" >&2; exit 2;;
  esac
done

if [[ $WITH_OPENCODE -eq 1 && $WITH_HOOK -eq 1 ]]; then
  echo "error: --hook and --opencode do not go together: opencode has no hooks to register." >&2
  exit 2
fi

if [[ $WITH_OPENCODE -eq 1 && $UNINSTALL -eq 1 ]]; then
  rm -rf "$OPENCODE_COMMANDS"
  echo "removed $OPENCODE_COMMANDS"
  if [[ -d "$COMMANDS" ]]; then
    echo "left $LIB: the Claude commands in $COMMANDS still use it."
  else
    rm -rf "$LIB"
    echo "removed $LIB (nothing else uses it)"
  fi
  echo "note: run state in ${ISSUE_PILOT_HOME:-$CLAUDE_DIR/issue-pilot} was left alone."
  exit 0
fi

if [[ $UNINSTALL -eq 1 ]]; then
  # The toolkit is shared with the opencode commands (./install.sh --opencode),
  # which point into it: keep it while they exist, as --opencode --uninstall keeps
  # it while the Claude commands do.  (Review fix-1.)
  if [[ -d "$OPENCODE_COMMANDS" ]]; then
    rm -rf "$COMMANDS"
    echo "removed $COMMANDS"
    echo "left $LIB: the opencode commands in $OPENCODE_COMMANDS still use it."
  else
    rm -rf "$LIB" "$COMMANDS"
    echo "removed $LIB and $COMMANDS"
  fi
  echo "note: the hooks, if you registered them, are still in $SETTINGS;"
  echo "      remove the issue-pilot entries from its PreToolUse and UserPromptSubmit lists by hand."
  echo "note: run state in ${ISSUE_PILOT_HOME:-$CLAUDE_DIR/issue-pilot} was left alone."
  exit 0
fi

# The toolkit, copied to the same place whichever host it is for.
install_toolkit() {
  mkdir -p "$LIB"
  rm -rf "$LIB/scripts" "$LIB/hooks" "$LIB/.claude-plugin"
  cp -r "$SRC/scripts" "$SRC/hooks" "$LIB/"
  mkdir -p "$LIB/.claude-plugin"
  cp "$SRC/.claude-plugin/plugin.json" "$LIB/.claude-plugin/plugin.json"
  find "$LIB" -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null || true
  chmod +x "$LIB"/scripts/*.py "$LIB"/scripts/*.sh "$LIB"/hooks/*.sh
}

if [[ $WITH_OPENCODE -eq 1 ]]; then
  for tool in git python3 curl; do
    command -v "$tool" >/dev/null 2>&1 || echo "warning: \`$tool\` is not on PATH; issue-pilot needs it" >&2
  done
  # opencode's installer puts the binary in ~/.opencode/bin, which only
  # interactive shells have on their PATH.
  command -v opencode >/dev/null 2>&1 || [[ -x "$HOME/.opencode/bin/opencode" ]] \
    || echo "warning: \`opencode\` is not on PATH and not in $HOME/.opencode/bin; issue-pilot needs it" >&2
  command -v gh >/dev/null 2>&1 || echo "warning: \`gh\` is not on PATH; issue-pilot needs it for projects on GitHub" >&2

  install_toolkit
  rm -rf "$OPENCODE_COMMANDS"
  mkdir -p "$OPENCODE_COMMANDS"
  # opencode reads plain markdown files and no Claude plugin: each command keeps
  # its description, gets the plugin root baked in, and says up front what is
  # different here (the spelling of the commands, the question tool, no hooks and,
  # for plan and fix, the check a hook makes elsewhere).  commands/*.md are not
  # edited for this: all of it is added here.  The texts are in scripts/prompts/.
  python3 - "$SRC" "$LIB" "$OPENCODE_COMMANDS" <<'PY'
import pathlib, sys

src, lib, target = pathlib.Path(sys.argv[1]), sys.argv[2], pathlib.Path(sys.argv[3])
prompts = src / "scripts" / "prompts"
preamble = (prompts / "opencode-preamble.md").read_text().strip("\n")
for path in sorted((src / "commands").glob("*.md")):
    lines = path.read_text().split("\n")
    if lines[0] != "---" or "---" not in lines[1:]:
        sys.exit(f"{path} has no frontmatter")
    end = lines.index("---", 1)
    description = [l for l in lines[1:end] if l.startswith("description:")]
    if len(description) != 1:
        sys.exit(f"{path} needs exactly one description line")
    body = "\n".join(lines[end + 1:]).lstrip("\n").replace("${CLAUDE_PLUGIN_ROOT}", lib)
    parts = [preamble]
    gate = prompts / f"opencode-gate-{path.stem}.md"
    if gate.exists():
        parts.append(gate.read_text().strip("\n").replace("{{LIB}}", lib))
    text = "---\n%s\n---\n\n%s\n\n%s" % (description[0], "\n\n".join(parts), body)
    (target / path.name).write_text(text)
PY
  echo "installed:"
  echo "  toolkit  -> $LIB"
  echo "  commands -> $OPENCODE_COMMANDS  (/issue-pilot/run, /issue-pilot/plan, ...)"
  echo
  echo "Open a new opencode session, then try:  /issue-pilot/plan <what you want built>"
  exit 0
fi

for tool in git claude python3 curl; do
  command -v "$tool" >/dev/null 2>&1 || echo "warning: \`$tool\` is not on PATH; issue-pilot needs it" >&2
done
# gh is only needed by projects on GitHub (issues or pull requests), so it gets
# its own wording: a project with a git of its own can run without it.
command -v gh >/dev/null 2>&1 || echo "warning: \`gh\` is not on PATH; issue-pilot needs it for projects on GitHub" >&2

mkdir -p "$COMMANDS"
install_toolkit

# The commands are written for a plugin, where Claude Code defines
# CLAUDE_PLUGIN_ROOT.  Installed as plain files nothing does, so bake the path in.
for f in "$SRC"/commands/*.md; do
  sed "s|\${CLAUDE_PLUGIN_ROOT}|$LIB|g" "$f" > "$COMMANDS/$(basename "$f")"
done

# An earlier version shipped the per-issue prompt as a command; it is a prompt
# file under scripts/prompts/ now, so do not leave the old command behind.
rm -f "$COMMANDS/one.md"

echo "installed:"
echo "  toolkit  -> $LIB"
echo "  commands -> $COMMANDS  (/issue-pilot:run, /issue-pilot:plan, ...)"

if [[ $WITH_HOOK -eq 1 ]]; then
  python3 - "$SETTINGS" "$LIB" "$SRC/hooks/hooks.json" <<'PY'
import json, pathlib, shutil, sys

settings_path, lib, manifest = pathlib.Path(sys.argv[1]), sys.argv[2], pathlib.Path(sys.argv[3])

settings = {}
if settings_path.exists():
    try:
        settings = json.loads(settings_path.read_text())
    except json.JSONDecodeError:
        sys.exit(f"{settings_path} is not valid JSON; not touching it")
    shutil.copy(settings_path, str(settings_path) + ".issue-pilot.bak")

# The plugin's own manifest is the single source of truth for which hooks
# exist; here they are just re-rooted from ${CLAUDE_PLUGIN_ROOT} to the copy
# this script made, and any entry a previous install left is replaced.
ours = json.loads(manifest.read_text())["hooks"]
hooks = settings.setdefault("hooks", {})


def is_ours(entry):
    return any(lib in (inner.get("command") or "") or "issue-pilot" in (inner.get("command") or "")
               for inner in entry.get("hooks", []))


for event, entries in ours.items():
    current = hooks.setdefault(event, [])
    current[:] = [h for h in current if not is_ours(h)]
    for entry in entries:
        current.append(json.loads(json.dumps(entry).replace("${CLAUDE_PLUGIN_ROOT}", lib)))
settings_path.parent.mkdir(parents=True, exist_ok=True)
settings_path.write_text(json.dumps(settings, indent=2) + "\n")
print(f"  hooks    -> {', '.join(ours)} registered in {settings_path} (backup: {settings_path}.issue-pilot.bak)")
PY
else
  cat <<EOF

The hooks are not registered. To have the usage guard watch your usage windows
and /issue-pilot:plan refuse an empty request, either re-run with --hook,
or copy the entries from $SRC/hooks/hooks.json into the "hooks" section of
$SETTINGS, replacing \${CLAUDE_PLUGIN_ROOT} with $LIB.
EOF
fi

echo
echo "Restart Claude Code, then try:  /issue-pilot:plan <what you want built>"
