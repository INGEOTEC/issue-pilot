---
name: issue-pilot-init
description: "Configure issue-pilot for this repository (GitHub or not), creating .issue-pilot.json. An issue-pilot command: use it only when the user invokes $issue-pilot-init by name."
---

**This command runs in Codex CLI.** Read what follows as part of the instructions below, and where it differs from them, it wins:

- **First of all, find the toolkit** (this is the only thing that comes before the check at the top, where there is one). `<ISSUE_PILOT_ROOT>` is the directory of the issue-pilot plugin: the absolute path of this `SKILL.md` with its last four components removed (`SKILL.md`, `issue-pilot-<name>`, `skills` and `codex`). Work it out once, check it with `test -f "<ISSUE_PILOT_ROOT>/scripts/pilot_config.py"`, and write the real path wherever the instructions say `<ISSUE_PILOT_ROOT>`.
- Here the issue-pilot commands are typed `$issue-pilot-<name>`. Wherever the instructions below, or the output of a script, name an issue-pilot command in the slash-and-colon spelling (`/issue-pilot` immediately followed by a colon and the name), tell the user `$issue-pilot-<name>` instead.
- `<the request>` stands for everything the user wrote after the name of this skill, in the message that invoked it. It is empty when they wrote nothing after the name.
- The instructions call the tool that asks the user a question `AskUserQuestion`. There is none you can rely on here: ask in one plain-text message, with every question numbered, and wait for the reply.
- No hook can be relied on in Codex, so nothing pauses this session on a usage limit and no prompt is checked before it reaches you. The checks a hook would make are made by the instruction at the top, where there is one.

Set up issue-pilot for this repository.

Nothing else in issue-pilot runs without `.issue-pilot.json`, and that is
deliberate: an unattended run has nobody to ask what "green" means and no way to
tell you it guessed wrong. Decided once here, in writing, it costs a minute;
discovered to be wrong three issues into a run, it costs the run.

If `<the request>` is `--show`, print the current configuration
(`python3 "<ISSUE_PILOT_ROOT>/scripts/pilot_config.py" show`) and stop.

## 1. Put the repository on the base branch

```bash
bash "<ISSUE_PILOT_ROOT>/scripts/base_sync.sh"
```

Do this before anything is asked or written. The configuration is going to be
landed from the base branch at the tip origin has for it, and a dirty tree or a
stale base is much better found now than after the questions. If it refuses,
show the user what it says and stop: it names the way out.

This also holds when the repository already has an `.issue-pilot.json`: init
then starts from it (step 2), changes only what the user answers differently, and
step 6 lands the update the way the project lands things.

## 2. See what the repository suggests

```bash
python3 "<ISSUE_PILOT_ROOT>/scripts/pilot_config.py" detect
```

That inspects the project — Makefile targets, `package.json` scripts, Python
packaging, `Cargo.toml`, `go.mod`, notes already left in any tracked file (or a
LaTeX macro defined for them) — and asks GitHub for the default branch when the repository is on GitHub. It is a proposal, not an
answer. It proposes, per setting, the value the existing `.issue-pilot.json`
already has, else what it detected, else the default; its `"detected"` entry holds
what detection alone gives where that differs from the proposal. Its `"notes"`
entry (`suggested`, `found`, `source`) is not a setting: it is what the notes
question below is built from. Then:

```bash
python3 "<ISSUE_PILOT_ROOT>/scripts/pilot_config.py" current
```

prints the settings the repository's `.issue-pilot.json` itself contains, as JSON
(`{}` when there is no file). When it prints anything the repository is already
configured: each question of step 4 offers the **current** value first, marked as
current, and the detected one (from `"detected"`) as the alternative. A setting
the user set by hand is not to be replaced by a detected one just because
detection runs again. If it fails because the file is not valid JSON, show its
message and stop: `write` would refuse the file too. Then:

```bash
python3 "<ISSUE_PILOT_ROOT>/scripts/pilot_config.py" hosting
```

prints `{"origin": ..., "github": ...}`, judged from the URL of `origin`, offline.
`github: true` is the flow issue-pilot always had: issues on GitHub, runs that
end in a pull request. Anything else — a remote that is not GitHub (Overleaf's
git, a self-hosted server) or no remote at all — is a project with a git of its
own: `detect` then proposes `tracker: local` and `landing: merge`, and the
questions of step 4 are about that. Then:

