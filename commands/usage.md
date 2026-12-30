---
description: Show how much of the usage windows (Claude's, the Copilot plan's or Codex's) is left and what the usage guard would do about it
allowed-tools: Bash
---

Show how much of the usage is left, and what the usage guard would do about it
right now. What is measured depends on the CLI the sessions run on: the Claude
usage windows on Claude Code, the plan's monthly AI-credit budget on GitHub
Copilot CLI (the `copilot_plan` source, one window called `plan`), and the plan's
two rate-limit windows on Codex CLI (the `codex_rate_limits` source, `5h` and
`7d`).

1. Take a live reading:

   ```bash
   "${CLAUDE_PLUGIN_ROOT}/hooks/usage-guard.sh" --check
   ```

   This is the same script the `PreToolUse` hook runs on every tool call, and
   that is the point of this command: `--check` is a dry run of the thing that
   pauses sessions, using the same code to decide, not a second implementation
   of it. Do not compare percentages against thresholds yourself — report the
   `verdict` it gives.

   Tell the reader where the figures came from (the `source` key) and that they
   are a live reading, not a cached one: `oauth_usage` is a free read of the
   account's usage, the same figures `/usage` shows; `headers` is one 1-token
   Haiku request, used when the token cannot read that (a `claude setup-token`
   one); `copilot_plan` is a free read of the Copilot plan's budget, used when
   the sessions run on Copilot CLI (the `engine` setting, or the CLI this was
   typed in); `codex_rate_limits` is a free read of the Codex plan's rate limits
   (from `codex app-server`, no usage spent), used when the sessions run on Codex
   CLI or this was typed in a Codex session. A `source` of `null` means nothing
   was read.

2. The output is one JSON object:

   - `windows` — one entry per window the API named (`5h`, `7d`, `overage`,
     whatever comes back; do not assume a fixed list; on Copilot just `plan`,
     the month's AI credits used, which resets on the plan's billing date; on Codex
     two, `5h` and `7d`, named by their length) with `percent`,
     `seconds_until_reset`, `scope` (`short` is waited out, `long` cannot be),
     `verdict` and `wait_seconds`.
   - `source` — `oauth_usage`, `headers`, `copilot_plan`, `codex_rate_limits`, or `null`.
   - `thresholds` — the limits the verdicts were reached under.
   - `halt` — the text of a halt already on record, or `null`.
   - `reason` — `null` when there is a reading; otherwise one sentence naming
     the endpoint that refused and the HTTP status.

   Report each window by its name, its percentage, how long until it resets as
   `Xh Ym`, and what the guard would do with it:

   - `ok` — calls go through.
   - `wait` — the session would pause until the reset; name the wait
     (`wait_seconds`, as `Xh Ym`).
   - `halt` — the run would be halted, because the window cannot be waited out.
   - `warn` — it would only log a warning (`USAGE_GUARD_LONG_ACTION=warn`).
   - `ignore` — it would do nothing (`USAGE_GUARD_LONG_ACTION=ignore`).

   Mention the thresholds briefly so the reader knows what "over" means.

3. When `halt` is not `null`, say a halt is already on record and quote it. Say
   that sessions of an autonomous run are refused until it is cleared, and print
   the command for the user to run themselves — do not run it:

   ```bash
   "${CLAUDE_PLUGIN_ROOT}/hooks/usage-guard.sh" --clear
   ```

   A halt means a window that cannot be waited out is nearly gone, so clearing
   it is a decision for the user, not a side effect of looking.

4. When the output is `{"error": ...}`, say the guard cannot measure right now
   and that it therefore lets every tool call through: a run is unprotected,
   not blocked. When `windows` is empty with no error, report the `reason` the
   guard gave, as it is (it names the endpoint and the status), instead of a
   generic sentence, and say the guard likewise lets calls through.

On Copilot say plainly what the guard cannot see: Copilot's Session and Weekly
rate limits are not readable in advance, so they are only recognised, by the
driver, when a session hits them; and the budget reading comes from an
undocumented endpoint, so when it gives nothing the guard lets calls through.

On Codex say plainly what the guard cannot do inside an unattended session: Codex
runs hooks only once the user has trusted them, and none runs in the sessions the
driver starts, so nothing there pauses a session on a window. The driver takes
this same reading itself, between sessions, and waits or halts then (a Codex halt
is kept apart from Claude's). A halt that is on record for Codex is shown as the
`halt` key, and is cleared by the same `--clear`.

This command is read-only. Do not modify anything, do not run the hook (no
argument), do not clear a halt, and do not start, resume or stop a run.
