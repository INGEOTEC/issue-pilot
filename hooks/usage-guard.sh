#!/usr/bin/env bash
# usage-guard.sh -- keeps a long autonomous run from burning through your usage
# windows.
#
# Registered as a PreToolUse hook, so it is reached on every tool call, but it
# only measures once every CHECK_INTERVAL seconds (default 300 = 5 min).
#
# What it does with a reading depends on how long the window is, and that is
# decided by the reading itself rather than by a hardcoded list of window names:
#
#   * A window that resets within MAX_WAIT (the 5-hour one) is waited out.  Over
#     threshold, the hook sleeps until the reset, so the session pauses instead
#     of hitting the hard limit mid-task.
#   * A window that resets later than that (the weekly one) cannot be waited
#     out -- sleeping for three days is not a pause, it is a hang.  Over its own
#     threshold the guard halts: it writes a halt file the run driver checks
#     between issues, and blocks the tool call with an explanation.
#
# It must never break a session by accident: any failure -- no network, expired
# token, unexpected payload -- exits 0 and lets the tool call through.
#
# Where the reading comes from, two ways, chosen by USAGE_GUARD_SOURCE:
#
#   * /api/oauth/usage -- what the session's own /usage shows, and free: no
#     model request.  It needs the `user:profile` scope, which a `claude login`
#     token carries and a `claude setup-token` one does not.
#   * The `anthropic-ratelimit-unified-*` response headers of an ordinary
#     /v1/messages call.  It works with any token, which is why it exists: a
#     setup-token (the way a remote, ssh-only machine is logged in) gets 403 from
#     the endpoint above.  It costs one real (1-output-token, Haiku) request per
#     check; that is a rounding error against the window it is protecting.
#
# In the default `auto` the first is tried and a 401, 403 or 429 from it falls
# back to the second in the same run; `headers` and `oauth` pin one of them.
# The endpoint is then left alone -- for a day after a 401/403 (the token's scope
# does not change while it is the same token; USAGE_GUARD_OAUTH_RETRY), for its
# own retry-after after a 429 -- in a record of its own (usage-guard.oauth-skip),
# keyed by a fingerprint of the token, and kept apart from the backoff of the
# headers probe: one endpoint being refused says nothing about the other.  Both
# print the same '<window> <percent> <seconds-until-reset>' lines, so the
# decision below is shared whatever produced the reading.
#
# Under GitHub Copilot CLI (ISSUE_PILOT_ENGINE=copilot, or a Copilot host when
# that is unset; USAGE_GUARD_SOURCE=copilot pins it) none of the above applies:
# the session spends the plan's AI-credit budget, not Claude's windows, so the
# reading is that budget as one more long window called `plan`
# (hooks/usage-guard-copilot.sh, sourced only then), and a refusal reaches the
# model as the JSON a Copilot hook can use to deny a call, because exit 2 there
# loses the explanation.  Under Claude Code none of that code is reached.
#
# Under opencode (ISSUE_PILOT_ENGINE=opencode) the guard stands aside -- no reading,
# nothing blocked, no request made -- except for the one provider whose usage it can
# read: with ISSUE_PILOT_OPENCODE_PROVIDER=claude-agent every model call is made by
# the local Claude Code on the Claude plan, so the Claude windows are exactly what
# the session spends, and the Claude reading is taken as for a Claude session.  That
# is a positive, explicit signal: the issue-pilot opencode plugin sends it for the
# sessions its `context` hook saw on a `claude-agent` model, the run driver exports
# it for a run whose `opencode_model` is one, and without it (any other provider, a
# local model, none known) nothing changes.
#
# Under Codex CLI (ISSUE_PILOT_ENGINE=codex; USAGE_GUARD_SOURCE=codex pins it) the
# reading is the plan's two windows from `codex app-server`, named `5h` and `7d` like
# the Claude ones (hooks/usage-guard-codex.sh, sourced only then), with a halt file
# and a state file of their own (usage-guard-codex.halt, usage-guard-codex.state), so
# a Codex halt never stops a Claude run and the reverse.  No Codex hook runs in an
# unattended session (Codex runs hooks only once the user trusts them), so the run
# driver takes this reading itself, between sessions (`--check`).  The Codex plugin's
# own hooks file (codex/hooks.json) does register this guard, with
# ISSUE_PILOT_ENGINE=codex on its command line: Codex sets no variable for a hook, so
# nothing else could tell.  `--check` with no engine and no source takes the Codex
# reading when the shell is a Codex one (pilot_host.py shell, CODEX_THREAD_ID).
#
# Modes:
#   usage-guard.sh            hook mode: measure, then wait or halt
#   usage-guard.sh --check    probe now regardless of the interval, print one JSON
#                             object -- the readings, where they came from, the
#                             verdict hook mode would
#                             reach on each, the thresholds, any halt on record
#                             and, when nothing could be read, the reason --
#                             never sleep, never block (used by the run driver,
#                             /issue-pilot:status and /issue-pilot:usage)
#   usage-guard.sh --clear    forget the recorded halts (Claude's and Codex's)

