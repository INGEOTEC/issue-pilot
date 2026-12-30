# Contributing to issue-pilot

Bug reports, ideas and pull requests are all welcome. A few things that will
make yours easy to merge.

## Ground rules

- **Standard library only.** The whole point of this toolkit is that it works on
  any machine that already runs Claude Code, GitHub Copilot CLI, opencode or Codex
  CLI: at run time it needs `git`, `gh`, `python3`, `curl` and the CLI of the engine, and
  nothing else. In particular it never needs Node.js: a
  Claude Code or Copilot user does not have it installed, and an opencode user has
  opencode's own runtime. *Developing* it needs the same four plus **Node.js 22 or
  newer**, used only by the tests of the opencode plugin (see "Running the
  tests"). A pull request that adds a dependency needs a very good reason.
  The toolkit is standard-library Python and shell. The one exception is
  `opencode/index.js`, the opencode plugin: plain JavaScript (an ES module), no
  dependency (not even opencode's plugin package), no TypeScript, no build step,
  no `node_modules`, no lock file, nothing published to npm. It holds no
  decision: it only connects opencode to the Python, by reading, spawning and
  registering. Anything that decides something belongs in the Python it calls.
- **The guard must never break a session.** Any failure inside
  `hooks/usage-guard.sh` — no network, no token, an unexpected payload — has to
  exit 0 and let the tool call through. A guard that blocks a session because it
  could not measure something is worse than no guard.
- **The dependency rule is deterministic.** Whether an issue starts from a clean
  conversation is decided by `scripts/issues_plan.py`, from the text of the
  issues, before the run starts. Do not move that decision into a prompt.
- **English everywhere**: code, comments, docstrings, command files, commit
  messages.

## Running the tests

```bash
python3 tests/run_parallel.py
```

`tests/run_parallel.py` discovers the same tests as `unittest discover` and runs
them in separate processes, one test class at a time per core (`-j N` or
`ISSUE_PILOT_TEST_JOBS` change that; `-v` shows every test's name; `--list`
shows the units, longest first). It prints each failing unit's output at the end
and exits non-zero if any unit failed or died. The standard-library command
stays the reference, and is the one for a single file, a single test (`-k`) or a
debugger:

```bash
python3 -m unittest discover -s tests -t tests
python3 -m unittest discover -s tests -t tests -p 'test_pilot_config.py'
```

The suite needs `node` on `PATH` (check with `node --version`; Node.js 22 or newer,
which is what CI runs): the tests of the opencode plugin run `opencode/index.js`
under it. Without it, or with a version older than 18, those tests fail by design
with a message saying so; they are never skipped.

A test has to be safe to run next to the others: its own temporary directories,
no fixed paths, ports or files shared with other tests.

They run the real scripts inside a throwaway git repository, against a fake `gh`
and a fake `curl` placed on `PATH` (see `tests/support.py`). Nothing is mocked at
the Python level, because the thing worth testing is the command lines that
actually ship.

Add a test for any change to:

- the dependency rule (`tests/test_issues_plan.py`),
- the run state or the driver's control flow (`tests/test_issues_state.py`),
- configuration precedence (`tests/test_pilot_config.py`),
- what the guard does with a reading (`tests/test_usage_guard.py`).

## Hosts and engines

The plugin works in four hosts, [Claude Code](https://claude.com/product/claude-code),
[GitHub Copilot CLI](https://docs.github.com/en/copilot/concepts/copilot-surfaces/copilot-cli),
[opencode](https://opencode.ai) and [Codex CLI](https://developers.openai.com/codex/cli),
and each of the four can be the engine of an unattended run.  It was written for Claude Code first, which is the installed
base, so the rules are:

- **Host detection goes through `scripts/pilot_host.py`, and only through it.**
  Python imports `hook_host` / `shell_host`; shell scripts run
  `pilot_host.py hook` / `pilot_host.py shell`.  Nothing else reads
  `COPILOT_CLI`, `CLAUDECODE`, `OPENCODE`, `CODEX_THREAD_ID` or
  `COPILOT_HOOK_DEPTH` to decide anything.
- **Claude is the default.**  Copilot, opencode or Codex behaviour is entered only
  on a positive answer of their own; "none", "ambiguous" and any doubt mean Claude.
  A hook recognises Copilot by `COPILOT_HOOK_DEPTH`, never by `COPILOT_CLI`
  alone, because a Claude session started from a Copilot shell inherits
  `COPILOT_CLI`.  opencode is recognised by `OPENCODE=1` (and no other CLI's
  marker) in a shell, through `pilot_host.py` only; it launches no hooks of the
  kind `hook_host` tells apart (its plugin's hooks are JavaScript and pass what
  they need explicitly), so there is no hook-side detection of it and `hook_host`
  never answers `opencode`.  Codex CLI is recognised in a shell by
  `CODEX_THREAD_ID` (set, non-empty and no other CLI's marker), which Codex sets in
  every shell it gives its agent along with `CODEX_SESSION_ID`, `CODEX_CI`,
  `CODEX_SANDBOX`, `CODEX_TOOL_CALL_ID` and `CODEX_VERSION`; only `shell_host` learns
  `codex`.  `hook_host` is never changed and never answers `codex`: what a Codex hook
  sees was not measured, and Codex runs hooks only once the user trusts them.  So a
  hook is told its host **on its command line**, not by a marker: `codex/hooks.json`
  runs `ISSUE_PILOT_ENGINE=codex bash .../usage-guard.sh` and `require_request.py
  --host codex`.
- **Engine-specific driver code lives in `scripts/engines/<engine>.sh`.**  The
  driver sources one file and calls the same functions whichever engine it is
  (`engine_prerequisites`, `engine_credentials`, `engine_autonomy_rules`,
  `engine_retry_prompt`, `engine_session_print`, `engine_session_pr`,
  `engine_session_interactive`), plus optional hooks the driver calls only when
  the file defines them (`engine_settings`, `engine_check_item_prompt`,
  `engine_item_prompt`, `engine_after_session`, `engine_check_usage` (a reading
  of the plan's windows taken between sessions, for an engine whose sessions run
  no guard hook), `engine_run_finished`;
  `copilot.sh` defines `engine_settings`, `engine_check_item_prompt`,
  `engine_item_prompt` and `engine_after_session`, `opencode.sh` those four and
  `engine_run_finished` (which removes its session markers when the run ends),
  `codex.sh` those four and `engine_check_usage`, and `claude.sh` none).  A new
  engine is a new file, not new branches inside the Claude one.  Each engine reads
  only its own model settings.
- **Codex CLI has its own engine file and its own plugin.**  `scripts/engines/codex.sh`
  runs `codex exec` sandboxed (`workspace-write`, network on, the state directory and
  the git directory writable, approvals never asked; never
  `--dangerously-bypass-approvals-and-sandbox` and never
  `--dangerously-bypass-hook-trust`) and keeps the thread id Codex reports, since the
  session id cannot be chosen.  Its header comment says what was measured on which
  version of `codex` and what was **not**, and the documentation says the same or
  nothing.  Codex has no hook the engine may rely on, so the driver takes the usage
  reading itself between sessions (`engine_check_usage`, through `usage-guard.sh
  --check`, whose Codex half is `hooks/usage-guard-codex.sh`, asking `codex
  app-server` through `scripts/codex_rpc.py`, the one place that talks to it), and
  Codex has a halt file of its own, `usage-guard-codex.halt`.  The plugin is
  `.codex-plugin/plugin.json` (its manifest, at the version of the other two) with
  `.agents/plugins/marketplace.json` (the marketplace `ingeotec`) and
  `codex/hooks.json`; Codex has no plugin commands, only skills, so the nine commands
  are rendered by `scripts/codex_commands.py` from the same `commands/*.md`, never
  forked, into `codex/skills/issue-pilot-<name>/SKILL.md`, which is **committed**
  because a plugin is installed as the repository is.  `tests/test_codex_commands.py`
  requires the committed files to be byte for byte what the generator writes: after
  changing a command file, run `python3 scripts/codex_commands.py write --plugin
  codex/skills` and commit the result.  `./install.sh --codex` writes the same skills
  with the toolkit's path baked in, to `${CODEX_HOME:-~/.codex}/skills` (never
  `~/.agents/skills`, which opencode reads too).  **What Codex hooks may and may not
  be relied on for:** only as a convenience (the early refusal of an empty plan or fix,
  the usage guard before tool calls), never for correctness, because they run only
  once the user trusts them; the `plan` and `fix` skills therefore run
  `require_request.py gate` as their first instruction, and the driver measures the
  usage itself.
- **opencode has its own plugin system, not Claude's.**  issue-pilot ships a
  plugin for it, `opencode/index.js` (installed with `opencode plugin add
  git+https://github.com/INGEOTEC/issue-pilot`; `package.json` at the root makes
  the repository a package, `private`, with the version of
  `.claude-plugin/plugin.json`).  It registers the commands as
  `/issue-pilot/<name>` from the same `commands/*.md`, which are never forked or
  edited for it: `scripts/opencode_commands.py` reduces the frontmatter to its
  `description`, bakes the toolkit path in, and adds what differs there (the
  `/issue-pilot/<name>` spelling, the `question` tool, which checks no hook makes)
  from `scripts/prompts/opencode-*.md`.  `./install.sh --opencode` is the
  plain-files route to the same commands and calls the same script, so the two
  cannot drift (`tests/test_opencode_commands.py` pins its output byte for byte);
  the plugin registers nothing while that route's commands directory exists.
  The refusals the prompt hook gives on the other hosts are made, with the
  plugin, by `hooks/require_request.py` itself from the request's real text (its
  hook mode, then `opencode-refusal`), before the model sees the command; with
  the plain files, by `require_request.py gate`, from facts (`--text`, `--force`,
  `--aside`, `--update`) and never from the text.
- **The plugin's hooks decide nothing either.**  A `ctx.permission.hook("evaluate")`
  denies the `question` tool in the sessions of an unattended run, and asks the
  usage guard before tool calls of sessions served by `claude-agent`; a
  `ctx.session.hook("context")` only records which provider a session is on.
  Whether the guard waits, refuses or lets a call through is `hooks/usage-guard.sh`'s
  (the plugin spawns it, asynchronously, and translates exit 2 into a denial; every
  other end lets the call through; an answer of 0 is remembered for 60 seconds, a
  refusal never).  What reads as "served by Claude" for the guard is the explicit
  signal `ISSUE_PILOT_OPENCODE_PROVIDER=claude-agent` (with `ISSUE_PILOT_ENGINE=opencode`):
  without it the guard keeps standing aside for opencode, for every other provider.
  The plugin lives in opencode's server and does not share the driver's environment,
  so a session is known to belong to a run by a **marker file**, written by
  `scripts/engines/opencode.sh` before each non-interactive session (never the
  interview) as `$ISSUE_PILOT_HOME/opencode-sessions/<session id>` with the
  provider in it, removed when the run ends normally and pruned after 30 days;
  `pilot_config.py home` tells the plugin where that directory is.  The driver's own
  `check_usage` and `guard_check` take the same signal from the run's model.
- **The plugin's JavaScript is tested by running it under `node`**, with a fake
  `ctx` (`tests/test_opencode_plugin.py`).  Node.js is a development requirement:
  without a `node` on `PATH` (18 is the lowest the code supports, 22 is what CI
  runs) those tests fail by design, never skip.
  Nothing in the suite starts a real opencode.
- **`tests/test_claude_contract.py` is the list of what Claude Code users get.**
  It is changed only for a deliberate change to Claude Code's behaviour, never to
  make room for another host.  The same goes for the golden prompts it holds.
- The tests never inherit a host marker: `tests/support.py` removes
  `COPILOT_CLI`, `CLAUDECODE`, `OPENCODE`, `CODEX_THREAD_ID`, every `COPILOT_*`,
  `OPENCODE*` and `CODEX_*` and `ISSUE_PILOT_ENGINE` from the environment it hands
  to the scripts, and a test that wants one sets it.  Nothing in the suite starts a
  real `codex`: `tests/stubs/codex` stands in for it.

## The website

The site at https://ingeotec.github.io/issue-pilot/ lives in `quarto/` (pages in
`quarto/index.qmd` and `quarto/pages/`, the navbar in `quarto/_quarto.yml`) and is
published by `.github/workflows/website.yml`. To build or preview it locally you
need [Quarto](https://quarto.org); nothing else, no page runs code:

```bash
quarto render quarto     # writes quarto/_site/, which is not tracked
quarto preview quarto
```

The site is the complete documentation: a user must find everything on it and
never be sent to the README. The README keeps the same content, since it is what
GitHub shows, so a change to what the plugin does, to a setting, to an install or
command line, or to what a host supports has to be made in both, and the two must
say the same about each host (the site may be organised differently, never say
something different). The reference pages are `quarto/pages/configuration.qmd`
(settings and engines), `run.qmd` (how a run behaves, the driver's command line)
and `usage-guard.qmd` (the guard on each host), listed under "Reference" in the
navbar; give a heading an explicit `{#id}` when other pages link to it.

`tests/test_website.py` checks: that the links between pages and their anchors
exist; that no page or navbar entry points at the README or at a README anchor on
GitHub, and that no page uses the word; that every setting in the README's
Configuration table is on the configuration page and every `USAGE_GUARD_*` and
`ISSUE_PILOT_*` variable the README names is somewhere on the site; that the
reference pages are in the navbar; the install lines of the four hosts; that the
home page and the README name the four hosts with their links; that the opencode
spelling of the commands (`/issue-pilot/<name>`) and Codex's (`$issue-pilot-<name>`)
are on the home page and the Usage page; that every setting and variable of the
Codex engine is in the README and on the configuration page; that no page counts
the hosts or the engines wrongly; that no file keeps a stale phrase (the old Copilot CLI link, a capitalised
product name for opencode, a lead that makes issue-pilot a Claude Code plugin
only, a claim about opencode's `question` tool that ignores the plugin); and that
every command in `commands/` is on the Usage page. It also checks that the Use
cases page shows this repository's own `test_command` and that this file names
every optional engine hook the driver calls. It does not check the wording.
Name the hosts as the rest of the documentation does: "Claude Code", "GitHub
Copilot CLI" (then "Copilot CLI"), lower-case "opencode" and "Codex CLI" (then
"Codex"), linked to https://developers.openai.com/codex/cli; only the CLI is
documented as supported, not the desktop app, the IDE extension or Codex Cloud.

GitHub Pages is enabled once, by a maintainer:

```bash
gh api -X POST repos/INGEOTEC/issue-pilot/pages -f build_type=workflow
gh repo edit INGEOTEC/issue-pilot --homepage https://ingeotec.github.io/issue-pilot/
```

Until then the workflow's `deploy` job fails on `main`; the `build` job still
passes.

## Checking the plugin

```bash
claude plugin validate . --strict
```

To exercise a change in Claude Code, load your checkout directly, for one
session, with nothing installed:

```bash
claude --plugin-dir /path/to/issue-pilot
```

It loads the nine commands and both hooks from the checkout as it is, so an edit
is picked up at the next start, with no reinstall and no version bump. If
issue-pilot is also installed from the catalog, both copies are loaded: disable
the installed one while you test (`/plugin disable issue-pilot@ingeotec`, and
`/plugin enable issue-pilot@ingeotec` afterwards). Copilot CLI loads a
checkout as it is, with nothing installed: `copilot --plugin-dir
/path/to/issue-pilot`. For opencode, `./install.sh --opencode` writes the plain
files from a checkout. For Codex CLI, add the checkout as a marketplace and install
the plugin from it:

```bash
codex plugin marketplace add <the path of your checkout>
codex plugin add issue-pilot@ingeotec
```

(The marketplace is named `ingeotec`, as in the README's install line, so remove one
added from `INGEOTEC/issue-pilot` first: `codex plugin remove issue-pilot@ingeotec`,
then `codex plugin marketplace remove ingeotec`.  `codex plugin add` copies the whole
checkout, so an edit is picked up by removing and adding the plugin again.)
`./install.sh --codex` writes the plain files instead.  Every real `codex` command
needs its standard input closed and a time limit, or it can hang:
`perl -e 'alarm 60; exec @ARGV' codex ... </dev/null`.

## Changing a command file

The files in `commands/` are prompts, and they are the only instructions an
unattended session gets. Two habits pay off there:

- Say *why*, not just what. Several of the rules in `scripts/prompts/one.md`
  exist because a run died; the reason is what keeps a later editor from
  removing them. That file is a prompt too, but not a command: the driver reads
  it and fills in `{{ITEM}}` and `{{ROOT}}` itself, so it uses those instead of
  `$ARGUMENTS` and `${CLAUDE_PLUGIN_ROOT}`.
- Refer to scripts as `${CLAUDE_PLUGIN_ROOT}/scripts/...`. `install.sh` rewrites
  that to an absolute path for people who install without the plugin system, and
  a hardcoded path breaks one of the two installations.

## Releasing

1. In the pull request, add a `## [X.Y.Z] - YYYY-MM-DD` section to
   `CHANGELOG.md` and bump `version` in `.claude-plugin/plugin.json`, in
   `package.json` (the opencode plugin's package) **and** in
   `.codex-plugin/plugin.json` (the Codex plugin's manifest). CI checks that they
   agree (`python3 .github/scripts/release.py manifests` runs the same check):
   a version without a changelog section, or a `package.json` or Codex manifest at
   another version, fails the `manifests` job.
2. Merge. The `Release` workflow (`.github/workflows/release.yml`) tags `vX.Y.Z`
   on the merge commit and publishes the GitHub release, titled
   `issue-pilot X.Y.Z`, with that changelog section as its notes. Nothing is done
   by hand.
3. If a version ever ends up without a release (the workflow failed, or it
   predates the workflow), go to Actions → Release → Run workflow and tick
   "backfill": every version of `main` that has no tag is tagged on the commit
   where it first appeared.

When the plugin's `description` in `.claude-plugin/plugin.json` changes, change
the `description` of the `issue-pilot` entry in the same way in
`.claude-plugin/marketplace.json` here (a test requires the two to be equal) and
in the catalog repository, [INGEOTEC/plugins](https://github.com/INGEOTEC/plugins),
with a pull request there (nothing here checks that one).

A change that only touches documentation, tests or other files that are not the
plugin does not need a release: leave the version alone and add no changelog
section, and merging it publishes nothing, since the workflow acts only when the
version changes.

The tool behind the workflow is `.github/scripts/release.py`. `notes`,
`versions`, `pending` and `publish --dry-run` only read, and are safe to run in a
checkout; `publish` without `--dry-run` creates tags and releases for real.
