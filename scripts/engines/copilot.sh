#!/usr/bin/env bash
# The GitHub Copilot CLI engine of the driver: the same functions as
# scripts/engines/claude.sh, for `copilot`.  The driver sources this file (it is
# not run on its own) when the engine is copilot (see the header of
# issues_run.sh for how that is decided), and calls:
#
#   engine_settings                     sets MODEL and EFFORT from copilot_model and
#                                       copilot_effort (never from model / effort)
#   engine_prerequisites                the `copilot` binary is installed
#   engine_credentials                  nothing: no check of a Copilot login is free
#   engine_autonomy_rules               prints the rules every session is given
#   engine_retry_prompt LABEL ID STATE  prints the prompt of a retry
#   engine_check_item_prompt FILE       the per-issue prompt can be built, or exit 78
#   engine_item_prompt PROMPT           the per-issue prompt, in Copilot's terms
#   engine_after_session ISSUE LOG      after a session: reports what it spent; stops the run
#                                       when the model or effort was refused; halts it, or
#                                       waits and asks for a retry (return 22), on a limit
#   engine_session_print PROMPT LOG SESSION-ARGS...   one autonomous session
#   engine_session_pr LOG SESSION-ID    the pull request session
#   engine_session_interactive PROMPT   the interview
#
# Copilot has no flag for an extra system prompt and does not expand a slash
# command given to -p, so the rules travel in the prompt, and the pull request
# session is built from the body of commands/pr.md.  Nothing here may be done by
# editing scripts/engines/claude.sh or scripts/prompts/one.md.

# shellcheck disable=SC2034  # read by the driver, which sources this file
ENGINE_NAME=copilot

COPILOT_RULES_FILE="$SCRIPTS/prompts/one-copilot-rules.md"

# Copilot takes a full model id (aliases such as `sonnet` are refused) and
# refuses to start when the model has no reasoning-effort setting, hence `off`.
# shellcheck disable=SC2034  # MODEL and EFFORT are read by the driver
engine_settings() {
  MODEL="$(cfg copilot_model)";   MODEL="${MODEL:-claude-sonnet-5.5}"
  EFFORT="$(cfg copilot_effort)"; EFFORT="${EFFORT:-high}"
  COPILOT_ARGS=(--model "$MODEL")
  [[ "$EFFORT" == off ]] || COPILOT_ARGS+=(--reasoning-effort "$EFFORT")
  # An optional cap on what one non-interactive session may spend (soft: the
  # response that crosses it finishes, the next model call is blocked).
  COPILOT_MAX_CREDITS="$(cfg copilot_max_credits)"
}

# What every non-interactive session is given besides its model: where to write
# what it spent (next to its log, so the run's logs say what the run cost) and,
# when asked for, the cap.  Sets COPILOT_SESSION_ARGS.
copilot_session_args() {  # copilot_session_args <log>
  COPILOT_SESSION_ARGS=(--usage-output-file "${1%.log}.usage.json")
  [[ -z "${COPILOT_MAX_CREDITS:-}" ]] || COPILOT_SESSION_ARGS+=(--max-ai-credits "$COPILOT_MAX_CREDITS")
}

engine_prerequisites() {
  command -v copilot >/dev/null 2>&1 || { echo "error: \`copilot\` is not installed or not on PATH." >&2; exit 78; }
}

# Nothing verifies a Copilot login without a model request, so nothing is
# checked: a session that cannot authenticate changes nothing, and the driver's
# "two consecutive sessions ended without changing anything" stop reports it.
engine_credentials() {
  :
}

