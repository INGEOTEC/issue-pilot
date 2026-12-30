---
name: issue-pilot-status
description: "Show the state of the issue-pilot run in this repository. An issue-pilot command: use it only when the user invokes $issue-pilot-status by name."
---

**This command runs in Codex CLI.** Read what follows as part of the instructions below, and where it differs from them, it wins:

- **First of all, find the toolkit** (this is the only thing that comes before the check at the top, where there is one). `<ISSUE_PILOT_ROOT>` is the directory of the issue-pilot plugin: the absolute path of this `SKILL.md` with its last four components removed (`SKILL.md`, `issue-pilot-<name>`, `skills` and `codex`). Work it out once, check it with `test -f "<ISSUE_PILOT_ROOT>/scripts/pilot_config.py"`, and write the real path wherever the instructions say `<ISSUE_PILOT_ROOT>`.
- Here the issue-pilot commands are typed `$issue-pilot-<name>`. Wherever the instructions below, or the output of a script, name an issue-pilot command in the slash-and-colon spelling (`/issue-pilot` immediately followed by a colon and the name), tell the user `$issue-pilot-<name>` instead.
- `<the request>` stands for everything the user wrote after the name of this skill, in the message that invoked it. It is empty when they wrote nothing after the name.
- The instructions call the tool that asks the user a question `AskUserQuestion`. There is none you can rely on here: ask in one plain-text message, with every question numbered, and wait for the reply.
- No hook can be relied on in Codex, so nothing pauses this session on a usage limit and no prompt is checked before it reaches you. The checks a hook would make are made by the instruction at the top, where there is one.

Report the state of the issue-pilot run in this repository.

Run this one command and show its output; it decides by itself how much to
gather, so run nothing else:

```bash
python3 "<ISSUE_PILOT_ROOT>/scripts/issues_state.py" report
```

If it says no run is in progress, say exactly that and stop — that is not an
error, it just means nothing has been started here.

Then follow the rule for its first line.

**`report     : quick`** — the run is going. Relay the lines as they are, with no
summary, and stop. If the `guard` line says `paused` or `halted`, say plainly
that this is why the run is not moving (a halt stays until the
user clears it and resumes the run; a pause ends by itself).

**`report     : full`** — the run is not going. Write a brief summary of what the
output shows: the running issue-pilot version and where it runs from, what is
done and what is pending (naming any `fix-<k>` items alongside the issues, the
way the table does), the driver, the model and effort level the run's sessions
are using (when the state has them), and whether the usage windows allow a run
now. If the run stopped on a blocked item, say **why**, from the log tails in the
output: the actual error, not just "it failed".

What the next step is:

- Something `blocked`: `issues_run.sh --resume --detach`.
- Every issue `done` but no `pull_request` recorded yet: `$issue-pilot-pr`
  to close the run, or `$issue-pilot-fix <finding>` first if a review of the
  branch turned up something to correct — it goes onto the same branch and
  the same pull request, so there is no need to decide between them; a fix
  can be added and applied as many times as review turns up findings.
- A run with no issues (every item is a `fix-<k>`: it was started by an empty
  `$issue-pilot-fix` attending notes, with no open run) is a standalone fix run. When every item
  is `done` and nothing is landed, the next step is the same: `$issue-pilot-pr`,
  or another `$issue-pilot-fix <finding>` to add to the same branch. There are no
  issues, so say nothing about closing any.
- `pull_request` is recorded: point at it and, if it is not merged into the
  default branch, at `$issue-pilot-close` once it is. The record may be a
  landing other than a pull request (merge, push, branch): relay the `landed`
  line, and `$issue-pilot-close` when it says the issues stay open.

Do not implement anything, do not modify the run state, and do not wait for a
running driver to finish — report where it is and stop.
