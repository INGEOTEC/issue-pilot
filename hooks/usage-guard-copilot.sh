#!/usr/bin/env bash
# The Copilot half of the usage guard.  hooks/usage-guard.sh sources this file
# only once it knows the session it guards is a GitHub Copilot CLI one (see
# "which reading to take" there); under Claude Code it is never read, and the
# guard works with this file absent.  It defines:
#
#   probe_copilot     prints the lines every probe prints,
#                     '<window> <percent> <seconds-until-reset>', for the plan's
#                     monthly AI-credit budget, as one window called `plan`
#   copilot_refuse    the refusal of a call, in the form a Copilot hook can use
#
# and uses what the guard defines: now, why, log, BACKOFF, SRC_FILE, MODE.
#
# The budget comes from GET /copilot_internal/user on the GitHub API -- the
# endpoint `gh api /copilot_internal/user` reaches.  It is not documented, so
# every way of not getting a reading from it (another status, another shape, an
# unlimited plan, no token and no `gh`) prints nothing and says why: the guard's
# rule that a failure to read lets the call through.  What it cannot read at
# all are Copilot's Session and Weekly rate limits: they arrive in headers the
# CLI keeps to itself.  The driver recognises those when they are hit.

GITHUB_API="${USAGE_GUARD_GITHUB_API:-https://api.github.com}"
COPILOT_PATH="/copilot_internal/user"

# The first of Copilot's own token variables that is set, in Copilot's order.
copilot_token() {
  local name
  for name in COPILOT_GITHUB_TOKEN GH_TOKEN GITHUB_TOKEN; do
    if [ -n "${!name:-}" ]; then
      printf '%s' "${!name}"
      return 0
    fi
  done
  return 1
}

# '<plan-percent-used> <seconds-until-reset>' on stdout and exit 0, or
# 'REASON: <why>' on stdout and exit 1, from the JSON body in file $1.
copilot_plan_line() {
  python3 -c "
import json, re, sys, time
from datetime import datetime, timezone

def number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)

def no(reason):
    print('REASON: ' + reason)
    sys.exit(1)

try:
    body = json.load(open(sys.argv[1]))
    snap = body['quota_snapshots']['premium_interactions']
    if not isinstance(snap, dict):
        raise TypeError
except Exception:
    no('the Copilot plan endpoint answered with nothing readable')

if snap.get('unlimited') is True:
    no('the Copilot plan has unlimited premium requests; nothing to guard')

remaining = snap.get('percent_remaining')
if not number(remaining):
    entitlement, left = snap.get('entitlement'), snap.get('remaining')
    if number(entitlement) and number(left) and entitlement > 0:
        remaining = 100.0 * left / entitlement
    else:
        no('the Copilot plan endpoint gave no percent_remaining')
used = min(100, max(0, round(100 - remaining)))

stamp = body.get('quota_reset_date_utc')
seconds = 0
if isinstance(stamp, str):
    t = stamp.strip()
    if t.endswith('Z'):
        t = t[:-1] + '+00:00'
    t = re.sub(r'(\.\d{6})\d+', r'\1', t)
    try:
        when = datetime.fromisoformat(t)
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        seconds = max(0, int(when.timestamp() - time.time()))
    except ValueError:
        pass
print('%d %d' % (used, seconds))
" "$1" 2>/dev/null || { echo "REASON: the Copilot plan endpoint answered with nothing readable"; return 1; }
}

# The reading.  Same contract as probe() in the guard: one line per window, or
# nothing and a reason.
probe_copilot() {
  local body hdr code retry token out rc
  body=$(mktemp) || return 0
  hdr=$(mktemp) || { rm -f "$body"; return 0; }
  code=""

  if token=$(copilot_token); then
    # The token goes in through a config on stdin, not an argument: it is on no
    # command line, so on no process list and in no log of one.
    code=$(printf 'header = "Authorization: Bearer %s"\n' "$token" \
      | curl -s -m 30 -K - -o "$body" -D "$hdr" -w '%{http_code}' \
          -H "Accept: application/vnd.github+json" \
          -H "X-GitHub-Api-Version: 2022-11-28" \
          "$GITHUB_API$COPILOT_PATH" 2>/dev/null)
  elif command -v gh >/dev/null 2>&1; then
    # Bounded, because macOS has no `timeout` and a keyring prompt could hang a
    # hook.  Any failure is "no reading".
    if python3 -c "
import subprocess, sys
try:
    out = subprocess.run(['gh', 'api', '$COPILOT_PATH'], stdin=subprocess.DEVNULL,
                         capture_output=True, text=True, timeout=20, check=True).stdout
    open(sys.argv[1], 'w').write(out)
except Exception:
    sys.exit(1)
" "$body" 2>/dev/null; then
      code=200
    else
      log "copilot plan: gh api $COPILOT_PATH failed; letting the call through"
      why "gh api $COPILOT_PATH failed (is gh logged in?)"
      rm -f "$body" "$hdr"
      return 0
    fi
  else
    log "copilot plan: no token and no gh; letting the call through"
    why "no COPILOT_GITHUB_TOKEN, GH_TOKEN or GITHUB_TOKEN, and no gh to ask"
    rm -f "$body" "$hdr"
    return 0
  fi

  if [ "$code" = "429" ]; then
    retry=$(grep -i '^retry-after:' "$hdr" 2>/dev/null | tail -1 | tr -d '\r' | awk '{print $2}')
    case "${retry:-}" in ''|*[!0-9]*) retry=1800 ;; esac
    # shellcheck disable=SC2154  # now is assigned by hooks/usage-guard.sh, which sources this file
    echo "$(( now + retry ))" >"$BACKOFF"
    log "copilot plan endpoint rate limited (429); not probing again for ${retry}s"
    why "copilot plan endpoint rate limited (HTTP 429), retry in ${retry}s"
    rm -f "$body" "$hdr"
    return 0
  fi

  if [ "$code" != "200" ]; then
    log "copilot plan endpoint answered HTTP ${code:-none}; letting the call through"
    why "copilot plan endpoint answered HTTP ${code:-none}"
    rm -f "$body" "$hdr"
    return 0
  fi

  out=$(copilot_plan_line "$body"); rc=$?
  rm -f "$body" "$hdr"
  if [ "$rc" -ne 0 ]; then
    log "copilot plan: ${out#REASON: }; letting the call through"
    why "${out#REASON: }"
    return 0
  fi
  rm -f "$BACKOFF"
  echo copilot_plan >"$SRC_FILE"
  echo "plan $out"
}

# The refusal under Copilot: exit 0 and a JSON object on stdout whose reason is
# the explanation.  The model receives it as "Denied by preToolUse hook: <text>";
# exit 2 would block the call too but the model would see only the exit code.
# Built by python so the text is escaped properly.
copilot_refuse() {  # copilot_refuse <explanation>
  GUARD_REASON="$1" python3 -c "
import json, os
print(json.dumps({'hookSpecificOutput': {
    'hookEventName': 'PreToolUse',
    'permissionDecision': 'deny',
    'permissionDecisionReason': os.environ['GUARD_REASON']}}))
" 2>/dev/null || return 1
  exit 0
}
