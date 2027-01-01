# Changelog

All notable changes to issue-pilot are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project
follows [semantic versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.16.3] - 2027-01-01

### Added

- Codex CLI launches a local observer for detached runs, resumes and fixes.
  It checks the driver once a minute without model calls or network requests,
  and requests one desktop alert when the driver stops. Use
  `$issue-pilot-status` for the full report.

## [0.16.2] - 2026-12-31

### Fixed

- Detached runs launched from Codex now survive caller cleanup on supported
  POSIX systems without the `setsid` command. The driver starts in a separate
  session, including when resuming a run or applying a review fix.

## [0.16.1] - 2026-12-30

### Removed

- **`.claude-plugin/marketplace.json`, the old `ingeotec` catalog this repository kept
  since 0.13.0 for Claude Code and Copilot CLI, is gone.** The catalog is
  `INGEOTEC/plugins` for every host that uses one, and this repository holds the
  plugin and no catalog at all. A marketplace added from `INGEOTEC/issue-pilot` no
  longer offers the plugin and no longer updates. Whoever added it switches:

  ```
  /plugin marketplace remove ingeotec
  /plugin marketplace add INGEOTEC/plugins
  /plugin install issue-pilot@ingeotec
  ```

  in Claude Code, and in a terminal for Copilot CLI:

  ```bash
  copilot plugin uninstall issue-pilot@ingeotec
  copilot plugin marketplace remove ingeotec
  copilot plugin marketplace add INGEOTEC/plugins
  copilot plugin install issue-pilot@ingeotec
  ```

- **The "Moving from the old catalog" section** of the README and the install page of
  the site. The documentation says where the plugin is installed from (the `ingeotec`
  catalog in `INGEOTEC/plugins`) and no longer talks about the old catalog; the
  migration commands above, and the Codex ones under Changed, are the only place that
  note is kept. A test keeps the section out.

### Changed

- **The Codex plugin is installed from the `ingeotec` catalog in `INGEOTEC/plugins`,
  like Claude Code's and Copilot CLI's:** `codex plugin marketplace add INGEOTEC/plugins`
  and `codex plugin add issue-pilot@ingeotec`. The catalog 0.16.0 put in this
  repository (`.agents/plugins/marketplace.json`) is removed: INGEOTEC has one catalog,
  for every host that uses one, and two catalogs with the same name cannot be added at
  once. The plugin itself (`.codex-plugin/plugin.json`, `codex/skills/`,
  `codex/hooks.json`) is unchanged.
- **Migration, for whoever added `INGEOTEC/issue-pilot` as a Codex marketplace with
  0.16.0:**

  ```bash
  codex plugin remove issue-pilot@ingeotec
  codex plugin marketplace remove ingeotec
  codex plugin marketplace add INGEOTEC/plugins
  codex plugin add issue-pilot@ingeotec
  ```

- The plain-files route, `./install.sh --codex` (and `--codex --uninstall`), is
  unchanged, and is how a checkout is tried in Codex: it needs no catalog.
- A test fails if a catalog (a `marketplace.json`, of any host) is added back to this repository.

## [0.16.0] - 2026-12-30

### Added

- **Codex CLI as the fourth engine of unattended runs** (`scripts/engines/codex.sh`).
  `engine: codex`, `--engine codex` and `ISSUE_PILOT_ENGINE=codex` run each session
  as `codex exec`, with `codex_model` and `codex_effort` (`ISSUE_PILOT_CODEX_MODEL`,
  `ISSUE_PILOT_CODEX_EFFORT`; unset, Codex's own default applies, and `model` and
  `effort` are never read there). A run started from a Codex session selects the
  engine by itself. An unattended Codex session is sandboxed (`workspace-write`,
  network on, the run's state directory and the git directory writable, approvals
  never asked) and never uses a `--dangerously-…` flag. The thread id Codex reports
  is what a retry or a dependent issue resumes, a model or effort Codex refuses stops
  the run with a message naming the setting, and the raw events are kept next to each
  log as `issue-<n>-attempt-<k>.codex.jsonl`. `pilot_config.py codex-models` lists the
  models (asked of `codex app-server`, which spends no usage).
- **Codex usage limits.** The plan's five-hour and weekly windows are read through
  `codex app-server` (source `codex_rate_limits`, windows `5h` and `7d`; an API-key
  login has none), with the guard's thresholds and variables, a halt file of its own
  (`usage-guard-codex.halt`) and no credential file touched. No hook runs inside an
  unattended Codex session, so the driver measures between sessions: it waits out a
  short window, halts at a long one, and a session that ends on Codex's usage-limit
  message is not an attempt and is repeated after the reset (or the run halts).
  `ISSUE_PILOT_RATE_LIMIT_BUFFER` (60) and `ISSUE_PILOT_CODEX_TIMEOUT` (10) are new.
- **The Codex plugin** (`.codex-plugin/plugin.json`, the marketplace `ingeotec` of this
  repository, `codex/hooks.json`): `codex plugin marketplace add INGEOTEC/issue-pilot`
  and `codex plugin add issue-pilot@ingeotec`. The nine commands are skills generated
  from `commands/*.md` (`scripts/codex_commands.py`, committed in `codex/skills/`),
  typed `$issue-pilot-<name>` followed by the request. The plugin's hooks (the early
  refusal of an empty plan or fix, the usage guard before tool calls) run only once
  the user trusts them in Codex, so nothing depends on them: the `plan` and `fix`
  skills check the request themselves.
- `./install.sh --codex` (and `--codex --uninstall`): the plain-files route, with the
  skills in `${CODEX_HOME:-~/.codex}/skills` and no hooks. `--hook` and `--codex` do
  not go together.
- `/issue-pilot:init` asks which Codex model and effort the unattended sessions use
  when `codex` is installed; `/issue-pilot:usage` and `/issue-pilot:bug` know Codex.
- The README and the website describe four hosts and engines, with the install,
  update and uninstall lines of both Codex routes and a section on the usage guard on
  Codex CLI.

### Changed

- `/issue-pilot:init` now also asks about Codex on a machine that has `codex`
  installed (nothing is written for "Codex's own default"), and `pilot_config.py
  engines` reports four engines.
- `usage-guard.sh --clear` also forgets a Codex halt, and a Codex halt never stops a
  Claude, Copilot or opencode run.
