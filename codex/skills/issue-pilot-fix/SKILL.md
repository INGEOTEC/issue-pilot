---
name: issue-pilot-fix
description: "Record a review finding on a finished run (or on a pull request whose checks fail), or, with no text and a notes_marker, attend the notes left in the files. An issue-pilot command: use it only when the user invokes $issue-pilot-fix by name."
---

**This command runs in Codex CLI.** Read what follows as part of the instructions below, and where it differs from them, it wins:

- **First of all, find the toolkit** (this is the only thing that comes before the check at the top, where there is one). `<ISSUE_PILOT_ROOT>` is the directory of the issue-pilot plugin: the absolute path of this `SKILL.md` with its last four components removed (`SKILL.md`, `issue-pilot-<name>`, `skills` and `codex`). Work it out once, check it with `test -f "<ISSUE_PILOT_ROOT>/scripts/pilot_config.py"`, and write the real path wherever the instructions say `<ISSUE_PILOT_ROOT>`.
- Here the issue-pilot commands are typed `$issue-pilot-<name>`. Wherever the instructions below, or the output of a script, name an issue-pilot command in the slash-and-colon spelling (`/issue-pilot` immediately followed by a colon and the name), tell the user `$issue-pilot-<name>` instead.
- `<the request>` stands for everything the user wrote after the name of this skill, in the message that invoked it. It is empty when they wrote nothing after the name.
- The instructions call the tool that asks the user a question `AskUserQuestion`. There is none you can rely on here: ask in one plain-text message, with every question numbered, and wait for the reply.
- No hook can be relied on in Codex, so nothing pauses this session on a usage limit and no prompt is checked before it reaches you. The checks a hook would make are made by the instruction at the top, where there is one.

**Before anything else, run this check**, and do not read or explore anything first:

```
python3 "<ISSUE_PILOT_ROOT>/hooks/require_request.py" gate fix [--text]
```

Add `--text` if anything was written after the name of this skill. Never put the text of the request on that command line. If the command exits with status 2, reply to the user with exactly what it printed (followed by one line saying that in Codex these commands are typed `$issue-pilot-<name>`), and stop: run nothing else, do not explore the repository, do not ask questions. If it exits 0, go on with the instructions below.

Record a review fix for: <the request>

This is the step between a finished run and `$issue-pilot-pr`: you reviewed the
branch, found something wrong or worth improving, and want it corrected on that
same branch, without pinning it on one of the original issues (it may not fit
any of them, or it may touch several). A fix is not an issue in the tracker — it is
recorded in the run state as a plan item of its own (`fix-<k>`) and applied by
the same driver that implemented the issues.

It is also the way back in after the pull request is open, when its CI fails:
the same command, the same driver, and the fix carries the failing checks and
their logs.

A fix **with text** always corrects a run, so there has to have been a plan and a
run before it: with no run state, a run that already landed, or a pull request
that is merged or closed, the gate refuses it and `$issue-pilot-plan` is the way
to start work. A fix **with no text** is the other way in: when the project sets
`notes_marker`, the request is the notes left in its files (see below), and with
no open run it starts a **standalone fix run** — a run with no issues, only
fixes, on a branch of its own, which `$issue-pilot-pr` lands like any other.
Nothing is created in the tracker.

Which case this is, and whether it is accepted at all, is decided by
`issues_state.py fix-gate` — code, with tests — and not by you.

## The two ways in: text, or notes

Look at `<the request>` first, because the rest of this command is decided by it:

- **Text** — a finding in words. It is a correction of an existing run: every
  call of `issues_state.py` below is made **without `--notes`**, and the gate
  refuses it when there is no run to correct. If notes also exist in the files,
  the text is the request; the notes are part of it only when the text refers to
  them, otherwise they are left where they are (a note may have been left for
  later) and the report says how many remain.
