---
description: Record a review finding on a finished run (or on a pull request whose checks fail) and have the driver correct it on the run branch
argument-hint: <what the review found>
allowed-tools: Bash, Read, Write, Glob, Grep, AskUserQuestion
---

Record a review fix for: $ARGUMENTS

This is the step between a finished run and `/issue-pilot:pr`: you reviewed the
branch, found something wrong or worth improving, and want it corrected on that
same branch, without pinning it on one of the original issues (it may not fit
any of them, or it may touch several). A fix is not an issue in the tracker — it is
recorded in the run state as a plan item of its own (`fix-<k>`) and applied by
the same driver that implemented the issues.

It is also the way back in after the pull request is open, when its CI fails:
the same command, the same driver, and the fix carries the failing checks and
their logs. Which of the two cases this is, and whether it is accepted at all,
is decided by `issues_state.py fix-gate` — code, with tests — and not by you.

## 0. Refuse to start unconfigured

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/pilot_config.py" check
```

If that fails, **stop**: tell the user to run `/issue-pilot:init` first.

## 1. Ask the gate

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/issues_state.py" fix-gate
```

This is the only check of the run's state in this command; do not inspect
`status` or `show` to second-guess it. What it prints decides what happens:

| Result | What to do |
|---|---|
| exits non-zero | **Stop.** Repeat the `error:` message exactly as printed (it says why and what to do instead). When it says there is no run in progress, also suggest `/issue-pilot:plan $ARGUMENTS`: people type `fix` when they meant `plan`. |
| `"mode": "review"` | The flow below, unchanged: the run finished and has no pull request yet. |
| `"mode": "pr_failure"` | The same flow, with the differences marked **pull request** in the steps below: the run's pull request is open, at the commit the run branch is at, and GitHub reports failing checks (they are in the gate's output). |

(The `UserPromptSubmit` hook only enforces the no-run, empty-request and
already-landed cases before the model sees the prompt; it cannot ask GitHub, so
a run with a pull request always reaches this step.)

## 2. Read the work, without checking anything out

Checking the run branch out is not this command's job — the driver does that
itself when it applies the fix (it needs a clean working tree), whichever branch
is checked out: usually the run branch for a finished run, and the base branch
after `/issue-pilot:pr`. Everything needed is reachable through git refs, from
wherever the repository currently is:

```bash
git log --oneline <base_commit>..<branch>
git diff --stat <base_commit>..<branch>
git show <branch>:<path/to/file>          # the code the finding touches
```

`<base_commit>` and `<branch>` are in the state (`python3
"${CLAUDE_PLUGIN_ROOT}/scripts/issues_state.py" show`). **Pull request:** the
failing checks in the gate's output are context for this step and the next —
read the code they point at. Read the texts of the run's
issues too (`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/issues_tracker.py" view <n>`, for each `issue` in the plan that is
a number, not a `fix-<k>`) — the finding is usually about work one of them
described, and their text is context for what "correct" means here.

## 3. Ask what is not obvious, once

One `AskUserQuestion` batch, only for what the diff and the issues do not
already settle:

- Which issue(s), if any, this fix corrects — when it is not obvious which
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

Then:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/issues_state.py" fix-add \
    --description-file <path> [--issues <n> ...]
```

Omit `--issues` when the fix names no issue. This prints the fix's id
(`fix-1`, `fix-2`, ...) and appends it, `pending`, to the plan. It decides again
with the same gate as step 1, so it is refused (exit 2, with a reason) when an
issue is not `done`, the run is blocked, the run landed with `merge`, `push` or
`branch`, a fix that came from the pull request is still pending or applied but
not yet pushed and commented on it (`issues_run.sh --fix` publishes it), GitHub no
longer reports the pull request as open with failing checks at the run branch's
commit (merged, closed, still running, nothing failing, no checks, another
commit, `gh` failing), a named issue is not part of the run, or the description
turned out empty. Re-read the message and go back rather than retrying blindly.

## 5. Start the driver

```bash
"${CLAUDE_PLUGIN_ROOT}/scripts/issues_run.sh" --fix --detach
```

`--fix` continues the run recorded in the state: no questions, no
re-initialisation, no unblocking of anything else — it applies the one fix that
is now `pending`. **Review fix:** it leaves the run branch checked out when done.
**Pull request:** it then pushes the run branch and comments on the pull request
itself, and leaves the repository on the base branch. `--detach` puts it
in a session of its own, exactly as `/issue-pilot:run` does, and returns with the
log path once the driver has rewritten the state for this run.

If it exits non-zero, the driver died before getting that far: report the error
it printed to the user and stop, and do **not** start the background `wait`
below.

### Wait for it, unless `watch` is off

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/pilot_config.py" get watch
```

If that prints `True` (the default), start this with the Bash tool and
`run_in_background: true`, right after `--fix --detach` has returned:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/issues_state.py" wait
```

It looks at the driver once a minute and exits when the driver has stopped,
after sending a desktop notification where the machine can show one, printing
the full report. The harness wakes this conversation up when it exits. If it
exits 1 saying the driver stopped before initialising the run, report that
error and the log tail it printed.

If it prints `False`, do not start it: the way to follow the fix is
`/issue-pilot:status`.

## 6. Report

Tell the user: the fix's id, which issues it names (or that it names none and
will start from a clean conversation), the defaults you decided in step 3, and
the driver's log path. Point them at `/issue-pilot:status` to follow it. **Review
fix:** say that `/issue-pilot:pr` is the step after every fix is applied.
**Pull request:** say instead that the driver will push the branch and comment
on the pull request when the fix is done, that it will leave the repository on
the base branch, that it does not wait for the new checks (if they fail again,
that is another `/issue-pilot:fix`), and that there is no `/issue-pilot:pr` to
run afterwards. When the wait was
started, say that this conversation will be told when the driver stops, and that
`"watch": false` in `.issue-pilot.json` (or `ISSUE_PILOT_WATCH=0`) turns that
off.

Do not implement the fix yourself, do not check the run branch out (the driver does), and do not
touch anything else in the repository. The background `wait` costs no turns
until it exits, so it is not polling; do not read its output in the meantime.
When it exits, its output is the full report of `/issue-pilot:status`:
summarise it by the `report     : full` rules of `commands/status.md` — whether
the fix is done or blocked and why, and the next step — without acting on it.