- A script started from a shell that has both `CODEX_THREAD_ID` and another CLI's
  marker (one CLI inside another's shell) is "ambiguous" and means Claude, with the
  usual note, as for the other CLIs. Nothing changes for the Claude, Copilot and
  opencode hosts and engines otherwise.
- `./install.sh --uninstall` and `--opencode --uninstall` keep the toolkit while Codex
  skills still use it.
- `pilot_host.py shell` knows a fourth marker, `CODEX_THREAD_ID`: a shell with only
  that one is `codex` (it was `none`), which makes a driver or `usage-guard.sh
  --check` started from a Codex session take the Codex engine and reading. `pilot_host.py
  hook` is not changed: a Codex hook carries no `CODEX_*` variable, so the plugin's
  hooks say the host on their own command line.
- `issues_state.py session --clear` forgets the stored conversation id (the Codex
  engine uses it when it could not learn the thread id), and the driver's
  `--- <engine> exited with status N (session <id>)` line names the id the state
  holds after the session (for Claude, Copilot and opencode the one it always showed).
- `/issue-pilot:usage`'s description now names the Copilot and Codex readings, not only
  Claude's.

## [0.15.0] - 2026-12-23

### Added

- `/issue-pilot:plan --aside` (`--aside --update <n>`) plans while a run is open
  without touching it: the plan is read against the tip of `origin/<base>`, in a
  detached `git worktree` kept inside the git directory, created for the plan and
  removed at its end (`scripts/plan_aside.sh`). The plan is stamped with that
  commit and the issue is created and, for a versioned local tracker, committed on
  the base branch and pushed. The flag is opt-in and also works with no run open;
  the refusal for a plan with a run open now suggests it. Without `--aside`
  nothing changes, and `--force` keeps its meaning.
- `issues_tracker.py commit --push --onto <branch>` publishes a commit made on a
  detached HEAD to that branch (with no remote, fast-forwards the local branch when
  that is safe). Without `--onto` a detached HEAD is still refused.

## [0.14.1] - 2026-12-18

### Changed

- `/issue-pilot:init` recommends keeping `.issue-pilot.json` out of git, on GitHub
  too, because it holds each person's models and effort and versioning it imposes
  them on everyone; it recommends versioning the issues directory, which is shared
  work. Existing projects keep their choice, and the current state is still offered
  first.

## [0.14.0] - 2026-12-17

### Added

- `/issue-pilot:bug` (`/issue-pilot/bug` in opencode) reports an issue-pilot bug to
  INGEOTEC/issue-pilot as a GitHub issue. It redacts personal and project data,
  asks separately before including a log excerpt, shows the exact report, and
  sends nothing without consent; without `gh` it gives a prefilled issues/new URL.
  It works in an unconfigured repository and with or without a description.

## [0.13.2] - 2026-12-16

### Changed

- **In `/issue-pilot:init`, the opencode question shows the effort in every
  option**, like the Claude and Copilot ones. A listed model is proposed with the
  current `opencode_effort`, else `high`; "opencode's own default" carries no
  effort and still writes nothing; "Other" takes a `provider/model` and an
  optional effort (`none` for no effort). No separate effort question remains.
  The default of the `opencode_effort` setting is unchanged (none).

## [0.13.1] - 2026-12-15

### Changed

- **`/issue-pilot:init` asks by topic, in three rounds.** The questions used to
  come in the order the features were added, and in practice in blocks: one for
  Claude, another for Copilot, another for opencode. Now a short summary of what
  was detected comes first, and then three rounds, each one call of the question
  tool: where things live (tracker, landing, whether `.issue-pilot.json` is
  versioned, the issues directory), what a run checks and starts from (test
  command, base branch, notes marker and, when it applies, merging the
  configuration pull request), and who does the work.
- **The engines are asked together.** The last round has one question per engine
  that is installed, all in one call and all with the same shape: model and
  effort in one answer. The model lists are printed once, one line per engine.
- **Claude's model is asked only when `claude` is installed**, like the other
  two engines. When it is not, `model` and `effort` keep their value (or
  `sonnet` / `high` on a new file).

### Added

- `pilot_config.py engines`: one JSON with whether `claude`, `copilot` and
  `opencode` are installed and the models Copilot CLI and opencode offer, so
  init has one detection step for the engines. `copilot-models` and
  `opencode-models` stay, with their `--check`.

## [0.13.0] - 2026-12-14

### Changed

- **Install from the `ingeotec` catalog in INGEOTEC/plugins.** INGEOTEC now has a
  second plugin, [bib-curator](https://github.com/INGEOTEC/bib-curator), so the
  group's catalog (marketplace), until now this repository itself, moved to a
  repository of its own, [INGEOTEC/plugins](https://github.com/INGEOTEC/plugins),
  which lists both plugins. Claude Code installs with `/plugin marketplace add
  INGEOTEC/plugins` and `/plugin install issue-pilot@ingeotec`, and GitHub Copilot
  CLI with `copilot plugin marketplace add INGEOTEC/plugins` and `copilot plugin
  install issue-pilot@ingeotec`. The catalog keeps the name `ingeotec`, so the
  install id `issue-pilot@ingeotec` and existing settings stay valid, and the
  Update and Uninstall commands are unchanged. opencode does not use catalogs:
  `opencode plugin add git+https://github.com/INGEOTEC/issue-pilot` is unchanged.
- **Moving from the old catalog.** Two catalogs with the same name cannot be
  added at once, so a user who added the issue-pilot repository as a marketplace
  switches with three commands in Claude Code (`/plugin marketplace remove
  ingeotec`, `/plugin marketplace add INGEOTEC/plugins`, `/plugin install
  issue-pilot@ingeotec`; removing a catalog uninstalls its plugins, hence the
  reinstall) and four in Copilot CLI (`copilot plugin uninstall
  issue-pilot@ingeotec` first, because Copilot CLI refuses to remove a catalog
  while a plugin from it is installed, then `copilot plugin marketplace remove
  ingeotec`, `copilot plugin marketplace add INGEOTEC/plugins` and `copilot plugin
  install issue-pilot@ingeotec`). The README and the install page have a section
  with both, and the home page links to it.
- **A checkout is tried with `claude --plugin-dir`.** Adding a checkout as a
  marketplace fails once `INGEOTEC/plugins` is added (it is named `ingeotec`
  too), so the developer instructions in the README and `CONTRIBUTING.md` now use
  `claude --plugin-dir /path/to/issue-pilot`, which loads the checkout's commands
  and hooks for one session, with nothing installed; an installed copy is loaded
  alongside it and is disabled while testing. `CONTRIBUTING.md` also says that a
  change of the plugin's `description` must be made in `INGEOTEC/plugins` too.
- **What was verified**, on Claude Code 2.1.346 and GitHub Copilot CLI 1.0.125, in
  throwaway configuration directories: (1) in Claude Code, `marketplace add
  INGEOTEC/plugins` and `install issue-pilot@ingeotec` succeed, and the plugin
  carries the eight commands and the two hooks (PreToolUse, UserPromptSubmit);
  (2) with the old catalog added, adding `INGEOTEC/plugins` fails because the name
  is taken, and `marketplace remove ingeotec` succeeds and uninstalls the plugin,
  after which the add and the install succeed; (3) Copilot CLI installs from the
  new catalog's `github` source, and `copilot plugin list` shows
  `issue-pilot@ingeotec`; (4) `copilot plugin marketplace remove ingeotec` refuses
  while the plugin is installed, and succeeds after `copilot plugin uninstall`;
  (5) `claude --plugin-dir /path/to/issue-pilot` loads the checkout as
  `issue-pilot@inline` with the eight commands and the two hooks, and alongside an
  installed `issue-pilot@ingeotec` both are loaded.
- **The Uninstall section covers either catalog and both hosts.** The README and
  the install page now say that the uninstall commands are the same whether
  issue-pilot was installed from `INGEOTEC/plugins` or from the old catalog in this
  repository (both are named `ingeotec`), that removing the `ingeotec` catalog also
  removes INGEOTEC's other plugins, in Claude Code as in Copilot CLI, and that in
  Copilot CLI the plugin must be uninstalled first, because Copilot CLI refuses to
  remove a catalog while a plugin from it is installed.

### Deprecated

- **The catalog inside this repository.** `.claude-plugin/marketplace.json` is
  kept, with its `issue-pilot` entry, so that existing installs keep working; its
  description now says the catalog moved. It will be removed in a later release.

## [0.12.0] - 2026-12-11

### Added

- **An opencode plugin.** opencode has a plugin system of its own, and issue-pilot
  now ships a plugin for it: `opencode plugin add
  git+https://github.com/INGEOTEC/issue-pilot` installs it, with no clone, and
  `opencode plugin update` / `opencode plugin remove` keep and drop it. The plugin
  (`opencode/index.js`, plain JavaScript with no dependency and no build, and a
  `package.json` at the root, `private`, at the version of `plugin.json`) registers
  the eight commands as `/issue-pilot/<name>` from the same `commands/*.md`, with
  the toolkit taken from the package it was unpacked from, and makes the
  refusals of an empty or untimely `/issue-pilot/plan` and `/issue-pilot/fix`
  before the model sees the command, deciding them with `hooks/require_request.py`
  from the request's real text. The commands are rendered by a new
  `scripts/opencode_commands.py`, which `./install.sh --opencode` (the plain-files
  route, unchanged in what it writes) now calls too, so the two cannot drift; the
  plugin registers nothing while that route's commands directory exists, and the
  installer says so when the opencode configuration names the plugin. This
  reverses 0.11.0's rule against an opencode plugin. CI checks that `package.json`
  and `plugin.json` carry one version and runs the plugin's tests under node.
- **The test suite requires Node.js.** The tests of the opencode plugin run
  `opencode/index.js` under `node`, so Node.js 22 or newer (18 is the lowest the
  code supports) is a development requirement of the repository, written in
  `CONTRIBUTING.md`; without it those tests fail with a message saying so instead
  of being skipped. Nothing changes at run time: the toolkit still needs only
  `git`, `gh`, `python3` and `curl`.
- **The opencode plugin's hooks: no hanging questions, and the usage guard for
  `claude-agent` models.** A permission hook denies opencode's `question` tool in
  the sessions of an unattended run, with a message telling the model that nobody
  will answer and to decide by itself, so a run no longer hangs on a question; a
  session a person is using is never touched, because the plugin, which lives in
  opencode's server and does not share the driver's environment, knows a session
  belongs to a run from a marker file the opencode engine writes
  (`$ISSUE_PILOT_HOME/opencode-sessions/<session id>`, before each non-interactive
  session and never for the interview; removed when the run ends, pruned after 30
  days). The same hook asks `hooks/usage-guard.sh`, asynchronously and with an
  answer of "fine" remembered for 60 seconds, before tool calls of sessions whose
  model is served by `claude-agent` (a `context` hook tells which provider a
  session is on): it waits when the guard waits and refuses the call with the
  guard's message when the guard halts; any other end of the guard lets the call
  through. `setup` returns the function that disposes the hooks. With the
  plain-files install there are no hooks, as before.
- **`pilot_config.py home`** prints the directory run state, logs and the opencode
  session markers live under, which is how the plugin finds the markers.

### Changed

- **The usage guard reads Claude's windows for opencode runs on `claude-agent`
  models.** Since 0.11.0 the guard stood aside for every opencode run; that is still
  so for every other provider (OpenCode Zen/Go, Copilot through opencode, local
  models, none set), but with the explicit signal
  `ISSUE_PILOT_OPENCODE_PROVIDER=claude-agent` and `ISSUE_PILOT_ENGINE=opencode` it
  takes the Claude reading exactly as for a Claude session, in hook mode and in
  `--check`. The opencode engine exports the signal for a run whose
  `opencode_model` starts with `claude-agent/`, so the driver's check between
  issues stops on a recorded halt as for a Claude run, `guard_check` (the usage
  section of the report, `/issue-pilot:status`, `/issue-pilot:usage`) reads the
  windows, and the sessions agree; for any other model nothing changes. The
  behaviour of the guard for Claude Code and Copilot is untouched. The rules the
  opencode sessions are given now say that `question` is refused with the plugin and
  hangs the run without it, the plugin's command preamble says that a usage guard
  runs for `claude-agent` models, and the README, the site and `CONTRIBUTING.md`
  describe what opencode has and does not have now.

### Fixed

- **The opencode engine no longer passes `--standalone`.** Measured on opencode
  v2.5.1 (2026-12-11): with the `claude-agent` provider every `opencode run
  --standalone` failed with `Claude Code is not logged in`, while the same run on
  opencode's shared background service works, and `--session ses_<hex>` creates a
  session and continues it there. So the engine, as released in 0.11.0, could not
  run a session for anyone using that provider. A new setting,
  `opencode_standalone` (boolean, default `false`; `ISSUE_PILOT_OPENCODE_STANDALONE`),
  puts the flag back on every `opencode run` for whoever wants a private server;
  the interview never gets it. `pilot_config.py check` refuses a value that is not
  a boolean. The engine's header, the README and the site say what was measured in
  place of "not verified"; the cross-directory hazard that motivated the flag was
  looked at again and not reproduced.

## [0.11.0] - 2026-12-11

### Added

- **opencode as an engine.** `issues_run.sh --engine opencode` (and `engine:
  opencode` in `.issue-pilot.json`, or `ISSUE_PILOT_ENGINE=opencode`) runs every
  session the driver launches with `opencode run`: the per-issue sessions
  (attempts, retries, `--resume`, `--fix`), the interview and the pull request
  session. The code is `scripts/engines/opencode.sh`, next to the Claude and
  Copilot ones; nothing of those changed. Each session is `opencode run <prompt>
  --auto --standalone --session ses_<id>`, where the id is the run's conversation
  id without its dashes (opencode creates and continues a session with the one
  flag). With no flag for an extra system prompt in opencode, the rules travel in the
  prompt (`scripts/prompts/one-opencode-rules.md`, built into the per-issue prompt
  with the same `copilot_prompt.py` the Copilot engine uses), and the pull request
  session is given the body of `commands/pr.md`. The binary is found on the
  `PATH` or at `~/.opencode/bin/opencode`, where opencode's installer puts it.
- Two settings only the opencode engine reads: `opencode_model` (a
  `provider/model` id as `opencode models` prints it; default none, so opencode's
  own default applies and no `--model` is passed) and `opencode_effort` (appended
  to the model as `#<variant>`; ignored without a model; a variant already in the
  model wins), with `ISSUE_PILOT_OPENCODE_MODEL` and `ISSUE_PILOT_OPENCODE_EFFORT`.
  A model opencode does not have (`Error: Model unavailable: ...`) stops the run
  with exit 78 naming `opencode_model`, and costs no attempt.
- **opencode as a host.** `pilot_host.py shell` answers `opencode` for `OPENCODE=1`
  with no other CLI's marker, and a driver started from an opencode session with
  no `engine` set runs on opencode; two markers together stay `ambiguous`, which
  means `claude`, as before. `hook_host` is unchanged: opencode launches no hooks.
- `./install.sh --opencode` installs the eight commands into opencode as
  `/issue-pilot/<name>` (`~/.config/opencode/commands/issue-pilot/`, or under
  `XDG_CONFIG_HOME`) from the same `commands/*.md`, which are not forked: the
  frontmatter is reduced to its `description`, the toolkit path replaces
  `${CLAUDE_PLUGIN_ROOT}`, and a preamble says what differs there (the `/`
  spelling, the `question` tool, no hooks). `./install.sh --opencode --uninstall`
  removes them (and the toolkit when no Claude commands use it); `--hook` with
  `--opencode` is refused. The default `./install.sh` is unchanged.
- `hooks/require_request.py gate <plan|fix> [--force] [--update] [--text]` gives
  the refusals of the prompt hook (an empty plan or fix, a plan while a run is
  open, a fix with no run to fix) from facts alone, with the hook's own messages
  and exit code 2, for a host with no prompt hook: the installed `plan` and `fix`
  commands of opencode run it first. With no arguments the script is the hook it
  was.
- `/issue-pilot:init` asks which opencode model and effort the autonomous sessions
  use whenever opencode is installed: "opencode's own default" first (it writes
  nothing), then the ids `opencode models` lists, and a free-text effort; the two
  keys are written only for a non-default answer. `pilot_config.py opencode-models`
  prints as JSON whether `opencode` is found (on the `PATH` or in
  `~/.opencode/bin`) and the ids it lists, never starts a session, gives the query
  10 seconds (`ISSUE_PILOT_OPENCODE_TIMEOUT`) and always exits 0; `--check <id>`
  exits 2 for an id that is not listed.
- The README and the site document installing, updating and uninstalling in
  opencode, the engine, its settings and its limitations (`On opencode` under the
  usage guard, `opencode as the engine` under the engine choice).
- `tests/run_parallel.py` runs the test suite in parallel with the standard
  library only: it discovers the same tests as `unittest discover -s tests -t
  tests`, runs each test class (the big ones in slices) in its own process,
  `os.cpu_count()` at a time (`-j N` or `ISSUE_PILOT_TEST_JOBS`), longest first,
  and prints the output of every failing unit, the number of tests and `OK` or
  `FAILED (...)` at the end. A unit whose process dies is reported by name and
  fails the run. The project's `test_command` and the CI `tests` job use it;
  `unittest discover` still works and stays the reference. Nothing users install
  changes.

### Changed

- The usage guard stands aside under `ISSUE_PILOT_ENGINE=opencode`: it takes no
  reading, blocks nothing and makes no request, in hook mode and in `--check`
  (which says why), and the driver does not stop an opencode run on a halt recorded
  for another engine.
- The unknown-engine messages of `issues_run.sh` name `opencode`, and the note
  printed when more than one of `CLAUDECODE`, `COPILOT_CLI` and `OPENCODE` is set
  names all three; the run still uses `claude` then.
- `./install.sh --uninstall` (the Claude Code one) keeps the shared toolkit while
  the opencode commands exist and says so, as `--opencode --uninstall` already
  kept it while the Claude commands exist; with no opencode commands it removes
  exactly what it removed before. Its `--help` lists the `--opencode` forms.
- `/issue-pilot:run` and `/issue-pilot:init` say that `opencode` is the third
  engine, with `opencode_model` and `opencode_effort`, and the `--engine` hint of
  `run` lists it.
- The test scaffolding (`tests/support.py`) builds its git repository once per
  process and copies it for every test, instead of running about ten git commands
  in each `setUp`. The change is to the tests only; nothing users install changes.

### Fixed

- The run state, the detached driver's pointer file and `driver.pid` are written
  atomically (a file of their own in the same directory, then `os.replace` or
  `mv`), instead of truncated and rewritten in place. A `report`, `wait` or
  `/issue-pilot:status` that read them while a driver was updating them could find
  them empty and crash with `JSONDecodeError`; it now sees the previous complete
  file or the new one. Two writers updating at once are still not serialised.

### Known limitations

- opencode has no usage guard and no recognition of rate or usage limits: a
  session stopped by one changes nothing, and the run stops after two such sessions
  (`--resume` continues). The interview runs on opencode's own default model (its
  TUI has no `--model`), and the `question` tool of `opencode run` cannot be
  turned off, so only the prompt tells a session never to call it.
- Not verified against a real opencode session, because opencode could not run one
  on the development machine (its Claude Agent provider was not logged in):
  `--standalone` with session creation and continuation, that opencode expands
  `/issue-pilot/<name>` for a nested command, and the markers of its shell under
  other providers.

## [0.10.1] - 2026-12-10

### Added

- `/issue-pilot:init` asks which GitHub Copilot model and effort the autonomous
  sessions use, and writes `copilot_model` and `copilot_effort` to
  `.issue-pilot.json`, whenever Copilot CLI is installed and lists its models,
  from whichever CLI init runs in. The user picks a concrete id from Copilot's own
  list (shown in full, because the question tool offers four options); the one set
  in Copilot CLI (`copilot config model`) and the built-in default are offered
  first, and the chosen id is checked against the list before it is written.
  Copilot does not expose its own default model, so that one cannot be offered:
  the user names it. Without Copilot CLI nothing is asked or written, and the
  report says a Copilot run would use `claude-sonnet-5.5` / `high`; running init
  again adds the settings to an already configured project.
- `pilot_config.py copilot-models` prints as JSON whether `copilot` is on `PATH`,
  the model ids `copilot help config` lists, and the model and effort set in
  Copilot CLI (`null` when none). It never starts a session, closes stdin, gives
  each query 10 seconds (`ISSUE_PILOT_COPILOT_TIMEOUT` overrides it) and always
  exits 0. `copilot-models --check <id>` exits 2, naming `copilot help config`,
  when the id is not in the list, and passes with a note when the list is not
  available.
- The README and the install page say how to update and uninstall the plugin in
  GitHub Copilot CLI (`copilot plugin marketplace update ingeotec`, `copilot
  plugin update issue-pilot@ingeotec`, `copilot plugin uninstall
  issue-pilot@ingeotec`) and how to check the installed version (`copilot plugin
  list`).

### Changed

- `pilot_config.py check` (and `write`) refuse an empty `copilot_model` and a
  `copilot_effort` that is not one of `off`, `none`, `minimal`, `low`, `medium`,
  `high`, `xhigh`, `max`. The model id itself is not checked there, so `check`
  keeps working on a machine without Copilot CLI.

## [0.10.0] - 2026-12-09

### Added

- `/issue-pilot:plan` is refused while the repository has a run that has not
  landed (a run state that records no pull request, merge, push or branch):
  planning checks out the base branch and writes the plan against code without
  the run's work. The refusal (`hooks/require_request.py`, also under Copilot CLI
  as the stop instruction) names the run's branch and points at
  `/issue-pilot:fix`, `/issue-pilot:pr` or `/issue-pilot:status` depending on
  whether the run is finished. `/issue-pilot:plan --force <text>` (or `--force
  --update <n>`) goes past it; `--force` alone is an empty request. Only `plan`
  is gated; the hook reads one file and lets the request through on any doubt.

- `--engine <claude|copilot>` on `issues_run.sh` and `/issue-pilot:run`: the
  engine of one run, chosen when it starts, whichever CLI it is typed in (a run
  prepared in Claude Code can be executed by Copilot and the reverse). It beats
  `ISSUE_PILOT_ENGINE`, the `engine` setting and the CLI the driver was started
  from, and a run started with it stays on that engine on `--resume` and `--fix`
  (the run state keeps `engine_pinned`, only for such runs). A value other than
  the two, or none, exits 2 before anything is created. `issue_base.py drift` and
  `pilot_config.py notes-file`/`branch-name` ignore the option wherever it
  stands, so the command passes its arguments whole. Runs started without it, and
  their state, are unchanged.
- GitHub Copilot CLI can load the plugin and run its interactive commands
  (`copilot --plugin-dir <clone>`, or `copilot plugin marketplace add
  INGEOTEC/issue-pilot` and `copilot plugin install issue-pilot@ingeotec`).
  `hooks/require_request.py` recognises Copilot by `COPILOT_HOOK_DEPTH` (through
  `scripts/pilot_host.py`) and there prints `{"additionalContext": ...}` and
  exits 0: the plugin root, which Copilot does not expand in the commands, for
  an issue-pilot command, or, where the hook exits 2 under Claude Code, an
  instruction to refuse with the same message (Copilot ignores exit 2). The
  Claude Code path is unchanged. The commands name Copilot's `ask_user` beside
  `AskUserQuestion`, and the install instructions have a Copilot section. The
  autonomous run and the usage guard remain Claude-only.
- `scripts/pilot_host.py`, the single place that decides which host code is
  running under (Claude Code or GitHub Copilot CLI), with Claude as the default
  for any doubt, and `tests/test_claude_contract.py`, which pins what Claude Code
  users get from the plugin (driver command lines and prompts, hooks, commands,
  installer). Nothing calls the host detection yet; this is groundwork and
  changes no behaviour.

- The driver can run its sessions on GitHub Copilot CLI instead of Claude Code.
  The new `engine` setting (`claude` or `copilot`; also `ISSUE_PILOT_ENGINE`)
  chooses; without it the driver uses the CLI it was started from, a plain
  terminal means `claude`, and so do both CLIs' markers at once (one inside
  the other; a note on stderr says so, and `engine` selects the other). `--resume` and `--fix` stay on the engine the run was
  started with, which `issues_state.py status` shows for a Copilot run. Each
  engine has settings of its own and neither reads the other's: `model` and
  `effort` for `claude`; the new `copilot_model` (default `claude-sonnet-5.5`)
  and `copilot_effort` (default `high`, `off` sends none) for `copilot`, so one
  `.issue-pilot.json` works from both hosts. A model or effort Copilot refuses
  stops the run at once, naming the setting, without costing an attempt. The
  engine lives in `scripts/engines/copilot.sh`; its prompts are derived from the
  Claude ones (`scripts/prompts/one-copilot-rules.md`, the body of
  `commands/pr.md`), which are untouched, and a run on `claude` is unchanged.
  `issues_state.py attempt --undo` takes an attempt back.