set -uo pipefail

THRESHOLD="${USAGE_GUARD_THRESHOLD:-70}"          # percent of a short window
LONG_THRESHOLD="${USAGE_GUARD_LONG_THRESHOLD:-90}" # percent of a long one
LONG_ACTION="${USAGE_GUARD_LONG_ACTION:-halt}"    # halt | warn | ignore
CHECK_INTERVAL="${USAGE_GUARD_INTERVAL:-300}"     # seconds between real checks
MAX_WAIT="${USAGE_GUARD_MAX_WAIT:-21600}"         # longest single sleep (6 h)
SOURCE_MODE="${USAGE_GUARD_SOURCE:-auto}"         # auto | headers | oauth | copilot | codex
OAUTH_RETRY="${USAGE_GUARD_OAUTH_RETRY:-86400}"   # seconds to leave the usage endpoint alone after a 401/403
case "$OAUTH_RETRY" in ''|*[!0-9]*) OAUTH_RETRY=86400 ;; esac
PROBE_MODEL="${USAGE_GUARD_MODEL:-claude-haiku-4-5-20251001}"
API="${USAGE_GUARD_API:-https://api.anthropic.com}"

PILOT_HOME="${ISSUE_PILOT_HOME:-${CLAUDE_CONFIG_DIR:-$HOME/.claude}/issue-pilot}"
CREDS="$HOME/.claude/.credentials.json"
STATE="$PILOT_HOME/usage-guard.state"
BACKOFF="$PILOT_HOME/usage-guard.backoff"          # a 429 of the headers probe (or of the usage endpoint when pinned)
OAUTH_SKIP="$PILOT_HOME/usage-guard.oauth-skip"    # the usage endpoint's refusal
HALT="$PILOT_HOME/usage-guard.halt"
LOG="$PILOT_HOME/usage-guard.log"
mkdir -p "$PILOT_HOME" 2>/dev/null || true
GUARD_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HOST_SCRIPT="$GUARD_DIR/../scripts/pilot_host.py"
COPILOT_PART="$GUARD_DIR/usage-guard-copilot.sh"
CODEX_PART="$GUARD_DIR/usage-guard-codex.sh"
CODEX_HALT="$PILOT_HOME/usage-guard-codex.halt"

MODE=hook
case "${1:-}" in
  --check|check) MODE=check ;;
  --clear|clear) rm -f "$HALT" "$CODEX_HALT"; echo "halt cleared"; exit 0 ;;
  "") ;;
  *) echo "usage: usage-guard.sh [--check|--clear]" >&2; exit 2 ;;
esac

log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*" >>"$LOG"; }

now=$(date +%s)

# A run on opencode (ISSUE_PILOT_ENGINE=opencode) takes no reading unless it was
# said, explicitly, that its models are served by Claude Agent
# (ISSUE_PILOT_OPENCODE_PROVIDER=claude-agent): which windows the sessions of any
# other provider spend is not something this guard can know, and measuring those of
# whoever is logged in to Claude Code would pause or halt a run for a budget it is
# not spending.  Nothing is blocked and nothing is requested, in hook mode and in
# --check, where the verdict says why in the JSON that mode uses for "no reading".
# With the signal the code below runs as for Claude (engine opencode is neither
# Copilot nor unset, so the Claude reading is the one taken).
if [ "${ISSUE_PILOT_ENGINE:-}" = opencode ] && [ "${ISSUE_PILOT_OPENCODE_PROVIDER:-}" != claude-agent ]; then
  [ "$MODE" = check ] && echo '{"error":"no usage reading for the opencode engine: the guard stands aside (it reads only claude-agent models)"}'
  exit 0