- **No text** — the notes left in the files, which is only possible when the
  project sets `notes_marker` in `.issue-pilot.json`. Every call of
  `issues_state.py` below is made **with `--notes`** (an internal flag that you
  pass and the user never types: it tells the code the request is notes, which is
  what lets a run start with none open, and what makes `fix-add` refuse to
  record anything when there turns out to be no note). The steps below mark what
  differs as **notes**.

The `UserPromptSubmit` hook refuses every empty request when there is no
`notes_marker`; with a marker it lets the prompt through **without looking for
notes**, because they are typically on the remote (written on Overleaf, say) and
reach this repository only when the base is synced below, and a hook must not
fetch. So you can be here with no text **and no note at all**: the scan after the
sync decides, and it stops the command when it finds nothing. When it finds some
— requests the author left in place, next to the text they are about
(`\COMMENT{...}` in a LaTeX or Quarto document, or in the comment of a program) — the notes are the request: a note in a
file is something the user said, which is what the rule "recorded from what you
say, not from a guess" asks for. The scanner (`scripts/notes_scan.py`) is code,
with tests, and decides what counts as a note; you only read them. It knows
nothing about the syntax of any language: it lists the lines that contain the
marker, as a fixed string.

Notes work in the `standalone` and `review` modes. In `pr_failure` mode they are
refused: failing checks are evidence, not a request, and a fix on them needs the
finding in words.

## 0. Refuse to start unconfigured

```bash
python3 "<ISSUE_PILOT_ROOT>/scripts/pilot_config.py" check
```

If that fails, **stop**: tell the user to run `$issue-pilot-init` first.

## 1. Ask the gate

```bash
python3 "<ISSUE_PILOT_ROOT>/scripts/issues_state.py" fix-gate [--notes]
```

Pass `--notes` only when `<the request>` is empty (see above).

This is the only check of the run's state in this command; do not inspect
`status` or `show` to second-guess it. What it prints decides what happens:

| Result | What to do |
|---|---|
| exits non-zero | **Stop.** Repeat the `error:` message exactly as printed (it says why and what to do instead). When it says there is no run in progress, also suggest `$issue-pilot-plan <the request>`: people type `fix` when they meant `plan`. |
| `"mode": "review"` | The flow below, unchanged: the run finished and has no pull request yet. |
| `"mode": "pr_failure"` | The same flow, with the differences marked **pull request** in the steps below: the run's pull request is open, at the commit the run branch is at, and GitHub reports failing checks (they are in the gate's output). |
| `"mode": "standalone"` | Only with `--notes`. There is no open run, so the notes start one. The same flow, with the differences marked **standalone** in the steps below. |

(The `UserPromptSubmit` hook refuses, before the model sees the prompt, an empty
request when the project has no `notes_marker`, and a fix with text when the
repository has no run state or the run landed with `merge`, `push` or `branch`.
It cannot ask GitHub, so a run with a pull request always reaches this step and
the gate decides.)

**Standalone** (only reached with `--notes`): right after the gate, bring the base
branch up to date:

```bash
bash "<ISSUE_PILOT_ROOT>/scripts/base_sync.sh"
```

If it refuses (dirty tree, local base ahead of origin, origin unreachable),
**stop** and repeat its message. This is what brings in what was edited
elsewhere — on Overleaf, say — and it matters because the fix is written against
the base branch as it is on the remote and the run is cut from that commit.

**Notes** (`<the request>` is empty): in `standalone` mode, once the base is synced
(this is what brings in the notes written on Overleaf), and in `review` mode right
away, list the notes where the fix will be made —
`<ref>` is the base branch in `standalone` mode and the run branch in `review`
mode:

```bash
python3 "<ISSUE_PILOT_ROOT>/scripts/notes_scan.py" list --ref <ref>
```

