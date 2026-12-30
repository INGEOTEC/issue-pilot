---
name: issue-pilot-run
description: "Implement a list of issues autonomously, on one branch, ready for a single pull request or landing. An issue-pilot command: use it only when the user invokes $issue-pilot-run by name."
---

**This command runs in Codex CLI.** Read what follows as part of the instructions below, and where it differs from them, it wins:

- **First of all, find the toolkit** (this is the only thing that comes before the check at the top, where there is one). `<ISSUE_PILOT_ROOT>` is the directory of the issue-pilot plugin: the absolute path of this `SKILL.md` with its last four components removed (`SKILL.md`, `issue-pilot-<name>`, `skills` and `codex`). Work it out once, check it with `test -f "<ISSUE_PILOT_ROOT>/scripts/pilot_config.py"`, and write the real path wherever the instructions say `<ISSUE_PILOT_ROOT>`.
- Here the issue-pilot commands are typed `$issue-pilot-<name>`. Wherever the instructions below, or the output of a script, name an issue-pilot command in the slash-and-colon spelling (`/issue-pilot` immediately followed by a colon and the name), tell the user `$issue-pilot-<name>` instead.
- `<the request>` stands for everything the user wrote after the name of this skill, in the message that invoked it. It is empty when they wrote nothing after the name.
- The instructions call the tool that asks the user a question `AskUserQuestion`. There is none you can rely on here: ask in one plain-text message, with every question numbered, and wait for the reply.
- No hook can be relied on in Codex, so nothing pauses this session on a usage limit and no prompt is checked before it reaches you. The checks a hook would make are made by the instruction at the top, where there is one.

Autonomously implement these issues: <the request>

An optional `--engine <claude|copilot|opencode|codex>` among the arguments chooses the CLI
that runs the autonomous sessions, whichever CLI this conversation is in (a run
prepared here can be executed by the other one). It is only for the driver: the
issue numbers are the rest of the arguments, and the other commands below that
take `<the request>` ignore the option, so pass the arguments to each of them whole.
Do not rewrite them.

The work is done by the driver, `<ISSUE_PILOT_ROOT>/scripts/issues_run.sh`,
in sessions of its own. You do two things here and nothing else: gather the
answers those sessions will need, and start the driver.

That split is the whole point. Once the driver starts, nobody can be asked
anything — so this is the last moment at which a question is possible, and you
are the one who can ask it.

## 0. Refuse to start unconfigured

```bash
python3 "<ISSUE_PILOT_ROOT>/scripts/pilot_config.py" check
```

If that fails, **stop**: tell the user to run `$issue-pilot-init` first and do
nothing else. Everything below depends on knowing what this project's tests are
and which branch runs start from, and guessing either is how an unattended run
goes quietly wrong.

## 1. Get onto the code the run will start from

```bash
bash "<ISSUE_PILOT_ROOT>/scripts/base_sync.sh"
```

That checks the base branch out, fetches, and fast-forwards it to the tip
origin has for it. The run will start from exactly that commit, so that is
what the issues have to be read against — not the working tree as you found
it, which is usually on a feature branch or a base branch that fell behind.

In a repository with no remote there is nothing to fetch: the local base branch
is the reference, and is taken as it is.

It refuses three things, and each one is a **stop and report**, in its own
words, with nothing stashed or discarded by you:

- A dirty tree, modified **or untracked**. A run commits as it goes, so anything
  already in the tree would end up inside its commits, attributed to an issue
  it has nothing to do with. List the files; suggest `git stash -u` (and
  `git stash pop` afterwards) for work that is merely in progress.
- A local base branch with commits origin does not have. Those are somebody's
  unpushed work; the run does not include them and will not delete them.
- An origin that cannot be reached.

## 2. Read every issue, against the code the run will start from

All of them, start to finish, in the order given:

```bash
python3 "<ISSUE_PILOT_ROOT>/scripts/issues_tracker.py" view <n>
```

Then find out how much the code has moved since each issue was written:

```bash
python3 "<ISSUE_PILOT_ROOT>/scripts/issue_base.py" drift <the request>
```

