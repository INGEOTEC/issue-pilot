---
name: issue-pilot-bug
description: "Report an issue-pilot bug to INGEOTEC/issue-pilot, after showing the report and asking. An issue-pilot command: use it only when the user invokes $issue-pilot-bug by name."
---

**This command runs in Codex CLI.** Read what follows as part of the instructions below, and where it differs from them, it wins:

- **First of all, find the toolkit** (this is the only thing that comes before the check at the top, where there is one). `<ISSUE_PILOT_ROOT>` is the directory of the issue-pilot plugin: the absolute path of this `SKILL.md` with its last four components removed (`SKILL.md`, `issue-pilot-<name>`, `skills` and `codex`). Work it out once, check it with `test -f "<ISSUE_PILOT_ROOT>/scripts/pilot_config.py"`, and write the real path wherever the instructions say `<ISSUE_PILOT_ROOT>`.
- Here the issue-pilot commands are typed `$issue-pilot-<name>`. Wherever the instructions below, or the output of a script, name an issue-pilot command in the slash-and-colon spelling (`/issue-pilot` immediately followed by a colon and the name), tell the user `$issue-pilot-<name>` instead.
- `<the request>` stands for everything the user wrote after the name of this skill, in the message that invoked it. It is empty when they wrote nothing after the name.
- The instructions call the tool that asks the user a question `AskUserQuestion`. There is none you can rely on here: ask in one plain-text message, with every question numbered, and wait for the reply.
- No hook can be relied on in Codex, so nothing pauses this session on a usage limit and no prompt is checked before it reaches you. The checks a hook would make are made by the instruction at the top, where there is one.

Report a problem with issue-pilot as a GitHub issue in **INGEOTEC/issue-pilot**,
after the user has seen the exact text and agreed to send it.

What the user said went wrong: <the request>

**INGEOTEC/issue-pilot is a public repository.** Whatever is sent is published
and indexed, and cannot be taken back. So this command never sends personal or
project information, and **nothing leaves this machine before the user has seen
the exact title and body and chosen to send them.**

This command works in a repository that is not configured and after any failure,
with or without a description: do **not** run the configuration check that `init`, `plan`, `run` and `fix` make, and write
nothing inside the repository (the draft goes to a temporary file outside it).
Do not run the failing command again to see what it prints: use what this session
already holds. Never read environment-variable dumps, `.credentials.json`, the
Keychain, the shell history or a whole log file.

Do the steps in order.

## 1. What happened

From this session, collect:

- the issue-pilot command that failed and its arguments, or the driver command
  (`issues_run.sh ...`);
- the full error output, refusal message or traceback;
- what was expected, and what happened instead.

`<the request>` is the user's own description. If the session holds no failure **and**
no description was given, ask the user to describe what went wrong, and stop until
they do.

## 2. Environment

Read-only, one line each:

- the issue-pilot version, from
  `python3 "<ISSUE_PILOT_ROOT>/scripts/pilot_config.py" version`. Keep the
  version only: the path it prints is redacted (step 4);
- the host and its version: `claude --version`, `copilot --version`,
  `opencode --version` or `codex --version`, whichever this session runs in;
- `uname -sr` (no hostname: never the full `uname`, and never its `-n` option);
- `python3 --version`, `git --version` and `gh --version` (first line only);
- `node --version`, when the host is opencode.

A tool that is not installed is reported as `not installed`, not as an error.

## 3. The run, when there is one

Run `python3 "<ISSUE_PILOT_ROOT>/scripts/issues_state.py" status`. If it
prints a run, keep only:

- the issue-pilot version;
- the engine and the model/effort line;
- the driver state (running or not);
- for each item: its kind (an issue, or `fix-<k>`), its state, its attempts and its
  `fresh`/`depends` flags, **without its title** and without its issue number;
- the overall verdict line (for example "every issue is done", or "blocked: ..."
  with the reason redacted as in step 4);
- the usage verdicts: window names, percentages and `ok`/`wait`/`halt`.

**Never** include the phase 1 notes, issue titles, issue numbers, the repository
path or the branch name. If it prints no run, there is no "Run state" section.

If the project is configured and it matters to the problem, include the settings'
**kinds**, not their values: `tracker`, `landing`, `engine`, whether
`test_command`, `notes_marker`, `copilot_model`, `opencode_model` and `codex_model` are set, and
`watch`. The `model` and `effort` values may be included: they are public model
names.

## 4. Redaction

Before drafting, remove or replace, **everywhere** in the text (title, error
output, paths, state):

