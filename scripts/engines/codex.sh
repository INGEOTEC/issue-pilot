#!/usr/bin/env bash
# The OpenAI Codex CLI engine of the driver: the same functions as
# scripts/engines/claude.sh, copilot.sh and opencode.sh, for `codex exec`.  The
# driver sources this file (it is not run on its own) when the engine is codex,
# chosen by the `engine` setting, ISSUE_PILOT_ENGINE, `--engine codex`, or by
# being started from a Codex session (see the header of issues_run.sh), and calls:
#
#   engine_settings                     sets MODEL and EFFORT from codex_model and
#                                       codex_effort (never from model / effort)
#   engine_prerequisites                the `codex` binary is installed
#   engine_credentials                  nothing: no check of a Codex login is free
#   engine_autonomy_rules               prints the rules every session is given
#   engine_retry_prompt LABEL ID STATE  prints the prompt of a retry
#   engine_check_item_prompt FILE       the per-issue prompt can be built, or exit 78
#   engine_item_prompt PROMPT           the per-issue prompt, in Codex's terms
#   engine_after_session ISSUE LOG      stops the run (exit 78) when the model or effort
#                                       was refused
#   engine_session_print PROMPT LOG SESSION-ARGS...   one autonomous session
#   engine_session_pr LOG SESSION-ID    the pull request session
#   engine_session_interactive PROMPT   the interview
#
# WHAT WAS MEASURED (codex-cli 0.180.0, macOS, 2026-12-30, a ChatGPT login), and
# what this engine does about it.  Nothing below was guessed.
#
#   * `codex exec [flags] "<prompt>"` is the non-interactive mode.  STDIN MUST BE
#     CLOSED (`</dev/null`): with it open Codex waits for more input.  It still
#     prints `Reading additional input from stdin. Close stdin to start the turn.`
#     on stderr; that line is noise.
#   * With `--json` stdout is JSON Lines.  In order: `{"type":"thread.started",
#     "thread_id":"<uuid>"}`, `{"type":"turn.started"}`, then `item.started` /
#     `item.completed` events, then `{"type":"turn.completed","usage":{...}}` and
#     exit status 0.  Items seen: `command_execution` (command, aggregated_output,
#     exit_code, status), `agent_message` (text, phase), `tool_call` (tool) and
#     `error` (message, severity).  A failed turn is `{"type":"error","message":..}`
#     then `{"type":"turn.failed","error":{"message":..}}` and exit status 1.
#     codex_events.py turns that into the readable log.
#   * THE SESSION ID CANNOT BE CHOSEN.  It is the `thread_id` of `thread.started`.
#     `codex exec resume <thread_id> [flags] "<prompt>"` continues it.  Resuming an
#     id that does not exist exits 1 with `Error: thread/resume: thread/resume
#     failed: no rollout found for thread id <id>`.  So the id the driver invents is
#     replaced, after every session, by the thread_id (codex_fix_session), and when
#     none could be read the stored id is cleared so the next attempt starts a new
#     conversation.
#   * `resume` takes -m, --effort, --json, -o and -c key=value; it does NOT take
#     -s/--sandbox, --add-dir or -C.  A resumed thread kept the sandbox of its first
#     session, and the same settings given as -c overrides were accepted and worked:
#     that is what CODEX_RESUME_ARGS is.
#   * PERMISSIONS.  With `-s workspace-write` the working tree is writable, `.git`
#     is NOT (`git commit` fails with "Operation not permitted" on .git/index.lock;
#     the command reports "Command denied by sandbox" and nothing waits for an
#     approval), $TMPDIR and /tmp are writable, the home directory is not.
#     `--add-dir <absolute git directory>` makes `git commit` and `git push` work;
#     `--add-dir <state dir>` makes the run state writable;
#     `-c sandbox_workspace_write.network_access=true` gives network (`gh issue
#     view` answered with the user's login); `-c 'approval_policy="never"'` is
#     accepted.  So an unattended session runs SANDBOXED, never with
#     --dangerously-bypass-approvals-and-sandbox, and never with
#     --dangerously-bypass-hook-trust (it would run every hook the user has,
#     unreviewed).  Nothing here depends on Codex hooks: they run only once the user
#     trusts them.
#   * A model Codex does not have: exit 1, `The '<id>' model is not supported when
#     using Codex with a ChatGPT account.`  An effort the service does not know:
#     exit 1, a message with `[reasoning.effort]` and `Invalid value: '<x>'.
#     Supported values are: ...`.  An effort the model does not list (`ultra` on a
#     model without it) is accepted silently.  engine_after_session recognises the
#     first two.
#   * In the shell of the agent's commands Codex sets CODEX_THREAD_ID,
#     CODEX_SESSION_ID, CODEX_CI, CODEX_SANDBOX, CODEX_TOOL_CALL_ID and
#     CODEX_VERSION (scripts/pilot_host.py relies on CODEX_THREAD_ID).
#   * `codex app-server` speaks JSON-RPC and spends no usage: scripts/codex_rpc.py
#     is the one place that talks to it (the model list, for `codex-models`).
#   * NOT MEASURED: whether background processes survive the end of a `codex exec`
#     turn (assumed not: the rules say never to end a turn to wait), and the names
#     of the agent's tools (a model reported `exec_command` and `write_stdin`; the
#     rules say "the shell tool" and rely on neither).
#
# Codex has no flag for an extra system prompt and does not expand a slash command
# given to `exec`, so the rules travel in the prompt (scripts/prompts/one-codex-rules.md
# replaces the section of one.md, as for Copilot and opencode), and the pull request
# session is built from the body of commands/pr.md.  The usage limits of Codex are
# NOT read or recognised here: a session stopped by a limit is a session that
# changed nothing, and the driver's "two consecutive sessions ended without changing
# anything" stop reports it.  Nothing here may be done by editing
# scripts/engines/claude.sh, copilot.sh, opencode.sh or scripts/prompts/one.md.