fi

# A run on Codex (ISSUE_PILOT_ENGINE=codex, or USAGE_GUARD_SOURCE=codex) reads the
# windows of its own plan, never Claude's, and keeps its halt and its interval gate
# in files of its own.  Decided here, before anything reads HALT or STATE.  Only a
# positive answer selects it: ISSUE_PILOT_ENGINE=claude, and a source pinned to the
# Copilot reading, never do.
USE_CODEX=0
# `--check` run by hand from a Codex session (/issue-pilot:usage under Codex) names
# neither an engine nor a source: the shell it runs in says it is Codex's
# (pilot_host.py shell, marker CODEX_THREAD_ID), as it says Copilot's further down.
# Hook mode is never decided this way: pilot_host.py hook never answers codex (Codex
# sets no variable for its hooks), so the Codex plugin's hook says
# ISSUE_PILOT_ENGINE=codex on its own command line (codex/hooks.json).
CODEX_SHELL=0
if [ "$MODE" = check ] && [ "$SOURCE_MODE" = auto ] && [ -z "${ISSUE_PILOT_ENGINE:-}" ] && [ -r "$HOST_SCRIPT" ]; then
  [ "$(python3 "$HOST_SCRIPT" shell 2>/dev/null)" = codex ] && CODEX_SHELL=1
fi
if [ "$SOURCE_MODE" = codex ] || [ "$CODEX_SHELL" = 1 ] || { [ "${ISSUE_PILOT_ENGINE:-}" = codex ] && [ "$SOURCE_MODE" != copilot ]; }; then
  USE_CODEX=1
  HALT="$CODEX_HALT"
  STATE="$PILOT_HOME/usage-guard-codex.state"
fi

# ------------------------------------------------------------- the refusals
# What the model is told when a call is blocked.  Under Claude Code it is
# printed on stderr with exit 2, which is how that host delivers it.  Under
# Copilot exit 2 blocks the call but the text is lost, so there the same text
# goes out as the JSON a Copilot hook can deny a call with (copilot_refuse, in
# the Copilot part); the wording is shared.
recorded_halt_text() {
  cat <<MSG
issue-pilot usage guard: this run is halted -- $(cat "$HALT")

Stop working on this issue now. Do not retry, do not try other tools: every
call will be refused until the window resets and the halt is cleared with
$0 --clear
MSG
}

new_halt_text() {
  cat <<MSG
issue-pilot usage guard: $halt_reason

This window cannot be waited out, so the guard stopped here instead of
exhausting it.  Stop the current run, report this, and do not retry.
Clear it with: $0 --clear
MSG
}

# Whether Copilot launched this hook.  Only a positive answer counts: a missing
# pilot_host.py, an error, or anything else is the Claude path.
hook_host_is_copilot() {
  [ -r "$HOST_SCRIPT" ] && [ "$(python3 "$HOST_SCRIPT" hook 2>/dev/null)" = copilot ]
}

refuse() {  # refuse <function that prints the text>
  if hook_host_is_copilot && [ -r "$COPILOT_PART" ]; then
    # shellcheck source=hooks/usage-guard-copilot.sh
    . "$COPILOT_PART" && copilot_refuse "$("$1")"
  fi
  # Exit 2 is how a PreToolUse hook blocks a call and tells the model why.
  "$1" >&2
  exit 2
}

# A halt already on record is final for the sessions of an autonomous run: they
# stop at the very next tool call, before spending another five minutes of a
# window that is nearly gone.  An interactive session is left alone -- a person
# can see the halt in /issue-pilot:status and decide for themselves.  The
# run driver marks its sessions with ISSUE_PILOT_RUN.
if [ "$MODE" = hook ] && [ -n "${ISSUE_PILOT_RUN:-}" ] && [ -r "$HALT" ]; then
  refuse recorded_halt_text
fi

if [ "$MODE" = hook ]; then
  last=$(cat "$STATE" 2>/dev/null || echo 0)
  case "$last" in ''|*[!0-9]*) last=0 ;; esac
  (( now - last < CHECK_INTERVAL )) && exit 0
  echo "$now" >"$STATE"
fi