- The usage guard protects a run on GitHub Copilot CLI. With
  `ISSUE_PILOT_ENGINE=copilot`, or a Copilot host when that is unset
  (`USAGE_GUARD_SOURCE=copilot` pins it), it reads the plan's monthly AI-credit
  budget (`GET /copilot_internal/user`, an undocumented endpoint; a token from
  `COPILOT_GITHUB_TOKEN`, `GH_TOKEN` or `GITHUB_TOKEN`, else `gh api`) as one
  long window, `plan`, with the verdicts and `USAGE_GUARD_LONG_*` settings the
  Claude weekly window has; and under Copilot a refusal reaches the model as the
  JSON a Copilot hook can deny a call with, because exit 2 loses the explanation.
  The code is in `hooks/usage-guard-copilot.sh`, read only on that path.
  Under Claude Code nothing changes. The driver, on the Copilot engine: an
  optional `copilot_max_credits` cap per session (`--max-ai-credits`, 30 or
  more), the credits each session spent (`--usage-output-file`, in the log
  directory, shown by `status`), and a recognised limit in a session's output
  handled as such: a weekly limit or exhausted plan halts the run, any other rate
  limit waits `ISSUE_PILOT_RATE_LIMIT_WAIT` seconds (1800) and resumes the same
  conversation, at most `ISSUE_PILOT_RATE_LIMIT_RETRIES` (4) times; neither costs
  an attempt. Copilot's Session and Weekly limits cannot be read in advance.