# shellcheck disable=SC2034  # read by the driver, which sources this file
ENGINE_NAME=codex

CODEX_RULES_FILE="$SCRIPTS/prompts/one-codex-rules.md"

# MODEL and EFFORT are what the run state records, so they say `default` when
# nothing was set; CODEX_ARGS is what is passed (nothing at all when neither is
# set: Codex's own configuration decides, because its model names change with
# each release).
# shellcheck disable=SC2034  # MODEL and EFFORT are read by the driver
engine_settings() {
  local model effort
  model="$(cfg codex_model)"
  effort="$(cfg codex_effort)"
  CODEX_ARGS=()
  CODEX_MODEL_ONLY=()
  if [[ -n "$model" ]]; then CODEX_ARGS+=(-m "$model"); CODEX_MODEL_ONLY=(-m "$model"); fi
  [[ -z "$effort" ]] || CODEX_ARGS+=(--effort "$effort")
  MODEL="${model:-default}"
  EFFORT="${effort:-default}"
}

engine_prerequisites() {
  command -v codex >/dev/null 2>&1 || {
    echo "error: \`codex\` is not installed or not on PATH. Install Codex CLI: https://developers.openai.com/codex/cli" >&2
    exit 78
  }
}

# Nothing verifies a Codex login without a model request, so nothing is checked:
# a session that cannot authenticate changes nothing, and the driver's "two
# consecutive sessions ended without changing anything" stop reports it.
engine_credentials() {
  :
}

# The rules, for the prompts that are not rendered from one.md.  The same rules
# as scripts/prompts/one-codex-rules.md, which carries them in the per-issue one.
engine_autonomy_rules() {
  cat <<'RULES'
You are in an autonomous, non-interactive run (`codex exec`). Nobody is watching,
nobody will answer a question, and nobody will restart this if it dies.

HARD RULE: if you end your turn, the process ends. The session dies and every
process you started in the background is killed with it. So NEVER end your turn
in order to "wait" for something. In particular, do not finish a turn saying
"I'll wait for the notification", "waiting for it to finish" or "I'll pick this up
when it completes": that is not a pause, it is the end of the run.

To wait for a long command, in order of preference:
  1. Run it in the foreground with the shell tool and a long timeout.
  2. If the tool returns while the command is still running, keep polling that
     same command until it finishes, and do not end the turn before it has.
  3. If it runs longer than that, make it resumable (write to a log and a
     sentinel file with `nohup`) and keep making tool calls while you check the
     sentinel; do not stop making tool calls.

NEVER ask a question: nobody will answer it, and a turn that waits for an answer
is the end of the run. Decide with a sensible default and document it in the
issue comment.

Commit as soon as the tests for the issue are green, BEFORE any optional
polish, so that an unexpected death does not take finished work with it.
RULES
}