```bash
python3 "<ISSUE_PILOT_ROOT>/scripts/pilot_config.py" engines
```

prints, as JSON, what a shell can learn about the four engines, whichever CLI
init runs in: for each one `installed` (whether `claude`, `copilot` or `codex` is
on `PATH`; for opencode, whether `opencode` is on `PATH` or at
`~/.opencode/bin/opencode`). For Copilot CLI it also prints `models` (the ids
Copilot accepts, from `copilot help config`, `[]` when they cannot be read), and
`configured_model` / `configured_effort` (what the user set in Copilot CLI
itself, `null` when nothing is set); for opencode, `models` (the `provider/model`
ids `opencode models` lists, `[]` when they cannot be read); for Codex CLI,
`models` (the ids `codex app-server` lists, `[]` when they cannot be read) and
`default_model` (the one it marks as its default, `null` when none is). It starts
no Copilot session, starts no opencode session and starts no Codex session, and it
spends nothing. Copilot does not
reveal its own default model anywhere, so the model its interface shows when
nothing is set cannot be detected. This decides which engine questions round 3 of
step 4 asks, whichever CLI init runs in.

## 3. Check the proposal against the project

This is the part that matters, and the reason a human is in the loop. Read
`CLAUDE.md`, the CI workflows under `.github/workflows/`, the `Makefile`, and the
test layout, and work out what the project **actually** runs. A repository whose
tests live in `tests/test_*.py` but are written with `unittest` will be offered
`pytest -q`, and that is wrong; the CI workflow usually tells the truth.

Note also whether a full run needs anything the bare command omits — network
tests that are skipped by default, a marker that has to be enabled, a package
path.

## 4. Confirm with the user

The questions go by **topic**, not by host and not in the order the features were
added: where things live, what a run checks and starts from, who does the work.
`AskUserQuestion` takes at most four questions per call (your host's question tool
may be `ask_user` in Copilot CLI or `question` in opencode; Codex CLI has none, so
there the questions of a round go in one plain-text message, numbered, and you wait
for the reply; the limit is stated for `AskUserQuestion`), so this is **three
rounds**, each a single call, and
nothing else is asked apart from the follow-ups named below. Do not tell the user
"call 1" or "call 2": introduce each round with one plain sentence that says what
it is about (for example "Now, what a run has to pass and where it starts from.").

**The summary, before round 1.** One short message, at most about ten lines: what
was detected and is proposed — the test command, the base branch, the tracker and
the landing, which engines were found, the notes marker. It is what the questions
then confirm, so the user reads the whole picture once instead of discovering it
question by question.

### Round 1 — where things live

Offer the detected value first, marked as recommended (on an already configured
repository, the current value first, marked as current, as step 2 says).

1. **Issues** (`tracker`): GitHub issues, or markdown files in a directory of
   this project. Recommended: what `detect` proposed.
2. **Finishing a run** (`landing`). On GitHub, `pull_request` is recommended.
   Otherwise recommend `merge`, described in plain words: the run branch is
   brought up to date with the base, tested, and becomes the base — pushed to
   the remote as the base branch when there is one. Say that this is what a
   single-branch remote such as Overleaf's git needs. Offer `push` (the branch
   goes to your server and you merge it there) and `branch` (nothing leaves this
   machine) as the others. Do not offer `pull_request` when `hosting.github` is
   false, nor `push` when `hosting.origin` is false.
3. **`.issue-pilot.json`**: versioned in the project's git, or kept out of it
   (`.git/info/exclude`: only this clone knows). Recommended: **kept out**, on
   every hosting, GitHub included. Say why, in a sentence or two: the file holds
   the models and effort each engine runs on, and those are personal — each
   person uses the models of the subscription they pay for — so versioning it
   makes everyone's runs use the models chosen here, while kept out, each person
   runs init in their own clone and chooses their own. Say what each costs:
   versioned is shared and travels with the repository, but it is a commit on
   the base branch that everybody sees, and it imposes the models on everyone;
   kept out leaves no trace, but has to be recreated in every clone. Say that
   versioning still makes sense when one team shares the same models on purpose.
   On an already configured repository, offer the current state first, marked as
   current (`pilot_config.py tracking .issue-pilot.json` says whether the file
   is `versioned` or `ignored` now): someone who versioned the file is not pushed
   to un-version it. The recommendation applies only where there is no current
   answer.
