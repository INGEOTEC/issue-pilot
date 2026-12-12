#!/usr/bin/env bash
# The opencode engine of the driver: the same functions as scripts/engines/claude.sh
# and scripts/engines/copilot.sh, for `opencode run`.  The driver sources this file
# (it is not run on its own) when the engine is opencode, chosen explicitly (the
# `engine` setting, ISSUE_PILOT_ENGINE or `--engine opencode`; see the header of
# issues_run.sh), and calls:
#
#   engine_settings                     sets MODEL and EFFORT from opencode_model and
#                                       opencode_effort (never from model / effort)
#   engine_prerequisites                resolves the `opencode` binary, or exit 78
#   engine_credentials                  nothing: a local model needs no login
#   engine_autonomy_rules               prints the rules every session is given
#   engine_retry_prompt LABEL ID STATE  prints the prompt of a retry
#   engine_check_item_prompt FILE       the per-issue prompt can be built, or exit 78
#   engine_item_prompt PROMPT           the per-issue prompt, in opencode's terms
#   engine_after_session ISSUE LOG      stops the run (exit 78) when the model was refused
#   engine_run_finished                 removes the session markers this run wrote
#   engine_session_print PROMPT LOG SESSION-ARGS...   one autonomous session
#   engine_session_pr LOG SESSION-ID    the pull request session
#   engine_session_interactive PROMPT   the interview
#
# What opencode (v2.5.1) is and is not, and what the engine does about it:
#
#   * No flag for an extra system prompt, and `opencode run "/issue-pilot:pr"` is
#     not what this engine relies on: the rules travel in the prompt, and the pull
#     request session is built from the body of commands/pr.md, as for Copilot.
#   * One flag, `--session <id>`, creates a session and continues it; the id has to
#     start with `ses`.  The driver's uuid is kept in the run state as it always was
#     and the id is derived from it: `ses_` + the uuid without its dashes.
#   * `--auto` auto-approves what is not explicitly denied: a session that cannot
#     ask (the run state lives outside the repository) would be a dead run.
#   * `--standalone` (a private server instead of the shared background service) is
#     NOT passed by default; the `opencode_standalone` setting puts it back.  Measured
#     on opencode v2.5.1 on 2026-12-11, from an interactive session: with the
#     claude-agent provider a run on the shared service works, repeatedly, and so does
#     `--session ses_<hex>` twice with the same id (the second turn remembers the
#     first); the same run with `--standalone` fails every time, also under
#     `env -i`, with "Error: Claude Code is not logged in".  Why was not
#     established.  The hazard that made `--standalone` the first choice (a session
#     whose file tools looked into another directory) was looked at again: a session
#     on the shared service reported the right working directory, and what had been
#     seen was the model wandering to other paths by itself.  Also measured there: a
#     variable set on the `opencode run` command line reaches the session's shell tool
#     with the shared service too, and `opencode run "/some/command args"` does not
#     expand a command (the text reaches the model literally).
#   * THE QUESTION TOOL.  `question` exists in `opencode run`, and a session that
#     calls it hangs until something kills it.  No flag turns it off, and the one
#     environment variable tried (OPENCODE_CONFIG_CONTENT with a deny permission)
#     did not take it out of the tool list.  With the issue-pilot opencode plugin
#     (opencode/index.js) a permission hook denies it, with a message, in the
#     sessions of a run; the plugin, which runs in opencode's server and does not
#     share this driver's environment, knows a session belongs to a run from a
#     MARKER FILE this engine writes (see opencode_mark_session).  Without the
#     plugin (the plain-files install) nothing denies it, and the only protection
#     is the rule in the prompt (scripts/prompts/one-opencode-rules.md and
#     engine_autonomy_rules below).  Both sentences are in the rules.
#   * The TUI (`opencode --prompt`) has no --model: the interview runs on opencode's
#     own default model.
#   * Limits: nothing is recognised.  A session stopped by a limit is a session that
#     changed nothing, and the driver's "two consecutive sessions ended without
#     changing anything" stop reports it.
#   * The usage guard (hooks/usage-guard.sh) stands aside for this engine, except
#     for a model of the `claude-agent` provider (`opencode_model` starting with
#     `claude-agent/`): every call of those is made by the local Claude Code on the
#     Claude plan, so the Claude windows are what the run spends.  engine_settings
#     exports ISSUE_PILOT_OPENCODE_PROVIDER=claude-agent for such a run, which is the
#     signal the guard needs, in the driver's own check between issues
#     (check_usage) and in the sessions; the plugin's permission hook asks the
#     guard before tool calls of the sessions it sees on a claude-agent model.
#
# Nothing here may be done by editing scripts/engines/claude.sh,
# scripts/engines/copilot.sh or scripts/prompts/one.md.

# shellcheck disable=SC2034  # read by the driver, which sources this file
ENGINE_NAME=opencode

OPENCODE_RULES_FILE="$SCRIPTS/prompts/one-opencode-rules.md"
OPENCODE_BIN=""