- A logo, in `quarto/logo/` (full, negative, one-colour and symbol-only SVG,
  with the name as outlines in Inter Bold). The website shows the symbol in the
  navbar and as favicon and takes its accent colour from the logo's violet; the
  README opens with the logo.
- A website, built with Quarto from `quarto/` and published on GitHub Pages at
  https://ingeotec.github.io/issue-pilot/ by the new `Publish website` workflow
  (built on every pull request that touches it, deployed from `main`). Five
  pages in English: Home, Install, Usage, Without GitHub and Use cases. The
  README stays the complete reference. Enabling Pages is a one-time step for a
  maintainer; see CONTRIBUTING.md.

### Changed

- `commands/close.md` and `commands/pr.md` have their `argument-hint` and
  `description` quoted. GitHub Copilot CLI reads the frontmatter as strict YAML
  and refused to load both (`[--force]` is a YAML list; the description had a
  second `: `); the text Claude Code shows is unchanged. The new
  `tests/test_commands.py` fails if any command file's frontmatter would be
  rejected by a strict YAML parser.
- The Claude-specific half of the driver (the `claude` prerequisite and
  credentials checks, the autonomy rules, the retry prompt and the three
  `claude` calls) moved, unchanged, to `scripts/engines/claude.sh`, behind
  functions the driver calls. A "Hosts and engines" section in `CONTRIBUTING.md`
  states the rules. The tests no longer inherit `COPILOT_CLI`, `CLAUDECODE` or
  `COPILOT_*` from the environment they are started from.
