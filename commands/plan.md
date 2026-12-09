---
description: Turn an idea into a well-formed implementation issue that an autonomous run can execute
argument-hint: "[--force] <what you want built> | --update <issue number>"
allowed-tools: Bash, Read, Write, Glob, Grep, WebFetch
---

Write the implementation issue for: $ARGUMENTS

**A plan is refused while a run is open.** A run that has not landed — still
under way, or finished with no pull request yet — lives on its own branch, and
planning checks out the base branch and writes the plan against code that does
not have that run's work. A hook refuses the request and names the way forward:
`/issue-pilot:fix <what you found>` to add to the finished run,
`/issue-pilot:pr` to land it and plan afterwards, `/issue-pilot:status` while it
is under way. `--force` goes past that, for planning something unrelated on
purpose or when the run was abandoned: `/issue-pilot:plan --force <text>` (or
`--force --update <n>`). `--force` is not part of the request: ignore it when
reading `$ARGUMENTS`; `--force` alone is still an empty request.

## Before anything: there has to be a request

If `$ARGUMENTS` is empty, or is `--update` with no issue number, **stop**. Do
not explore the code to work out what might be wanted, do not ask a round of
questions to reconstruct a request, do not propose something plausible. Say, in
two lines, that the command needs the request written out —
`/issue-pilot:plan <what you want built>` — and end there.

The rule holds for the rest of this command too: the plan is built **from what
was said**. Questions in step 3 sharpen the stated request; they never replace
it. Where the request is silent, decide a default and record it as a decision —
but where the request is *absent*, there is nothing to decide about.

This is the front half of issue-pilot. `/issue-pilot:run` will later hand this
issue to a session that has **nobody to ask** — so everything that session will
need has to be decided here, while you still have a person in front of you.

If `$ARGUMENTS` starts with `--update`, load the issue that follows with
`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/issues_tracker.py" view <n>` and rewrite it into the shape below instead of
creating a new one, preserving anything already agreed in its comments. (How
the rewritten issue is saved is in step 5.)

## 0. Refuse to start unconfigured

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/pilot_config.py" check
```

If that fails, **stop**: tell the user to run `/issue-pilot:init` first and do
nothing else. Everything below depends on knowing what this project's tests are
and which branch runs start from, and guessing either is how an unattended run
goes quietly wrong.

## 1. Get onto the code the work will land on

```bash
bash "${CLAUDE_PLUGIN_ROOT}/scripts/base_sync.sh"
```

That checks the base branch out, fetches, and fast-forwards it to the tip
origin has for it, and prints the commit it is now at. The plan is written
against that commit and nothing else: not a feature branch that happened to be
checked out, not a base branch that fell behind while something else was being
worked on. A plan written against either is a plan for the wrong codebase.

In a repository with no remote there is nothing to fetch: the local base branch
is the reference, and is taken as it is.

If it refuses, **stop** and repeat its message to the user: a dirty tree
(suggest `git stash -u`, and `git stash pop` afterwards), a base branch with
commits origin does not have, or an origin that cannot be reached. Do not fall
back to whatever is checked out, and do not stash or discard anything yourself.

## 2. Read before you ask

Explore first, so your questions are about decisions and not about facts you
could have looked up:

- `CLAUDE.md` and the project's conventions (tests, layout, style, base branch).
- The code the change touches: where it would live, what already does something
  similar, what would have to change with it.
- The existing issues that overlap: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/issues_tracker.py" list --state all --search '<keywords>'`.
- `.issue-pilot.json`, for the test command and base branch the issue must
  name.

## 3. Ask everything, once

Put **all** your open questions into a single `AskUserQuestion` batch (or your host's question tool, `ask_user` in Copilot CLI). What
counts as a question: where two readings lead to materially different work, a
design decision the request does not settle, a trade-off with no obvious default,
or scope that could reasonably be cut. What does not: anything a sensible default
settles — decide it, and record it under "Decisions" so it is on the record.

Ask as well, when they are not already obvious:

- How large is this really? If it is more than one coherent commit, propose
  splitting it into several issues and say which order they go in.
- How is "done" checked — which test, which command, which observable behaviour?
- Anything slow the implementation will have to run (downloads, training,
  sweeps), roughly how long it takes, and how to tell it finished. An autonomous
  session that does not know this is the single most common way a run dies.

## 4. Write the issue

One issue = one coherent piece of work with its own commit and its own tests.
Use exactly these sections; the autonomous session reads them in this order:

```markdown
## Context
Why this is being done, and what is true about the code today. Enough for
somebody who has never seen this conversation.

## Scope
What is in. Then, explicitly, **Out of scope:** what is not — this is what keeps
an unattended session from wandering.

## Implementation plan
Numbered steps, each naming the files or modules it touches. Concrete enough to
follow, not so prescriptive that it forbids a better local solution.

## Acceptance criteria
- [ ] Checkable statements, one per line. Behaviour, not implementation.

## Tests
Which tests to add or change, where they go, and the exact command that must be
green.

## Decisions
The defaults you settled here, with a one-line reason each. This is what stops a
later session from re-litigating them.

_Planned against `<base>` at `<commit>`._
```

The last line is printed for you, and has to be **exactly** what it prints:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/issue_base.py" stamp
```

It records the commit this plan was read against. When the issue is finally
implemented, days and several merged pull requests later,
`/issue-pilot:run` reads it back and works out what has landed on the base
branch since — which is how a plan that names a file that has since moved, or
a behaviour another change already altered, gets caught while there is still a
person to ask. With `--update`, replace the stamp the issue already carries:
the plan has just been re-read against today's code.

**Dependencies, deliberately.** issue-pilot decides whether a later issue starts
from a clean conversation by looking for `#N` mentions between the issues of a
run. So mention a sibling issue when the work genuinely continues from it — that
is how they get to share context — and do *not* mention one merely as background
reading, because that will force them into the same conversation and spend
context on it. Say which it is in the text: "builds on #12" versus "see #12 for
history".

## 5. Create it

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/issues_tracker.py" create \
    --title '<imperative, specific, under ~70 chars>' --body-file <file>
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/issues_tracker.py" commit --push \
    -m 'Add issue <n>: <title>'
```

`create` prints two lines: the issue's number, and where it is (a URL on
GitHub, a file path for a local tracker). `commit --push` is always run and
usually does nothing: when the issues are markdown files versioned in the
repository it commits the new file on the base branch and pushes it, because
everything else starts from a clean base branch that matches the remote. If it
exits non-zero, report its message and stop.

Add `--label <l>` to `create` for each label that
`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/pilot_config.py" get issue_labels`
prints (comma-separated), if it prints any. Write the body to a temporary file
rather than passing it inline: bodies with backticks and newlines do not
survive shell quoting.

**`--update` on an existing issue.** The tracker has no "edit the body"
operation, so this is the one place that branches on `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/issues_tracker.py" kind`:

- `github`: `gh issue edit <n> --body-file <file>`.
- `local`: edit the issue's markdown file directly — it is the one in the
  directory `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/pilot_config.py" get issues_dir`
  prints, named `<NNNN>-<slug>.md` — keeping its header and its comments, and
  then run the same `commit --push`, with the message
  `Update issue <n>: <title>`.

If the work was split, create the issues in dependency order and cross-reference
them as described above.

## 6. Report

Print what `create` printed for each issue (the URL or the path) and the exact command to implement them:

```
/issue-pilot:run <n> [<n> ...]
```

Also say, in one line each, which questions you decided yourself and what the
defaults were — the user should be able to catch a wrong default here, before a
run spends an hour on it.

Do not implement anything. Leave the repository where step 1 put it, on the
base branch.