`$issue-pilot-plan` ends every issue it writes with the commit of the
base branch the plan was read against. This prints, per issue, whether that
commit is still the tip or which commits have landed since, and which files
they touched. For an issue that is behind, read those commits next to the
issue — `git log -p <planned>..HEAD -- <files>` is usually enough — looking for
what the plan assumes that is no longer true: a file that moved, a function
that was renamed or removed, a behaviour another change already added or
altered, a step that is now already done. Every such point is either a
question for step 3 or a decision recorded in the notes; none of it may be
left for a session with nobody to ask. An issue with no recorded commit is read
against the tip as it is now, and you say so in the notes.

Then read `CLAUDE.md` and enough of the code each issue touches, in the
working tree — which step 1 put at the tip of origin — to know whether it is
implementable as written. Not just the first issue: a contradiction between
the third and the fifth is exactly the kind of thing that has to surface now.

## 3. Ask everything, once

Put **all** your questions into a single `AskUserQuestion` batch (or your host's question tool, `ask_user` in Copilot CLI; Codex CLI has none, so there ask every question in one plain-text message, numbered, and wait for the reply). What counts as
a question: where two readings of an issue lead to materially different work,
where a design decision is not settled, where two issues contradict each other,
where an issue depends on one that is not in the list, where the code has moved
under an issue since it was planned and the plan no longer fits. What does not:
anything a sensible default settles — decide it, and record the default.

Ask as well how long the slowest thing that has to run takes (downloads, sweeps,
training) and how to tell whether it finished. An autonomous session that does
not know this is the most common way a run dies.

## 4. Write the answers down

They are the only thing that survives the clearing between issues, so they go to
disk, written for a session that never saw this conversation:

```bash
NOTES="$(python3 "<ISSUE_PILOT_ROOT>/scripts/pilot_config.py" notes-file --fresh <the request>)"
```

`--fresh` empties that path first: it may hold the notes of an earlier run, and
the Write tool refuses to overwrite a file it has not read, so the write would
fail and the run would start from stale answers.

Write to that path with the Write tool, in one step: the answers, the defaults
you decided, which issue each point applies to, what has changed in the code
since each issue was planned and how the plan is to be read in the light of it,
how long the slow steps take, and — explicitly — what must **not** be done.
Plain text. Do not write it through a shell chain or a heredoc
(`ls … | grep -c … && cat > "$NOTES" <<'EOF'`): if an unrelated command earlier
in the chain exits non-zero, the write is skipped silently and the run is
refused for an empty notes file.

## 5. Start the run

```bash
"<ISSUE_PILOT_ROOT>/scripts/issues_run.sh" --detach --notes-file "$NOTES" <the request>
```

`--detach` puts the run in a session of its own and returns once the driver
has initialised the run — the state file is now this run's, not the previous
one's — which takes the seconds the base branch needs to sync. It has to detach:
a run takes hours, far longer than any tool call, and a run tied to this
conversation would die with it. The command prints the branch and the driver's
log path.

It can also fail: if the driver dies before initialising the run (an
unreachable origin, say) it exits non-zero with the error and the tail of the
log. Report that error to the user and stop: do **not** start the background
`wait` below, and do not retry blindly. (`ISSUE_PILOT_DETACH_TIMEOUT` seconds
past without an answer, 120 by default, it exits 0 saying the driver is still
starting; the wait below is right then.)

The driver syncs the base branch with origin once more, exactly as step 1 did,
and cuts the run branch from it right before the first
per-issue session — never from whatever happens to be checked out. The
base branch comes from `.issue-pilot.json` or from the repository's default
branch on GitHub; do not guess it yourself, and do not pass `--from-head`
unless the user explicitly asks to start from the local checkout.

### Wait for it, unless `watch` is off

```bash
python3 "<ISSUE_PILOT_ROOT>/scripts/pilot_config.py" get watch
```

If that prints `True` (the default), start this with the Bash tool and
`run_in_background: true`, right after `--detach` has returned:

```bash
python3 "<ISSUE_PILOT_ROOT>/scripts/issues_state.py" wait
```

It looks at the driver once a minute and exits when the driver has stopped,
after sending a desktop notification where the machine can show one, printing
the full report. The harness wakes this conversation up when it exits. If it
exits 1 saying the driver stopped before initialising the run, report that
error and the log tail it printed: the run never started.

If it prints `False`, do not start it: the user turned the wait off, and the way
to follow the run is `$issue-pilot-status`.

## 6. Report

Tell the user, briefly: the branch, the driver's log path, the engine and the
model the sessions run on (`issues_state.py status` prints both once the run is
initialised; with `--engine copilot`, `--engine opencode` or `--engine codex` say so, and that it holds on `--resume`),
the questions you decided yourself and with what defaults, and that the run is now in the
background. Point them at `$issue-pilot-status` to follow it. When the wait was
started, say that this conversation will be told when the run stops, and that
`"watch": false` in `.issue-pilot.json` (or `ISSUE_PILOT_WATCH=0`) turns that
off.

Do not tail the log waiting for the run to finish, and do not start implementing
anything yourself. The background `wait` is not tailing: it costs no turns
until it exits, which is exactly why it is allowed and polling is not. Do not
read its output in the meantime, and do not poll for it.

When it exits, the output is the full report of `$issue-pilot-status`: summarise
it by the `report     : full` rules of `commands/status.md` — what is done or
blocked and why (from the log tails: the actual error), and the next step
(`issues_run.sh --resume --detach` for a blocked item, `$issue-pilot-fix` or
`$issue-pilot-pr` once every issue is done). Do not act on that next step
yourself. If it says there is no detached driver, say so and stop.

## What the driver does, so you can read its log

- **Prerequisites and credentials.** It checks `git`, the CLI that runs the
  sessions (`claude`, `copilot`, `opencode` or `codex` by the engine, see **The model**)
  and `python3`; `gh` too, and that it is authenticated, but only when the
  project uses GitHub (`pilot_config.py uses-github`: the tracker is `github`
  or the landing is `pull_request`). It resolves a
  token for the `claude` subprocesses it launches: `CLAUDE_CODE_OAUTH_TOKEN`, else that same export in
  your shell rc, else `~/.claude/.credentials.json`, else (on macOS) a
  `Claude Code-credentials` item in the Keychain, whose existence is checked
  without ever reading the secret. With none of those it exits 78 before
  starting rather than failing half-way through.

- **The branch.** Derived from the issue list (`issues-165-166-170`) and cut by
  the driver, right before the first issue, from the base branch after it has
  been checked out, fetched and fast-forwarded to origin's tip — every time. A
  local base branch with commits origin does not have stops the run rather than
  being reset. The commit the branch was cut from is kept in the state. One
  branch for the whole run, not one per issue. When the run finishes — or a
  `--resume` or a `--fix` does — the driver leaves the run branch checked out:
  the next step is reviewing the work, and that is where it is. Only
  `$issue-pilot-pr` (by hand, or via `--pr`) goes back to the base branch. A
  run that stopped early stays on its branch too, where the unfinished work is.

- **One issue at a time.** Each issue that does **not** depend on those already
  implemented starts with a clean conversation. Which issue is independent is
  computed by `scripts/issues_plan.py` (an issue depends on an earlier one in
  the list when either mentions the other — `#N` or its URL — in title, body or
  comments), and applied by the driver: a fresh `claude` process for the
  independent ones, resuming the run's own conversation by id for the dependent
  ones — never "the most recent conversation in this directory", which during a
  run is whichever one you opened last. For each issue it
  starts a session on the driver's own per-issue prompt
  (`scripts/prompts/one.md`), which implements, tests, commits and
  comments on the issue. It only moves on when the issue is `done`.

- **The model.** Every autonomous session runs on the model and effort level in
  `.issue-pilot.json` (`sonnet`/`high` by default), never on whatever this
  conversation happens to be using. The sessions can be run by Claude Code, by
  GitHub Copilot CLI, by opencode or by Codex CLI: the `engine` setting says which, and without
  it the driver uses the CLI it was started from. Each engine has its own model
  settings and neither reads the other's: `model` and `effort` for the Claude
  engine, `copilot_model` and `copilot_effort` for the Copilot one, and
  `opencode_model` and `opencode_effort` for the opencode one, which default to
  opencode's own model, and `codex_model` and `codex_effort` for the Codex one,
  which default to Codex's own (`$issue-pilot-init` asks for the Copilot, opencode
  and Codex ones when it finds those CLIs). `--engine <name>`
  (to the driver, or typed after `$issue-pilot-run`) beats the setting, the
  environment and the CLI the driver was started from, for this run only; a run
  started with it stays on that engine on `--resume` and `--fix`, whatever the
  settings say, and `--engine` again changes it. Without the option the order
  is the `engine` setting (`ISSUE_PILOT_ENGINE`, then `.issue-pilot.json`), the
  engine the run was started with, and the CLI the driver was started from.