# MODEL and EFFORT are what the run state records, so they say `default` when
# nothing was set; OPENCODE_MODEL_ARG is what is passed (nothing at all, when no
# model is set: opencode uses its own default).
# shellcheck disable=SC2034  # MODEL and EFFORT are read by the driver
engine_settings() {
  local model effort
  model="$(cfg opencode_model)"
  effort="$(cfg opencode_effort)"
  # `--standalone` only when asked for (see the header): the config prints a
  # boolean as True/False, from the file or from the environment.
  OPENCODE_STANDALONE_ARG=()
  if [[ "$(cfg opencode_standalone | tr '[:upper:]' '[:lower:]')" == "true" ]]; then
    OPENCODE_STANDALONE_ARG=(--standalone)
  fi
  OPENCODE_MODEL_ARG=()
  if [[ -n "$model" ]]; then
    if [[ -n "$effort" && "$model" != *'#'* ]]; then model="$model#$effort"; fi
    OPENCODE_MODEL_ARG=(--model "$model")
  elif [[ -n "$effort" ]]; then
    echo "note: opencode_effort is set but opencode_model is not; the effort is a variant of a model and is ignored." >&2
  fi
  MODEL="${model:-default}"
  EFFORT="${effort:-default}"
  # The one provider the usage guard can read (see the header).  Always set or
  # unset here, so a variable left in somebody's environment never decides it.
  OPENCODE_PROVIDER="${model%%/*}"
  [[ "$model" == */* ]] || OPENCODE_PROVIDER=""
  if [[ "$OPENCODE_PROVIDER" == claude-agent ]]; then
    export ISSUE_PILOT_OPENCODE_PROVIDER=claude-agent
  else
    unset ISSUE_PILOT_OPENCODE_PROVIDER
  fi
}

# opencode's installer puts the binary in ~/.opencode/bin and adds that to the
# PATH only in the profiles of interactive shells, which the driver does not read.
engine_prerequisites() {
  if command -v opencode >/dev/null 2>&1; then
    OPENCODE_BIN="$(command -v opencode)"
  elif [[ -x "$HOME/.opencode/bin/opencode" ]]; then
    OPENCODE_BIN="$HOME/.opencode/bin/opencode"
  else
    echo "error: \`opencode\` is not installed: it is not on PATH and not at $HOME/.opencode/bin/opencode." >&2
    exit 78
  fi
}

# No free check is both cheap and right: a local model needs no login, and an
# unauthenticated provider is not an error by itself.
engine_credentials() {
  :
}

# --------------------------------------------------------- the session markers
# The issue-pilot opencode plugin runs inside opencode's server, which does not
# share this driver's environment, so it cannot tell from there that a session
# belongs to a run.  The session id is the one thing both sides know: before each
# non-interactive session this writes $PILOT_HOME/opencode-sessions/<session id>,
# holding the provider of the run's model (empty when none is set), and the plugin
# treats a session with such a file as "in a run": it denies the `question` tool
# there, and nowhere else.  Never for the interview.  The driver removes its own
# when the run ends (engine_run_finished); anything older than 30 days is pruned
# whenever one is written, for a run that died before it could.
OPENCODE_MARKERS=()

opencode_mark_session() {  # opencode_mark_session <session id>
  local dir="$PILOT_HOME/opencode-sessions"
  mkdir -p "$dir" 2>/dev/null || return 0
  find "$dir" -maxdepth 1 -type f -name 'ses_*' -mtime +30 -delete 2>/dev/null || true
  printf '%s\n' "${OPENCODE_PROVIDER:-}" >"$dir/$1" 2>/dev/null || return 0
  OPENCODE_MARKERS+=("$dir/$1")
}

engine_run_finished() {
  local marker
  for marker in "${OPENCODE_MARKERS[@]}"; do rm -f "$marker"; done
  OPENCODE_MARKERS=()
}

# The rules, for the prompts that are not rendered from one.md.  The same rules
# as scripts/prompts/one-opencode-rules.md, which carries them in the per-issue one.
engine_autonomy_rules() {
  cat <<'RULES'
You are in an autonomous, non-interactive run (`opencode run`). Nobody is watching,
nobody will answer a question, and nobody will restart this if it dies.

HARD RULE: if you end your turn, the process ends. The session dies and every
process you started in the background is killed with it. So NEVER end your turn
in order to "wait" for something. In particular, do not finish a turn saying
"I'll wait for the notification", "waiting for it to finish" or "I'll pick this up
when it completes": that is not a pause, it is the end of the run.

To wait for a long command, in order of preference:
  1. Run it in the foreground with the `shell` tool and a long timeout.
  2. If the tool says a command was "moved to the background", keep reading the
     output file it names, as many times as it takes, until the command
     finishes.
  3. If it runs longer than that, make it resumable (write to a log and a
     sentinel file with `nohup`) and keep making tool calls while you check the
     sentinel; do not stop making tool calls.

NEVER call the `question` tool: nobody will answer it. With the issue-pilot
plugin it is refused; without the plugin the run hangs until it is killed.
Decide with a sensible default and document it in the issue comment.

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
wait for a background process: under \`opencode run\` that ends the session and
kills that process.

Pick $label up where it was left. Before anything else find out what is
already done (\`git status\`, \`git log --oneline\`, the artifacts the issue
produces) instead of redoing it. If a long process died half-way, start it again
and WAIT for it without ending your turn (the \`shell\` tool in the foreground
with a long timeout, or reading the output file it names until the command
finishes).

Finish the work: tests green, commit, comment on the issue, and
\`python3 "$state" done $issue --commit "\$(git rev-parse HEAD)"\`.
If there really is a blocker you cannot resolve, mark it with
\`python3 "$state" block $issue --reason '...'\`
instead of just ending your turn.
EOF
}

# --------------------------------------------------------- the per-issue prompt
# The same replacement of one.md's section on not ending the turn that Copilot
# uses (copilot_prompt.py takes the rules file as an argument), with opencode's.
engine_check_item_prompt() {  # engine_check_item_prompt <one.md>
  [[ -f "$OPENCODE_RULES_FILE" ]] || { echo "error: $OPENCODE_RULES_FILE is missing; reinstall issue-pilot." >&2; exit 78; }
  python3 "$SCRIPTS/engines/copilot_prompt.py" check "$1" || exit 78
}

engine_item_prompt() {  # engine_item_prompt <rendered prompt>
  python3 "$SCRIPTS/engines/copilot_prompt.py" build "$OPENCODE_RULES_FILE" <<<"$1" || exit 78
}

# ----------------------------------------------------------- after a session
# opencode refuses a model it does not have before any model request, with a line
# `Error: Model unavailable: <id>`.  That is a mistake in a setting, not an attempt:
# stop the run, take the attempt back, and say which setting to change.  The issue
# stays pending, so --resume continues.  Nothing else is recognised here.
engine_after_session() {  # engine_after_session <issue> <log>
  local issue="$1" log="$2" line
  line="$(tail -n 20 "$log" | sed $'s/\x1b\\[[0-9;]*m//g' | grep -E 'Model unavailable: ' | tail -n 1 || true)"
  [[ -n "$line" ]] || return 0
  python3 "$STATE" attempt "$issue" --undo >/dev/null
  cat >&2 <<MSG
error: opencode refused the session before it started:

    $line

  Change \`opencode_model\` in .issue-pilot.json, or set ISSUE_PILOT_OPENCODE_MODEL
  for one run.  \`opencode models\` lists the ids it has.
  Nothing was attempted: continue with \`issues_run.sh --resume\` once it is fixed.
MSG
  exit 78
}

# ------------------------------------------------------------------ the sessions
# The driver's session arguments are `--session-id <uuid>` (a new conversation) or
# `--resume <uuid>` (continue one); opencode has one flag for both and wants an id
# that starts with `ses`.  Sets OPENCODE_SESSION_ARGS.
opencode_session_args() {  # opencode_session_args <--session-id|--resume> <uuid>
  case "${1:-}" in
    --session-id|--resume) ;;
    *) echo "error: the opencode engine was given the session argument '${1:-}'." >&2; exit 70;;
  esac
  OPENCODE_SESSION_ARGS=(--session "ses_${2//-/}")
}

# One autonomous session.  Same shape as the others: no `|| true`, the pipeline's
# exit status is the driver's, and the log is kept.
engine_session_print() {  # engine_session_print <prompt> <log> <session-args...>
  local prompt="$1" log="$2"
  shift 2
  opencode_session_args "$@"
  opencode_mark_session "${OPENCODE_SESSION_ARGS[1]}"
  "$OPENCODE_BIN" run "$prompt" "${OPENCODE_MODEL_ARG[@]}" --auto "${OPENCODE_STANDALONE_ARG[@]}" \
    "${OPENCODE_SESSION_ARGS[@]}" 2>&1 | tee "$log"
}

# The command's own instructions, as for Copilot: the body of commands/pr.md,
# without the frontmatter, with the plugin root filled in, behind the rules.  It
# must not begin with `/`, which opencode would take for a command.
engine_session_pr() {  # engine_session_pr <log> <session-id>
  local body
  shopt -u patsub_replacement 2>/dev/null || true
  body="$(awk 'NR == 1 && $0 != "---" { state = 2 }
               state < 2 && $0 == "---" { state++; next }
               state >= 2 { print }' "$ROOT/commands/pr.md")"
  body="${body//'${CLAUDE_PLUGIN_ROOT}'/$ROOT}"
  opencode_session_args --session-id "$2"
  opencode_mark_session "${OPENCODE_SESSION_ARGS[1]}"
  "$OPENCODE_BIN" run "$(engine_autonomy_rules)

$body" "${OPENCODE_MODEL_ARG[@]}" --auto "${OPENCODE_STANDALONE_ARG[@]}" \
    "${OPENCODE_SESSION_ARGS[@]}" 2>&1 | tee "$1"
}

# Interactive: the TUI takes --prompt and --auto, and no --model, so it runs on
# opencode's own default.  The question tool stays (asking is the point of this
# session); the driver's prompt names Claude Code's, opencode's is `question`.
engine_session_interactive() {  # engine_session_interactive <prompt>
  "$OPENCODE_BIN" --prompt "${1//AskUserQuestion/question}" --auto
}