4. **The issues directory** — only when the answer to 1 is local files; if 1 is
   answered "GitHub", skip this question. Versioned or kept out, with the same
   two costs, plus this one: versioned issues are committed to the base branch
   by `$issue-pilot-plan` every time one is written. Recommended: **versioned**,
   on every hosting, because issues are shared work, not personal preferences,
   and versioned issues travel with the repository. Say the cost too: in an
   Overleaf project versioned issues show in everybody's file tree. The
   directory is `issues` unless the user names another one (the "Other" answer).

   Because question 4 depends on question 1 and all four go in one call: always
   include it when `detect` proposed `local`; when `detect` proposed `github`
   leave it out, and ask it in a follow-up call only if the user chose local
   files anyway.

### Round 2 — what a run checks and starts from

The questions about how runs behave, offering what you worked out in step 3 as
the first option and the detected value as an alternative:

- **`test_command`** — what has to be green before an autonomous session may
  commit. The one setting with no sensible fallback. A project with no tests can
  use a command that exits 0, but say so out loud.
- **`base_branch`** — which branch runs start from, and pull requests or the
  landing target, when the repository's default is not it. Without GitHub there
  is no default to fall back on, so this one is always written down.
- **Notes left in the files** — **always asked**, whatever the language of the
  project: a note is a marker (a literal string) followed by the request, written
  wherever the file's own syntax allows text — in a LaTeX, Quarto or Markdown
  document, or inside a comment of a program (`# \COMMENT{use a log scale}`). With
  a marker set, an empty `$issue-pilot-fix` attends the notes in the files instead
  of being refused. The options are built from what `detect` printed, not from
  your judgement of the repository (that is code, with tests):
  - the file already has a `notes_marker`: that marker, marked as current,
    recommended; "No" removes it (`null` in the values file);
  - else `notes.found` is not `null`: that marker, recommended, saying where it
    comes from (`notes.source`: `definition` — the project defines a LaTeX macro
    for notes — or `use` — notes are already written in the tracked files); "No"
    is the other option;
  - else (nothing found): "No" first and recommended, and `notes.suggested` (the
    conventional `\COMMENT{`) as the other option.

  "Other" is a different literal marker, taken as typed, not as a regular
  expression. Say that the opening brace is part of the marker because it keeps a
  LaTeX definition (`\newcommand{\COMMENT}`) from counting as a note.
- Only when the configuration is to be versioned **and** the landing is
  `pull_request`: **merge the configuration pull request right away?** Step 6
  opens a pull request for the configuration, and merging it is the moment the
  configuration becomes binding for everyone's runs, so a person confirms it —
  but they should not have to leave the session to do it. Offer "Yes, merge it
  now" and "No, I will review it first".

That is four questions at most, so the round fits one call.

### Round 3 — who does the work

Start with one sentence: each engine has its own model settings, and a run uses
those of the engine that drives it — `model` / `effort` for Claude Code,
`copilot_model` / `copilot_effort` for GitHub Copilot CLI, `opencode_model` /
`opencode_effort` for opencode, `codex_model` / `codex_effort` for Codex CLI. They
are what the autonomous sessions run on, regardless of what you are running on
now.

Then, **before the call**, **print the whole list** of models once, compactly:
one line per installed engine whose list is not empty, such as
`Copilot CLI: id1, id2, …`, `opencode: provider/model, …` and `Codex CLI: id1, id2, …`. The question tool
shows few options, so say that any id of those lists can be typed ("Other").

Then one call, with **one question per engine that is installed**, in the order
Claude, Copilot CLI, opencode, Codex CLI (four at most), each titled after its
engine and each with the **same shape**: every option names the model and the
effort together (for example "sonnet · high"). All four engines go in the same
question round: four questions is the limit of one call of the question tool, so
none of them may take a second one. When no engine is installed — it cannot
happen in the CLI init runs in, but `claude` may be missing when init runs in
Copilot CLI, in opencode or in Codex CLI — the round is skipped. When an engine's question is
not asked, nothing is asked about it and neither of its keys is written: step 7
says so.