# The rules, for the prompts that are not rendered from one.md.  The same rules
# as scripts/prompts/one-copilot-rules.md, which carries them in the per-issue one.
engine_autonomy_rules() {
  cat <<'RULES'
You are in an autonomous, non-interactive run (`copilot -p`). Nobody is watching,
nobody will answer a question, and nobody will restart this if it dies.

HARD RULE: if you end your turn, the process ends. The session dies and every
process you started in the background is killed shortly after (ten minutes of
grace at most). So NEVER end your turn in order to "wait" for something. In
particular, do not finish a turn saying "I'll wait for the notification",
"waiting for it to finish" or "I'll pick this up when it completes": that is not
a pause, it is the end of the run.

To wait for a long command, in order of preference:
  1. Run it in the foreground with the `bash` tool and a long `timeout`.
  2. If you already started it in the background, keep reading its output with
     `read_bash`, as many times as it takes, until the command finishes.
  3. If it runs longer than that, make it resumable (write to a log and a
     sentinel file with `nohup`) and keep making tool calls while you check the
     sentinel; do not stop making tool calls.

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
wait for a background process: under \`copilot -p\` that ends the session and
kills that process.

Pick $label up where it was left. Before anything else find out what is
already done (\`git status\`, \`git log --oneline\`, the artifacts the issue
produces) instead of redoing it. If a long process died half-way, start it again
and WAIT for it without ending your turn (the \`bash\` tool in the foreground
with a timeout, or \`read_bash\` until it finishes).

Finish the work: tests green, commit, comment on the issue, and
\`python3 "$state" done $issue --commit "\$(git rev-parse HEAD)"\`.
If there really is a blocker you cannot resolve, mark it with
\`python3 "$state" block $issue --reason '...'\`
instead of just ending your turn.
EOF
}

# --------------------------------------------------------- the per-issue prompt
# one.md is the Claude Code prompt and stays as it is; the section on not ending
# the turn is replaced by Copilot's (copilot_prompt.py), and fails loudly if a
# future edit of one.md moved the headings it looks for.
engine_check_item_prompt() {  # engine_check_item_prompt <one.md>
  [[ -f "$COPILOT_RULES_FILE" ]] || { echo "error: $COPILOT_RULES_FILE is missing; reinstall issue-pilot." >&2; exit 78; }
  python3 "$SCRIPTS/engines/copilot_prompt.py" check "$1" || exit 78
}

engine_item_prompt() {  # engine_item_prompt <rendered prompt>
  python3 "$SCRIPTS/engines/copilot_prompt.py" build "$COPILOT_RULES_FILE" <<<"$1" || exit 78
}

# ----------------------------------------------------------- after a session
# What the session spent: `--usage-output-file` wrote it (10^9 nano-AIU is one AI
# credit).  A missing or unreadable file is not an error: nothing is said.
copilot_report_credits() {  # copilot_report_credits <log>
  local file="${1%.log}.usage.json" credits
  [[ -r "$file" ]] || return 0
  credits="$(python3 -c '
import json, sys
try:
    print("%.2f" % (int(json.load(open(sys.argv[1]))["totalNanoAiu"]) / 1e9))
except Exception:
    pass
' "$file" 2>/dev/null || true)"
  [[ -n "$credits" ]] || return 0
  echo "--- copilot spent $credits AI credits in this session" | tee -a "$1"
}

# Copilot rejects a model it does not offer, and an effort the model has no
# setting for, before any model request, with one line.  That is a mistake in a
# setting, not an attempt: stop the run, take the attempt back, and say which
# setting to change.  The issue stays pending, so --resume continues.
copilot_refused_session() {  # copilot_refused_session <issue> <log>
  local issue="$1" log="$2" line setting variable hint=""
  line="$(tail -n 20 "$log" | grep -E 'Model ".*" is not available|does not support reasoning effort configuration' | tail -n 1 || true)"
  [[ -n "$line" ]] || return 0
  if [[ "$line" == *"not available"* ]]; then
    setting=copilot_model; variable=ISSUE_PILOT_COPILOT_MODEL
    hint="  The ids are listed by \`copilot help config\`, under \`model\`."
  else
    setting=copilot_effort; variable=ISSUE_PILOT_COPILOT_EFFORT
    hint="  \`off\` sends no effort at all, for a model that has no effort setting."
  fi
  python3 "$STATE" attempt "$issue" --undo >/dev/null
  cat >&2 <<MSG
error: Copilot CLI refused the session before it started:

    $line

  Change \`$setting\` in .issue-pilot.json, or set $variable for one run.
$hint
  Nothing was attempted: continue with \`issues_run.sh --resume\` once it is fixed.
MSG
  exit 78
}

# ------------------------------------------------------------ limits, when hit
# Copilot's Session and Weekly rate limits cannot be read ahead of time (they
# arrive in headers the CLI keeps to itself), so they are recognised when they
# are hit, from the end of the session's output.  Every text, and where it comes
# from, is here and nowhere else:
#
#   `copilot help limits`:  "You've hit the rate limit for this model."
#                           "You've hit your session rate limit."
#                           "You've reached your weekly rate limit."
#                           "You've hit your rate limit."
#   `copilot help billing`: the footer of an exhausted plan, "Plan: 100% used,
#                           resets <date>"; and the service's quota message when
#                           model calls fail (a line with `quota` and `exceeded`,
#                           `exhausted` or `reached`).
#
# Matched case-insensitively, on the last 200 lines of that attempt's log only:
# a session that wrote or read about rate limits earlier in its transcript is
# less likely to be taken for one that hit them.
COPILOT_LIMIT_TAIL=200
COPILOT_HALTING_LIMIT='weekly rate limit|Plan: 100% used'
COPILOT_QUOTA_WORDS='quota'
COPILOT_QUOTA_STATE='exceeded|exhausted|reached'
COPILOT_WAITING_LIMIT='rate limit'

# The line of the log that is the limit, and which kind: `halt` or `wait`.
copilot_limit_line() {  # copilot_limit_line <log>; prints "<kind> <line>"
  local tail_text line
  tail_text="$(tail -n "$COPILOT_LIMIT_TAIL" "$1")"
  line="$(grep -iE "$COPILOT_HALTING_LIMIT" <<<"$tail_text" | tail -n 1 || true)"
  if [[ -z "$line" ]]; then
    line="$(grep -iE "$COPILOT_QUOTA_WORDS" <<<"$tail_text" | grep -iE "$COPILOT_QUOTA_STATE" | tail -n 1 || true)"
  fi
  if [[ -n "$line" ]]; then echo "halt $line"; return 0; fi
  line="$(grep -iE "$COPILOT_WAITING_LIMIT" <<<"$tail_text" | tail -n 1 || true)"
  if [[ -n "$line" ]]; then echo "wait $line"; fi
  return 0
}

# Halting is what the usage guard does with a window that cannot be waited out:
# a halt on record, which the driver's check_usage turns into "stop and say how
# to resume".  Nothing is blocked and the attempt is taken back: the issue is
# not at fault.
copilot_halt() {  # copilot_halt <issue> <reason>
  printf '%s\n' "$2" >"$PILOT_HOME/usage-guard.halt"
  python3 "$STATE" attempt "$1" --undo >/dev/null
  echo "=== copilot limit: $2" >&2
  return 21
}

COPILOT_WAIT_ISSUE=""
COPILOT_WAITS=0

# Returns 0 for "nothing found", 21 for "halt" (a halt is on record and the
# driver stops), 22 for "waited: try the same conversation again".
copilot_limit_session() {  # copilot_limit_session <issue> <log>
  local issue="$1" log="$2" found kind line wait retries
  [[ "$(status_of "$issue")" == pending ]] || return 0
  found="$(copilot_limit_line "$log")"
  [[ -n "$found" ]] || return 0
  kind="${found%% *}"; line="${found#* }"
  if [[ "$kind" == halt ]]; then
    copilot_halt "$issue" "copilot plan or weekly limit reached on $(label "$issue"): $line"
    return $?
  fi
  wait="${ISSUE_PILOT_RATE_LIMIT_WAIT:-1800}"
  retries="${ISSUE_PILOT_RATE_LIMIT_RETRIES:-4}"
  [[ "$wait" =~ ^[0-9]+$ ]] || wait=1800
  [[ "$retries" =~ ^[0-9]+$ ]] || retries=4
  if [[ "$COPILOT_WAIT_ISSUE" != "$issue" ]]; then COPILOT_WAIT_ISSUE="$issue"; COPILOT_WAITS=0; fi
  if (( COPILOT_WAITS >= retries )); then
    copilot_halt "$issue" "copilot rate limit still hit on $(label "$issue") after $COPILOT_WAITS waits of ${wait}s: $line"
    return $?
  fi
  COPILOT_WAITS=$((COPILOT_WAITS + 1))
  echo "=== copilot rate limit on $(label "$issue"): \"$line\"; waiting ${wait}s, then resuming the same conversation (wait $COPILOT_WAITS/$retries, not an attempt) ===" | tee -a "$log"
  python3 "$STATE" attempt "$issue" --undo >/dev/null
  sleep "$wait"
  return 22
}

# The driver calls this after every non-interactive session, and acts on what it
# returns (see issues_run.sh).  A refused model or effort exits here, as before.
engine_after_session() {  # engine_after_session <issue> <log>
  copilot_report_credits "$2"
  copilot_refused_session "$1" "$2"
  copilot_limit_session "$1" "$2"
}

# ------------------------------------------------------------------ the sessions
# One autonomous session.  Same shape as the Claude one: no `|| true`, the
# pipeline's exit status is the driver's, and the log is kept.  --allow-all
# because a session that is denied a path outside the repository (the run state
# lives under ~/.claude/issue-pilot) or a URL cannot ask, and a refused call
# mid-issue is a dead run; --no-ask-user because nobody is there.
engine_session_print() {  # engine_session_print <prompt> <log> <session-args...>
  local prompt="$1" log="$2"
  shift 2
  copilot_session_args "$log"
  copilot -p "$prompt" "${COPILOT_ARGS[@]}" --allow-all --no-ask-user \
    "${COPILOT_SESSION_ARGS[@]}" "$@" 2>&1 | tee "$log"
}

# `-p "/issue-pilot:pr"` is not expanded by Copilot: the model would get the
# literal text.  Send the command's own instructions instead: the body of
# commands/pr.md, without the frontmatter, with the plugin root filled in.
engine_session_pr() {  # engine_session_pr <log> <session-id>
  local body
  shopt -u patsub_replacement 2>/dev/null || true
  body="$(awk 'NR == 1 && $0 != "---" { state = 2 }
               state < 2 && $0 == "---" { state++; next }
               state >= 2 { print }' "$ROOT/commands/pr.md")"
  body="${body//'${CLAUDE_PLUGIN_ROOT}'/$ROOT}"
  copilot_session_args "$1"
  copilot -p "$(engine_autonomy_rules)

$body" "${COPILOT_ARGS[@]}" --allow-all --no-ask-user "${COPILOT_SESSION_ARGS[@]}" \
    --session-id "$2" 2>&1 | tee "$1"
}

# Interactive: the prompt goes with -i, and the question tool stays (asking is
# the point of this session).  The driver's prompt names Claude Code's question
# tool; Copilot's is called ask_user.
engine_session_interactive() {  # engine_session_interactive <prompt>
  copilot -i "${1//AskUserQuestion/ask_user}" "${COPILOT_ARGS[@]}" --allow-all
}
