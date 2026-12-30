<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="quarto/logo/issue-pilot-logo-negative.svg">
    <img src="quarto/logo/issue-pilot-logo.svg" alt="issue-pilot" width="360">
  </picture>
</p>

# issue-pilot

Implements your issues one by one, unattended, on a single branch ready for
review — on GitHub (ending in a pull request), or without it (see [Without GitHub](#without-github)).

`issue-pilot` is a plugin for [Claude Code](https://claude.com/product/claude-code),
[GitHub Copilot CLI](https://docs.github.com/en/copilot/concepts/copilot-surfaces/copilot-cli),
[opencode](https://opencode.ai) and [Codex CLI](https://developers.openai.com/codex/cli)
that turns a list of issues into working,
tested code without requiring supervision. You describe each change as an issue
(on GitHub, or as a markdown file in the project) and answer the questions it has
once, at the start. A run then implements the issues one after another — reading each one, writing the code
and the tests, committing, commenting on the issue, and moving on to the next —
and leaves everything on a single branch, ready for you to review. Your time goes
into deciding what should be built and into reviewing the result, not into
supervising the work in between.

Website: https://ingeotec.github.io/issue-pilot/ — the complete documentation,
with the same content as this file organised in pages (install, usage, configuration,
how a run behaves, the usage guard, working without GitHub), and also use cases
and a table comparing the plugin with the plan mode of each host.

**Plan with one model, implement with another.** You write the plan with
`/issue-pilot:plan`, in your ordinary conversation of whichever host you use, so
it uses the model you have selected there — typically the most capable one, since
planning is where the decisions are made and it is short. The implementation,
started with `/issue-pilot:run`, does not use that model: every autonomous
session always uses the model and effort that `.issue-pilot.json` names for the
engine that runs it — `model` and `effort` for Claude Code (`sonnet` and `high`
by default), `copilot_model` and `copilot_effort` for Copilot CLI,
`opencode_model` and `opencode_effort` for opencode, `codex_model` and
`codex_effort` for Codex CLI — and the engine can be a
different CLI from the one you planned in (`--engine`). The most capable model is
spent on the plan, and a more economical one on the long, unattended part.

**How this differs from a plan mode.** Each of the four hosts already separates
planning from doing: [Claude Code](https://code.claude.com/docs/en/permission-modes) has a plan mode, [GitHub Copilot CLI](https://docs.github.com/en/copilot/concepts/copilot-surfaces/copilot-cli) has a plan mode, [opencode](https://opencode.ai/docs/agents) has a Plan
agent that explores and plans without editing project files, and [Codex CLI](https://developers.openai.com/codex/cli/slash-commands#switch-to-plan-mode-with-plan)
has a `/plan` mode that proposes a plan before the work starts. A plan made in
any of them can be carried out in the same conversation. issue-pilot extends that
to work that is long, spans several issues and runs with nobody present: the plan
is an issue that can be read, edited and reviewed by others and implemented days
later, every question is asked before the run starts, each session's state is kept
on disk, and what is left at the end is a commit per issue on one branch. For a
small change that the person wishes to follow as it is made, a plan mode is the
better tool. The website has the
[comparison in a table](https://ingeotec.github.io/issue-pilot/#plan-mode).

**It works for documents as well as code.** The only condition is a command that
checks the work, the `test_command` in `.issue-pilot.json`: a LaTeX article that
compiles, a Quarto book that renders, a site that builds.

## Where it runs

issue-pilot works in four hosts, and any of the four can also be the *engine*
that runs the unattended sessions (see [Choosing the engine](#choosing-the-engine)).

| Host | Installed with | Commands | Engine it selects by default | What guards the usage |
|---|---|---|---|---|
| [Claude Code](https://claude.com/product/claude-code) | [`/plugin install`](#claude-code), as a plugin, or as plain files | `/issue-pilot:plan` | `claude` | The 5-hour and weekly usage windows |
| [GitHub Copilot CLI](https://docs.github.com/en/copilot/concepts/copilot-surfaces/copilot-cli) | [`copilot plugin install`](#github-copilot-cli) | `/issue-pilot:plan` | `copilot` | The plan's monthly AI-credit budget |
| [opencode](https://opencode.ai) | [`opencode plugin add`](#opencode), or plain files | `/issue-pilot/plan` | `opencode` | With the plugin, the Claude windows for `claude-agent` models; nothing for any other provider |
| [Codex CLI](https://developers.openai.com/codex/cli) | [`codex plugin add`](#codex-cli), or plain files | `$issue-pilot-plan` | `codex` | The plan's five-hour and weekly windows, read through `codex` |

This README writes the commands as `/issue-pilot:<name>`; in opencode they are
spelled `/issue-pilot/<name>`, with a `/`, and in Codex they are skills, typed
`$issue-pilot-<name>` followed by the request. See [the usage guard](#the-usage-guard)
for what each host measures.

## Where it works

issue-pilot needs a git repository and nothing else; which of the cases below
you are in decides where the issues live and how a finished run lands.

| The project's git | Where issues live (`tracker`) | How a run lands (`landing`) | Needs `gh` |
|---|---|---|---|
| GitHub | `github` | `pull_request` | yes |
| A server of your own (Gitea, GitLab, bare ssh) | `local` | `merge`, `push` or `branch` | no |
| Overleaf's git (a single branch) | `local` | `merge` | no |
| No remote at all | `local` | `merge` or `branch` | no |

The two settings are independent, so mixed setups exist (GitHub issues with
`landing: merge`, local issues with a GitHub pull request); `gh` is needed
whenever either one is GitHub's. `/issue-pilot:init` detects the case and asks.
The details are in [Without GitHub](#without-github).

Implementing several issues one after another, with nobody present, runs into
three problems that no amount of prompting fixes. issue-pilot is the three
answers.

**A long run has to forget.** Issue #170 does not need the conversation that
implemented #165, and carrying it costs context that the actual work needs. But
issue #166 *does*, because it was written as a continuation of #165. issue-pilot
decides this before the run starts, deterministically, from what the issues say
about each other — a `#N` mention in either direction means they share a
conversation, anything else starts clean. It is not a judgement the model makes
mid-run, so it is the same every time and you can read it off the plan.

**A long run has to survive its own sessions dying.** In a non-interactive
session (`claude -p`, `copilot -p`, `opencode run`, `codex exec`), ending a turn ends the
process, and every background job with it. A session that ends
its turn to "wait for the download to finish" takes finished, green,
uncommitted work down with it. issue-pilot keeps the plan, the answers you gave up front,
the per-issue status and the commits in a state file on disk, retries a session
that died mid-task by *continuing* it rather than restarting it, and tells apart
a session that crashed from one that declared a real blocker — only the second
stops the run.

**A long run has to fit in your usage window.** A bundled hook measures what the
run spends every few minutes. With Claude Code that is your 5-hour and weekly
windows: over the 5-hour threshold it sleeps until the window resets, so the run
pauses instead of hitting a hard limit mid-issue, and the weekly window cannot be
waited out, so over *its* threshold it halts the run cleanly and tells you when
to come back. With Copilot CLI it measures the plan's monthly AI-credit budget,
with opencode the same Claude windows when the model is a `claude-agent` one
(any other provider has no reading), and with Codex CLI the plan's five-hour and
weekly windows, read through the `codex` binary and measured by the driver between
sessions; see [the usage guard](#the-usage-guard).

---

## Install

Install it in the host you use: [Claude Code](#claude-code), [GitHub Copilot
CLI](#github-copilot-cli), [opencode](#opencode) or [Codex CLI](#codex-cli). The
unattended run is executed by an engine (`claude`, `copilot`, `opencode` or
`codex`), which by default is the
CLI you typed `/issue-pilot:run` in, so the requirements below say what each
engine needs.

**Requirements.** What every install needs: `git`, `python3` (3.10+, standard
library only), `curl`, and the [GitHub CLI](https://cli.github.com) authenticated
(`gh auth login`) unless the project uses no GitHub at all (`tracker` `local` and
a `landing` other than `pull_request`). And the CLI of the engine that runs the
sessions, on the machine that runs them:

- **`claude`**: credentials that a `claude` started by the driver can find by
  itself, because the driver launches one per issue. The ordinary way is to have
  logged in with `claude` in a terminal on that machine (`claude login`), which
  stores the login in the macOS Keychain, or in `~/.claude/.credentials.json`
  elsewhere. On a machine where an interactive login is not practical (a remote,
  ssh-only one), run `claude setup-token` once and export
  `CLAUDE_CODE_OAUTH_TOKEN` (or set `ANTHROPIC_API_KEY`). A login that exists only
  inside a running session is not enough, since the driver does not inherit that
  session's token. The driver checks this before starting and stops with a message
  naming these options if it finds none.
- **`copilot`**: `copilot` on the `PATH`, and logged in. The driver checks that it
  is installed, not that it is logged in: a session that cannot authenticate
  changes nothing, and the run stops after two such sessions.
- **`opencode`**: `opencode` on the `PATH` (or in `~/.opencode/bin`, where its
  installer puts it), and a provider with a model behind it (`opencode models`
  lists them). The driver checks that it is installed, not that a provider is
  logged in. Its [Claude Agent provider](https://opencode.ai/docs/claude-agent)
  runs the models through a Claude Code login on the same machine, and is not
  required.
- **`codex`**: `codex` on the `PATH`, and logged in. The driver checks that it is
  installed, not that it is logged in: a session that cannot authenticate changes
  nothing, and the run stops after two such sessions.

### Claude Code

A [Claude Code plugin](https://code.claude.com/docs/en/plugins/overview):

```
/plugin marketplace add INGEOTEC/plugins
/plugin install issue-pilot@ingeotec
```

The `ingeotec` catalog (marketplace) lives in
[INGEOTEC/plugins](https://github.com/INGEOTEC/plugins), which also offers
INGEOTEC's other plugins; the part after the `@` is that catalog, not the GitHub
organisation. Plain `/plugin install issue-pilot` also works as long as no other
marketplace you have added offers a plugin of that name. If you added
`INGEOTEC/issue-pilot` as a marketplace, that catalog was removed in 0.16.1 and
no longer offers anything: see
[Moving from the old catalog](#moving-from-the-old-catalog).

Restart Claude Code, then configure the repository you want to use it on:

```
/issue-pilot:init
```

By default init keeps `.issue-pilot.json` out of git, in this clone only, because
it holds the models each person runs on. If you choose to version it, it lands on
the repository's base branch through a pull request, and init offers to merge it
right away.

Prefer plain files under `~/.claude`, or on an older Claude Code without
`/plugin`? Clone the repository and run the installer instead — it puts the
commands in `~/.claude/commands/issue-pilot/`, so they are invoked by exactly
the same names:

```bash
git clone https://github.com/INGEOTEC/issue-pilot
cd issue-pilot
./install.sh --hook      # --hook also registers the usage guard
```

### GitHub Copilot CLI

issue-pilot is also a [GitHub Copilot CLI plugin](https://docs.github.com/en/copilot/concepts/customizations/plugins):
it installs from the same `ingeotec` catalog, in
[INGEOTEC/plugins](https://github.com/INGEOTEC/plugins), and the commands keep
their `/issue-pilot:<name>` names. To try it from a clone, without installing anything:

```bash
git clone https://github.com/INGEOTEC/issue-pilot
copilot --plugin-dir ./issue-pilot
```

To install it:

```bash
copilot plugin marketplace add INGEOTEC/plugins
copilot plugin install issue-pilot@ingeotec
```

What it does there: all nine commands (`/issue-pilot:plan`, `init`, `status`,
`usage`, `fix`, `close`, `pr`, `bug`, and `run`, whose asking half is interactive and
whose doing half is the unattended run). The plugin's prompt hook tells Copilot
where the plugin lives and repeats the refusals (an empty `/issue-pilot:plan`,
say) as an instruction, because Copilot does not block a prompt the way Claude
Code does. The autonomous run started from Copilot CLI is driven by `copilot`
itself (see [Choosing the engine](#choosing-the-engine)), with its own model
settings. The usage guard protects a Copilot run's monthly AI-credit budget; what
it cannot do is read Copilot's Session and Weekly rate limits in advance, so it
recognises those only when they are hit (see
[the usage guard on Copilot CLI](#on-copilot-cli)).

### opencode

[opencode](https://opencode.ai) has [plugins](https://opencode.ai/docs/plugins) of
its own (JavaScript modules, which are not Claude Code's), and issue-pilot ships
one: install it from this
repository, in any terminal, with no clone:

```bash
opencode plugin add git+https://github.com/INGEOTEC/issue-pilot
```

opencode unpacks the repository, writes the plugin into its configuration
(`~/.config/opencode/opencode.json`, or under `$XDG_CONFIG_HOME` when that is set)
and the plugin registers the nine commands from the same `commands/*.md` as the
other hosts, using the toolkit in the package it was unpacked from. Open a new
opencode session, then configure the repository and plan:

```
/issue-pilot/init
/issue-pilot/plan <what you want built>
```

The plugin needs `python3`, `git` and, for GitHub projects, `gh` on the `PATH`
of the opencode server (opencode runs plugins in its background service, whose
environment is not that of the terminal you typed in). Nothing is published to
npm: the plugin is installed from the git repository.

In opencode the commands are spelled **with a `/`**, not a `:` —
`/issue-pilot/run`, `/issue-pilot/status`, and so on — because opencode names a
command in a subdirectory that way (and has built-in `/init` and `/review` of its
own). The messages and the documentation still write `/issue-pilot:plan`; the
commands tell opencode to say `/issue-pilot/plan` to you.

**As plain files, without the plugin system.** From a clone, the way
`./install.sh` is the alternative to the plugin for Claude Code:

```bash
git clone https://github.com/INGEOTEC/issue-pilot
cd issue-pilot
./install.sh --opencode
```

That copies the toolkit to `~/.claude/issue-pilot/lib` (the same copy the Claude
Code installer uses; `ISSUE_PILOT_HOME` moves it) and writes the same nine
commands to `~/.config/opencode/commands/issue-pilot/` (`$XDG_CONFIG_HOME/opencode/...`
when that is set). `--hook` and `--opencode` do not go together: that route
registers no hooks. **Do not combine the two routes**: while the commands
directory exists the plugin registers none of its own (it says so on opencode's
standard error), so switching means `./install.sh --opencode --uninstall` first;
the installer prints a note when your opencode configuration already names the
plugin.

opencode needs a provider with a model behind it (`opencode models` lists what
you have). A convenient one when Claude Code is already installed and logged in
on the machine is opencode's
[Claude Agent provider](https://opencode.ai/docs/claude-agent), which runs the
models (`claude-agent/sonnet`, `claude-agent/haiku`, ...) through that local
Claude Code login. It is not required: the engine works with any provider
opencode has a model for, and a local one needs no login at all.

What differs in opencode, and what stands in for it:

- **The refusals** that the prompt hook gives in Claude Code (an empty
  `/issue-pilot/plan`, a plan while a run is open (without `--aside`), a fix with nothing to fix) are
  given, with the plugin, before the model sees the command: the plugin asks
  `hooks/require_request.py` about the request's real text and, on a refusal,
  sends the model an instruction to reply with that message and stop, as under
  Copilot. With the plain files the installed `plan` and `fix` commands run
  `python3 ~/.claude/issue-pilot/lib/hooks/require_request.py gate <plan|fix>`
  as their first instruction, which only knows whether there was text. Either
  way it is an instruction a model could argue with; the verdict itself is
  computed by the same code in every host.
- **Hooks, with the plugin.** The plugin denies the `question` tool in the
  sessions of an unattended run (it is the one thing a run could hang on) and runs
  the usage guard before tool calls of sessions whose model is a `claude-agent`
  one (see [the usage guard on opencode](#on-opencode)). With the plain-files
  install there are no hooks at all: the guard does not run and `question` is
  only discouraged by the prompt.
- **The autonomous run** started from opencode is driven by `opencode run` (see
  [Choosing the engine](#choosing-the-engine)), with its own model settings.

What was measured on opencode v2.5.1: that a plugin's command named
`issue-pilot/<name>` is listed and runs, and sends the model exactly the text the
plugin passes, and that a command file in a subdirectory is named the same way.
Typing `opencode run "/issue-pilot/plan ..."` does not run a command (the model
gets the literal text): the commands are for the interactive session.

### Codex CLI

[Codex CLI](https://developers.openai.com/codex/cli) has a plugin system of its
own, and issue-pilot ships a plugin for it. It installs from the same `ingeotec`
catalog as for the other hosts, in
[INGEOTEC/plugins](https://github.com/INGEOTEC/plugins), so the install id is the
same too; in any terminal, with no clone:

```bash
codex plugin marketplace add INGEOTEC/plugins
codex plugin add issue-pilot@ingeotec
```

Open a new Codex session, then configure the repository and plan:

```
$issue-pilot-init
$issue-pilot-plan <what you want built>
```

Codex has no plugin commands, only skills, so each of the nine commands is a skill
named `issue-pilot-<name>`, generated from the same `commands/*.md` as the other
hosts' commands (`codex/skills/`, which is committed). You type `$` and its name,
followed by the request: `$issue-pilot-plan <what you want built>`,
`$issue-pilot-run 165 166`. The messages and the rest of this documentation still
write `/issue-pilot:plan`; read it as `$issue-pilot-plan` there.

The skills run the toolkit's scripts from the shell Codex gives its commands, so
`python3`, `git` and, for GitHub projects, `gh` have to be on that shell's `PATH`.

**As plain files, without the plugin system.** From a clone, the way `./install.sh`
is the alternative to the plugin for Claude Code:

```bash
git clone https://github.com/INGEOTEC/issue-pilot
cd issue-pilot
./install.sh --codex
```

That copies the toolkit to `~/.claude/issue-pilot/lib` (the same copy the other
plain-files installers use; `ISSUE_PILOT_HOME` moves it) and writes the same nine
skills to `~/.codex/skills/` (`$CODEX_HOME/skills` when that is set), never to
`~/.agents/skills`, which opencode reads too. `--hook` and `--codex` do not go
together, nor do `--opencode` and `--codex`: that route registers no hooks in
Codex (the plugin has them) and one call installs one route. Choose one of the two
Codex routes rather than both.

The unattended run needs `codex` logged in on the machine that runs it; see
[Requirements](#install). Only Codex CLI is documented as supported, not the
desktop app, the IDE extension or Codex Cloud.

What differs in Codex, and what stands in for it:

- **Questions come as one plain-text message.** issue-pilot relies on no Codex
  question tool: where the other hosts ask with their question tool, the command
  asks every question in a single plain-text message, numbered, and waits for your
  reply.
- **The hooks run only once you trust them.** The plugin ships hooks (the early
  refusal of an empty `$issue-pilot-plan` or `$issue-pilot-fix`, and the usage guard
  before tool calls), but Codex runs a hook only after the user trusts it. Nothing
  here depends on them: without that trust the commands still refuse by themselves
  (the `plan` and `fix` skills run the check as their first instruction, a
  decision made by the same code as in every host), and an unattended run is still
  protected by the driver, which measures the usage between sessions (see
  [the usage guard on Codex CLI](#on-codex-cli)). With the plain-files install no
  hook is registered at all.
- **An unattended Codex session runs sandboxed**: the `workspace-write` sandbox,
  with network on, the run's state directory and the repository's git directory
  writable (so that `git commit` and `git push` work) and approvals never asked.
  No `--dangerously-…` flag is used, and the sandbox is never turned off.
- **The autonomous run** started from Codex is driven by `codex exec` (see
  [Choosing the engine](#choosing-the-engine) and
  [Codex as the engine](#codex-as-the-engine)), with its own model settings.

### Moving from the old catalog

Until 0.12.0 this repository was itself the `ingeotec` catalog; the catalog now
lives in [INGEOTEC/plugins](https://github.com/INGEOTEC/plugins). The install id,
`issue-pilot@ingeotec`, does not change. Since two catalogs with the same name
cannot be added at once, whoever added `INGEOTEC/issue-pilot` as a marketplace
switches as follows. The old catalog, which this repository kept for a transition
period, was removed in 0.16.1: a marketplace added from `INGEOTEC/issue-pilot` no
longer offers anything and no longer updates, in Claude Code, Copilot CLI and
Codex CLI alike, so the commands below are how to switch.

In Claude Code:

```
/plugin marketplace remove ingeotec
/plugin marketplace add INGEOTEC/plugins
/plugin install issue-pilot@ingeotec
```

Removing a catalog uninstalls the plugins installed from it, hence the
reinstall. Restart Claude Code afterwards.

In GitHub Copilot CLI, in a terminal:

```bash
copilot plugin uninstall issue-pilot@ingeotec
copilot plugin marketplace remove ingeotec
copilot plugin marketplace add INGEOTEC/plugins
copilot plugin install issue-pilot@ingeotec
```

Copilot CLI refuses to remove a catalog while a plugin from it is installed,
hence the uninstall first. Start a new Copilot CLI session afterwards.

In Codex CLI, whoever added `INGEOTEC/issue-pilot` as a marketplace (0.16.0
shipped a catalog for it, and Codex also reads the Claude Code one), in a
terminal:

```bash
codex plugin remove issue-pilot@ingeotec
codex plugin marketplace remove ingeotec
codex plugin marketplace add INGEOTEC/plugins
codex plugin add issue-pilot@ingeotec
```

The plugin goes first, then its marketplace, the same order as in
[Uninstall](#uninstall). Open a new Codex session afterwards.

opencode does not use catalogs, so nothing changes there. None of this touches the
run state and logs under `ISSUE_PILOT_HOME` or the `.issue-pilot.json` of each
repository.

## Update

Plugin install in **Claude Code**: refresh the marketplace before updating, since
`/plugin update` only acts when the version in `plugin.json` has changed —
otherwise it has nothing to do.

```
/plugin marketplace update ingeotec
/plugin update issue-pilot@ingeotec
```

Restart Claude Code afterwards: the commands and hooks are loaded at start-up.
If you added `INGEOTEC/issue-pilot` as the marketplace, it no longer updates: see
[Moving from the old catalog](#moving-from-the-old-catalog).

Plugin install in **GitHub Copilot CLI**: the same two steps, for the same reason
(the update only acts when the version in `plugin.json` has changed, so the
marketplace catalog is refreshed first), typed in a terminal:

```bash
copilot plugin marketplace update ingeotec
copilot plugin update issue-pilot@ingeotec
```

Start a new Copilot CLI session afterwards: the commands and hooks are loaded at
start-up. `copilot plugin list` shows the installed version as
`issue-pilot@ingeotec (vX.Y.Z)`.

Plugin install in **opencode**:

```bash
opencode plugin check     # which package plugins have an update
opencode plugin update    # updates the outdated ones; a configured target narrows it
```

Open a new opencode session afterwards, since the commands are read at start-up.

Plain-files install in **opencode**: pull the checkout and re-run the installer. It
replaces the commands in `~/.config/opencode/commands/issue-pilot/` and the toolkit
copy, and starts no opencode session; open a new opencode session afterwards.

```bash
git pull
./install.sh --opencode
```

Plugin install in **Codex CLI**: `codex plugin marketplace upgrade` refreshes the
marketplace. What that does to a plugin that is already installed was not measured,
so to be sure of the new version remove the plugin and add it again:

```bash
codex plugin marketplace upgrade
codex plugin remove issue-pilot@ingeotec
codex plugin add issue-pilot@ingeotec
```

Open a new Codex session afterwards, since the skills are read at start-up.

Plain-files install in **Codex CLI**: pull the checkout and re-run the installer. It
replaces the skills in `~/.codex/skills/` and the toolkit copy, and starts no Codex
session; open a new Codex session afterwards.

```bash
git pull
./install.sh --codex
```

Plain-files install in Claude Code: pull the checkout and re-run the installer, with `--hook`
again if you registered the hooks the first time. It overwrites the copy under
`~/.claude/issue-pilot/lib` and the commands in `~/.claude/commands/issue-pilot/`,
and rewrites the hook entries in `settings.json` in place, keeping a
`.issue-pilot.bak`:

```bash
git pull
./install.sh --hook
```

None of these paths touches `.issue-pilot.json` in your repositories or the run
state under `ISSUE_PILOT_HOME`, so a run in progress survives an update of the
tooling, in Copilot CLI, opencode and Codex CLI as in Claude Code. Iterating on a local checkout at an unchanged version is a different
problem, covered in **Developing**.

## Uninstall

The plugin commands below apply to issue-pilot installed from the `ingeotec`
catalog in [INGEOTEC/plugins](https://github.com/INGEOTEC/plugins). A marketplace
named `ingeotec` that was added from the removed old catalog is taken off the same
way, with the same commands.

Plugin install in Claude Code:

```
/plugin uninstall issue-pilot@ingeotec
/plugin marketplace remove ingeotec   # only if you do not want the marketplace either
```

Removing the `ingeotec` catalog also uninstalls every plugin installed from it,
including INGEOTEC's other plugins, so the second line is only for when you want
none of them; on its own it also removes issue-pilot. Restart Claude Code
afterwards.

Plugin install in GitHub Copilot CLI:

```bash
copilot plugin uninstall issue-pilot@ingeotec
copilot plugin marketplace remove ingeotec   # only if you do not want the marketplace either
```

Run the lines in this order: Copilot CLI refuses to remove a catalog while a
plugin from it is installed. Removing the `ingeotec` catalog also removes
INGEOTEC's other plugins. Start a new Copilot CLI session afterwards.

Plain-files install, from the checkout:

```bash
./install.sh --uninstall
```

which removes `~/.claude/issue-pilot/lib` and `~/.claude/commands/issue-pilot`
(only the commands, with a note saying the toolkit was left, while the opencode
commands in `~/.config/opencode/commands/issue-pilot` or the Codex skills in
`~/.codex/skills` still use it).

Plugin install in opencode:

```bash
opencode plugin remove git+https://github.com/INGEOTEC/issue-pilot
```

(the same specifier it was added with), and a new opencode session afterwards.

Plain-files install in opencode, from the checkout:

```bash
./install.sh --opencode --uninstall
```

which removes `~/.config/opencode/commands/issue-pilot`, says so, and leaves the
toolkit in `~/.claude/issue-pilot/lib` while the Claude Code commands in
`~/.claude/commands/issue-pilot` still use it (it removes it otherwise). It works the
same the other way round: `./install.sh --uninstall` keeps the toolkit while the
opencode commands exist, so removing both takes both commands.

Plugin install in Codex CLI, in this order (the plugin first, then its marketplace):

```bash
codex plugin remove issue-pilot@ingeotec
codex plugin marketplace remove ingeotec   # only if you do not want the marketplace either
```

Removing the `ingeotec` catalog also removes INGEOTEC's other plugins, so the
second line is only for when you want none of them, as in the other hosts. Start a
new Codex session afterwards.

Plain-files install in Codex CLI, from the checkout:

```bash
./install.sh --codex --uninstall
```

which removes the `issue-pilot-*` skills it wrote to `~/.codex/skills` (only
directories that hold a `SKILL.md`, and nothing else in that directory), says how
many, and leaves the toolkit in `~/.claude/issue-pilot/lib` while the Claude Code
commands or the opencode commands still use it (it removes it otherwise).

**What is left behind**, because nobody discovers this on their own:

- Plain-files install only: the hook entries that `./install.sh --hook` added to
  `~/.claude/settings.json` — the `PreToolUse` usage guard and the
  `UserPromptSubmit` request check — have to be removed by hand. A plugin
  install, in Claude Code or in Copilot CLI, carries its hooks in the plugin's
  own `hooks/hooks.json`, and uninstalling the plugin removes them. The Codex
  plain-files install registers no hooks, so it leaves none.
- Every install: the run state and logs under `ISSUE_PILOT_HOME`
  (`~/.claude/issue-pilot` unless `ISSUE_PILOT_HOME` or `CLAUDE_CONFIG_DIR` says
  otherwise, holding `state/` and `logs/`, also when the runs were started from
  Copilot CLI, opencode or Codex CLI) are deliberately kept; delete them yourself once no run matters.
- Every install: `.issue-pilot.json` in each repository is a project file that
  none of these install paths touches.

Uninstalling does not stop a run in progress — the detached driver is a
process of its own — so finish or kill it first.

## The loop

```
  /issue-pilot:init        ->  .issue-pilot.json, once per repository
              |
  /issue-pilot:plan  ->  a well-formed issue (on GitHub, or a file)
              |
  /issue-pilot:run 165 166 170
              |
      the asking: your session reads every issue and asks you everything it
              needs, once, and writes the answers to disk.  Then it starts the
              run in the background and hands you back the prompt.
              |
      the doing: one issue at a time, unattended.  Fresh conversation when the
              plan says the issue is independent; resumed when it is not.
              Implement -> test -> commit -> comment -> mark done.
              |
              |    `--->  /issue-pilot:status  ->  where the run is right now,
              |                  from any session, while it runs
              |
   the review: /issue-pilot:fix <what you found>  ->  correct it on the same
              branch, as many times as review turns anything up (optional;
              also once the pull request is open, if its CI fails)
              |
     the close: /issue-pilot:pr  ->  one pull request, Closes #165 #166 #170
              (or, without GitHub, the run landed the way `landing` says)
              |
              |  (only if the base branch is not the repository's default one)
              v
  /issue-pilot:close  ->  the issues closed by hand, after the merge
```

Start once per repository, by saying what this project's tests are:

```
/issue-pilot:init
```

That is not optional — nothing else runs without `.issue-pilot.json`. It
inspects the project, proposes a configuration, and asks you to confirm it. The
proposal is often nearly right and occasionally wrong in a way only a person
notices: a repository whose tests live in `tests/test_*.py` but are written with
`unittest` gets offered `pytest -q`. Everything else starts from the base branch
as it is on origin, so init never commits the file locally. It recommends keeping
the file out of git, on GitHub too, and then there is nothing to land. If you
choose to version it, on GitHub init opens a pull request against the base branch
with the configuration and offers to merge it right away; if you decline, or
GitHub wants a review first, `/issue-pilot:plan` and `/issue-pilot:run` refuse
until it is merged and the base pulled. In a project with a git of its own, init
asks the extra questions of [Without GitHub](#without-github) and, if you version
the file, commits it straight to the base branch.

Then write the issue:

```
/issue-pilot:plan add a --format flag to the export command
```

The request is not optional, and that is enforced by a hook rather than asked
for: `/issue-pilot:plan` with nothing after it is refused before it
reaches the model. The plan is written from what you say; a plan produced from
an empty request would be a guess at what you might have wanted, which is the
one thing this workflow exists to rule out.

That session puts the repository on the base branch, at the tip origin has for
it, and reads your code there (with `--aside`, it reads it in a separate tree of
the base branch and leaves your working tree where it is). It asks everything it cannot settle with a
sensible default — in one batch, not one question at a time — and opens an
issue with the sections the autonomous side knows how to read: context, scope
(including what is *out* of scope), implementation plan, acceptance criteria,
tests, the defaults it decided, and the commit the plan was read against. It
prints the command to implement it.

Then run it:

```
/issue-pilot:run 165 166 170
```

That session puts the repository on the base branch again, at origin's tip,
and reads each issue against it — including what has landed on the base branch
since the issue was planned, when anything has. It asks you everything the run
will need — in one batch — and then puts the run in the background and gives
you the prompt back. It takes hours, and it is designed to proceed unattended.

Check on it at any time, from any session:

```
/issue-pilot:status
```

```
repository : /home/you/project
branch     : issues-165-166-170 (off develop at 3c9d1e2f0)
model      : sonnet, effort high

 + #165    done     fresh=True  depends=-        attempts=1 commit=a1b2c3d4e
     Extract the reader into its own module
 + #166    done     fresh=False depends=#165     attempts=2 commit=9f8e7d6c5
     Use the new reader in the CLI
 . #170    pending  fresh=True  depends=-        attempts=0
     Add a --format flag to the export command

pending: #170
```

## How the run behaves

**All the asking happens before the run starts.** Everything after it has nobody
to answer, so `/issue-pilot:run` reads every issue in the list, reads
`CLAUDE.md` and the code, and asks all of its questions at once, in the session
you are sitting in. The answers go to a file and are passed to every autonomous
session as `--notes` — they are the only thing that survives the clearing between
issues. The file is `state/notes/<slug>-<branch>.txt`, per repository (the slug is
the one in the run state's name); `pilot_config.py notes-file --fresh <issues>`
prints that path after emptying it, so a file left by an earlier run, in this
repository or another, is never mistaken for this run's. `--fresh` also removes
the old-format `state/issues-notes-*.txt` files, and nothing else.

**The run itself is detached.** It is started with `--detach`, in a session of
its own, so it outlives both the tool call that started it and the conversation
it was started from. It returns once the driver has initialised the run (the
state file is this run's, so a `wait` or a status started right after cannot
read the previous run's) and fails, with the tail of the log, if the driver dies
first; it stops waiting after `ISSUE_PILOT_DETACH_TIMEOUT` seconds (120 by
default, `0` to not wait) and says the driver is still starting. You get the
branch and a log path back, and follow it with `/issue-pilot:status`. The driver
launched is recorded in `state/issues-driver-<slug>.json`, which is what `wait`,
`quick` and `report` look at. Started from a terminal instead, the
driver can conduct the interview itself; that is the only path that needs a TTY.

**The conversation is told when the run stops.** Right after detaching,
`/issue-pilot:run` and `/issue-pilot:fix` start `issues_state.py wait` as a
background command. It checks once a minute whether the driver is still alive
and costs no model turns while it is; when the driver stops, it sends a desktop
notification (`notify-send`, or `osascript` on macOS, when either is there) and
the conversation is woken up once, with the full report, to say what finished or
what blocked. If the conversation is closed first, the wait dies with it, which
is harmless: `/issue-pilot:status` still answers. Set `"watch": false` in
`.issue-pilot.json`, or `ISSUE_PILOT_WATCH=0`, to turn it off.

**Conversations are addressed by id.** Dependent issues and retries go back to
the run's own conversation, recorded in the state — never to "the most recent
conversation in this directory", which during a run is whichever one you opened
last to look at the status. Opening your CLI in the repository while a run is
going is safe.

**The branch starts from origin, always.** One branch for the whole run, named
from the issue list (`issues-165-166-170`), cut by the driver right before the
first issue from the base branch **as it is on origin**: the base branch is
checked out, fetched and fast-forwarded first, every time. Whatever you had
checked out does not come into it. A local base branch with commits origin does
not have stops the run rather than being reset — those are somebody's unpushed
work — and the driver lists them. `--from-head` is the deliberate exception.
Never one branch per issue, and never a pull request per issue.

**And you stay on it.** When the run finishes — and after a `--resume` or a
`--fix` — the driver leaves the run branch checked out: the next step is
reviewing the work, and that is where it is. `/issue-pilot:pr` is what goes back
to the base branch, after opening the pull request or landing the run (with
`--pr`, the driver only does so once either is recorded; a failed one leaves you
on the work),
and `/issue-pilot:close` pulls the merge and deletes the local run branch once
everything on it is on origin. A run that stops early — a blocker, a session
that kept dying — stays on its branch too, where the unfinished work is.

**Planning happens on the same code, and the issue remembers which.**
`/issue-pilot:plan` puts the repository on the base branch at origin's
tip before it reads anything (with `--aside`, it reads origin's tip in a separate
tree instead, and leaves your working tree alone) — not on the feature branch you
happened to be on — and ends the issue with the commit the plan was read against. Days later,
`/issue-pilot:run` reads that commit back and lists what has landed on the
base branch since, and which files it touched, so a plan that names a file
that has moved or a behaviour another change already altered is caught in the
one session that still has somebody to ask.

**The model.** Every autonomous session runs on the model and effort level in
`.issue-pilot.json` for its engine, never on whatever the session that started
the run happens to be using: `model` and `effort` (`sonnet` and `high` by default)
on the Claude engine, `copilot_model` and `copilot_effort` on the Copilot engine
and `opencode_model` and `opencode_effort` on the opencode engine and `codex_model` and
`codex_effort` on the Codex engine, which `/issue-pilot:init` asks for when it
finds Copilot CLI, opencode or Codex CLI; see
[Choosing the engine](#choosing-the-engine).

**Retries.** A session that ends without marking its issue done has almost never
hit a blocker — it died mid-task. The driver resumes that same conversation, so
it picks up its own context and whatever is already on disk, up to
`max_attempts` times. It gives up early if two consecutive attempts leave the
working tree byte-identical: more sessions will not help.

**Blocking is explicit.** A session that finds a real blocker calls
`issues_state.py block`. *That* stops the run, without retries, with the commits
of the issues that did finish left intact, nothing landed and no pull request
opened. Ending a
turn quietly is not a way to give up.

**Resuming.** `issues_run.sh --resume` reopens the blocked issue and hands it out
again — one retry per invocation, so a persistently failing issue still stops the
run instead of looping. It does not ask the questions again: the answers
are already in the state.

**Review fixes.** Between a finished run and `/issue-pilot:pr` there is
usually a review of the branch. A finding from it is not an issue of its own — it
is not necessarily about any one of the run's issues, and pinning it on one
arbitrarily loses the rest — so `/issue-pilot:fix <what you found>` records it
as a plan item of its own (`fix-1`, `fix-2`, ...) directly in the run state,
and `issues_run.sh --fix` applies it on the same branch, retried and blocked
exactly like an issue. It names the issues it corrects when that is obvious
from the review, and starts a clean conversation when it does not — the same
deterministic rule `issues_plan.py` uses for issues. It lands with the run
(in the same pull request, in its own section, with no `Closes`, when the run
ends in one; there is no issue to close). A finished run's state refuses to be started over with the same issue
list precisely so this is the way back in, not a rerun.

**A plan is refused while a run is open, unless `--aside`.** `/issue-pilot:plan` checks out the base
branch and writes the plan against code that does not have the work of a run
waiting on its own branch (or, with a driver still running, checks out another
branch under it). So while a run has a state and has not landed — no pull
request, merge, push or branch recorded — a hook refuses the plan, with text or
`--update <n>`, names the run's branch and points at `/issue-pilot:fix` (to add
to a finished run), `/issue-pilot:pr` (to land it, and plan afterwards) or
`/issue-pilot:status` (while it is under way). `/issue-pilot:plan --force <text>`
goes past it, for planning something unrelated on purpose or when the run was
abandoned; `--force` alone is still an empty request. To plan now without
waiting and without touching the run, `/issue-pilot:plan --aside <text>` (or
`--aside --update <n>`) plans in a separate tree instead: a detached `git
worktree` of the base branch at origin's tip, kept inside the git directory,
created for the plan and removed at its end, so the run's working tree and branch
stay exactly as they were. The plan is made under the same rules (read against
that commit, stamped with it, the issue created and, for a versioned local
tracker, committed on the base branch and pushed); it also works with no run
open. `--aside` is opt-in, not a replacement for waiting, and does not change
what `--force` means (with both, `--aside` decides where the plan is made);
`--aside` alone is still an empty request. A tree left by an earlier plan that
died is replaced when it is clean; when it holds work (an issue never committed)
the plan stops and says where it is, and nothing is discarded. With no remote, a
versioned local tracker and the base branch checked out here, `--aside` refuses
up front and asks you to plan without it, which works in that situation. The hook
reads one file,
uses no network, and on any doubt lets the plan through; a run with an open
pull request does not block planning, because `/issue-pilot:pr` already put the
repository back on the base branch. Only `plan` is gated.

**Fixing a pull request whose CI fails.** `/issue-pilot:fix` is also accepted
after the pull request is open, but only when GitHub reports it open, at the
commit the run branch is at, with at least one failing check — not because a
review asked for changes, and not for an open pull request with nothing failing.
That is decided by code (`issues_state.py fix-gate`, which `/issue-pilot:fix`
runs first and obeys), never by the model reading the command. The failing
checks and the tail of each failed log (150 lines, 5 jobs) are attached to the
fix by code, so the unattended session is given the failure. When
`issues_run.sh --fix` has applied it, the driver pushes the run branch to
`origin` (never forced), posts one comment on the pull request naming the fix,
its commit and the checks it addressed, and returns to the base branch; it does
not wait for the new checks, and if they fail again that is another
`/issue-pilot:fix`. A failed push or comment leaves you on the run branch;
`issues_run.sh --fix` again retries only that. The same publishing happens when
a blocked fix is finished with `issues_run.sh --resume`, and `status` says
`issues_run.sh --fix` is the next step while a done fix is waiting to be
published.

**Notes with no run: standalone fix runs.** A fix with text always corrects a run,
so there has to have been a plan and a run before it: with no run state, a run
that landed with `merge`, `push` or `branch`, or a pull request that is merged or
closed, `/issue-pilot:fix <text>` is refused (by the hook, or by `fix-gate`) and
`/issue-pilot:plan` is the way to start work. The one way in with no open run is
an empty `/issue-pilot:fix` in a project that sets `notes_marker` (see
[Notes in the files](#notes-in-the-files)): it syncs the base branch, finds the
notes in it and starts a **standalone fix run**, a run with no issues, only
fixes, which records the fix as `fix-1` on a new branch
(`<branch_prefix>-fix-<UTC timestamp>`, for example `issues-fix-20261129-180255`)
that the same driver applies. More `/issue-pilot:fix` calls accumulate on that
branch, and `/issue-pilot:pr` lands it the way the project is configured; it does
not land by itself, so there is a review step, and several fixes can land
together. Nothing is created in the tracker. "A request from notes" is told to the
code by an internal flag, `--notes`, that `commands/fix.md` passes to
`fix-gate` and `fix-add` (you never type it); `fix-add --notes` writes nothing
unless the marker is set and a note exists at the commit the fix starts from, and
`fix-gate --notes` refuses a pull request with failing checks, which needs the
finding in words.

`/issue-pilot:fix` with no text is refused before the model sees it, unless the
project sets `notes_marker`; with text and no run it is refused too. Whether a
fix is accepted is decided by `fix-gate`, which refuses it, with the
reason, when an issue of the run is not done, the run is blocked, or the run's
pull request is open but has checks still running, has none failing, has none at
all, is at another commit than the local run branch, `gh` cannot answer, or an
earlier fix of that kind is still pending or applied but not yet published
(`issues_run.sh --fix` publishes it; do not push by hand).

**Logs.** The driver's own output goes to
`~/.claude/issue-pilot/logs/<branch>/driver.log`, and every attempt is kept
whole, with the exit status of the engine's CLI at the end, in
`issue-<n>-attempt-<k>.log` next to it (a Codex run also keeps the engine's raw
events beside each, as `issue-<n>-attempt-<k>.codex.jsonl`). Those are the first
things to read when a run ends badly.

## The usage guard

This section describes the guard as it works for Claude Code (and for the Claude
windows wherever they are what a run spends); what differs on
[Copilot CLI](#on-copilot-cli), on [opencode](#on-opencode) and on
[Codex CLI](#on-codex-cli) follows it.

Registered as a `PreToolUse` hook, so it is reached on every tool call, but it
only measures once every five minutes. It reads every window the API reports,
whatever it is called, rather than a hardcoded list, in one of two ways:

- **`/api/oauth/usage`** — what the session's own `/usage` shows, and free: no
  model request. It needs the `user:profile` scope, which a `claude login` token
  has and a `claude setup-token` one does not.
- **The `anthropic-ratelimit-unified-*` response headers** of one 1-token Haiku
  request. It works with any token, which is why it stays: a setup-token (how a
  remote, ssh-only machine is usually logged in) is refused by the endpoint
  above.

By default (`USAGE_GUARD_SOURCE=auto`) the first is tried and a 401, 403 or 429
falls back to the second in the same run, so a machine only pays for the headers
probe when it has to. The endpoint is then left alone: for a day after a 401/403
(a token's scope does not change while it is the same token;
`USAGE_GUARD_OAUTH_RETRY`), for its own `retry-after` after a 429. That record
(`usage-guard.oauth-skip`) holds a time and a short fingerprint of the token,
never the token, so logging in differently takes effect at once; it is kept
apart from the backoff that a 429 from the headers probe itself causes
(`usage-guard.backoff`), because one endpoint being refused says nothing about
the other. Pinned to `oauth` there is no other reading, so a 429 from the usage
endpoint is backed off in `usage-guard.backoff` like one from the headers probe.
Both readings feed the same decision.

The token comes from, in order: `CLAUDE_CODE_OAUTH_TOKEN`, an `export` of it in
`~/.bashrc`, `~/.zshrc` or `~/.profile`, `~/.claude/.credentials.json`, and — on
macOS only, when none of those has one — the `Claude Code-credentials` item of
the Keychain that `claude login` writes. It uses whatever token is there and
never refreshes or writes one back; a stale token is a 401, and the call goes
through.

What it does with a reading depends on how long the window is, decided from the
reading itself:

| Window | Over threshold |
|---|---|
| Resets within `USAGE_GUARD_MAX_WAIT` (the 5-hour one) | Sleeps until it resets. The session pauses; the run continues afterwards. |
| Resets later than that (the weekly one) | Halts: blocks the call, writes a halt file, and the driver stops between issues. |

Once halted, the sessions of an autonomous run are refused at their very next
tool call rather than five minutes later; an interactive session is left alone,
so you can still open Claude Code and look. Clear a halt with
`usage-guard.sh --clear`.

It must never break a session by accident, so any failure — no network, expired
token, an unexpected payload — lets the tool call through.

See it yourself at any time with `/issue-pilot:usage`. It takes a live reading
and tells you, per window, how much is used, when it
resets and what the guard would do about it. It is read-only: it never clears a
halt, it prints the `--clear` command for you to run. The same thing outside
Claude Code:

```bash
~/.claude/issue-pilot/lib/hooks/usage-guard.sh --check   # or the plugin's copy
```

`--check` prints exactly one JSON object, in every case, and always exits 0 —
it never sleeps and never writes a halt:

```json
{
  "source": "oauth_usage",
  "thresholds": {"short": 70, "long": 90, "long_action": "halt", "max_wait": 21600},
  "windows": [
    {"window": "5h", "percent": 10, "seconds_until_reset": 3600,
     "scope": "short", "verdict": "ok", "wait_seconds": 0}
  ],
  "halt": null,
  "reason": null
}
```

- `source` — `oauth_usage` or `headers`, whichever produced the reading, or
  `null` when none did (for instance a 429).
- `reason` — `null` when there is a reading; otherwise one sentence naming what
  refused and the HTTP status (`usage endpoint rate limited (HTTP 429), retry in
  2457s; headers probe answered HTTP 500`).
- `windows` — every window the API named. From `/api/oauth/usage` they are
  `5h`, `7d` and one `7d_<model>` per model-scoped weekly limit. `scope` is `long` for a window that
  resets later than `max_wait`, `short` otherwise. `verdict` is `ok`, `wait`
  (the hook would sleep `wait_seconds`), `halt`, `warn` or `ignore` (what
  `USAGE_GUARD_LONG_ACTION` makes of a long window over its threshold).
- `thresholds` — the limits the verdicts were reached under, following the
  variables below.
- `halt` — the text of a halt on record, or `null`.

The verdict is produced by the same function the hook acts on, so `--check` is a
dry run of the guard, not a second opinion about it. Without credentials it
prints `{"error": ...}` instead, and the guard lets every call through.

| Variable | Default | Meaning |
|---|---|---|
| `USAGE_GUARD_THRESHOLD` | `70` | Percent of a short window at which to start waiting. |
| `USAGE_GUARD_LONG_THRESHOLD` | `90` | Percent of a long (weekly) window at which to halt. |
| `USAGE_GUARD_LONG_ACTION` | `halt` | `halt`, `warn` or `ignore`. |
| `USAGE_GUARD_SOURCE` | `auto` | `auto`, `headers`, `oauth`, `copilot` or `codex`: which reading to take (see above). |
| `USAGE_GUARD_GITHUB_API` | `https://api.github.com` | Base URL of the Copilot plan reading (tests, GitHub Enterprise). |
| `ISSUE_PILOT_RATE_LIMIT_WAIT` | `1800` | Seconds the driver waits after a Copilot rate limit that is not the weekly or plan one, or after a Codex usage limit it has no reading for. |
| `ISSUE_PILOT_RATE_LIMIT_RETRIES` | `4` | Such waits on one issue before the run halts. |
| `ISSUE_PILOT_RATE_LIMIT_BUFFER` | `60` | Seconds added to a window's reset when the driver sleeps until it, after a Codex session ended on its usage limit. |
| `USAGE_GUARD_OAUTH_RETRY` | `86400` | Seconds to leave `/api/oauth/usage` alone after a 401/403 (a 429 uses its own `retry-after`). Only in `auto`. |
| `USAGE_GUARD_INTERVAL` | `300` | Seconds between real measurements. |
| `USAGE_GUARD_MAX_WAIT` | `21600` | Longest single sleep, and the line between a short and a long window. |
| `USAGE_GUARD_MODEL` | `claude-haiku-4-5-20251001` | Model used for the probe. |

### On Copilot CLI

A run on GitHub Copilot CLI (see [Choosing the engine](#choosing-the-engine))
spends the plan's AI credits, not Claude's windows, so the guard reads those
instead: with `ISSUE_PILOT_ENGINE=copilot` (the driver sets it), or with no engine
set and Copilot as the host (`USAGE_GUARD_SOURCE=copilot` pins it), it takes the
plan's monthly budget as one more long window, called `plan`, from
`GET /copilot_internal/user` — what `gh api /copilot_internal/user` reaches. The
token is the first of `COPILOT_GITHUB_TOKEN`, `GH_TOKEN` and `GITHUB_TOKEN` that
is set, else `gh`'s own login; it is never on a command line or in the log. The
window resets on the plan's billing date, so it is a long one: the same
`USAGE_GUARD_LONG_THRESHOLD` (90%) and `USAGE_GUARD_LONG_ACTION` apply, and past
the threshold the run is halted. The Claude code is not reached on this path, and
no Claude credential is looked for. `--check` reports the source
`copilot_plan`.

A refusal reaches the model with its explanation: under Copilot exit 2 blocks the
call but the model sees only the exit code, so the guard exits 0 and prints the
JSON a Copilot hook can deny a call with (`permissionDecision: deny` and the
explanation as its reason). Under Claude Code the refusal is the same exit 2 and
stderr as before. The Copilot part lives in `hooks/usage-guard-copilot.sh`, read
only on this path.

What the driver adds on the Copilot engine:

- **A cap per session**, if you want one: `copilot_max_credits` (30 or more) gives
  every non-interactive session `--max-ai-credits`. It is soft — the response that
  crosses it finishes, the next model call is blocked — and off by default, since
  a cap that is too low kills a legitimate long issue.
- **What each session spent**: every session writes `--usage-output-file` next to
  its log, the driver prints the credits after it, and `/issue-pilot:status`
  shows the run's total.
- **Limits recognised when hit.** A session that ends with its issue unfinished
  and a weekly rate limit or an exhausted plan at the end of its output (the last
  200 lines) halts the run — a halt on record, exit 1, the issue still pending and
  no attempt used; `--resume` continues once it is cleared. Any other rate limit
  (the session limit, the limit for a model) waits `ISSUE_PILOT_RATE_LIMIT_WAIT`
  seconds (1800) and resumes the same conversation, at most
  `ISSUE_PILOT_RATE_LIMIT_RETRIES` times (4) on one issue, and then halts; a wait
  is not an attempt.

What it cannot do: Copilot's Session and Weekly rate limits cannot be read in
advance — the CLI keeps them to itself — so they are only recognised once hit,
by the messages above. The budget reading relies on an endpoint GitHub does not
document; if it changes the guard has no reading and blocks nothing (`--check`
says why). With `continueOnAutoMode` on in Copilot's own settings, Copilot may
switch models on a rate limit instead of failing.

### On opencode

What guards a run on opencode depends on two things: whether the issue-pilot
**plugin** is installed (see [opencode](#opencode)), and which **provider** serves
the model (`opencode_model`, `provider/model`):

- **`claude-agent` models, with the plugin: the guard works.** Every call of a
  `claude-agent/...` model is made by the local Claude Code on the Claude plan, so
  the Claude usage windows are exactly what the run spends. The driver exports
  `ISSUE_PILOT_OPENCODE_PROVIDER=claude-agent` for such a run, which is the
  explicit signal `hooks/usage-guard.sh` needs to take the Claude reading on this
  engine; the thresholds and settings are the ones of Claude Code
  ([the usage guard](#the-usage-guard)). The driver's check between issues
  stops on a recorded halt as for a Claude run, `--check` and `/issue-pilot:usage`
  read the windows, and the plugin's permission hook asks the guard before tool
  calls of sessions it saw on a `claude-agent` model: it waits when the guard
  waits (asynchronously, so other sessions keep being served) and refuses the call,
  with the guard's message, when the guard halts. A guard that cannot run lets the
  call through, as everywhere, and an answer of "fine" is remembered for 60
  seconds so a process is not started per tool call.
- **Every other provider (OpenCode Zen/Go, Copilot through opencode, a local
  model, none set): no guard**, as before. With `ISSUE_PILOT_ENGINE=opencode` and
  no such signal the guard stands aside: it blocks nothing, makes no request, and
  `--check` says there is no reading for the engine. Which windows those sessions
  spend is not something the guard can know.
- **The plain-files install has no hooks at all**, so there the guard does not
  run in sessions whatever the provider; the driver's check between issues still
  works for a `claude-agent` run, since it is the driver's own.
- **No recognition of a rate or usage limit**, with or without the plugin. A
  session stopped by a limit is a session that changed nothing: the driver's
  existing stop (two consecutive sessions that ended without changing anything)
  reports it, the issue stays pending, and `--resume` continues once the limit is
  gone. A usage halt recorded by another engine does not stop a run on a model
  that is not a `claude-agent` one.
- **The plugin finds the sessions of a run through marker files.** Before each
  non-interactive session the driver writes
  `$ISSUE_PILOT_HOME/opencode-sessions/<session id>` (`~/.claude/issue-pilot/...`
  by default), holding the provider of the run's model; the plugin runs in
  opencode's server, which does not share the driver's environment, and the
  session id is the one thing both know. The driver removes its own when the run
  ends normally, and any older than 30 days is pruned when a new one is written.
  If you move `ISSUE_PILOT_HOME`, the server needs the same variable in its
  environment, or the plugin will not recognise the run's sessions.

### On Codex CLI

A run on Codex CLI (see [Choosing the engine](#choosing-the-engine)) spends the
usage of the plan Codex is logged in with, not Claude's windows or Copilot's
budget, so the guard reads that instead. A ChatGPT plan has two windows, a
**five-hour** one and a **weekly** one. With `ISSUE_PILOT_ENGINE=codex` (the driver
sets it), or with no engine set and Codex as the host (`USAGE_GUARD_SOURCE=codex`
pins it), the reading is the plan's rate limits as `codex app-server` reports them,
asked of the `codex` binary itself: the request spends no usage and answers in about
a second, and `--check` reports the source `codex_rate_limits`. The windows are named
`5h` and `7d` like Claude's, by their length (a window of 1440 minutes or less is
`5h`, a longer one `7d`), so the same decision applies. No credential file is read
and no OpenAI endpoint is called: everything goes through `codex`. An API-key login
has no windows, so then there is no reading and nothing is measured: every call goes
through, and `--check` says why.

The thresholds are the guard's own, with the same variables ([the table above](#the-usage-guard)):
a short window over `USAGE_GUARD_THRESHOLD` (70 %) is waited out until it resets, a
long one over `USAGE_GUARD_LONG_THRESHOLD` (90 %) halts the run
(`USAGE_GUARD_LONG_ACTION`), and `USAGE_GUARD_MAX_WAIT` is the line between the two.
`--check` and `/issue-pilot:usage` (typed `$issue-pilot-usage` in Codex) show the
reading and what the guard would do about it; in a Codex session they take the Codex
reading by themselves, and `ISSUE_PILOT_ENGINE=codex usage-guard.sh --check` takes it
from anywhere. A run on Codex is never measured on Claude's or Copilot's windows, nor
the other way round: Codex has a halt file of its own, `usage-guard-codex.halt`
(and a state file), so a Codex halt never stops a Claude run and the reverse.

How an unattended run is kept inside the windows:

- **The driver measures between sessions.** No hook runs inside an unattended Codex
  session (Codex runs hooks only once the user trusts them, and the driver does not
  force them), so before each issue and before each retry the driver takes the
  reading itself, through `usage-guard.sh --check`. A short window over its threshold
  is slept out until it resets, then the session starts. A long window over its
  threshold is recorded in `usage-guard-codex.halt` and the run stops cleanly
  between issues, saying so.
- **A session that ends on Codex's usage-limit message** (`You've hit your usage
  limit`; the wording was read from the binary, not seen in a live session) did not
  fail its issue: the attempt is taken back and the windows are read again. A window
  at 100 %, or one the guard would wait on, that resets within `USAGE_GUARD_MAX_WAIT`
  is slept out until its reset plus `ISSUE_PILOT_RATE_LIMIT_BUFFER` seconds (60) and
  the same conversation continues. With no reading the driver waits
  `ISSUE_PILOT_RATE_LIMIT_WAIT` seconds (1800) and resumes, at most
  `ISSUE_PILOT_RATE_LIMIT_RETRIES` times (4) on one issue; anything else is a halt.
  A wait is not an attempt.
- **To resume a halted run**, once the window has reset: clear the halt with
  `usage-guard.sh --clear` (it forgets the recorded halts, Claude's and Codex's),
  then `issues_run.sh --resume`; the driver prints both lines when it stops. The
  issue is still pending and no attempt was used.
- **The plugin's hooks** (`codex/hooks.json`) also register the guard before tool
  calls, but only once you have trusted the hooks in Codex, and what a Codex hook
  sees was not measured: nothing here depends on them.

What it cannot do:

- **Nothing pauses a session while it runs.** A single unattended session that
  spends the rest of a window does so in the middle of a session: nothing can stop
  it there, and the driver deals with the consequence afterwards, by the message
  above.
- **The hooks need your trust.** Without it the guard does not run inside Codex at
  all, and only the driver's reading between sessions protects a run.

## Configuration

**Required**, per repository, in `.issue-pilot.json` at its root — write it with
`/issue-pilot:init` rather than by hand. Nothing starts without it, and that is
deliberate: an unattended run has nobody to ask what "green" means and no way to
tell you it guessed wrong. `test_command` is the one setting with no sensible
fallback, so it is the one the check insists on; a project with no tests can set
it to a command that exits 0. The file has to be on the base branch (on origin,
when there is one), which is what init arranges — unless you chose to keep it
out of git, see [Without GitHub](#without-github).

Running `/issue-pilot:init` again on a repository that is already configured
starts from the file: every question offers the current value first, and the
detected one as the alternative, and every setting init does not ask about
(`branch_prefix`, `max_attempts`, `pr_draft`, `issue_labels`, `watch`,
`notes_marker` unless you change it) is kept exactly as it was. That is done by
the scripts, not left to the session: `pilot_config.py current` prints what the
file holds, `detect` proposes from it, and `write --values-file` is the only thing
that writes it, validating the result before touching the file and reporting what
was added, changed or removed.

`/issue-pilot:init` asks by topic, in three rounds after a short summary of what it
found: where things live (tracker, landing, whether `.issue-pilot.json` is
versioned, the issues directory), what a run checks and starts from (test command,
base branch, notes marker and, when the configuration is versioned and the landing
is `pull_request`, whether to merge the configuration pull request right away), and
who does the work. The last round has one question
per engine, all together, each answer giving a model and an effort, and each one
asked only when that engine is installed, Claude Code included: when `claude` is
not found, `model` and `effort` keep their value, or `sonnet` and `high` on a new
file. `pilot_config.py engines` shows what init sees of the four engines.

When `copilot` is on the `PATH` and lists its models (`pilot_config.py
engines` shows what init sees: no session is started and no AI credits
are spent), `/issue-pilot:init` also asks which Copilot model and effort the
autonomous sessions use, from whichever CLI it runs in, and writes
`copilot_model` and `copilot_effort`. You pick a concrete id from Copilot's list:
Copilot does not reveal its own default model, so the one its interface shows
cannot be detected, and the file always names the model a run uses. Without
Copilot CLI nothing is asked or written and a Copilot run uses `claude-sonnet-5.5`
and `high`; running init again on a machine that has it adds the two settings.

When `opencode` is installed (on the `PATH` or at `~/.opencode/bin/opencode`),
`/issue-pilot:init` also asks which opencode model and effort the autonomous
sessions use (`pilot_config.py engines` shows what init sees: it runs
`opencode models`, starts no session and spends nothing; `opencode-models` and
`copilot-models` print each part alone, with a `--check <id>`). The first answer is
"opencode's own default", which writes nothing: an unset `opencode_model` means
exactly that, since no model id works for everyone; any `provider/model` of the
list can be picked or typed, and each answer gives the model and the effort
together: a listed model is proposed with the current effort, else `high` (opencode
cannot list the variants a provider defines, so init proposes one and cannot check
it), and any variant, or none, can be typed. `opencode_model` and
`opencode_effort` are written only for a non-default answer, and without opencode
nothing is asked or written.

When `codex` is on the `PATH`, `/issue-pilot:init` also asks which Codex model and
effort the autonomous sessions use, whichever CLI it runs in (`pilot_config.py
engines` shows what init sees; `codex-models` prints the ids `codex app-server` lists,
starts no session and spends no usage, and prints none when they cannot be read).
The first answer is "Codex's own default", which writes nothing: an unset
`codex_model` means exactly that, since what an account may use depends on its plan
and the names change with each release. Any listed id can be picked or typed, with an
effort (`codex_effort` is written only for a non-default answer); Codex does not list
which efforts a model accepts, so init proposes one and cannot check it. Without Codex
nothing is asked or written.

Every setting can be overridden for a single run by an environment variable
(`ISSUE_PILOT_TEST_COMMAND`, `ISSUE_PILOT_MODEL`, ...). See
`.issue-pilot.example.json`.

| Setting | Default | Meaning |
|---|---|---|
| `base_branch` | the repository's default branch on GitHub, when it is on GitHub | Branch a run starts from and its pull request or landing targets. Required without GitHub. |
| `branch_prefix` | `issues` | The issue numbers are appended: `issues-165-166`. |
| `test_command` | inferred from the project | The suite that has to be green before a commit. |
| `engine` | the CLI the run is started from | CLI that runs the autonomous sessions: `claude`, `copilot`, `opencode` or `codex`. A plain terminal means `claude`; see [Choosing the engine](#choosing-the-engine). |
| `model` | `sonnet` | Model every autonomous session runs on when the engine is `claude`, whatever your interactive default is. |
| `effort` | `high` | Effort level of those sessions when the engine is `claude`. |
| `copilot_model` | `claude-sonnet-5.5` | Model of the autonomous sessions when the engine is `copilot` (a full id; `copilot help config` lists them). `model` is not read there. |
| `copilot_effort` | `high` | Reasoning effort of those sessions when the engine is `copilot`; `off` sends none, for a model that has no effort setting. `effort` is not read there. |
| `copilot_max_credits` | none | Cap, in AI credits (30 or more), on each non-interactive session when the engine is `copilot` (`--max-ai-credits`; soft). No cap by default. |
| `opencode_model` | opencode's own default | Model of the autonomous sessions when the engine is `opencode`, as `provider/model` (`opencode models` lists them). `model` is not read there. |
| `opencode_effort` | none | Variant (effort) appended to that model as `#<variant>` when the engine is `opencode`. `effort` is not read there. |
| `codex_model` | Codex's own default | Model of the autonomous sessions when the engine is `codex` (`python3 scripts/pilot_config.py codex-models` lists the ids). `model` is not read there. |
| `codex_effort` | Codex's own default | Reasoning effort of those sessions when the engine is `codex` (`low`, `medium`, `high`, ...). `effort` is not read there. |
| `opencode_standalone` | `false` | Run each opencode session with a private server (`--standalone`) instead of opencode's background service. Off by default: with the `claude-agent` provider a private server was measured not to see the Claude login. Only the opencode engine reads it. |
| `max_attempts` | `3` | Attempts on one issue before the run stops. |
| `pr_draft` | `false` | Open the final pull request as a draft. |
| `issue_labels` | `[]` | Labels applied to issues opened by `/issue-pilot:plan`. |
| `tracker` | `github` | Where issues live: `github`, or `local` (markdown files under `issues_dir`). |
| `issues_dir` | `issues` | Directory, relative to the repository root, that holds the issues when `tracker` is `local`. |
| `landing` | `pull_request` | How a finished run reaches the base branch: `pull_request` (GitHub), `merge`, `push` or `branch`. |
| `notes_marker` | none | Literal text (not a regular expression) that marks a note left in a tracked file for `/issue-pilot:fix` to attend, e.g. `\COMMENT{`, in a document or in a comment of a program; written `"\\COMMENT{"` in the JSON. With it set and notes in the files, `/issue-pilot:fix` needs no text. See [Notes in the files](#notes-in-the-files). |
| `watch` | `true` | After `/issue-pilot:run` and `/issue-pilot:fix` detach the driver, wait in the background and tell the conversation when it stops. `false` turns it off. |

`ISSUE_PILOT_HOME` (default `~/.claude/issue-pilot`) is where state and logs live.

### Choosing the engine

The autonomous sessions are run by Claude Code (`claude`), by GitHub Copilot
CLI (`copilot`), by opencode (`opencode`) or by Codex CLI (`codex`). The `engine`
setting (`claude`, `copilot`, `opencode` or `codex`, in `.issue-pilot.json` or as
`ISSUE_PILOT_ENGINE` for one run) says which. When it is not set, the driver uses
the CLI it was started from: `/issue-pilot:run` typed in Copilot CLI runs on
Copilot, typed in opencode (`/issue-pilot/run`) runs on opencode, typed in Codex
(`$issue-pilot-run`) runs on Codex, typed in Claude Code runs on Claude, and a plain
terminal means Claude. If two CLIs' markers are in the environment (one
running inside another's shell) the driver does not guess: in doubt it uses
Claude, says so on stderr, and `engine` selects another there. `--resume` and
`--fix` stay on the engine the run was started with, and `/issue-pilot:status`
names it for a Copilot, an opencode or a Codex run.

#### Choosing it for one run: `--engine`

`/issue-pilot:run --engine <claude|copilot|opencode|codex> <issues>` (or `issues_run.sh
--engine <name> <issues>`) chooses the engine of that one run, whichever CLI you
typed it in. The conversation that reads the issues and asks its questions runs
in the CLI you are in; only the unattended sessions change engine. The option is
for the driver: the issue numbers are the rest of the arguments. It decides in
this order, strongest first:

1. `--engine <name>`, on the command line;
2. on `--resume` and `--fix`, the engine a run started with `--engine`
   remembers (it stays on it, whatever the settings say, and says so on stderr
   when a setting names the other one; `--engine` again changes it);
3. `ISSUE_PILOT_ENGINE`;
4. the `engine` key of `.issue-pilot.json`;
5. on `--resume` and `--fix`, the engine recorded in the run;
6. the CLI the driver was started from (a plain terminal, or any doubt, means `claude`).

A run started without the option follows 3 to 6 exactly as before. A value other
than `claude`, `copilot`, `opencode` or `codex`, or none, stops with exit 2 before
anything is created. `--engine copilot` uses `copilot_model` and `copilot_effort`,
never `model` and `effort`, and the other way round; `--engine opencode` uses
`opencode_model` and `opencode_effort`; `--engine codex` uses `codex_model` and
`codex_effort`.

Typed in Claude Code, to have Copilot execute the run:

```
/issue-pilot:run --engine copilot 12 13
```

Typed in Copilot CLI, to have Claude Code execute it:

```
/issue-pilot:run --engine claude 12 13
```

Typed in Claude Code, to have opencode execute it:

```
/issue-pilot:run --engine opencode 12 13
```

Typed in Claude Code, to have Codex execute it:

```
/issue-pilot:run --engine codex 12 13
```

`/issue-pilot:status` names the engine and the model, and a later
`issues_run.sh --resume --detach` needs no option: the run remembers.

Each engine has its own model settings, and neither reads the other's, so one
`.issue-pilot.json` serves all the CLIs without being edited:

| Engine | Model | Effort | Environment overrides |
|---|---|---|---|
| `claude` | `model` (default `sonnet`) | `effort` (default `high`) | `ISSUE_PILOT_MODEL`, `ISSUE_PILOT_EFFORT` |
| `copilot` | `copilot_model` (default `claude-sonnet-5.5`) | `copilot_effort` (default `high`; `off` sends none) | `ISSUE_PILOT_COPILOT_MODEL`, `ISSUE_PILOT_COPILOT_EFFORT` |
| `opencode` | `opencode_model` (default: opencode's own) | `opencode_effort` (default none) | `ISSUE_PILOT_OPENCODE_MODEL`, `ISSUE_PILOT_OPENCODE_EFFORT` |
| `codex` | `codex_model` (default: Codex's own) | `codex_effort` (default: Codex's own) | `ISSUE_PILOT_CODEX_MODEL`, `ISSUE_PILOT_CODEX_EFFORT` |

Copilot wants a full model id, not an alias such as `sonnet`; `copilot help
config` lists them under `model` (`claude-sonnet-5.5`, `claude-opus-5.5`,
`claude-haiku-4.5`, `gpt-6.2-sol`, `auto`, ...). issue-pilot does not check the
name: Copilot does, and when it refuses the model, or an effort the model has no
setting for, the run stops at once with a message naming the setting to change.
That costs no attempt, and `--resume` continues once it is fixed. A model with no
effort setting (`claude-haiku-4.5`, for one) needs `"copilot_effort": "off"`.

The mixed workflow needs nothing more: run `/issue-pilot:init` and
`/issue-pilot:plan` in Claude Code, which writes `model` and `effort` and plans
the issues, then open Copilot CLI in the same repository and type
`/issue-pilot:run 12 13`. The driver reads the same file, finds Copilot as its
host, and runs `copilot` on `claude-sonnet-5.5` and `high`; a project that wants
another Copilot model adds one key, `"copilot_model": "gpt-6.2-sol"` (or run
`/issue-pilot:init` again).

If you have turned on `continueOnAutoMode` in Copilot's own settings, Copilot may
switch models when it meets a rate limit, so the model that finishes a run is not
always `copilot_model`.

The mixed workflow works towards opencode too: run `/issue-pilot:init` and
`/issue-pilot:plan` in Claude Code, which plans with the model you selected
there, then run `/issue-pilot:run --engine opencode 12 13` (or open opencode in
the same repository and type `/issue-pilot/run 12 13`, which needs no option). The
driver reads the same file and runs `opencode` on whatever model `opencode_model`
names, or on opencode's own default; a project that wants a particular one adds
`"opencode_model": "claude-agent/sonnet"`.

The same works towards Codex: plan in Claude Code, then
`/issue-pilot:run --engine codex 12 13` (or open Codex in the same repository and
type `$issue-pilot-run 12 13`, which needs no option), or set `"engine": "codex"`
in `.issue-pilot.json` to make it the engine of every run started from anywhere.
The driver reads the same file and runs `codex` on whatever `codex_model` names, or
on Codex's own default.

#### opencode as the engine

`opencode_model` is a `provider/model` id exactly as `opencode models` prints it
(`claude-agent/sonnet`, `ollama/qwen3:4b-instruct`, ...), and with it unset no
`--model` is passed at all, so opencode's own default applies: there is no id
that works for everyone, hence no default of issue-pilot's. `opencode_effort` is
appended as the model's variant, `claude-agent/sonnet#high`, and is not
validated, since the variants depend on the provider; a `#variant` already in
`opencode_model` wins, and an effort without a model is ignored (with a note).
When opencode refuses the model (`Error: Model unavailable: ...`) the run stops at
once with a message naming `opencode_model`; that costs no attempt and
`--resume` continues once it is fixed.

Each autonomous session is `opencode run <prompt> --auto --session ses_<id>`:
`--auto` approves what is not explicitly denied, and the session id is the run's
own conversation id without its dashes, which is how a retry or a dependent issue
continues the conversation. Sessions run on opencode's shared background service,
not on a private server: `--standalone` is **not** passed unless
`"opencode_standalone": true` (or `ISSUE_PILOT_OPENCODE_STANDALONE=true`) asks for
it. It was measured (opencode v2.5.1, 2026-12-11) that with the `claude-agent`
provider a run on the shared service works, creates a session with `--session
ses_<hex>` and continues it when given the same id again, while the same run with
`--standalone` fails every time with `Claude Code is not logged in`, even in a
clean environment; why was not established. The old reason for `--standalone`, a
session whose file tools looked into another directory, was not reproduced: a
session on the shared service reported the right working directory. Turn the
setting on only on another provider where you want a private server per session.
The binary is looked up on the `PATH` and then in
`~/.opencode/bin`, where its installer puts it, because non-interactive shells do
not have that directory on their `PATH`.

Limitations, as built:

- **The usage guard only for `claude-agent` models, no limit recognition** (see
  [the usage guard on opencode](#on-opencode)): for any other provider there is no
  reading.
- **The question tool is removed only by the plugin.** opencode's `question` tool
  exists in `opencode run`, and a session that calls it waits forever: no flag turns
  it off (an environment variable that should deny it was tried and did not remove
  it). With the issue-pilot plugin installed a permission hook denies it in the
  sessions of a run, with a message that tells the model to decide by itself. With
  the plain-files install the only protection is the rule in the prompt — never call
  `question` — so a session that ignores it hangs until it is killed. (A session
  the model starts for itself, such as a subagent's, has no marker and is not covered.)
- **Still not verified:** the shell markers the prompts rely on under providers
  other than `claude-agent`, and the `question` tool, which is not denied per
  invocation (above). What was measured on `claude-agent` (creating and continuing
  a session, `--standalone`, a variable set on the command line reaching the
  session's shell) is described above; `opencode run "/some/command"` does not
  expand a command, which is why the pull request session is given the body of
  `/issue-pilot:pr` instead.
- **The interview** (phase 1 of `/issue-pilot:run`, the only interactive step)
  runs in opencode's TUI on opencode's own default model: the TUI has no
  `--model`.
- **The pull request** session is given the body of `/issue-pilot:pr` as its
  prompt, since `opencode run` is not given the command itself.

#### Codex as the engine

`codex_model` is a model id as Codex lists it (`python3 scripts/pilot_config.py
codex-models` prints them, asking `codex app-server`, which spends nothing), and
with it unset no `-m` is passed at all, so Codex's own configuration applies: what
an account can use depends on its plan and the names change with each release,
hence no default of issue-pilot's. `codex_effort` is passed as `--effort` and is
checked against the efforts Codex's service knows (`none`, `minimal`, `low`,
`medium`, `high`, `xhigh`, `max`, `ultra`, `persistent`); an effort the model does
not list is accepted silently by Codex. When Codex refuses the model (`The '<id>'
model is not supported when using Codex with a ChatGPT account.`) or an effort the
service does not know, the run stops at once with a message naming `codex_model` or
`codex_effort`; that costs no attempt and `--resume` continues once it is fixed.

Each autonomous session is `codex exec` with its standard input closed (Codex waits
for more input otherwise), and its events as JSON Lines: they are kept next to the
log as `issue-<n>-attempt-<k>.codex.jsonl`, and the readable log is made from them.
The conversation id belongs to Codex, not to the driver: after each session the
driver records the `thread_id` Codex reported, and a retry or a dependent issue
continues the conversation with `codex exec resume <thread_id>`. When no id could be
read the next attempt starts a new conversation rather than resuming one that does
not exist.

An unattended session is **sandboxed**: `workspace-write`, with the network on, the
run's state directory and the repository's git directory writable (so that commits
and pushes work), and `approval_policy="never"`. The driver never passes
`--dangerously-bypass-approvals-and-sandbox` or `--dangerously-bypass-hook-trust`,
and nothing it does depends on Codex hooks. Codex has no flag for an extra system
prompt and does not expand a slash command given to `exec`, so the rules of an
unattended run travel in the prompt, and the pull request session is given the body
of `/issue-pilot:pr` as its prompt.

`ISSUE_PILOT_CODEX_TIMEOUT` (default 10, in seconds) is how long the exchange with
`codex app-server` may take: it bounds the model list and the usage reading, which
let the call through when it is not met.

Limitations, as built:

- **The usage limits** are read through the `codex` binary and measured by the driver
  between sessions, and a halt is recorded in `usage-guard-codex.halt`; nothing pauses
  a single session in the middle, and the hooks run only once you trust them (see
  [the usage guard on Codex CLI](#on-codex-cli)).
- **A login is not checked** before the run, because nothing verifies one without a
  model request: a session that cannot authenticate changes nothing, and the run
  stops after two such sessions.
- **Not verified:** whether background processes survive the end of a `codex exec`
  turn (assumed not: the rules say never to end a turn to wait, and a session that
  does is retried as on every engine), and the names of the agent's tools, which the
  rules do not rely on.
- **The interview** (phase 1 of `/issue-pilot:run`, the only interactive step) runs
  in Codex's own TUI, sandboxed, with the run's state directory writable, on
  `codex_model` (`codex_effort` is not passed there), and asks its questions in a
  plain-text message because Codex has no question tool the driver relies on.
- **The pull request** session is given the body of `/issue-pilot:pr` as its prompt,
  since `codex exec` does not expand a command.

## Commands

| Command | What it does |
|---|---|
| `/issue-pilot:init` | Configures issue-pilot for this repository, asking where issues live and how runs land, and lands the configuration (a pull request on GitHub, a direct commit otherwise, or nothing when it is kept out of git). Run it once, before anything else. |
| `/issue-pilot:plan <idea>` | Interviews you and opens a well-formed implementation issue (on GitHub, or a markdown file). `--update <n>` rewrites an existing one. `--aside` plans while a run is open, in a separate tree of the base branch, without touching the run. |
| `/issue-pilot:run <n>...` | Asks you everything the run needs, then starts it in the background and tells the conversation when it stops (`"watch": false` turns that off). |
| `/issue-pilot:status` | Answers at once while a run is going (is it moving, or paused or halted by the usage guard?), and gives the full report, with the usage windows, once it has stopped. |
| `/issue-pilot:usage` | A live reading of the usage windows and what the usage guard would do with it. Read-only. |
| `/issue-pilot:fix <finding>` | Records a review finding on a finished run and has the driver correct it on the same branch, and tells the conversation when it stops (`"watch": false` turns that off). Also accepted after the pull request is open when its checks fail (the driver then pushes and comments on it). With no text it attends the notes in the files, when the project sets `notes_marker`; with no open run (none, one that landed, or one whose pull request is merged or closed) that starts a run of its own with no issues, which `/issue-pilot:pr` lands. A fix with text needs a run before it, and is refused otherwise. Refuses with a reason when the pull request has no failing check. |
| `/issue-pilot:pr` | Opens the single pull request, if every issue is done, or lands the run the way `landing` says. |
| `/issue-pilot:close` | Closes the issues by hand once the work is merged, when nothing closed them already. |
| `/issue-pilot:bug [what went wrong]` | Reports an issue-pilot bug to INGEOTEC/issue-pilot as a GitHub issue. It redacts personal and project data, shows you the exact report and sends it only if you agree. Works unconfigured and after any failure. |

The driver underneath, for the times you want it directly:

```bash
scripts/issues_run.sh 165 166 170                 # interview here, then run
scripts/issues_run.sh --from-head 165             # cut the branch from HEAD, not origin
scripts/issues_run.sh --notes-file notes.txt 165  # answers gathered elsewhere
scripts/issues_run.sh --no-interview 165          # no questions at all
scripts/issues_run.sh --detach --no-interview 165 # run in the background
scripts/issues_run.sh --plan-only 165 166 170     # show the plan, touch nothing
scripts/issues_run.sh --pr 165 166                # finish the run too (pull request or landing)
scripts/issues_run.sh --resume                    # retry the blocked issue
scripts/issues_run.sh --fix                       # apply a pending review fix (issues_state.py fix-add); a pull-request fix is then pushed and commented
```

The driver fast-forwards the local base branch to `origin/<base>` and cuts the
run branch from it unless told `--from-head`; a base branch with unpushed
commits stops it rather than being reset. Run from your own terminal
with no `--notes`, it conducts the interview itself in an interactive session of
the engine's CLI. `--detach` cannot: it has nobody to
ask, so it requires the answers up front or none at all.

### Reporting a bug

When issue-pilot itself fails (a command that refuses wrongly, a driver that
dies, a run blocked for no good reason, a hook that misfires), run
`/issue-pilot:bug` right after it, with a line saying what went wrong if you like
(`/issue-pilot/bug` in opencode, `$issue-pilot-bug` in Codex). It works in a repository that is not
configured, and with or without a description. It is a prompt, with no script
behind it.

- **What it collects.** The command that failed and its error output; the
  versions of issue-pilot, of the host (Claude Code, Copilot CLI, opencode or Codex CLI), of
  Python, git and `gh` (and of Node.js, when the host is opencode), and the
  operating system (no hostname); and, when there is
  a run, its state: the engine, the model, the driver, and each item's state and
  attempts, with no titles, notes or issue numbers.
- **What it never sends.** Absolute paths (the home directory becomes `~`, the
  repository `<project>`), user names, the hostname, e-mail addresses, people's
  names, tokens and keys, the git remote, repository and branch names, issue
  titles and text, commit messages, and any code or text of your project. When in
  doubt it leaves the thing out.
- **The log excerpt is asked separately.** If a run is involved it offers the last
  ~40 lines of the relevant log, redacted and without any line of project code or
  issue text, and includes them only if you say so. It never offers a whole log.
- **It asks before sending anything.** INGEOTEC/issue-pilot is public, so it shows
  you the exact title and body and says so, and you choose to send it, change
  something or cancel. Nothing is sent without your choice; an unattended
  session never sends.
- **How it is sent.** With `gh` authenticated it opens the issue in
  INGEOTEC/issue-pilot with the label `bug` and prints its URL, after looking for
  a report of the same problem, open or closed. When `gh` is not authenticated no
  search is made, and the report says so; it gives you a prefilled `issues/new`
  URL, and the draft file when the text is too long for one.

## Closing the issues

GitHub honours `Closes #165` only when the pull request merges into the
repository's **default** branch. A project whose runs target `develop`, or any
other integration branch, gets the link in the pull request UI and nothing else:
the issues stay open, and it is easy not to notice for weeks.

issue-pilot compares the run's base branch against the repository's default
branch when it opens the pull request, records which case it is, and says so
in `/issue-pilot:status`:

```
pull req   : https://github.com/you/project/pull/42 -> develop
             merging this will NOT close the issues (the base is not
             the default branch); run /issue-pilot:close after.
```

After the merge:

```
/issue-pilot:close
```

which checks the pull request really is merged, comments on each issue with the
pull request and the commit that implemented it, and closes it. It refuses to
close anything for an unmerged pull request unless you pass `--force`.

With a local tracker, or with `landing: merge`, the issues are closed when the
run lands and `/issue-pilot:close` has nothing to do. With `landing: push` or
`branch` on a GitHub tracker, it is what closes them once you have merged the
branch.

## Without GitHub

issue-pilot also works in a project that cannot be on GitHub and has a git of its
own: a paper whose only remote is Overleaf's git, a repository on a self-hosted
server, or one with no remote at all. `/issue-pilot:init` looks at where
`origin` points (offline, from its URL), and when it is not GitHub it proposes
`tracker: local` and `landing: merge` and asks the questions below. Two
independent settings decide everything:

- **`tracker`** — where issues live: `github` (the default), or `local`,
  markdown files in `issues_dir` (default `issues`).
- **`landing`** — how a finished run reaches the base branch:

| `landing` | what `/issue-pilot:pr` does |
|---|---|
| `pull_request` | Pushes the run branch and opens a GitHub pull request. The default. |
| `merge` | Brings the base into the run branch if it moved, runs the tests, then makes the base equal to the run branch: pushed to `origin` *as* the base branch when there is a remote, a local fast-forward when there is none. The run branch itself is never pushed. This is the one for a single-branch remote such as Overleaf's. |
| `push` | Runs the tests and pushes the run branch to `origin`; you merge it on your server. |
| `branch` | Runs the tests and leaves the branch for you to merge by hand. |

Nothing is rebased or force-pushed in any landing, so the remote's base only ever
moves forward. Without GitHub, `base_branch` has to be set (there is no default
branch to ask for), and `gh` is not needed.

### Local issues

One file per issue, `issues/NNNN-<slug>.md`, the number zero-padded to four
digits. The file is the issue's whole history, comments included:

```markdown
---
number: 7
title: Add a --format flag to the export command
state: open
created: 2026-11-25
closed:
labels: bug, export
---

The body, in markdown.

<!-- issue-pilot:comment 2026-11-25T18:03:11Z -->

The first comment.
```

The header is plain `key: value` lines (no YAML), the marker is an HTML comment
so markdown renderers hide it. A file you write by hand, with no header at all, is
accepted: its number is the leading digits of its name, its title the first `# `
heading, and it is open. `#N` mentions between issues decide which of them share a
conversation exactly as on GitHub. Closed issues stay where they are with
`state: closed`. Issues are closed when the run lands (`/issue-pilot:close` has
nothing to do); everything goes through `scripts/issues_tracker.py`, which you can
also call yourself (`view`, `list`, `create`, `comment`, `close`).

### Versioned or ignored

`/issue-pilot:init` asks, separately for `.issue-pilot.json` and for the issues
directory, whether each is **versioned** in the project's git or **ignored**.
Ignoring uses `.git/info/exclude`, the clone-local ignore file: unlike
`.gitignore` it is not a versioned file, so choosing it changes nothing in the
repository.

- **Versioned** is shared and travels with the repository, but it is a visible
  commit on the base branch: `/issue-pilot:plan` commits and pushes every new
  issue there (with `--aside`, the commit is made in the separate tree and
  published to the base branch from there; with no remote, the local base branch
  is fast-forwarded when that is safe), and the landing commits the closed ones. In an Overleaf project
  every versioned file shows up in everybody's file tree.
- **Ignored** leaves no trace, but exists only in this clone and has to be
  recreated in the next.

`.issue-pilot.json` is recommended kept out of git, on every hosting, GitHub
included: it holds the models and effort each engine runs on, and those are
personal, since each person uses the models of the subscription they pay for.
Versioning it makes everybody's runs use the models chosen by whoever versioned
it; kept out, each person runs `/issue-pilot:init` in their own clone and chooses
their own. Versioning still makes sense when one team shares the same models on
purpose. The issues directory is the opposite, and is recommended versioned: issues
are shared work, not personal preferences. A repository that is already configured
keeps its choice: init offers the current state first.

To switch later, by hand: to ignore something that is versioned,
`git rm -r --cached <path>`, commit, then
`python3 scripts/pilot_config.py exclude <path>`; to version something ignored,
delete its line from `.git/info/exclude` and `git add` it. `pilot_config.py
tracking <path>` says which one a path is right now.

### A walkthrough: an Overleaf project

1. Clone the project from Overleaf (`git clone https://git.overleaf.com/<id>`).
2. `/issue-pilot:init`: local issues, landing `merge`, and both the configuration
   and the issues ignored. Nothing is committed.
3. `/issue-pilot:plan make the introduction shorter` writes `issues/0001-...md`,
   in this clone only.
4. `/issue-pilot:run 1` implements it on a branch, unattended.
5. `/issue-pilot:pr` merges the base into the branch if someone edited the
   document meanwhile, runs the tests, pushes the branch as the base, and closes
   the issue.

What arrives in Overleaf is the commits of the run on the document's history, and
nothing else.

With a `notes_marker` there is a shorter loop, with no issue at all: set
`notes_marker` in `.issue-pilot.json`, leave notes in the document on Overleaf
(`\COMMENT{...}`), run `/issue-pilot:fix` with nothing after it (it syncs the base,
so what was edited on Overleaf comes in), review the branch, and `/issue-pilot:pr`.
Run `/issue-pilot:fix` again to attend more notes on the same branch before
landing. A small edit described in words, with no run, goes through
`/issue-pilot:plan` as above. See [Notes in the files](#notes-in-the-files).

### Notes in the files

A request is often already written where it applies: while editing a document
(on Overleaf, say) the author leaves `\COMMENT{separate this paragraph in two}`
next to the text, or a programmer leaves a note in a comment of the code. Typing
it again as the argument of `/issue-pilot:fix` would be redundant, and an empty
`/issue-pilot:fix` is refused on purpose (a fix is recorded from what you say, not
from a guess). A note in a file *is* something you said, so a project can tell
issue-pilot what a note looks like:

```json
{ "notes_marker": "\\COMMENT{" }
```

The marker is a **literal string**, matched line by line in every tracked text
file, with no knowledge of LaTeX or of any other syntax, so it works the same in a
LaTeX document, a Quarto or Markdown one, or a program. A note is the marker
followed by the request, written wherever the file's own syntax allows text. In a
Quarto document (`report.qmd`) both of these are found:

````markdown
The effect is small. \COMMENT{say how small, with the interval}

```{r}
# \COMMENT{use a log scale}
plot(x, y)
```
````

Including the opening brace is what keeps a LaTeX definition line
(`\newcommand{\COMMENT}[1]{...}`) from counting as a note. With
the marker set, an empty `/issue-pilot:fix` reaches the command without anything
being looked for first: the notes are typically still on the remote when you type
it, and a hook must not fetch. The command then syncs the base branch, lists the
notes (`scripts/notes_scan.py list`, which reads the tracked files of the branch
it will work on), takes them as the request, attends each one and deletes the
note's call, keeping the marker's definition. It stops there, saying so, when
there is no note. With text, the text is the request (and needs a run to correct) and the
notes are left alone unless the text refers to them. `.issue-pilot.json` and, with
the local tracker, everything under `issues_dir` are not scanned, because they
quote the marker without being notes; neither are untracked or binary files. With
no marker an empty `/issue-pilot:fix` is refused exactly as before, by the hook
(as it is when the configuration cannot be read); with a marker and no note it is
refused by the command, after the sync. `/issue-pilot:plan` with no text always is
refused. `/issue-pilot:init` always asks whether to turn it on. It recommends a
marker when it finds one: a project that defines a LaTeX note macro
(`\newcommand{\COMMENT}`, and the same with `\TODO`, `\NOTE` or `\FIXME`, in a
tracked `.tex`, `.sty` or `.cls` file), or else notes already in use in any
tracked file (`\COMMENT{`, `\TODO{`, `\NOTE{` or `\FIXME{`); exactly one name
found, else nothing is found. When it finds nothing, "No" is the recommended
answer and `\COMMENT{` is offered as the conventional marker. For any other
convention, set `notes_marker` by hand.

### Not supported

Merge requests on other forges (GitLab, Gitea), and a remote that is not named
`origin`.

## Writing issues it can implement

The autonomous session has your issue and nothing else. The difference between a
run that works and one that stalls is almost always in the issue, so
`/issue-pilot:plan` exists to write them — but if you write your own:

- Say what is **out** of scope. That is what stops an unattended session from
  wandering into a refactor.
- Give acceptance criteria that can be checked, and name the test command.
- Say how long anything slow takes and how to tell it finished. A session that
  does not know this is the most common way a run dies.
- Mention a sibling issue with `#N` **only** when the work genuinely continues
  from it: that mention is what makes them share a conversation. For background
  reading, say so in words without the number.

## Developing

```bash
python3 tests/run_parallel.py
```

That runs the same tests as `python3 -m unittest discover -s tests -t tests`, in
separate processes, one test class at a time per core; the standard-library
command stays the one for a single file or test (see
[CONTRIBUTING.md](CONTRIBUTING.md#running-the-tests)). The suite needs Node.js 22
or newer on the `PATH`, because the tests of the opencode plugin run
`opencode/index.js` under `node`; without it those tests fail, they are not
skipped.

To try a working copy in Claude Code, load the checkout directly, for one
session, with nothing installed:

```bash
claude --plugin-dir /path/to/issue-pilot
```

It loads the nine commands and both hooks from the checkout as it is, so an
edit is picked up at the next start, with no reinstall and no version bump. If
issue-pilot is also installed from the catalog, both copies are loaded: disable
the installed one while you test (`/plugin disable issue-pilot@ingeotec`, and
`/plugin enable issue-pilot@ingeotec` afterwards). In Copilot CLI, `copilot --plugin-dir /path/to/issue-pilot`
loads the checkout as it is, with nothing installed (see
[GitHub Copilot CLI](#github-copilot-cli)). In Codex CLI a checkout is tried with
`./install.sh --codex`, which writes the plain files and needs no catalog (see
[CONTRIBUTING.md](CONTRIBUTING.md#checking-the-plugin)).

The toolkit has no dependencies beyond the standard library, and Node.js is needed
only to *develop* it, never to run it: the tests run the real scripts against a
throwaway git repository, a fake `gh` and a fake `curl`, so what is tested is the
command lines that actually ship.

Releases are published by the `Release` workflow when a merged pull request
changes the version; see [CONTRIBUTING.md](CONTRIBUTING.md#releasing).

Contributions are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md).

## License

Apache License 2.0. See [LICENSE](LICENSE).
