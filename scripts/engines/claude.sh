#!/usr/bin/env bash
# The Claude Code engine of the driver: everything issues_run.sh does that is
# specific to launching `claude`, behind the functions every engine provides.
# The driver sources this file (it is not run on its own) and calls:
#
#   engine_prerequisites                the engine's binary is installed
#   engine_credentials                  the engine can authenticate, or exit 78
#   engine_autonomy_rules               prints the rules every session is given
#   engine_retry_prompt LABEL ID STATE  prints the prompt of a retry
#   engine_session_print PROMPT LOG SESSION-ARGS...   one autonomous session
#   engine_session_pr LOG SESSION-ID    the pull request session
#   engine_session_interactive PROMPT   the interview
#
# and reads ENGINE_NAME.  It reads two globals the driver computes: CLAUDE_ARGS
# (--model and --effort) and AUTONOMY_RULES.  Nothing in here may be reworded
# without being a deliberate change to what Claude Code is given: the prompts
# and command lines are pinned by tests/test_claude_contract.py.
#
# A new engine is a new file with the same functions, not new branches in this
# one.

# shellcheck disable=SC2034  # read by the driver, which sources this file
ENGINE_NAME=claude

engine_prerequisites() {
  command -v claude >/dev/null 2>&1 || { echo "error: \`claude\` is not installed or not on PATH." >&2; exit 78; }
}

# --------------------------------------------------------------- authentication
# Every issue runs in a `claude` subprocess, which needs credentials of its own.
# Two ways those go missing even though you are logged in: CLAUDE_CODE_OAUTH_TOKEN
# lives in ~/.bashrc, which a non-interactive shell never reads; and Claude Code
# strips that variable from the environment it gives its own Bash tool, so a
# driver launched from inside a session inherits nothing.  Recover just that one
# export instead of sourcing the whole rc file.

# On macOS `claude login` keeps the login in the Keychain, not in a file, so
# there is no ~/.claude/.credentials.json to find.  Probe for the item without
# -w: whether it exists is all that matters, and its secret is never read.
keychain_has_credentials() {
  [[ "$(uname -s 2>/dev/null)" == "Darwin" ]] || return 1
  command -v security >/dev/null 2>&1 || return 1
  security find-generic-password -s "Claude Code-credentials" >/dev/null 2>&1
}

engine_credentials() {
  local rc token_line
  if [[ -z "${CLAUDE_CODE_OAUTH_TOKEN:-}" ]]; then
    for rc in "$HOME/.bashrc" "$HOME/.zshrc" "$HOME/.profile"; do
      [[ -r "$rc" ]] || continue
      token_line="$(grep -hE '^[[:space:]]*export[[:space:]]+CLAUDE_CODE_OAUTH_TOKEN=' "$rc" | tail -1 || true)"
      [[ -n "$token_line" ]] && { eval "$token_line"; break; }
    done
  fi

  if [[ -z "${CLAUDE_CODE_OAUTH_TOKEN:-}" && -z "${ANTHROPIC_API_KEY:-}" \
        && ! -f "$HOME/.claude/.credentials.json" ]] && ! keychain_has_credentials; then
    cat >&2 <<'MSG'
error: no credentials for the `claude` subprocesses this driver launches.

  Found no CLAUDE_CODE_OAUTH_TOKEN, no ANTHROPIC_API_KEY, no
  ~/.claude/.credentials.json and, on macOS, no `Claude Code-credentials` item
  in the Keychain.  Being logged in inside a Claude Code session is not enough:
  that token is not exported to subprocesses.

  Fix it with one of:
    claude login
    claude setup-token
    export CLAUDE_CODE_OAUTH_TOKEN=...      (or put it in ~/.bashrc)
MSG
    exit 78
  fi
}