# ------------------------------------------------------- which reading to take
# Decided after the interval gate, so the common case (a call inside the
# interval) costs a Claude session nothing new.  The Claude reading is the
# default and the answer to every doubt: Copilot is entered only on a positive
# answer -- USAGE_GUARD_SOURCE=copilot, ISSUE_PILOT_ENGINE=copilot, or, with no
# engine set, a Copilot host (pilot_host.py: `hook` in hook mode, `shell` in
# --check).  ISSUE_PILOT_ENGINE=claude, and a source pinned to the Claude
# readings, always mean Claude.
USE_COPILOT=0
case "$SOURCE_MODE" in
  copilot) USE_COPILOT=1 ;;
  auto)
    case "${ISSUE_PILOT_ENGINE:-}" in
      copilot) USE_COPILOT=1 ;;
      "")
        if [ -r "$HOST_SCRIPT" ]; then
          [ "$MODE" = hook ] && question=hook || question=shell
          [ "$(python3 "$HOST_SCRIPT" "$question" 2>/dev/null)" = copilot ] && USE_COPILOT=1
        fi
        ;;
    esac
    ;;
esac
if [ "$USE_CODEX" = 1 ]; then
  if [ -r "$CODEX_PART" ]; then
    # shellcheck source=hooks/usage-guard-codex.sh
    . "$CODEX_PART"
  else
    [ "$MODE" = check ] && echo '{"error":"the Codex part of the guard (usage-guard-codex.sh) is missing"}'
    exit 0
  fi
elif [ "$USE_COPILOT" = 1 ]; then
  if [ -r "$COPILOT_PART" ]; then
    # shellcheck source=hooks/usage-guard-copilot.sh
    . "$COPILOT_PART"
  else
    # No Copilot reading without its part: let the call through, as for any
    # other way of not being able to read.
    [ "$MODE" = check ] && echo '{"error":"the Copilot part of the guard (usage-guard-copilot.sh) is missing"}'
    exit 0
  fi
fi

# ------------------------------------------------------------------ the token
# Four ways to be authenticated, and a given machine may use any of them.  The
# credentials file is absent when you log in via CLAUDE_CODE_OAUTH_TOKEN, and
# that variable is stripped from the environment Claude Code hands its hook
# subprocesses -- so also recover the export straight from ~/.bashrc.  Reading
# only the credentials file left this guard dead: it exited early on every
# single tool call and never throttled anything.  On macOS a `claude login`
# keeps its credentials in the Keychain instead (there is no credentials file),
# so that is the last resort, tried only when nothing above produced a token.
token="${CLAUDE_CODE_OAUTH_TOKEN:-}"
# The Copilot reading has its own credentials (probe_copilot): with it, no
# Claude credential is looked for.  A placeholder is all the discovery below
# needs to be skipped, and it is never sent anywhere.
[ "$USE_COPILOT" = 1 ] && token=copilot
[ "$USE_CODEX" = 1 ] && token=codex

if [ -z "$token" ]; then
  for rc in "$HOME/.bashrc" "$HOME/.zshrc" "$HOME/.profile"; do
    [ -r "$rc" ] || continue
    token_line=$(grep -hE '^[[:space:]]*export[[:space:]]+CLAUDE_CODE_OAUTH_TOKEN=' "$rc" | tail -1)
    if [ -n "$token_line" ]; then
      eval "$token_line" 2>/dev/null || true
      token="${CLAUDE_CODE_OAUTH_TOKEN:-}"
      [ -n "$token" ] && break
    fi
  done
fi