- **Claude Code** (`model` and `effort`) — asked only if `engines` (step 2)
  printed `claude.installed: true`, like the other two. The options, in this
  order, skipping repeats:
  1. the `model` / `effort` already in `.issue-pilot.json`, marked as current;
  2. `sonnet` · `high`, described as the default, and recommended unless the work
     is unusually hard;
  3. `opus` · `high`;
  4. "Other": a model typed, and optionally an effort.

  When the question is not asked (`claude` was not found), `model` and `effort`
  are **not** put in the values file: `write` keeps the current ones, or writes
  the defaults `sonnet` / `high` on a new file.
- **GitHub Copilot CLI** (`copilot_model` and `copilot_effort`) — **asked only if
  `copilot.installed` is `true` and `copilot.models` is not empty** (step 2),
  whichever CLI init runs in: which Copilot model and effort the autonomous
  sessions use when the engine is Copilot. The user picks a concrete id; there is
  no "use Copilot's default" answer, so the file always names the model a run
  uses. The options, in this order, skipping repeats:
  1. the `copilot_model` already in `.issue-pilot.json`, marked as current;
  2. `configured_model`, when it is not `null`, described as "the model your
     Copilot CLI is set to";
  3. `claude-sonnet-5.5`, described as what issue-pilot uses when the file says
     nothing;
  4. "Other": any id of the list, typed.

  The first of those that exists is the recommended one. Say that Copilot does not
  reveal its own default model, so the one its interface shows cannot be
  detected: the user names it if that is the one they want. The effort goes in the
  same option as the model: the current `copilot_effort`, else `configured_effort`
  when not `null`, else `high`; `off` sends none and is for a model with no effort
  setting. Before writing, check the chosen id:

  ```bash
  python3 "<ISSUE_PILOT_ROOT>/scripts/pilot_config.py" copilot-models --check <id>
  ```

  On exit 2 show its message and ask again.
- **opencode** (`opencode_model` and `opencode_effort`) — **asked only if
  `opencode.installed` is `true`** (step 2), whichever CLI init runs in: which
  opencode model and effort the autonomous sessions use when the engine is
  opencode. opencode has no id that works for everyone (it depends on the
  providers the user connected), so the first option is **"opencode's own
  default"**, recommended, which writes nothing: an unset `opencode_model`
  already means exactly that. Like the other two engines, every option names the
  model and the effort together (`<model> · <effort>`). The options, in this
  order, skipping repeats:
  1. the `opencode_model` already in `.issue-pilot.json`, marked as current, with
     the current `opencode_effort`, or "no effort" when none is set;
  2. "opencode's own default", with no effort (write nothing; on an already
     configured repository this removes `opencode_model` and `opencode_effort`,
     `null` in the values file). Say so in the option: an effort without a model
     is ignored, so there is none to show;
  3. the first ids of `models`, when it is not empty, one option each, with the
     current `opencode_effort` if one is set, else `high`;
  4. "Other": a `provider/model` from `opencode models`, typed, optionally
     followed by an effort; `none`, or nothing, means no effort.

  The effort is a variant such as `high` or `max` that the model's provider
  defines, appended to the model as `#<variant>`. opencode cannot list the
  variants each provider defines, so the effort of a listed id is a proposal
  that init cannot check: say so in the question. There is no separate effort
  question: round 3 asks nothing more about opencode. When the chosen
  answer has no effort, `opencode_effort` is not written on a new file, and is
  `null` when the file had one. Before writing a typed id, check it:

  ```bash
  python3 "<ISSUE_PILOT_ROOT>/scripts/pilot_config.py" opencode-models --check <id>
  ```

  On exit 2 show its message and ask again. Write `opencode_model` and
  `opencode_effort` **only when something other than the default was chosen**.