- The home page and the README's introduction are rewritten to make the case for
  the plugin. They now state that the plan and the run use different models (the
  interactive session's for `/issue-pilot:plan`, the `model` of
  `.issue-pilot.json` for the run), and the home page gains a section comparing
  the plugin with Claude Code's plan mode, with a table and a sentence on when
  plan mode is the better tool. The block "Applicability beyond source code" is
  now "Works for documents as well as code" and says what the condition is, the
  `test_command`; the other block headings are reworded so that each can be
  understood without its paragraph, and a block on the commit a plan was written
  against is added.
- The home page's section "Why work this way" is retitled "Design principles",
  and its eight block headings are reworded in a more academic register (for
  example "Say it once" becomes "Upfront requirement elicitation"); the text of
  the blocks is unchanged.
- The authentication requirement in the README and on the install page is
  corrected: a terminal login with `claude` (`claude login`) is enough, since the
  driver reads it from the Keychain or `~/.claude/.credentials.json`;
  `claude setup-token` / `CLAUDE_CODE_OAUTH_TOKEN` (or `ANTHROPIC_API_KEY`) is the
  alternative for machines where an interactive login is not practical. Also
  fixes a doubled "the" in the README's requirements.
- The tagline is reworded: "Implements your issues one by one, unattended, on a
  single branch ready for review" replaces "Turn a list of issues into one
  reviewed branch, unattended" (the branch is left for you to review; nothing
  has reviewed it). Changed in the website's subtitle and opening paragraph, the
  README, and the descriptions in `.claude-plugin/plugin.json` and
  `marketplace.json`.

## [0.9.0] - 2026-11-29

### Added

- `notes_marker`, a new setting in `.issue-pilot.json`: a literal string that
  marks a note left in a tracked file (`\COMMENT{` in a LaTeX or Quarto
  document edited on Overleaf, or in a comment of a program). `scripts/notes_scan.py list [--ref REF]` prints the occurrences
  as JSON (`path`, `line`, `text`), skipping `.issue-pilot.json`, the local
  tracker's `issues_dir` and binary files, and exits 3 when no marker is set.
- `/issue-pilot:fix` with no text is accepted when the project sets
  `notes_marker`: the hook lets it through without scanning (the notes written
  on Overleaf are still on the remote when the prompt is typed, and a hook must
  not fetch), and the command syncs the base (when no run is open), runs
  `notes_scan.py` and stops there when it finds no note. Otherwise the notes are
  the request, each is attended and its call deleted (the marker's definition
  stays). It works in the `standalone` and `review` modes; with no marker, or a
  configuration the hook cannot read, an empty fix is refused by the hook as
  before, and `/issue-pilot:plan` with no text still is.
- With no open run (no run state, a run that landed with `merge`, `push` or
  `branch`, or a pull request GitHub reports merged or closed), an empty
  `/issue-pilot:fix` attending notes starts a **standalone fix run**: a run with
  no issues and only fixes, on a branch of its own
  (`<branch_prefix>-fix-<UTC timestamp>`). Further `/issue-pilot:fix` calls
  accumulate on that branch, and `/issue-pilot:pr` lands it the way the project
  is configured; it does not land by itself. Nothing is created in the tracker.
  A fix **with text** never starts a run: it needs a plan and a run before it, as
  ever.
- `issues_state.py fix-gate` and `fix-add` take an internal `--notes` flag, passed
  by `commands/fix.md` and never typed, which says the request is notes. Only
  with it is there a `standalone` mode (the state of a run whose only item is
  `fix-1`, `base_commit` the commit the local base branch is at; `issues_run.sh
  --fix` cuts the branch from it, without fetching); `fix-add --notes` writes
  nothing unless `notes_marker` is set and a note exists at the commit the fix
  starts from, and `fix-gate --notes` refuses a pull request with failing checks.

- `/issue-pilot:init` keeps and proposes settings in code. `pilot_config.py
  current` prints the settings `.issue-pilot.json` itself holds; `detect` now
  proposes from that file (existing value, else detected, else default) and adds a
  `"detected"` entry with what detection alone gives where it differs;
  `write --values-file <json>` merges the answers over the file (`null` removes a
  key), always writes `model`, `effort`, `tracker`, `landing` (and `issues_dir`
  with a local tracker), validates with the rules of `check` before touching the
  file, and writes it atomically in the order of the settings table, printing
  what was `added`, `changed` or `removed` (or `unchanged`). A re-run of init can
  no longer lose a setting it does not ask about (`notes_marker`, `branch_prefix`,
  `watch`, ...). Corrects a review finding (fix-3).