if [ -z "$token" ] && [ -r "$CREDS" ]; then
  token=$(python3 -c "
import json, sys
try:
    print(json.load(open('$CREDS'))['claudeAiOauth']['accessToken'])
except Exception:
    sys.exit(1)
" 2>/dev/null) || token=""
fi

if [ -z "$token" ] && [ "$(uname -s 2>/dev/null)" = Darwin ] \
    && command -v security >/dev/null 2>&1; then
  # Bounded, because macOS has no `timeout` and an access prompt could hang a
  # hook.  Any failure leaves the token empty: that is the no-credentials path.
  token=$(python3 -c "
import json, subprocess, sys
try:
    out = subprocess.run(
        ['security', 'find-generic-password', '-s', 'Claude Code-credentials', '-w'],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10,
        check=True).stdout
    print(json.loads(out)['claudeAiOauth']['accessToken'])
except Exception:
    sys.exit(1)
" 2>/dev/null) || token=""
fi

if [ -z "$token" ]; then
  [ "$MODE" = check ] && echo '{"error":"no credentials available to probe usage"}'
  exit 0
fi

# A 429 from /v1/messages asks for a retry-after measured in tens of minutes.
# Probing straight through it (this hook fires from every session) just wastes
# calls, so park every session until the header says we are welcome back.  The
# headers probe writes this file; in `auto` a refusal of the usage endpoint is
# kept in OAUTH_SKIP instead, because it must not park the reading that does
# work.  Pinned with USAGE_GUARD_SOURCE=oauth the usage endpoint writes it too
# (on a 429), because then it is the only reading there is.
if [ "$MODE" = hook ] && [ "$USE_CODEX" = 0 ] && [ -r "$BACKOFF" ]; then
  until=$(cat "$BACKOFF" 2>/dev/null || echo 0)
  case "$until" in ''|*[!0-9]*) until=0 ;; esac
  (( now < until )) && exit 0
fi

# Which reading produced the answer cannot be a plain variable -- the readers run
# in a subshell -- so they leave its name here: oauth_usage or headers.  The same
# device carries, one line per refusal, why there was no reading at all.
SRC_FILE=$(mktemp 2>/dev/null) || SRC_FILE=/dev/null
REASON_FILE=$(mktemp 2>/dev/null) || REASON_FILE=/dev/null
# Never `rm` the /dev/null fallback.
trap '[ "$SRC_FILE" = /dev/null ] || rm -f "$SRC_FILE"; [ "$REASON_FILE" = /dev/null ] || rm -f "$REASON_FILE"' EXIT
why() { printf '%s\n' "$*" >>"$REASON_FILE"; }

# A short fingerprint of the token, for OAUTH_SKIP: the first 12 hex digits of its
# sha256 -- never the token, nor a prefix of it.  The token goes in through the
# environment so that it is on no command line.  Empty when it cannot be
# computed, and then no record is written or believed.
FINGERPRINT=$(GUARD_TOKEN="$token" python3 -c "
import hashlib, os
print(hashlib.sha256(os.environ['GUARD_TOKEN'].encode()).hexdigest()[:12])
" 2>/dev/null) || FINGERPRINT=""

# '<epoch> <fingerprint>': do not call /api/oauth/usage with this token before
# that time.  Unreadable, malformed or someone else's token counts as no record.
oauth_skip_until() {
  local until fp
  [ -n "$FINGERPRINT" ] && [ -r "$OAUTH_SKIP" ] || { echo 0; return 0; }
  read -r until fp <"$OAUTH_SKIP" 2>/dev/null || true
  case "${until:-}" in ''|*[!0-9]*) echo 0; return 0 ;; esac
  [ "${fp:-}" = "$FINGERPRINT" ] || { echo 0; return 0; }
  echo "$until"
}
oauth_skip_set() {   # seconds
  [ "$SOURCE_MODE" = oauth ] && return 0
  [ -n "$FINGERPRINT" ] || return 0
  printf '%s %s\n' "$(( now + $1 ))" "$FINGERPRINT" >"$OAUTH_SKIP" 2>/dev/null || true
}

# ------------------------------------------------------------------- the probe
# Prints one line per window: '<name> <percent> <seconds-until-reset>'.
# On 429 it records the backoff and prints nothing; whatever else goes wrong it
# prints nothing and says why.
probe() {
  local hdr code retry
  hdr=$(mktemp) || return 0
  code=$(curl -s -m 30 -o /dev/null -D "$hdr" -w '%{http_code}' \
    "$API/v1/messages" \
    -H "Authorization: Bearer $token" \
    -H "anthropic-beta: oauth-2025-04-20" \
    -H "anthropic-version: 2023-06-01" \
    -H "content-type: application/json" \
    -d "{\"model\":\"$PROBE_MODEL\",\"max_tokens\":1,\"messages\":[{\"role\":\"user\",\"content\":\"hi\"}]}" \
    2>/dev/null)

  if [ "$code" = "429" ]; then
    retry=$(grep -i '^retry-after:' "$hdr" 2>/dev/null | tail -1 | tr -d '\r' | awk '{print $2}')
    case "${retry:-}" in ''|*[!0-9]*) retry=1800 ;; esac
    echo "$(( now + retry ))" >"$BACKOFF"
    log "headers probe rate limited (429); not probing again for ${retry}s"
    why "headers probe rate limited (HTTP 429), retry in ${retry}s"
    rm -f "$hdr"
    return 0
  fi

  if [ "$code" != "200" ]; then
    log "headers probe answered HTTP ${code:-none}; letting the call through"
    why "headers probe answered HTTP ${code:-none}"
    rm -f "$hdr"
    return 0
  fi

  rm -f "$BACKOFF"
  echo headers >"$SRC_FILE"
  # Every window the API reports, whatever it is called: pair each
  # anthropic-ratelimit-unified-<window>-utilization with its -reset sibling.
  # Utilization arrives as a 0..1 fraction, but a 0..100 percentage is accepted
  # too in case that ever changes -- anything above 1 is already a percentage.
  python3 -c "
import re, sys, time
h = {}
for line in sys.stdin:
    if ':' in line:
        k, _, v = line.partition(':')
        h[k.strip().lower()] = v.strip()
now = int(time.time())
for key, value in sorted(h.items()):
    m = re.fullmatch(r'anthropic-ratelimit-unified-(.+)-utilization', key)
    if not m:
        continue
    window = m.group(1)
    try:
        u = float(value)
    except ValueError:
        continue
    pct = u * 100 if u <= 1 else u
    try:
        reset = int(h.get('anthropic-ratelimit-unified-%s-reset' % window) or 0)
    except ValueError:
        reset = 0
    left = max(reset - now, 0) if reset else 0
    print('%s %d %d' % (window, round(pct), left))
" <"$hdr" 2>/dev/null
  rm -f "$hdr"
}