- **Codex CLI** (`codex_model` and `codex_effort`) — **asked only if
  `codex.installed` is `true`** (step 2), whichever CLI init runs in: which Codex
  model and effort the autonomous sessions use when the engine is Codex. What
  the account may use depends on the plan, so the first option is **"Codex's own
  default"**, recommended, which writes neither key: an unset `codex_model`
  already means exactly that (`codex.default_model`, when it is not `null`, is
  the id Codex would use: say it in the option). Like the other engines, every
  option names the model and the effort together (`<model> · <effort>`), the
  effort being one of `low`, `medium`, `high`, `xhigh` or `max`. The options, in
  this order, skipping repeats:
  1. the `codex_model` already in `.issue-pilot.json`, marked as current, with
     the current `codex_effort`, or "no effort" when none is set;
  2. "Codex's own default", with no effort (write nothing; on an already
     configured repository this removes `codex_model` and `codex_effort`, `null`
     in the values file). An effort without a model is ignored, so there is none
     to show;
  3. the first ids of `codex.models`, when it is not empty, one option each, with
     the current `codex_effort` if one is set, else `high`;
  4. "Other": an id of `codex.models`, typed, optionally followed by an effort;
     `none`, or nothing, means no effort.

  Not every model accepts every effort, and Codex does not list which: the effort
  of a listed id is a proposal that init cannot check, so say so in the question.
  There is no separate effort question. When the chosen answer has no effort,
  `codex_effort` is not written on a new file, and is `null` when the file had
  one. Before writing a typed id, check it:

  ```bash
  python3 "<ISSUE_PILOT_ROOT>/scripts/pilot_config.py" codex-models --check <id>
  ```

  On exit 2 show its message and ask again. Write `codex_model` and `codex_effort`
  **only when something other than the default was chosen**.

Do not ask about `branch_prefix`, `max_attempts`, `pr_draft`, `watch` or
`issue_labels` unless the user brings them up: the defaults are fine and each
question spends attention that step 3 needed. They are nevertheless **kept**: `write`
(step 5) leaves every setting the file has and the user did not change exactly as
it was.

## 5. Write it

If the user chose a `base_branch` other than the one step 1 put the repository
on, move there first, while the tree is still clean — the file has to be written
on the base it configures:

```bash
ISSUE_PILOT_BASE_BRANCH=<chosen> bash "<ISSUE_PILOT_ROOT>/scripts/base_sync.sh"
```

When the configuration is to be kept out of git, first run:

```bash
python3 "<ISSUE_PILOT_ROOT>/scripts/pilot_config.py" exclude .issue-pilot.json
```

**before** writing the file. If it refuses because the file is already
versioned, show its message and stop: it says how a versioned file becomes an
ignored one.

Write the answers, as a JSON object of just the settings the user answered (or
changed), to a new file outside the repository (under the directory
`python3 "<ISSUE_PILOT_ROOT>/scripts/pilot_config.py" path` prints, so it is not left
behind as an untracked file), and have the script write `.issue-pilot.json`:

```bash
python3 "<ISSUE_PILOT_ROOT>/scripts/pilot_config.py" write --values-file <file>
```

The values file is JSON rather than command-line arguments because a value such
as `\COMMENT{` does not survive shell quoting. A value of `null` removes that
setting (answering "No" to the notes question when the file has a marker). The
script, not you, merges the answers over the existing file, always writes
`model`, `effort`, `tracker` and `landing` (and `issues_dir` with a local tracker)
even when they are the defaults — the file should say what the runs use, not leave
it to the plugin's defaults, which can change between versions —, validates the
result as `check` does before touching anything, and writes it atomically. The
`model` and `effort` answers go in the same values file only when the Claude
question was asked, and so do the Copilot ones (`copilot_model`, `copilot_effort`)
only when they were asked, the opencode ones (`opencode_model`,
`opencode_effort`) only for a non-default answer, and the Codex ones
(`codex_model`, `codex_effort`) likewise; `engine` and
`copilot_max_credits` are never asked about nor written here. Do not
write `.issue-pilot.json` with the Write tool, nor copy settings across by hand: a
file rewritten by a session keeps only what that session remembered, and a
setting init does not ask about (`notes_marker`, `branch_prefix`, `watch`, ...)
would silently be lost. If `write` refuses (exit 2), it printed why and left the
file as it was: show that, fix the answers and run it again. Keep its output for
step 7.

When the tracker is local, make the directory with `mkdir -p <issues_dir>`, and
when the issues are to be kept out of git run
`python3 "<ISSUE_PILOT_ROOT>/scripts/pilot_config.py" exclude <issues_dir>/`.

Then prove it is valid:

```bash
python3 "<ISSUE_PILOT_ROOT>/scripts/pilot_config.py" check
```

If that reports a problem, fix it and check again. Do not report success on an
unchecked file. (`write` has already validated the result with the same rules;
this proves what is on disk.)

## 6. Land it