- `detect` proposes `notes_marker` (`\COMMENT{`, `\TODO{`, `\NOTE{` or `\FIXME{`)
  when exactly one of those macros is defined with `\newcommand`,
  `\renewcommand`, `\providecommand` or `\DeclareRobustCommand` in a tracked
  `.tex`, `.sty` or `.cls` file or, failing that, when exactly one of those calls
  is already in use in any tracked file (a Quarto document, Markdown, a program;
  `.issue-pilot.json` and the local tracker's `issues_dir` are left out). Its new
  `"notes"` entry (`suggested`, `found`, `source`) is not a setting. Init always
  asks about the marker, in any kind of project: the found one is recommended,
  and with none found "No" is, offering `\COMMENT{` as the conventional marker.
  Corrects a review finding (fix-4).

### Changed

- The `UserPromptSubmit` hook still refuses `/issue-pilot:fix <text>` when
  there is no run or the run landed, handing back `/issue-pilot:plan <text>`; a
  fix with no text is refused unless the project sets `notes_marker`. Without
  `--notes`, `fix-gate` and `fix-add` keep refusing the no-run, landed, merged and
  closed cases with the same messages and exit statuses.
- A standalone fix run's closing lines from `issues_run.sh` say "every fix is
  applied" instead of "all issues implemented".
- A run with no issues lands with `run_land.sh` and `/issue-pilot:pr` without
  closing anything, and is recorded as closing automatically, so `status` does
  not send you to `/issue-pilot:close`. `status` does not talk about issues for
  such a run.
- The session prompt for a standalone fix says the fix is the work itself: its
  commit is `<summary> (fix-<k>)`, without the remark about a review finding
  found after the fact.

## [0.8.0] - 2026-11-27

### Added

- `/issue-pilot:fix` now works after the pull request is open, when its CI
  fails. The fix is accepted only if GitHub reports the pull request as open, at
  the commit the run branch is at, with at least one failing check; a review that
  merely requested changes, or an open pull request with nothing failing, is
  still refused with a reason and what to do instead. The decision is made by
  code (`scripts/pr_checks.py` and `issues_state.py fix-gate`), not by the model
  reading the command file.
- The fix carries its evidence: the failing checks (name, workflow, URL, result)
  and the tail of each failed job's log (150 lines, up to 5 jobs) are stored in
  the fix and appended to its description, so the autonomous session never has to
  query GitHub.
- `issues_state.py fix-gate`, which prints whether a fix would be accepted (mode
  `review` or `pr_failure`) without adding anything, and `issues_state.py
  fix-publish`.
- After such a fix is applied, `issues_run.sh --fix` pushes the run branch to
  `origin` (never forced), posts one comment on the pull request naming each fix,
  its commit and the checks it addressed, and returns to the base branch. It does
  not wait for the new checks. If the push or the comment fails it exits 1 on the
  run branch, and running `issues_run.sh --fix` again retries only what failed.
  The same publishing happens when a blocked fix is finished with `--resume`;
  `fix-publish` exits 3 when nothing was waiting, and the driver then says so
  instead of claiming a push. `status` names `issues_run.sh --fix` as the next
  step while a done fix is unpublished, and `fix-gate` refuses a new fix then
  (`fix_unpublished`) instead of telling you to push by hand.

### Changed

- `/issue-pilot:fix` (`commands/fix.md`) runs `fix-gate` first and follows what it
  prints, instead of inspecting the run itself.
- The `UserPromptSubmit` hook lets `/issue-pilot:fix` through when the run's
  recorded landing is a pull request; whether its checks are failing needs the
  network, so `fix-gate` decides. It still refuses it with no run, with nothing
  said, and when the run landed with `merge`, `push` or `branch`.
- The session prompt tells a fix that came from a pull request to reproduce the
  failure and not to push or comment: the driver does both.

## [0.7.1] - 2026-11-26

### Added

- The `Release` workflow (`.github/workflows/release.yml`) and the tool it runs,
  `.github/scripts/release.py`. On every push to `main` it creates the annotated
  tag `vX.Y.Z` and the GitHub release (titled `issue-pilot X.Y.Z`, with that
  version's section of this changelog as its notes) for a version that has no
  tag yet; run by hand with "backfill" it does the same for every earlier version
  without one. The tool lives under `.github/`, so it is not installed with the
  plugin.
- A check in the `manifests` job of CI: the version in `plugin.json` must have a
  section in this changelog, so a release cannot reach `main` without notes.

### Changed

- The releasing instructions in CONTRIBUTING.md: the tag and the release are
  published by the `Release` workflow after the merge, not by hand
  (`claude plugin tag .` created `issue-pilot--vX.Y.Z`, which is not the name of
  any tag of this repository).
- The plugin and marketplace descriptions (and the plugin's keywords), the
  description of `/issue-pilot:run` and the README now say that issue-pilot
  works with or without GitHub, instead of describing a GitHub-only tool. The
  README has a "Where it works" overview of the supported kinds of repository,
  and the sentences that presented a pull request or a GitHub issue as the only
  possibility (review fixes, blocking, `/issue-pilot:fix`) now cover a run that
  lands without one.

## [0.7.0] - 2026-11-25

issue-pilot without GitHub. A project that cannot be on GitHub and has a git of
its own — a paper whose only remote is Overleaf's git, a repository on a
self-hosted server, one with no remote at all — can now be planned, run and
landed. Two independent settings decide it: `tracker` (where issues live) and
`landing` (how a finished run reaches the base branch). With the defaults
(`github`, `pull_request`) nothing changes beyond the spelling of the commands
the sessions run.

### Added

- Settings `tracker` (`github` or `local`), `issues_dir` (default `issues`) and
  `landing` (`pull_request`, `merge`, `push` or `branch`), validated by
  `pilot_config.py check`.
- `scripts/issues_tracker.py`, which performs every issue operation (`view`,
  `list`, `create`, `comment`, `close`, and `commit` for the issue files) for the
  configured tracker. The `local` tracker keeps one markdown file per issue in
  `issues_dir`, comments included; a file written by hand is accepted.
- `scripts/run_land.sh`, which finishes a run without a GitHub pull request.
  `merge` brings the base into the run branch if it moved, runs the tests and
  makes the base equal to the run branch (pushing it *as* the base to `origin`,
  or fast-forwarding locally when there is no remote; the run branch itself is
  never pushed); `push` pushes the run branch; `branch` leaves it for you to
  merge. Local issues are closed on the run branch before it lands, GitHub
  issues are closed by the script for `merge` (and when that fails,
  `/issue-pilot:close` finishes them). Nothing is rebased or
  force-pushed.
- `/issue-pilot:init` asks where issues live, how runs land, and whether the
  configuration file and the issues directory are versioned or ignored (two
  `AskUserQuestion` calls), and lands the configuration in the way that fits.
  Ignoring uses `.git/info/exclude`, so choosing it changes nothing in the
  repository.
- `pilot_config.py` subcommands `uses-github`, `remote`, `hosting` (origin and
  GitHub, judged offline from the URL), `exclude <path>...` and `tracking
  <path>`; `detect` proposes `local` and `merge` for a repository that is not on
  GitHub, without calling `gh`.
- `config_land.sh --direct`, which commits the configuration on the base branch
  (and pushes it when there is a remote) for projects that do not land through
  pull requests; a refused push is undone. Every mode refuses when
  `.issue-pilot.json` is ignored.
- `issues_state.py pr --kind --head` records how a run landed, and `status`
  shows a `landed` line for the new kinds.
- A "Without GitHub" section in the README.

### Changed

- `/issue-pilot:plan`, `/issue-pilot:run`, `/issue-pilot:fix`, the per-issue
  prompt and the driver's interview reach issues through `issues_tracker.py`
  instead of `gh issue ...`. `plan` commits and pushes a new local issue file to
  the base branch, and each item records its outcome with a comment followed by
  `issues_tracker.py commit`. Finishing an issue notes the work's commit hash
  before commenting, so the hash recorded for the item is the work's, not the
  comment's.
- `/issue-pilot:pr` hands over to `run_land.sh` for any landing other than
  `pull_request`, and `/issue-pilot:close` works for every landing and tracker.
- issue-pilot starts in a repository with no remote: `base_sync.sh`,
  `issue_base.py stamp` and `issue_base.py drift` take the local base branch as
  the reference when there is no `origin`.
- `gh` is required only when the project uses GitHub (`pilot_config.py
  uses-github`: the tracker is `github` or the landing is `pull_request`), and
  is not called to look up the default branch otherwise; `check` then insists on
  `base_branch`. The configuration is checked before the driver looks for `gh`.
  `install.sh` words its `gh` warning accordingly.

## [0.6.0] - 2026-11-18

### Removed

- `/issue-pilot:one` is no longer a command. Nobody typed it (0 times in a month
  of real use) while the driver launched it for every item (34 times), so it was
  only noise in the `/` menu and in the skill list of every session. Its prompt
  now lives in `scripts/prompts/one.md`, the driver reads it and fills in the
  item (`{{ITEM}}`) and the plugin root (`{{ROOT}}`) itself, and `install.sh`
  removes the old `one.md` command from an earlier install. Nothing changes for
  anyone who only used `run`.

### Changed

- The per-issue `claude -p` sessions (first attempts and retries alike) are now
  started with an explicit `--allowedTools "Bash Read Edit Write Glob Grep"`,
  which is what the command's frontmatter used to grant. The driver refuses to
  start, before touching the run state, when the prompt file is missing.

### Fixed

- The usage guard no longer goes blind on a machine whose token cannot use
  `/api/oauth/usage` (a `claude setup-token` one). A 429 from that endpoint now
  falls back to the headers probe in the same run, as a 401/403 already did,
  instead of returning nothing; and it no longer writes the backoff file that
  parks the headers probe, which was working all along. The endpoint gets a
  record of its own (`usage-guard.oauth-skip`, keyed by a fingerprint of the
  token) and is left alone for a day after a 401/403
  (`USAGE_GUARD_OAUTH_RETRY`) or for its `retry-after` after a 429, in hook mode
  and in `--check`, so the guard stops asking it every five minutes, which is
  what kept it rate limited. `USAGE_GUARD_SOURCE=oauth` still asks it on purpose, and,
  having no other reading, still backs off on a 429 in `usage-guard.backoff`.
- `usage-guard.sh --check` has a `reason` key saying why nothing was read, and
  `/issue-pilot:usage` reports it. The log names the endpoint (`usage endpoint
  rate limited (429)` versus `headers probe rate limited (429)`).

## [0.5.4] - 2026-11-10

### Changed

- `/issue-pilot:init` now always writes `model` and `effort` to
  `.issue-pilot.json`, like `test_command` and `base_branch`, even when they are
  the defaults, so the file says what the runs use instead of following the
  plugin's defaults across versions. Existing files are not rewritten.
- The oldest supported `python3` is now 3.10 (was 3.9). Python 3.9 reached its
  end of life in October 2025, and CI's `ubuntu-latest` image no longer has it.

### Fixed

- A run's notes were kept at `state/issues-notes-<branch>.txt`, a name with no
  repository in it, so every repository running the same issue numbers shared
  one file. They now live at `state/notes/<slug>-<branch>.txt`, with the same
  slug as the run state file.
- A notes file left by an earlier run made the Write tool refuse to overwrite it
  (it had not been read), and the driver was then started on the stale -- even
  foreign -- notes because the file was non-empty. `pilot_config.py notes-file
  --fresh` removes whatever is at the path before printing it; `/issue-pilot:run`
  step 4 and the driver's interactive phase 1 use it. Plain `notes-file` still
  deletes nothing.
- The old-format `state/issues-notes-*.txt` files are removed by `--fresh`
  (top-level files only; the state, driver and any other file are left alone).

## [0.5.3] - 2026-10-26

### Changed

- `/issue-pilot:fix <finding>` is refused, before it reaches the model, when
  the repository has no run state or the run's pull request is already
  recorded -- typing it then is nearly always a slip for `/issue-pilot:plan`.
  The refusal shows `/issue-pilot:plan <the same text>` ready to copy and, when
  the pull request is open, says a finding on it goes in by hand. Any doubt (no
  `cwd`, not a git repository, an unreadable state file) lets the prompt
  through, and the hook never creates the state directory. `commands/fix.md`
  step 1 states the same two cases for installs without the hook.

## [0.5.2] - 2026-10-22

### Fixed

- `issues_state.py wait`, `quick`, `report` and `/issue-pilot:status` right
  after `--detach` described the **previous** run of the repository: the child
  driver only rewrites the per-repository state file after syncing the base
  branch and cutting the run branch, so for those seconds the state still named
  the old run, whose driver was long dead. `wait` returned at once with that
  run's full report.
- `--detach` printed `run started` even when the child died before initialising
  the run (an unreachable origin, say). It now exits non-zero with the error and
  the tail of `driver.log`.
- `issues_run.sh --resume --detach` was refused with "nobody to ask phase 1's
  questions" although `--resume` never runs phase 1; `--resume` now implies no
  interview, as `--fix` already did.
- `commands/run.md` says the notes are written with the Write tool in one step,
  not through a shell chain where an earlier command's exit status can skip the
  write silently.

### Added

- `--detach` returns once the state names the run branch and has been rewritten
  since launch (`init`, or `engine` for `--resume`/`--fix`). It gives up waiting
  after `ISSUE_PILOT_DETACH_TIMEOUT` seconds (default 120, `0` to not wait),
  says the driver is still starting and exits 0.
- A driver pointer per repository, `state/issues-driver-<slug>.json` (branch,
  pid, log, start time), written by `--detach` through
  `issues_state.py driver-pointer`. `wait`, `quick` and `report` resolve the
  driver from it; `quick` says `starting <branch>` until the run is initialised,
  and `wait` exits 1 with the log tail if the driver dies first. Without a
  pointer they behave as before.
- `run.md` and `fix.md`: a non-zero `--detach` is reported and the background
  `wait` is not started.

## [0.5.1] - 2026-10-21

### Added

- `issues_state.py wait`: blocks while the detached driver is alive, polling
  `driver.pid` every `--interval` seconds (60 by default), and when it stops
  sends a best-effort desktop notification (`notify-send`, or `osascript` on
  macOS) saying whether the run finished, is blocked or has items pending, then
  prints the same full report as `report`. With no `driver.pid` it says there is
  no detached driver and prints the report at once.
- `/issue-pilot:run` and `/issue-pilot:fix` start that wait as a background
  command right after `--detach`, so the conversation is woken up once, when the
  run stops, and summarises it. It costs no model turns while the run goes,
  unlike polling with `/loop`.
- The `watch` setting (default `true`; `ISSUE_PILOT_WATCH=0` or
  `"watch": false` turns it off) controls that automatic wait.

## [0.5.0] - 2026-10-20

### Changed

- A finished run, a `--resume` and a `--fix` now leave the run branch checked
  out instead of going back to the base branch: the next step is reviewing the
  work, and every review used to start with a manual `git checkout`. The
  driver's last message says which branch is checked out and that
  `/issue-pilot:pr` is the next step. A run that stops early stayed on its branch
  already, and still does.
- Going back to the base branch now happens only when the pull request is
  opened. With `--pr` the driver does it itself, and only once the pull request
  is recorded in the state, not from whatever branch the pr session left; a pr
  session that failed leaves you on the work. `/issue-pilot:pr` still ends on
  the base branch, as before.
- `commands/run.md`, `commands/fix.md`, `commands/pr.md` and the README say so.

## [0.4.1] - 2026-10-17

### Changed

- `/issue-pilot:status` answers at once while a detached run is going. It runs
  the new `issues_state.py quick`, which reads `driver.pid`, the run state and
  the usage guard's halt file and log (no `--check` probe, no session logs, no
  model summary), and says whether the run is moving or why it is not: paused
  or halted by the guard. Once the driver has stopped, or when the run was
  never detached, it prints the full report as before.
- The choice between the two is made in code, not by the model:
  `/issue-pilot:status` is now one command, `issues_state.py report`, which
  prints `report     : quick` or `report     : full`. The full report gathers
  the run table, the usage guard's `--check` (an error line if it fails, never a
  crash) and the tails of `driver.log` and of the latest session log itself.

## [0.4.0] - 2026-10-17

### Added

- `/issue-pilot:usage` shows how much of each usage window is left, when it
  resets and what the usage guard would do about it. It runs
  `hooks/usage-guard.sh --check` and measures nothing itself; it is read-only
  and prints the `--clear` command rather than running it.
- The guard's per-window decision (`ok`, `wait`, `halt`, `warn`, `ignore`, and
  the wait it would sleep) now lives in one function that hook mode acts on and
  `--check` reports, so `--check` is a dry run of the code that stops a session.
  Hook mode behaves as before. `--check` gains `thresholds`, and per window
  `scope`, `verdict` and `wait_seconds`.