- **Retries.** A session that ends without marking the issue has almost never hit
  a real blocker: it died mid-task, typically by ending its turn to wait for a
  background process (under `claude -p` that ends the process and kills that
  work). The driver resumes that same conversation with a note to pick up what
  is already there, up to 3 attempts (`--max-attempts N`), giving up earlier if
  two consecutive attempts change absolutely nothing.

- **Explicit blocking.** If a session calls `issues_state.py block`, that *is* an
  answer: the driver stops there without retrying, leaves the commits of the
  issues that did finish intact, and ends **without opening a pull request**.

- **Usage guard.** Between issues the driver checks whether the usage guard has
  halted the run because a window that cannot be waited out (the weekly one) is
  nearly exhausted. If so it stops cleanly and says when to resume.

- **Logs.** The driver's own output goes to
  `$ISSUE_PILOT_HOME/logs/<branch>/driver.log`, and every attempt is saved whole
  to `issue-<n>-attempt-<k>.log` next to it, with `claude`'s exit status at the
  end. Those are the first things to read when a run ends badly.

To see the plan without starting anything — which issues will share a
conversation, and why:

```bash
"<ISSUE_PILOT_ROOT>/scripts/issues_run.sh" --plan-only <the request>
```

Inspect or resume, at any time:

```bash
$issue-pilot-status  # the run, in plain words
python3 "<ISSUE_PILOT_ROOT>/scripts/issues_state.py" next  # what is next
python3 "<ISSUE_PILOT_ROOT>/scripts/issues_state.py" unblock
"<ISSUE_PILOT_ROOT>/scripts/issues_run.sh" --resume --detach  # retry the blocked issue
```