engine_retry_prompt() {  # engine_retry_prompt <label> <issue> <state-path>
  local label="$1" issue="$2" state="$3"
  engine_autonomy_rules
  cat <<EOF

The previous session on $label ended WITHOUT marking it done and without
declaring it blocked, so it died mid-task. The usual cause is ending the turn to
wait for a background process: under \`codex exec\` that ends the session and
kills that process.

Pick $label up where it was left. Before anything else find out what is
already done (\`git status\`, \`git log --oneline\`, the artifacts the issue
produces) instead of redoing it. If a long process died half-way, start it again
and WAIT for it without ending your turn (the shell tool in the foreground with
a long timeout, or polling the same command until it finishes).

Finish the work: tests green, commit, comment on the issue, and
\`python3 "$state" done $issue --commit "\$(git rev-parse HEAD)"\`.
If there really is a blocker you cannot resolve, mark it with
\`python3 "$state" block $issue --reason '...'\`
instead of just ending your turn.
EOF
}

# --------------------------------------------------------- the per-issue prompt
# The same replacement of one.md's section on not ending the turn that Copilot
# and opencode use (copilot_prompt.py takes the rules file as an argument), with
# Codex's.
engine_check_item_prompt() {  # engine_check_item_prompt <one.md>
  [[ -f "$CODEX_RULES_FILE" ]] || { echo "error: $CODEX_RULES_FILE is missing; reinstall issue-pilot." >&2; exit 78; }
  python3 "$SCRIPTS/engines/copilot_prompt.py" check "$1" || exit 78
}

engine_item_prompt() {  # engine_item_prompt <rendered prompt>
  python3 "$SCRIPTS/engines/copilot_prompt.py" build "$CODEX_RULES_FILE" <<<"$1" || exit 78
}

# ----------------------------------------------------------- after a session
# Codex refuses a model it does not offer, and an effort the service does not
# know, before any work, with one message.  That is a mistake in a setting, not an
# attempt: stop the run, take the attempt back, and say which setting to change.
# The issue stays pending, so --resume continues.  Nothing else is recognised
# here (the usage limits are not read yet).
engine_after_session() {  # engine_after_session <issue> <log>
  local issue="$1" log="$2" line setting variable hint
  line="$(tail -n 20 "$log" | grep -E 'model is not supported when using Codex' | tail -n 1 || true)"
  if [[ -n "$line" ]]; then
    setting=codex_model; variable=ISSUE_PILOT_CODEX_MODEL
    hint="  \`python3 scripts/pilot_config.py codex-models\` lists the ids."
  else
    line="$(tail -n 20 "$log" | grep -F '[reasoning.effort]' | grep -F 'Invalid value' | tail -n 1 || true)"
    [[ -n "$line" ]] || return 0
    setting=codex_effort; variable=ISSUE_PILOT_CODEX_EFFORT
    hint="  The message above lists the efforts the service accepts."
  fi
  python3 "$STATE" attempt "$issue" --undo >/dev/null
  cat >&2 <<MSG
error: Codex CLI refused the session before it started:

    $line

  Change \`$setting\` in .issue-pilot.json, or set $variable for one run.
$hint
  Nothing was attempted: continue with \`issues_run.sh --resume\` once it is fixed.
MSG
  exit 78
}

# ------------------------------------------------------------------ the sessions
# The permissions of an unattended session (see the header): sandboxed, writable
# working tree, the run state directory and the git directory writable, network
# on, no approval ever asked.  A new session takes them as flags; `resume` takes
# no -s, --add-dir or -C, so the same settings are given to it as -c overrides.
# Sets CODEX_NEW_ARGS and CODEX_RESUME_ARGS.
codex_permission_args() {
  local gitdir
  gitdir="$(cd "$(git rev-parse --git-common-dir)" && pwd)"
  mkdir -p "$PILOT_HOME"
  CODEX_NEW_ARGS=(-s workspace-write -c sandbox_workspace_write.network_access=true
                  -c 'approval_policy="never"' --add-dir "$PILOT_HOME" --add-dir "$gitdir")
  CODEX_RESUME_ARGS=(-c 'sandbox_mode="workspace-write"' -c sandbox_workspace_write.network_access=true
                     -c 'approval_policy="never"'
                     -c "sandbox_workspace_write.writable_roots=[\"$PILOT_HOME\",\"$gitdir\"]")
}

# The conversation id belongs to Codex, not to the driver: after a session, the
# one stored in the run state is replaced by the thread_id of the first
# `thread.started` line of the raw events.  With none (the session died before
# starting, or the output has none), or when Codex said there is no such thread,
# the stored id is cleared, so the next attempt starts a new conversation instead
# of resuming one that does not exist.
codex_fix_session() {  # codex_fix_session <log>
  local jsonl="${1%.log}.codex.jsonl" thread_id=""
  if [[ -r "$jsonl" ]] && ! grep -q 'no rollout found for thread id' "$jsonl"; then
    thread_id="$(python3 -c '
import json, sys
try:
    with open(sys.argv[1], errors="replace") as fh:
        for line in fh:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict) and event.get("type") == "thread.started" and event.get("thread_id"):
                print(event["thread_id"])
                break
except OSError:
    pass
' "$jsonl" 2>/dev/null || true)"
  fi
  if [[ -n "$thread_id" ]]; then
    python3 "$STATE" session "$thread_id" >/dev/null
  else
    python3 "$STATE" session --clear >/dev/null
  fi
}

# One `codex exec`, new or resumed, whose events are kept raw next to the log and
# readable in it.  The driver runs with pipefail, so the status is Codex's.  Stdin
# is closed: with it open Codex waits for more input.  The session id is fixed
# after it, whatever the status.
codex_run() {  # codex_run <prompt> <log> <--session-id|--resume> <id>
  local prompt="$1" log="$2" mode="$3" id="$4" rc=0
  codex_permission_args
  case "$mode" in
    --session-id)
      codex exec --json -o "${log%.log}.last.txt" "${CODEX_ARGS[@]+"${CODEX_ARGS[@]}"}" \
        "${CODEX_NEW_ARGS[@]}" "$prompt" </dev/null 2>&1 \
        | tee "${log%.log}.codex.jsonl" | python3 "$SCRIPTS/engines/codex_events.py" | tee "$log" || rc=$?;;
    --resume)
      codex exec resume "$id" --json -o "${log%.log}.last.txt" "${CODEX_ARGS[@]+"${CODEX_ARGS[@]}"}" \
        "${CODEX_RESUME_ARGS[@]}" "$prompt" </dev/null 2>&1 \
        | tee "${log%.log}.codex.jsonl" | python3 "$SCRIPTS/engines/codex_events.py" | tee "$log" || rc=$?;;
    *) echo "error: the codex engine was given the session argument '$mode'." >&2; exit 70;;
  esac
  codex_fix_session "$log"
  return "$rc"
}

# One autonomous session.  Same shape as the others: the exit status is the
# driver's, and the log is kept.
engine_session_print() {  # engine_session_print <prompt> <log> <--session-id|--resume> <id>
  codex_run "$1" "$2" "${3:-}" "${4:-}"
}

# `exec "/issue-pilot:pr"` is not expanded by Codex: the model would get the
# literal text.  Send the command's own instructions instead: the body of
# commands/pr.md, without the frontmatter, with the plugin root filled in, behind
# the rules, as a new session.
engine_session_pr() {  # engine_session_pr <log> <session-id>
  local body
  shopt -u patsub_replacement 2>/dev/null || true
  body="$(awk 'NR == 1 && $0 != "---" { state = 2 }
               state < 2 && $0 == "---" { state++; next }
               state >= 2 { print }' "$ROOT/commands/pr.md")"
  body="${body//'${CLAUDE_PLUGIN_ROOT}'/$ROOT}"
  codex_run "$(engine_autonomy_rules)

$body" "$1" --session-id "$2"
}

# Interactive: the interview runs in Codex's own TUI, sandboxed, with the run's
# state directory writable (the notes are written there).  The interactive `codex`
# is not given --effort.  The driver's prompt names Claude Code's question tool;
# Codex has none, so the questions go in plain text.
engine_session_interactive() {  # engine_session_interactive <prompt>
  mkdir -p "$PILOT_HOME"
  codex "${CODEX_MODEL_ONLY[@]+"${CODEX_MODEL_ONLY[@]}"}" -s workspace-write --add-dir "$PILOT_HOME" \
    "${1//AskUserQuestion/a plain-text message with every question numbered, after which you wait for my reply}"
}