# The other reading: GET /api/oauth/usage, free, but only for a token with the
# `user:profile` scope.  Prints the very lines probe() prints, so classify()
# and everything after it are shared.  Prints
# nothing, and returns 0, for every other way of not getting a reading.  Returns
# 10 -- the usage endpoint cannot give a reading, whatever else is true of the
# headers -- for 401, 403 and 429 alike, and records that it is to be left alone
# (see OAUTH_SKIP) unless the source is pinned to it; pinned, there is no other
# reading to fall back to, so a 429 goes to BACKOFF instead.
# (Review fix-1, found after issue 32: pinned `oauth` mode lost its backoff.)
probe_oauth() {
  local body hdr code retry
  body=$(mktemp) || return 0
  hdr=$(mktemp) || { rm -f "$body"; return 0; }
  code=$(curl -s -m 30 -o "$body" -D "$hdr" -w '%{http_code}' \
    "$API/api/oauth/usage" \
    -H "Authorization: Bearer $token" \
    -H "anthropic-beta: oauth-2025-04-20" \
    -H "content-type: application/json" \
    2>/dev/null)

  case "$code" in
    200) ;;
    429)
      retry=$(grep -i '^retry-after:' "$hdr" 2>/dev/null | tail -1 | tr -d '\r' | awk '{print $2}')
      case "${retry:-}" in ''|*[!0-9]*) retry=1800 ;; esac
      if [ "$SOURCE_MODE" = oauth ]; then
        # Pinned to this endpoint there is no other reading to fall back to,
        # so its 429 parks the guard, as a 429 from the headers probe does.
        echo "$(( now + retry ))" >"$BACKOFF"
        log "usage endpoint rate limited (429); not probing again for ${retry}s"
      else
        oauth_skip_set "$retry"
        log "usage endpoint rate limited (429); not asking it again for ${retry}s"
      fi
      why "usage endpoint rate limited (HTTP 429), retry in ${retry}s"
      rm -f "$body" "$hdr"
      return 10
      ;;
    401|403)
      if [ "$SOURCE_MODE" = oauth ]; then
        log "usage endpoint answered HTTP $code; letting the call through"
      else
        oauth_skip_set "$OAUTH_RETRY"
        log "usage endpoint answered HTTP $code; not asking it again for ${OAUTH_RETRY}s"
      fi
      why "usage endpoint answered HTTP $code (this token cannot read it)"
      rm -f "$body" "$hdr"
      return 10
      ;;
    *)
      log "usage endpoint answered HTTP ${code:-none}; letting the call through"
      why "usage endpoint answered HTTP ${code:-none}"
      rm -f "$body" "$hdr"
      return 0
      ;;
  esac

  # limits[] is the primary source: every entry with a numeric percent and a
  # parseable reset is a window, active or not.  Without it, fall back to the
  # top-level objects that carry both a utilization and a resets_at.  Both are
  # already 0..100.
  if python3 -c "