- **Paths and identities:**
  - absolute paths: the home directory becomes `~`, the repository directory
    becomes `<project>`, and `ISSUE_PILOT_HOME` becomes `<issue-pilot-home>`;
  - the plugin's install path becomes `<plugin>`;
  - user names and the hostname, anywhere, including inside paths and prompts.
- **People:**
  - e-mail addresses (including the git author's);
  - people's names;
  - institution names taken from the user's environment.
- **Secrets:**
  - any API key, token or secret: `CLAUDE_CODE_OAUTH_TOKEN` values, and
    `ghp_`, `gho_`, `github_pat_`, `sk-ant-` or `sk-` style tokens;
  - `Authorization` headers;
  - `token=` and `key=` query parameters;
  - URLs with credentials;
  - session ids.
- **The project:**
  - the project's git remote URL, its repository, organisation and branch names;
  - issue titles and issue text;
  - commit messages;
  - IP addresses.
- **Project content:** file names and any code or text of the user's project.

When in doubt, leave it out. Error messages keep their structure, with the
redacted pieces as placeholders (`<project>/.issue-pilot.json`,
`<issue-pilot-home>/logs/<branch>/driver.log`).

## 5. Log tail, asked separately

If the failure involves a run, propose a log excerpt:

- the last ~40 lines (at most) of the relevant log: `driver.log`, or the last
  `issue-<n>-attempt-<k>.log` when a session failed, from the logs directory that
  `issues_state.py status` names;
- redacted as in step 4, and with every line of project code, diff, issue text or
  model prose about the project **removed**. Keep the driver's own lines, exit
  statuses and error messages.

Show this excerpt **separately** from the rest and ask whether it may be included
(with the host's question tool, as in step 8). If the user says no, leave it out
and say in the report that a log excerpt exists and was withheld. Never offer a
whole log file.

## 6. Duplicates

Only if `gh auth status` succeeded, run (when it did not, skip this step, and say
in the report that no duplicate search was made):

```bash
gh issue list -R INGEOTEC/issue-pilot --label bug --state all --search "<2-4 keywords from the redacted title>"
```

If something matches, show the links and ask whether to open a new issue anyway or
stop. Do not comment on the existing issue.

## 7. Draft

In English, written to a temporary file **outside the repository**:

```bash
mktemp -t issue-pilot-bug.XXXXXX.md
```

(`-t` puts the file in `$TMPDIR`, or `/tmp`. Write the template as shown, without
a path or a shell variable in it: Copilot CLI asks for approval of a path it cannot
see, and an unattended session then has no draft file to report.)

- **Title:** descriptive, under ~70 characters, with no personal or project data.
- **Body**, in these sections:
  - Summary;
  - Steps to reproduce (the command, with redacted paths);
  - Expected;
  - Actual (the error output trimmed to the relevant part, keeping the traceback's
    head and tail);
  - Environment;
  - Run state (only if there is a run);
  - Log excerpt (only if the user approved it in step 5);
  - a final line: `_Reported with $issue-pilot-bug._`.

## 8. Consent

- Show the user the **exact** title and body that would be published, and say
  plainly that INGEOTEC/issue-pilot is **public**.
- Ask with the host's question tool (`AskUserQuestion`; it is `ask_user` in Copilot
  CLI and `question` in opencode; Codex CLI has none, so there put the choices in one plain-text message and wait for the reply). The choices are:
  - **Send it**;
  - **Change something**: apply the change, show the draft again and ask again;
  - **Cancel**.
- **Nothing is sent before the user chooses "Send it".** Cancelling sends nothing.
- If the question tool is unavailable or refused (an unattended session), do **not**
  send anything: print the draft file's path and stop.

## 9. Submit

- If `gh auth status` succeeds, run
  `gh issue create -R INGEOTEC/issue-pilot --label bug --title '<title>' --body-file <file>`
  and report the URL it prints.
- Otherwise (no `gh`, or not authenticated), build the URL
  `https://github.com/INGEOTEC/issue-pilot/issues/new?labels=bug&title=<urlencoded>&body=<urlencoded>`
  with `python3 -c` and `urllib.parse.quote`, and give it to the user. If the URL
  would exceed ~8000 characters, give the URL with only the title and the label,
  and tell the user to paste the body from the draft file.
- If `gh issue create` fails with something other than authentication, **never retry
  it**: report the error and offer the URL.

## 10. Clean up

Delete the draft file once the issue exists. Keep it if the user cancelled or has
to paste it, and say where it is.