`--resume` does not repeat the questions: the notes are already in the state, and
it returns to the run branch before continuing.

## Between the run and the pull request — review

Once every issue is `done`, the branch is there to be reviewed before the
single pull request opens, and the driver has left it checked out for that. A finding from that review is **not** a reason to
run this command again over the same issue list — a finished run's state
refuses that outright, since it would silently forget which issues are already
done. It is `$issue-pilot-fix <what you found>` instead: it records the
finding on the run state as a plan item of its own and has the driver correct
it on the same branch, retried and blocked exactly like an issue, with no
issue to attach it to. Repeat it as many times as review turns anything
up; `$issue-pilot-pr` comes after, once there is nothing left to fix. (A fix with
text always needs a run like this one before it. With no run open, the only fix
is an empty `$issue-pilot-fix` in a project that sets `notes_marker`, which
attends the notes left in the files in a standalone fix run of its own, with
no issues; anything
else new starts with `$issue-pilot-plan`.)

## Phase 3 — pull request

Only if **every** issue in the list is implemented and green
(`$issue-pilot-status` with no `blocked` and everything `done`). Run it
with `$issue-pilot-pr`, or pass `--pr` to the driver to have it done at
the end of the run. Until then the repository stays on the run branch; opening the pull request is
what puts it back on the base branch (with `--pr`, the driver only does so once
the pull request is recorded in the state, so a failed one leaves you on the
work), with the work on the pushed run branch.

## Rules

- One pull request at the end; never one per issue.
- Do not implement the issues yourself and do not bypass the driver: the
  clearing between issues is decided by the plan, and outside the driver it
  never happens.
- Never commit data or generated artifacts.
- No force-pushing and no rewriting history that has already been pushed.
- Report results as they are: if something was skipped or failed, say so with
  the output.