import json, re, sys, time
from datetime import datetime, timezone

def number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)

def seconds_left(ts):
    if not isinstance(ts, str):
        return None
    t = ts.strip()
    if t.endswith('Z'):
        t = t[:-1] + '+00:00'
    t = re.sub(r'(\.\d{6})\d+', r'\1', t)   # fromisoformat() stops at 6 digits
    try:
        d = datetime.fromisoformat(t)
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return max(0, int(d.timestamp() - time.time()))

def slug(text):
    return re.sub(r'[^a-z0-9]', '', str(text).lower())

body = json.load(open(sys.argv[1]))
found = {}
def add(name, pct, ts):
    left = seconds_left(ts)
    if not number(pct) or left is None:
        return
    pct = round(pct)
    if name not in found or pct > found[name][0]:
        found[name] = (pct, left)

for entry in body.get('limits') or []:
    if not isinstance(entry, dict):
        continue
    kind = entry.get('kind')
    if kind == 'session':
        name = '5h'
    elif kind == 'weekly_all':
        name = '7d'
    elif kind == 'weekly_scoped':
        model = ((entry.get('scope') or {}).get('model') or {}).get('display_name')
        name = '7d_' + (slug(model) or 'scoped')
    elif isinstance(kind, str) and kind:
        name = kind
    else:
        continue
    add(name, entry.get('percent'), entry.get('resets_at'))

if not found:
    for key, value in body.items():
        if key == 'limits' or not isinstance(value, dict):
            continue
        if key == 'five_hour':
            name = '5h'
        elif key == 'seven_day':
            name = '7d'
        elif key.startswith('seven_day_'):
            name = '7d_' + key[len('seven_day_'):]
        else:
            name = key
        add(name, value.get('utilization'), value.get('resets_at'))

if not found:
    sys.exit(1)
for name, (pct, left) in found.items():
    print('%s %d %d' % (name, pct, left))
" "$body" 2>/dev/null; then
    echo oauth_usage >"$SRC_FILE"
    rm -f "$BACKOFF"
    [ "$SOURCE_MODE" = oauth ] || rm -f "$OAUTH_SKIP"
  else
    log "usage endpoint answered 200 but with nothing readable; letting the call through"
    why "usage endpoint answered HTTP 200 with nothing readable"
  fi
  rm -f "$body" "$hdr"
}

# Whichever reading USAGE_GUARD_SOURCE asks for, same output as probe().
measure() {
  local rc skip
  : >"$SRC_FILE"; : >"$REASON_FILE"
  if [ "$USE_CODEX" = 1 ]; then probe_codex; return 0; fi
  if [ "$USE_COPILOT" = 1 ]; then probe_copilot; return 0; fi
  case "$SOURCE_MODE" in
    headers) probe ;;
    oauth)   probe_oauth ;;
    *)
      # A usage endpoint that refused this token is not asked again until its
      # record runs out -- from hook mode or --check alike.
      skip=$(oauth_skip_until)
      if (( now < skip )); then
        why "usage endpoint left alone for another $(( skip - now ))s after an earlier refusal"
        probe
      else
        probe_oauth; rc=$?
        [ "$rc" -eq 10 ] && probe
      fi
      ;;
  esac
  return 0
}