# ------------------------------------------------- the rule that keeps a run alive
# Both observed failures of this driver were the same one: the model started a
# long job with run_in_background and then ENDED ITS TURN to wait for the
# completion notification.  Under `claude -p` a finished turn is a finished
# process, so the session exited, the harness killed the background job
# ("N background shell command tasks didn't finish before the previous session
# ended"), and hours of finished-but-uncommitted work were left on the floor.
# Interactively that pattern is right; here it is fatal, and no command file
# says so.  Say it in the system prompt, where every autonomous session sees it
# regardless of which command it is running.
engine_autonomy_rules() {
  cat <<'RULES'
You are in an autonomous, non-interactive run (`claude -p`). Nobody is watching,
nobody will answer a question, and nobody will restart this if it dies.

HARD RULE: if you end your turn, the process ends. The session dies and EVERY
process you started in the background is killed at that instant. So NEVER end
your turn in order to "wait" for something. In particular, do not finish a turn
saying "I'll wait for the notification", "waiting for it to finish" or "I'll
pick this up when it completes": that is not a pause, it is the end of the run.

To wait for a long command, in order of preference:
  1. Run it in the foreground with the Bash tool's `timeout` (up to 600000 ms).
  2. If you already started it with run_in_background, wait on it with
     TaskOutput(task_id, block=true, timeout=600000), calling it again as many
     times as it takes until the command finishes.
  3. If it runs longer than that, make it resumable (write to a log and a
     sentinel file with `nohup`) and keep making tool calls while you check the
     sentinel; do not stop making tool calls.
Foreground `sleep` is blocked by the harness: do not try to work around it, use
the options above.

Commit as soon as the tests for the issue are green, BEFORE any optional
polish, so that an unexpected death does not take finished work with it.
RULES
}

# A session that exits with the issue still pending has almost always ended its
# turn while work was in flight, not hit a real blocker: the code is usually
# written, green and uncommitted.  Resuming the same conversation picks it up
# with all of that context intact.
engine_retry_prompt() {  # engine_retry_prompt <label> <issue> <state-path>
  local label="$1" issue="$2" state="$3"
  cat <<EOF
The previous session on $label ended WITHOUT marking it done and without
declaring it blocked, so it died mid-task. The usual cause is ending the turn to
wait for a background process: under \`claude -p\` that ends the session and
kills that process.

Pick $label up where it was left. Before anything else find out what is
already done (\`git status\`, \`git log --oneline\`, the artifacts the issue
produces) instead of redoing it. If a long process died half-way, start it again
and WAIT for it without ending your turn (foreground Bash with a timeout, or
TaskOutput with block=true).

Finish the work: tests green, commit, comment on the issue, and
\`python3 "$state" done $issue --commit "\$(git rev-parse HEAD)"\`.
If there really is a blocker you cannot resolve, mark it with
\`python3 "$state" block $issue --reason '...'\`
instead of just ending your turn.
EOF
}

# One autonomous session.  No `|| true`: the exit status is the pipeline's, which
# the driver reads, and the log is kept so a dead run can be read afterwards
# instead of guessed at.
engine_session_print() {  # engine_session_print <prompt> <log> <session-args...>
  local prompt="$1" log="$2"
  shift 2
  claude -p "$prompt" "${CLAUDE_ARGS[@]}" --permission-mode acceptEdits \
    --allowedTools "Bash Read Edit Write Glob Grep" "$@" \
    --append-system-prompt "$AUTONOMY_RULES" 2>&1 | tee "$log"
}

# The pull request needs the state and the git log, not anybody's context.
engine_session_pr() {  # engine_session_pr <log> <session-id>
  claude -p "/issue-pilot:pr" "${CLAUDE_ARGS[@]}" --permission-mode acceptEdits \
    --session-id "$2" \
    --append-system-prompt "$AUTONOMY_RULES" 2>&1 | tee "$1"
}

# Interactive on purpose, and the only interactive session of a run: the prompt
# goes as a positional argument rather than -p's payload, which is what lets
# this session talk to you.
engine_session_interactive() {  # engine_session_interactive <prompt>
  claude "${CLAUDE_ARGS[@]}" --permission-mode acceptEdits "$1"
}