If it exits 3 or prints `[]` — or the mode is `pr_failure` — **stop**. This is
decided by the scanner's output and exit status, not by your judgement. Say in two
lines that no note was found in the synced base branch (or in the run branch, in
`review` mode) and that this command needs either the finding in words or notes
in the files, and how the marker is configured (`notes_marker` in
`.issue-pilot.json`, a literal string such as `\COMMENT{`, whatever the language of the file). Otherwise read each note in its file,
whole — a note can span lines, and the scanner only gives the first — together
with the text around it: where a note sits is part of what it asks.

## 2. Read the work, without checking anything out

**Standalone:** there is no run branch, no diff and no issue to read. Read the
base branch as it now is (`git show <base_branch>:<path>`, or the files
themselves: `base_sync.sh` left it checked out) — the code the finding touches
— and skip the rest of this step.

Checking the run branch out is not this command's job — the driver does that
itself when it applies the fix (it needs a clean working tree), whichever branch
is checked out: usually the run branch for a finished run, and the base branch
after `$issue-pilot-pr`. Everything needed is reachable through git refs, from
wherever the repository currently is:

```bash
git log --oneline <base_commit>..<branch>
git diff --stat <base_commit>..<branch>
git show <branch>:<path/to/file>          # the code the finding touches
```

`<base_commit>` and `<branch>` are in the state (`python3
"<ISSUE_PILOT_ROOT>/scripts/issues_state.py" show`). **Pull request:** the
failing checks in the gate's output are context for this step and the next —
read the code they point at. Read the texts of the run's
issues too (`python3 "<ISSUE_PILOT_ROOT>/scripts/issues_tracker.py" view <n>`, for each `issue` in the plan that is
a number, not a `fix-<k>`) — the finding is usually about work one of them
described, and their text is context for what "correct" means here.

## 3. Ask what is not obvious, once