# ---------------------------------------------------------------- the verdict
# The one place a reading becomes a decision, shared by hook mode (which acts on
# it) and --check (which only reports it), so --check is a dry run of the very
# code that stops a session rather than a second opinion about it.
#
# Reads probe's '<window> <percent> <seconds-until-reset>' lines and prints, per
# window:
#   <window> <percent> <seconds-until-reset> <scope> <verdict> <wait-seconds>
# scope   short | long -- long is a window that resets later than MAX_WAIT
# verdict ok | wait | halt | warn | ignore
# It only classifies: it never sleeps, logs, writes a file or exits non-zero.
classify() {
  local window pct left scope verdict wait_for
  while read -r window pct left; do
    [ -n "${window:-}" ] || continue
    wait_for=0
    if (( left > 0 && left > MAX_WAIT )); then
      # Long window: cannot be waited out.
      scope=long
      verdict=ok
      if (( pct >= LONG_THRESHOLD )); then
        case "$LONG_ACTION" in
          ignore) verdict=ignore ;;
          warn)   verdict=warn ;;
          *)      verdict=halt ;;
        esac
      fi
    else
      scope=short
      verdict=ok
      if (( pct >= THRESHOLD )); then
        verdict="wait"
        # A small buffer past the reset, never a busy-spin, and never longer
        # than MAX_WAIT -- the cap is applied last, so configuring a short one
        # actually shortens the sleep instead of being overridden by the floor.
        wait_for=$(( left + 60 ))
        (( wait_for < 60 )) && wait_for=60
        (( wait_for > MAX_WAIT )) && wait_for=$MAX_WAIT
      fi
    fi
    printf '%s %s %s %s %s %s\n' "$window" "$pct" "$left" "$scope" "$verdict" "$wait_for"
  done
}

# --------------------------------------------------------------- check mode
if [ "$MODE" = check ]; then
  readings="$(measure)"
  SOURCE="$(cat "$SRC_FILE" 2>/dev/null)"
  REASON="$(paste -sd';' "$REASON_FILE" 2>/dev/null | sed 's/;/; /g')"
  classify <<<"$readings" | SOURCE="$SOURCE" REASON="$REASON" THRESHOLD="$THRESHOLD" LONG_THRESHOLD="$LONG_THRESHOLD" \
    LONG_ACTION="$LONG_ACTION" MAX_WAIT="$MAX_WAIT" HALT="$HALT" python3 -c "
import json, os, sys
windows = []
for line in sys.stdin:
    parts = line.split()
    if len(parts) == 6:
        windows.append({'window': parts[0], 'percent': int(parts[1]),
                        'seconds_until_reset': int(parts[2]),
                        'scope': parts[3], 'verdict': parts[4],
                        'wait_seconds': int(parts[5])})
try:
    with open(os.environ['HALT']) as fh:
        halt = fh.read().strip() or None
except OSError:
    halt = None
print(json.dumps({
    'source': os.environ.get('SOURCE') or None if windows else None,
    'thresholds': {'short': int(os.environ['THRESHOLD']),
                   'long': int(os.environ['LONG_THRESHOLD']),
                   'long_action': os.environ['LONG_ACTION'],
                   'max_wait': int(os.environ['MAX_WAIT'])},
    'windows': windows,
    'halt': halt,
    'reason': (os.environ.get('REASON') or None) if not windows else None,
}, indent=2))
"
  exit 0
fi

# ---------------------------------------------------------------- hook mode
for _ in 1 2 3; do
  readings="$(measure)"
  [ -n "$readings" ] || exit 0
  case "$(cat "$SRC_FILE" 2>/dev/null)" in
    oauth_usage) log "reading via oauth usage" ;;
    copilot_plan) log "reading via copilot plan" ;;
    codex_rate_limits) log "reading via codex rate limits" ;;
    *)           log "reading via headers" ;;
  esac

  worst_wait=0
  halt_reason=""
  ok=1

  while read -r window pct left scope verdict wait_for; do
    [ -n "${window:-}" ] || continue
    case "$verdict" in
      halt) halt_reason="${window} window at ${pct}% (threshold ${LONG_THRESHOLD}%), resets in $(( left / 3600 ))h" ;;
      warn) log "warning: ${window} window at ${pct}% (threshold ${LONG_THRESHOLD}%)" ;;
      wait)
        ok=0
        (( wait_for > worst_wait )) && worst_wait=$wait_for
        log "throttling: ${window} window at ${pct}% >= ${THRESHOLD}%, sleeping ${wait_for}s"
        ;;
      ok) [ "$scope" = short ] && log "ok: ${window} window at ${pct}% (threshold ${THRESHOLD}%)" ;;
    esac
  done < <(classify <<<"$readings")

  if [ -n "$halt_reason" ]; then
    printf '%s\n' "$halt_reason" >"$HALT"
    log "halting: $halt_reason"
    refuse new_halt_text
  fi

  (( ok == 1 )) && exit 0

  sleep "$worst_wait"
  echo "$(date +%s)" >"$STATE"
done

log "resuming after wait"
exit 0
