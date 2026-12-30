#!/usr/bin/env bash
# The Codex half of the usage guard.  hooks/usage-guard.sh sources this file only
# once it knows the run it guards is a Codex CLI one (ISSUE_PILOT_ENGINE=codex or
# USAGE_GUARD_SOURCE=codex; see "which reading to take" there); under any other
# engine it is never read, and the guard works with this file absent.  It defines:
#
#   probe_codex     prints the lines every probe prints,
#                   '<window> <percent> <seconds-until-reset>', for the two windows
#                   of the plan, named like the Claude ones: `5h` and `7d`
#
# and uses what the guard defines: now, why, log, SRC_FILE, GUARD_DIR.
#
# The reading is `account/rateLimits/read` of `codex app-server`, asked through
# scripts/codex_rpc.py (measured on codex-cli 0.180.0, 2026-12-30: it answers in
# about a second and spends no usage).  `primary` is the five-hour window (300
# minutes) and `secondary` the weekly one (10080), but each is named by its LENGTH,
# not its position, so a plan whose `primary` is something else is still
# classified right: a window of 1440 minutes or less is `5h`, a longer one `7d`.
# `usedPercent` is rounded to an integer, `resetsAt` is Unix seconds.  A window
# that is null, or has no numeric `usedPercent` or `resetsAt`, is left out; an
# API-key login has no windows at all, and then there is no reading.
#
# Nothing here reads a file under ~/.codex or calls an OpenAI endpoint: everything
# goes through the `codex` binary.  Every way of not getting a reading prints
# nothing, says why, and returns 0: the guard's rule that a failure to read lets
# the call through.

# The windows of a `rateLimits/read` result on stdin, as probe lines.  Exit 1 when
# there is none.
codex_window_lines() {  # codex_window_lines <now>
  python3 -c '
import json, sys

def number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)

now = int(sys.argv[1])
try:
    body = json.load(sys.stdin)
    limits = body["rateLimits"]
except Exception:
    sys.exit(1)
found = {}
for key in ("primary", "secondary"):
    window = limits.get(key) if isinstance(limits, dict) else None
    if not isinstance(window, dict):
        continue
    used, resets, minutes = window.get("usedPercent"), window.get("resetsAt"), window.get("windowDurationMins")
    if not number(used) or not number(resets):
        continue
    name = "5h" if number(minutes) and minutes <= 1440 else "7d"
    entry = (int(round(used)), max(0, int(resets) - now))
    if name not in found or entry[0] > found[name][0]:
        found[name] = entry
if not found:
    sys.exit(1)
for name in ("5h", "7d"):
    if name in found:
        print("%s %d %d" % (name, found[name][0], found[name][1]))
' "$1"
}

# The reading.  Same contract as probe() in the guard: one line per window, or
# nothing and a reason.
probe_codex() {
  local answer lines rc
  if ! command -v codex >/dev/null 2>&1; then
    log "codex rate limits: no codex on PATH; letting the call through"
    why "codex is not installed or not on PATH"
    return 0
  fi
  answer="$(python3 "$GUARD_DIR/../scripts/codex_rpc.py" rate-limits 2>/dev/null </dev/null)"; rc=$?
  if [ "$rc" -ne 0 ] || [ -z "$answer" ]; then
    log "codex rate limits: codex app-server gave no answer; letting the call through"
    why "codex app-server did not answer the rate-limits request"
    return 0
  fi
  # shellcheck disable=SC2154  # now is assigned by hooks/usage-guard.sh, which sources this file
  lines="$(codex_window_lines "$now" <<<"$answer")"; rc=$?
  if [ "$rc" -ne 0 ] || [ -z "$lines" ]; then
    log "codex rate limits: the answer has no window; letting the call through"
    why "codex reported no rate-limit window (an API-key login has none)"
    return 0
  fi
  echo codex_rate_limits >"$SRC_FILE"
  printf '%s\n' "$lines"
}