Everything else in issue-pilot starts from the base branch as it is on origin
(or, with no remote, the local base), so a configuration that only exists on this
machine — committed or not — is exactly what the next command refuses ("local
main is 1 commit(s) ahead of origin/main"). Exactly one of:

- **The configuration is kept out of git:** there is nothing to land. Say so.
- **Versioned, and the landing is `pull_request`:** a pull request is the one
  path that also works when the base branch is protected, so that is how it
  gets there:

  ```bash
  bash "<ISSUE_PILOT_ROOT>/scripts/config_land.sh"            # open the pull request
  bash "<ISSUE_PILOT_ROOT>/scripts/config_land.sh" --merge    # ... and merge it now
  ```

  Use `--merge` only if the user said yes to merging. The script puts
  `.issue-pilot.json` alone on a branch `configure-issue-pilot`, pushes it, opens
  the pull request against the base branch and leaves the repository on the base
  branch; its only stdout line is the pull request URL. With `--merge` it also
  squash-merges, deletes the branch and brings the local base up to the merge. If
  GitHub refuses the merge (approvals required, checks failing) the script still
  exits 0, with the pull request open — that is the second case of the report.
- **Versioned, and any other landing:** there is no review step to route a
  configuration through, so it is committed straight to the base branch, and
  pushed when there is a remote:

  ```bash
  bash "<ISSUE_PILOT_ROOT>/scripts/config_land.sh" --direct
  ```

  Its only stdout line is `committed <sha> on <base>` (and pushed to origin). If
  the remote refuses the push it undoes the commit, leaves the file as an
  uncommitted change and exits 1; tell the user, and offer to keep the
  configuration out of git instead (`pilot_config.py exclude .issue-pilot.json`).

If the script refuses (exit 2) it names the cause and the way out; show that to
the user and stop. A leftover `configure-issue-pilot` branch is refused rather
than reused: it may be an earlier attempt that someone is still looking at.

## 7. Report

Show the final configuration, and say what you inferred versus what the user
chose. Say what changed from `write`'s output (`added`, `changed`, `removed`, or
`unchanged`), not from memory. Then, asking `python3 "<ISSUE_PILOT_ROOT>/scripts/pilot_config.py" tracking <path>`
for each — do not repeat the answer from memory — whether `.issue-pilot.json`
and, with a local tracker, the issues directory are `versioned` or `ignored`.
Report the engines together, as one short list with one line per engine
(Claude Code, GitHub Copilot CLI, opencode, Codex CLI), each saying one of: the model and
effort written; kept as they were, or the defaults; not asked because the engine
was not found. For Claude Code: when `claude` was found, the `model` and `effort`
written (or kept); when it was not, that the Claude settings were not asked about
because `claude` was not found, and that a Claude run would use the current
`model` / `effort`, or `sonnet` / `high`. For Copilot CLI: name `copilot_model`
and `copilot_effort` too when `write`'s output says they were written; when the
question was not asked, say in one line that the Copilot settings were not asked
about because Copilot CLI was not found (or its list of models could not be read),
that a Copilot run would then use `claude-sonnet-5.5` / `high`, and that running
`$issue-pilot-init` again on a machine with Copilot CLI adds them. For opencode:
name `opencode_model` and `opencode_effort` when `write`'s output says they were
written, and the model and the effort that a run will use (for example
`claude-agent/sonnet#high`), or "no effort"; when opencode is installed and the default was kept, say that an opencode
run uses opencode's own model, and when opencode was not found, that the opencode
settings were not asked about and that running `$issue-pilot-init` again on a
machine with opencode adds them. For Codex CLI: name `codex_model` and
`codex_effort` when `write`'s output says they were written, and the model and the
effort that a run will use, or "no effort"; when Codex is installed and the default
was kept, say that a Codex run uses Codex's own model, and when `codex` was not
found, that the Codex settings were not asked about and that running
`$issue-pilot-init` again on a machine with Codex adds them.
Say which landing was chosen and what `$issue-pilot-pr` will therefore do
(open a pull request; merge into the base and push it; push the branch; leave
the branch), and then which case happened:

- **Landed, and on the base branch** (merged, committed directly, or nothing to
  land because the file is kept out of git). Everything is in place; point at
  the next step:

  ```
  $issue-pilot-plan <what you want built>
  ```

- **Pull request open** (the GitHub flow). Give its URL, and say plainly that
  `$issue-pilot-plan` and `$issue-pilot-run` refuse until it is merged and the
  base branch pulled (`base_sync.sh` does the pull). Once it is merged, the next
  step is the same.