- The usage guard reads the macOS Keychain (`Claude Code-credentials`) as a
  fourth source of credentials, after the environment variable, the shell rc
  and `~/.claude/.credentials.json`, so it measures on a Mac logged in with
  `claude login`. Before, it found no credentials there and let every call
  through.
- The guard can read `GET /api/oauth/usage` (what `/usage` shows, no model
  request) as well as the rate-limit headers of a 1-token request, chosen by
  `USAGE_GUARD_SOURCE`: `auto` (default; the endpoint first, the headers when
  the token cannot use it), `headers` or `oauth`.

### Changed

- `usage-guard.sh --check` gains `source` (`oauth_usage`, `headers` or `null`),
  and the header probe is now the fallback for tokens that cannot read
  `/api/oauth/usage`.
- `usage-guard.sh --check` always prints exactly one JSON object: a halt on
  record is now the `halt` key (its text, or `null`) instead of `halted:` lines
  printed after the JSON.

## [0.3.2] - 2026-10-17

### Fixed

- `scripts/issues_run.sh` refused to start on macOS with "no credentials" for
  anyone logged in with `claude login`, because the login lives in the Keychain
  and there is no `~/.claude/.credentials.json`. On macOS it now also looks for
  a `Claude Code-credentials` item in the Keychain (existence only, the secret
  is never read), and the error message names it and suggests `claude login`.

## [0.3.1] - 2026-10-01

