#!/usr/bin/env python3
"""Which host is this code running under: Claude Code, GitHub Copilot CLI, opencode or Codex CLI?

This is the one place that decides it.  Python imports `hook_host` and
`shell_host`; shell scripts run `pilot_host.py hook` / `pilot_host.py shell`.
Nothing else in the repository may look at COPILOT_CLI, CLAUDECODE, OPENCODE,
CODEX_THREAD_ID or COPILOT_HOOK_DEPTH to take that decision: two implementations would drift.

THE RULE THAT GOVERNS EVERY USE OF IT: Claude is the default.  Copilot,
opencode and Codex behaviour is entered only on a positive answer of their own.
"none" and any doubt mean Claude.  "ambiguous" is for the caller to refuse or to
treat as Claude, never as Copilot, opencode or Codex.

Why the markers are read the way they are (measured on Copilot CLI 1.0.122):

- Claude Code sets CLAUDECODE=1 in the shell it gives its agent, and in its hooks.
- Copilot sets COPILOT_CLI=1 in its agent's shell and in its hooks, and -- only
  in hooks -- COPILOT_HOOK_DEPTH (also COPILOT_HOOK_DIR and, for a plugin's
  hooks, COPILOT_PLUGIN_ROOT).
- Those markers are inherited.  A Claude Code session started from a shell that
  Copilot opened (the driver of this plugin, launched from Copilot, does exactly
  that) has BOTH COPILOT_CLI=1 and CLAUDECODE=1, and so does the reverse.
  COPILOT_CLI alone therefore does not mean "this hook is run by Copilot".
  COPILOT_HOOK_DEPTH does: Copilot sets it for the hook process it launches, and
  nothing hands it to the hooks of a Claude Code session.

opencode (measured on v2.5.1, 2026-12-11) sets OPENCODE=1 -- also
OPENCODE_SESSION_ID and OPENCODE_TERMINAL=1 -- in the shell tool of its sessions,
and it is inherited like the others: a session started from a Claude Code shell
had CLAUDECODE=1 and OPENCODE=1 together.  opencode launches no hooks of the kind
`hook_host` tells apart (the hooks of its plugin are JavaScript, which says what it
needs explicitly: ISSUE_PILOT_ENGINE and ISSUE_PILOT_OPENCODE_PROVIDER), so
`hook_host` has nothing to say about it and never answers "opencode".  (The
sessions that could have settled what a session under a `claude-agent/...` model
or another provider sees were not re-run for this note: the provider was not
logged in on the machine.  Only OPENCODE=1 is relied on.)

Codex CLI (measured on codex-cli 0.180.0, 2026-12-30) sets CODEX_THREAD_ID,
CODEX_SESSION_ID, CODEX_CI, CODEX_SANDBOX, CODEX_TOOL_CALL_ID and CODEX_VERSION in
the shell of the agent's commands; markers of a surrounding CLI (OPENCODE,
CLAUDECODE) are inherited there like the others.  CODEX_THREAD_ID is the one
relied on: it is set in every agent shell and belongs to one session.  A Codex
hook, measured on the same version and day, gets PLUGIN_ROOT, CLAUDE_PLUGIN_ROOT,
PLUGIN_DATA and CLAUDE_PLUGIN_DATA and no CODEX_* variable, so nothing marks it as
Codex's.  That is why `hook_host` is not changed and never answers "codex" (the
Codex plugin's hooks say which host they are on their own command line), and
nothing here depends on Codex hooks anyway: they run only once the user trusts them.

So a hook asks `hook_host` ("who launched me?"), and a script started from an
agent's shell or a terminal asks `shell_host`.

    pilot_host.py hook     prints "claude" or "copilot"
    pilot_host.py shell    prints "claude", "copilot", "opencode", "codex", "none" or "ambiguous"

Both exit 0 always.  An error inside `hook` prints "claude": a hook that cannot
tell must behave as it always has.  An error inside `shell` prints "none", which
the rule above treats as Claude.
"""
import os
import sys


def _set(env, name):
    return bool((env.get(name) or "").strip())


def hook_host(env=None):
    """The host that launched this hook: "copilot" only with COPILOT_HOOK_DEPTH set."""
    env = os.environ if env is None else env
    return "copilot" if _set(env, "COPILOT_HOOK_DEPTH") else "claude"


def shell_host(env=None):
    """What a script started from an agent's shell (or a terminal) is under.

    "copilot"   COPILOT_CLI=1 and CLAUDECODE unset or empty
    "opencode"  OPENCODE=1, CLAUDECODE unset or empty and COPILOT_CLI not 1
    "codex"     CODEX_THREAD_ID set and non-empty and no other marker
    "claude"    CLAUDECODE set and neither COPILOT_CLI nor OPENCODE is 1
    "none"      no marker
    "ambiguous" two or more markers: one CLI inside another's shell; the caller
                decides, and never takes it for Copilot or opencode
    """
    env = os.environ if env is None else env
    copilot = (env.get("COPILOT_CLI") or "").strip() == "1"
    opencode = (env.get("OPENCODE") or "").strip() == "1"
    claude = _set(env, "CLAUDECODE")
    codex = _set(env, "CODEX_THREAD_ID")
    if copilot + opencode + claude + codex >= 2:
        return "ambiguous"
    if copilot:
        return "copilot"
    if opencode:
        return "opencode"
    if codex:
        return "codex"
    if claude:
        return "claude"
    return "none"


def main(argv):
    question = argv[1] if len(argv) > 1 else ""
    try:
        if question == "hook":
            print(hook_host())
        elif question == "shell":
            print(shell_host())
        else:
            sys.stderr.write("usage: pilot_host.py hook|shell\n")
            return 2
    except Exception:
        print("claude" if question == "hook" else "none")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