One `AskUserQuestion` batch (or your host's question tool, `ask_user` in Copilot CLI; Codex CLI has none, so there ask every question in one plain-text message, numbered, and wait for the reply), only for what the diff and the issues do not
already settle (**notes:** only where a note has two readings that lead to
different text; typos in a note are read charitably, and the reading goes into
the spec):

- **Not asked when standalone**, where there are no issues. Which issue(s), if
  any, this fix corrects — when it is not obvious which
  piece of work it belongs to. Naming none is a legitimate answer: it just means
  the fix's session starts from a clean conversation instead of resuming one.
- How "fixed" is checked, beyond the test suite — a specific behaviour to
  observe, a command to run.
- Anything the fix must explicitly leave alone.

Anything a sensible default settles is not a question: decide it and record the
default in the spec below.

## 4. Write the spec and record it

Write a temporary file with these sections (**pull request:** "What is wrong"
is the user's finding in their own words; do **not** paste check names or logs
into it — `fix-add` appends the failing checks and their logs itself):

```markdown
## What is wrong


## Where
Files, and the commits (from step 2) that introduced it.

## Fix


## How to check
The test command from the project's configuration, and anything else that
must be observable.

## Out of scope

```

**Notes:** "What is wrong" lists every note verbatim with its `path:line` and one
line on what it asks. "Fix" says to attend each note and to delete the note's call
once attended, leaving the definition of the marker (and any package it needs) in
place — the author asked for exactly that whenever notes were handled before.
"How to check" adds that `notes_scan.py list` on the run branch prints `[]`.
"Out of scope" says nothing beyond what the notes ask is changed.

Then:

```bash
python3 "<ISSUE_PILOT_ROOT>/scripts/issues_state.py" fix-add \
    --description-file <path> [--issues <n> ...] [--notes]
```

Pass `--notes` exactly when you passed it to the gate. Omit `--issues` when the fix
names no issue, and always when **standalone** (it is refused there: the run has
no issue to name). This prints the fix's id
(`fix-1`, `fix-2`, ...) and appends it, `pending`, to the plan. It decides again
with the same gate as step 1, so it is refused (exit 2, with a reason) when an
issue is not `done`, the run is blocked, the run landed with `merge`, `push` or
`branch`, a fix that came from the pull request is still pending or applied but
not yet pushed and commented on it (`issues_run.sh --fix` publishes it), GitHub no
longer reports the pull request as open with failing checks at the run branch's
commit (merged, closed, still running, nothing failing, no checks, another
commit, `gh` failing), a named issue is not part of the run, or the description
turned out empty. **Notes:** it is also refused, writing nothing, unless
`notes_marker` is set and the scanner finds a note at the commit the fix starts
from (the synced base branch, or the run branch in `review` mode), so a run that
exists only because of notes cannot be started on none. **Standalone:** it replaces the run state with a fresh run
whose only item is `fix-1`, on a new branch named after the time
(`<branch_prefix>-fix-<timestamp>`) that the driver cuts from the commit the base
branch is at; it creates nothing in git itself. Re-read the message and go back rather than retrying blindly.

## 5. Start the driver

```bash
"<ISSUE_PILOT_ROOT>/scripts/issues_run.sh" --fix --detach
```

`--fix` continues the run recorded in the state: no questions, no
re-initialisation, no unblocking of anything else — it applies the one fix that
is now `pending`. **Standalone:** the branch does not exist yet, so the driver
creates it from the commit `fix-add` recorded, without fetching (this command
synced the base a moment ago, and landing merges the base in if it moved).
**Review fix:** it leaves the run branch checked out when done.
**Pull request:** it then pushes the run branch and comments on the pull request
itself, and leaves the repository on the base branch. `--detach` puts it
in a session of its own, exactly as `$issue-pilot-run` does, and returns with the
log path once the driver has rewritten the state for this run.

If it exits non-zero, the driver died before getting that far: report the error
it printed to the user and stop, and do **not** start the background `wait`
below.

### Wait for it, unless `watch` is off

```bash
python3 "<ISSUE_PILOT_ROOT>/scripts/pilot_config.py" get watch
```

If that prints `True` (the default), start this with the Bash tool and
`run_in_background: true`, right after `--fix --detach` has returned:

```bash
python3 "<ISSUE_PILOT_ROOT>/scripts/issues_state.py" wait
```

It looks at the driver once a minute and exits when the driver has stopped,
after sending a desktop notification where the machine can show one, printing
the full report. The harness wakes this conversation up when it exits. If it
exits 1 saying the driver stopped before initialising the run, report that
error and the log tail it printed.

If it prints `False`, do not start it: the way to follow the fix is
`$issue-pilot-status`.

## 6. Report

Tell the user: **notes:** how many notes the fix attends (and, when text was
given and the notes were left alone, how many remain); **standalone:** the branch that was created, that further
`$issue-pilot-fix` calls accumulate on it, and that `$issue-pilot-pr` lands it
the way the project is configured (the run does not land by itself); the fix's id, which issues it names (or that it names none and
will start from a clean conversation), the defaults you decided in step 3, and
the driver's log path. Point them at `$issue-pilot-status` to follow it. **Review
fix:** say that `$issue-pilot-pr` is the step after every fix is applied.
**Pull request:** say instead that the driver will push the branch and comment
on the pull request when the fix is done, that it will leave the repository on
the base branch, that it does not wait for the new checks (if they fail again,
that is another `$issue-pilot-fix`), and that there is no `$issue-pilot-pr` to
run afterwards. When the wait was
started, say that this conversation will be told when the driver stops, and that
`"watch": false` in `.issue-pilot.json` (or `ISSUE_PILOT_WATCH=0`) turns that
off.

Do not implement the fix yourself, do not check the run branch out (the driver does), and do not
touch anything else in the repository. The background `wait` costs no turns
until it exits, so it is not polling; do not read its output in the meantime.
When it exits, its output is the full report of `$issue-pilot-status`:
summarise it by the `report     : full` rules of `commands/status.md` — whether
the fix is done or blocked and why, and the next step — without acting on it.