### Added

- `scripts/config_land.sh` lands `.issue-pilot.json` on the base branch through
  a pull request: a branch `configure-issue-pilot` from the base at origin's
  tip, with the file as its one commit, pushed and opened against the base
  (`--draft` when `pr_draft` is set). It refuses, naming the way out, when the
  tree has anything else in it, when it is not on the base or the base is not
  at origin's tip, or when a `configure-issue-pilot` branch is left over.
- `config_land.sh --merge` squash-merges that pull request right away, deletes
  the branch and fast-forwards the local base. When GitHub refuses the merge it
  still exits 0, with the pull request open to be merged by hand.
- `/issue-pilot:init` runs `base_sync.sh` before anything is asked or written,
  asks whether to merge the pull request right away, and its report says
  whether `/issue-pilot:plan` can run now or has to wait for the merge.

### Fixed

- `/issue-pilot:init` committed the configuration on the local base branch,
  which `base_sync.sh` then refused ("local main is 1 commit(s) ahead of
  origin/main"), and on a base branch that requires pull requests a direct push
  would not have worked either. The configuration now reaches origin through a
  pull request.

## [0.3.0] - 2026-09-22

### Added

- **Review fixes.** Between a finished run and `/issue-pilot:pr` there is
  usually a review of the branch; a finding from it is now `/issue-pilot:fix
  <what you found>` instead of a rerun over the same issue list. It records
  the finding as a plan item of its own (`fix-1`, `fix-2`, ...) directly in
  the run state — `scripts/issues_state.py` gained `fix-add`, and `done`,
  `block`, `attempt` and `unblock` now accept a fix id as well as an issue
  number — and `scripts/issues_run.sh --fix` applies it on the run branch,
  retried and blocked exactly like an issue, with no GitHub issue required. It
  goes into the pull request in its own **Review fixes** section, with no
  `Closes` for it.
- `hooks/require_request.py` now also refuses a bare `/issue-pilot:fix`, in
  the same shape as the existing `/issue-pilot:plan` refusal.

### Changed

- `issues_run.sh` refuses to start a run over the same issue list when its
  state already has every item `done`, instead of silently forgetting which
  issues were already implemented: that path is now `/issue-pilot:fix` for a
  review finding, or deleting the branch and state file on purpose to start
  over.
- `commands/one.md` now handles a `fix-<k>` item: its spec is the fix's
  description rather than a GitHub issue, its commit message names the issues
  it corrects (`<summary> (review fix-<k>: #4 #3)`, or `(review fix-<k>)` for
  none), and it comments only on the issues it names.

## [0.2.1] - 2026-09-17

### Added

- `/issue-pilot:status` now prints, as its first line, the version of
  issue-pilot producing the report and the path it is running from. A missing
  model line used to have two indistinguishable causes -- a run started before
  that field existed, or a reader running an older copy of the tool -- and this
  removes the second one: the version line always names which copy is talking.
  `scripts/pilot_config.py` gained a `version` subcommand for it, and
  `install.sh` now ships `.claude-plugin/plugin.json` into the lib it installs,
  so the plain-files install reports its version too instead of "unknown".

## [0.2.0] - 2026-09-14

### Added

- `/issue-pilot:status` now reports the model and effort level the run's
  sessions are being launched on. The driver records them in the run state
  when it starts handing out issues, and again on a `--resume`, so what is
  reported is what the sessions are really using rather than what
  `.issue-pilot.json` happens to say now; `scripts/issues_state.py` gained an
  `engine` subcommand for it. A state file written before this release has no
  such field and simply prints no model line.
- The README now covers updating and uninstalling the plugin on both install
  paths, including what an uninstall leaves behind — the hook entries in
  `~/.claude/settings.json`, the state and logs under `ISSUE_PILOT_HOME`, and
  each repository's `.issue-pilot.json` — and `/issue-pilot:status` now
  appears in the loop diagram.

### Changed

- **Breaking:** the commands drop the `issue-`/`issues-` prefix that
  repeated the plugin namespace: `/issue-pilot:plan`, `/issue-pilot:run`,
  `/issue-pilot:status`, `/issue-pilot:pr`, `/issue-pilot:close`,
  `/issue-pilot:one` (was `issue-plan`, `issues`, `issues-status`,
  `issues-pr`, `issues-close`, `issues-one`). `/issue-pilot:init` is
  unchanged. There are no aliases; a run started before the upgrade keeps
  its state file and finishes on the new names.

## [0.1.0] - 2026-09-11

First public release.

### Added

- `/issue-pilot:issues` — asks, in your own session, everything an unattended
  run will need — including what has landed on the base branch since each issue
  was planned — then starts that run in the background: a list of GitHub issues
  implemented one at a time with a single pull request at the end, clearing the
  conversation between issues that do not depend on each other.
- `/issue-pilot:issues-one` and `/issue-pilot:issues-pr` — the per-issue and
  pull-request steps the driver invokes.
- `/issue-pilot:init` — inspects the project, proposes a configuration and
  confirms it with you. Nothing else runs until `.issue-pilot.json` exists.
- `/issue-pilot:issue-plan` — interviews you and opens a well-formed
  implementation issue that an unattended run can execute, ending with the
  commit of the base branch the plan was read against. A hook refuses it when
  given nothing to plan: the plan is written from what was said, never
  inferred.
- `/issue-pilot:issues-close` — closes the run's issues once its pull request is
  merged, for the projects where GitHub will not: `Closes #<n>` is honoured only
  on a merge into the repository's default branch.
- `/issue-pilot:issues-status` — the state of the run in plain words, together
  with how much usage window is left.
- `scripts/issues_plan.py` — the deterministic dependency rule that decides
  which issues start from a clean conversation.
- `scripts/issues_state.py` — run state on disk, so a run survives the clearing
  between issues: plan, the answers gathered up front, per-issue status,
  attempts and commits.
- `scripts/issues_run.sh` — the driver: one session per issue, addressed by id
  so other conversations opened in the repository during a run are never picked
  up by mistake; retries that resume a dead session rather than restarting it;
  an explicit distinction between a crash and a declared blocker; `--detach` so
  a run outlives whatever started it; `--plan-only` to read the plan before
  committing to it; and a run branch that is always cut, right before the first
  issue, from the base branch fast-forwarded to its tip on origin (`--from-head`
  to opt out), and checked back out of when the run finishes, so the repository
  is left on the base branch and not on the run's.
- `scripts/base_sync.sh` — puts the repository on the base branch at the tip
  origin has for it, refusing a dirty tree and never discarding unpushed
  commits; every planning command and the driver start there.
- `scripts/issue_base.py` — the stamp that records in an issue which commit it
  was planned against, and the report of what has landed on the base branch
  since, per issue.
- `hooks/usage-guard.sh` — measures every usage window the API reports; waits
  out a window that resets soon, halts the run on one that cannot be waited out
  (the weekly one), and once halted refuses an autonomous session's very next
  tool call while leaving interactive sessions alone.
- `.issue-pilot.json` — required per-repository configuration (base branch, test
  command, model, effort, attempts), overridable per run from the environment and
  validated before a run may start.
- `install.sh` — installation without the plugin system, under the same command
  names.
- Tests covering the dependency rule, the run state, configuration precedence
  and the guard's decisions, using only the standard library.

[Unreleased]: https://github.com/INGEOTEC/issue-pilot/compare/v0.16.3...HEAD
[0.16.3]: https://github.com/INGEOTEC/issue-pilot/compare/v0.16.2...v0.16.3
[0.16.2]: https://github.com/INGEOTEC/issue-pilot/compare/v0.16.1...v0.16.2
[0.4.1]: https://github.com/INGEOTEC/issue-pilot/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/INGEOTEC/issue-pilot/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/INGEOTEC/issue-pilot/releases/tag/v0.3.1
[0.3.0]: https://github.com/INGEOTEC/issue-pilot/releases/tag/v0.3.0
[0.2.1]: https://github.com/INGEOTEC/issue-pilot/releases/tag/v0.2.1
[0.2.0]: https://github.com/INGEOTEC/issue-pilot/releases/tag/v0.2.0
[0.1.0]: https://github.com/INGEOTEC/issue-pilot/releases/tag/v0.1.0
