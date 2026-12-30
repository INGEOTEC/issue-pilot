"""The frontmatter of every command file must be valid for a strict YAML parser.

Claude Code reads the frontmatter of `commands/*.md` leniently; GitHub Copilot
CLI reads it as strict YAML and refuses to load a command whose `description` or
`argument-hint` is not a string (`argument-hint: [--force]` is a list) or is not
valid YAML at all (an unquoted `description` with a second `: `).  The toolkit
runs on the standard library only, so this is a rule narrower than YAML that
catches both observed failures and the usual ways of repeating them.
"""
import pathlib
import unittest

from support import ROOT

COMMANDS = sorted((ROOT / "commands").glob("*.md"))
STRING_KEYS = ("description", "argument-hint")
BAD_START = tuple("[]{},*&!|>%@`\"'")


def frontmatter_lines(text):
    """The lines between the leading `---` and the closing one."""
    lines = text.split("\n")
    if not lines or lines[0].rstrip() != "---":
        raise AssertionError("the file does not start with a '---' block")
    for i, line in enumerate(lines[1:], 1):
        if line.rstrip() == "---":
            return lines[1:i]
    raise AssertionError("the frontmatter is never closed")


def scalar_problem(value):
    """Why a strict YAML parser would not read `value` as a string, or None."""
    if not value:
        return "is empty"
    if value[0] in "\"'":
        quote = value[0]
        if len(value) < 2 or value[-1] != quote:
            return "starts with a quote it does not close"
        inner = value[1:-1]
        if quote == "'":
            inner = inner.replace("''", "")
            if "'" in inner:
                return "contains a single quote that is not doubled"
        else:
            if '"' in inner.replace('\\"', ""):
                return "contains a double quote that is not escaped"
        return None
    if value[0] in BAD_START:
        return "starts with %r, which YAML reads as syntax; quote it" % value[0]
    if value.startswith(("- ", "? ")):
        return "starts with an indicator (%r); quote it" % value[:2]
    if ": " in value:
        return "contains ': '; quote it"
    if " #" in value:
        return "contains ' #', which starts a comment; quote it"
    if value.endswith(":"):
        return "ends in ':'; quote it"
    return None


def problems(text):
    """Every reason the frontmatter of `text` would be rejected."""
    found = []
    for line in frontmatter_lines(text):
        if not line.strip():
            continue
        key, sep, value = line.partition(": ")
        if not sep and line.endswith(":"):
            key, value = line[:-1], ""
        elif not sep:
            found.append("line is not 'key: value': %r" % line)
            continue
        if key in STRING_KEYS:
            why = scalar_problem(value.strip())
            if why:
                found.append("%s %s" % (key, why))
    return found


def doc(*lines):
    return "\n".join(("---",) + lines + ("---", "body", ""))


class CommandFrontmatterTests(unittest.TestCase):
    def test_there_are_commands_to_check(self):
        self.assertGreaterEqual(len(COMMANDS), 9)

    def test_every_command_file_has_strict_yaml_frontmatter(self):
        for path in COMMANDS:
            with self.subTest(command=path.name):
                found = problems(path.read_text(encoding="utf-8"))
                self.assertEqual(found, [], "%s: %s" % (path.name, found))

    def test_every_command_file_has_a_description(self):
        for path in COMMANDS:
            with self.subTest(command=path.name):
                lines = frontmatter_lines(path.read_text(encoding="utf-8"))
                self.assertTrue(any(l.startswith("description: ") for l in lines))


class RunCommandEngineOption(unittest.TestCase):
    """`/issue-pilot:run --engine <name>`: documented, and the file still loads."""

    def setUp(self):
        self.text = (ROOT / "commands" / "run.md").read_text(encoding="utf-8")

    def test_the_frontmatter_still_loads_and_the_hint_names_the_option(self):
        self.assertEqual(problems(self.text), [])
        hint = [l for l in frontmatter_lines(self.text) if l.startswith("argument-hint: ")][0]
        self.assertIn("--engine claude|copilot|opencode", hint)
        self.assertEqual(hint.split(": ", 1)[1][0], '"')       # quoted: `[` is not a plain scalar

    def test_the_body_documents_the_option_and_what_it_is_for(self):
        flat = " ".join(self.text.split())
        self.assertIn("--engine", flat)
        self.assertIn("only for the driver", flat)
        self.assertIn("stays on that engine", flat)

    def test_the_report_names_the_engine_and_the_model(self):
        report = self.text.split("## 6. Report", 1)[1].split("## What the driver does", 1)[0]
        flat = " ".join(report.split())
        self.assertIn("the engine and the model", flat)
        self.assertIn("issues_state.py status", flat)

    def test_the_arguments_are_still_passed_whole_to_every_command(self):
        for command in ('issue_base.py" drift $ARGUMENTS', "notes-file --fresh $ARGUMENTS",
                        '--notes-file "$NOTES" $ARGUMENTS', "--plan-only $ARGUMENTS"):
            with self.subTest(command=command):
                self.assertIn(command, self.text)


class InitCommandCopilotQuestion(unittest.TestCase):
    """`/issue-pilot:init` asks for the Copilot model and effort when Copilot CLI is found (issue 64)."""

    def setUp(self):
        self.text = (ROOT / "commands" / "init.md").read_text(encoding="utf-8")
        self.flat = " ".join(self.text.split())

    def test_the_frontmatter_still_loads(self):
        self.assertEqual(problems(self.text), [])

    def test_it_runs_engines_and_explains_its_output(self):
        self.assertIn('pilot_config.py" engines', self.text)
        for needle in ("`installed`", "`models`", "`configured_model`", "`configured_effort`",
                       "starts no Copilot session"):
            self.assertIn(needle, self.flat)

    def test_it_asks_only_when_copilot_and_its_list_were_found(self):
        self.assertIn("(`copilot_model` and `copilot_effort`)", self.flat)
        self.assertIn("asked only if `copilot.installed` is `true` and `copilot.models` is not empty", self.flat)
        self.assertIn("whichever CLI init runs in", self.flat)
        self.assertIn("print the whole list", self.flat)
        self.assertIn("Copilot does not reveal its own default model", self.flat)

    def test_it_checks_the_chosen_id_before_writing(self):
        self.assertIn('pilot_config.py" copilot-models --check <id>', self.text)
        self.assertIn("On exit 2 show its message and ask again", self.flat)
        self.assertLess(self.text.index("copilot-models --check"), self.text.index("## 5. Write it"))

    def test_it_no_longer_says_the_copilot_settings_are_never_written(self):
        self.assertNotIn("neither asked about nor written", self.flat)
        self.assertIn("never asked about nor written here", self.flat)   # engine, copilot_max_credits
        for key in ("engine", "copilot_max_credits"):
            self.assertIn("`%s`" % key, self.flat)

    def test_the_report_covers_both_outcomes(self):
        report = self.text.split("## 7. Report", 1)[1]
        flat = " ".join(report.split())
        self.assertIn("`copilot_model` and `copilot_effort` too", flat)
        self.assertIn("because Copilot CLI was not found", flat)
        self.assertIn("`claude-sonnet-5.5` / `high`", flat)
        self.assertIn("running `/issue-pilot:init` again", flat)


class InitCommandOpencodeQuestion(unittest.TestCase):
    """`/issue-pilot:init` asks for the opencode model and effort when opencode is found (issue 71)."""

    def setUp(self):
        self.text = (ROOT / "commands" / "init.md").read_text(encoding="utf-8")
        self.flat = " ".join(self.text.split())

    def test_the_frontmatter_still_loads(self):
        self.assertEqual(problems(self.text), [])

    def test_it_runs_engines_and_explains_its_output(self):
        self.assertIn('pilot_config.py" engines', self.text)
        for needle in ("`installed`", "`models`", "~/.opencode/bin/opencode",
                       "starts no opencode session"):
            self.assertIn(needle, self.flat)

    def test_it_asks_only_when_opencode_is_installed(self):
        self.assertIn("(`opencode_model` and `opencode_effort`)", self.flat)
        self.assertIn("asked only if `opencode.installed` is `true`", self.flat)
        self.assertIn("nothing is asked about it and neither of its keys is written", self.flat)

    def test_it_offers_opencodes_own_default_first_and_writes_nothing_for_it(self):
        # The opencode question has its own text: it starts at its heading in round 3.
        options = self.flat.split("**opencode** (`opencode_model` and `opencode_effort`)", 1)[1]
        self.assertLess(options.index("opencode's own default"), options.index("the first ids of `models`"))
        self.assertIn("**\"opencode's own default\"**, recommended, which writes nothing", self.flat)
        self.assertIn("only when something other than the default was chosen", self.flat)

    def test_each_option_carries_the_effort(self):
        # Issue 84: the effort is part of every option, not a separate free-text question.
        question = self.flat.split("**opencode** (`opencode_model` and `opencode_effort`)", 1)[1]
        question = question.split("Do not ask about", 1)[0]
        self.assertIn("`#<variant>`", question)
        self.assertIn("high", question)
        self.assertNotIn("free text, default none", question)
        self.assertNotIn("follow-up", question)

    def test_a_typed_id_is_checked_before_writing(self):
        self.assertIn('pilot_config.py" opencode-models --check <id>', self.text)
        self.assertLess(self.text.index("opencode-models --check"), self.text.index("## 5. Write it"))

    def test_the_report_covers_both_outcomes(self):
        report = " ".join(self.text.split("## 7. Report", 1)[1].split())
        self.assertIn("`opencode_model` and `opencode_effort`", report)
        self.assertIn("opencode's own model", report)
        self.assertIn("the opencode settings were not asked about", report)

    def test_the_engine_lists_of_init_and_run_name_the_third_one(self):
        run = " ".join((ROOT / "commands" / "run.md").read_text(encoding="utf-8").split())
        self.assertIn("`opencode_model` and `opencode_effort`", run)
        self.assertIn("--engine <claude|copilot|opencode|codex>", run)


class InitCommandFlowsByTopic(unittest.TestCase):
    """`/issue-pilot:init` asks by topic in three rounds, the engines together (issue 81)."""

    def setUp(self):
        self.text = (ROOT / "commands" / "init.md").read_text(encoding="utf-8")
        self.step = " ".join(self.text.split("## 4.")[1].split("## 5.")[0].split())
        self.lower = self.step.lower()
        self.round3 = self.step.split("### Round 3", 1)[1]

    def test_the_three_rounds_come_in_order_by_topic(self):
        positions = [self.lower.index(title) for title in
                     ("where things live", "what a run checks", "who does the work")]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("three rounds", self.step)

    def test_nothing_speaks_of_two_calls_nor_of_a_follow_up_for_the_notes(self):
        self.assertNotIn("two calls", self.lower)
        notes = self.step.split("Notes left in the files", 1)[1].split("### Round 3", 1)[0]
        self.assertNotIn("follow-up", notes)
        self.assertNotIn("follow-up", self.step.split("### Round 2", 1)[1].split("### Round 3", 1)[0])

    def test_the_claude_question_is_asked_only_when_claude_is_installed(self):
        self.assertIn("`claude.installed: true`", self.round3)
        self.assertIn("asked only if `engines` (step 2) printed `claude.installed: true`", self.round3)
        self.assertIn("are **not** put in the values file", self.round3)

    def test_the_engines_are_asked_in_one_call_in_order_with_model_and_effort_together(self):
        positions = [self.round3.index(name) for name in
                     ("**Claude Code** (`model` and `effort`)",
                      "**GitHub Copilot CLI** (`copilot_model` and `copilot_effort`)",
                      "**opencode** (`opencode_model` and `opencode_effort`)")]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("one question per engine that is installed", self.round3)
        self.assertIn("names the model and the effort together", self.round3)
        self.assertIn("print the whole list", self.round3)

    def test_a_summary_of_what_was_found_comes_before_round_1(self):
        before = self.step.split("### Round 1", 1)[0]
        self.assertIn("summary", before)
        self.assertIn("which engines were found", before)

    def test_the_merge_question_is_in_round_2_and_the_marker_too(self):
        round2 = self.step.split("### Round 2", 1)[1].split("### Round 3", 1)[0]
        for needle in ("`test_command`", "`base_branch`", "Notes left in the files",
                       "merge the configuration pull request right away"):
            self.assertIn(needle, round2)

    def test_readme_and_website_name_the_merge_question_in_round_2_alike(self):
        # Corrects a review finding found after the fact (review fix-1: #81): both
        # documents had left the merge question out of their round 2.
        needle = ("whether to merge the configuration pull request right away")
        for name in ("README.md", "quarto/pages/configuration.qmd"):
            with self.subTest(name=name):
                flat = " ".join((ROOT / name).read_text(encoding="utf-8").split())
                paragraph = flat.split("asks by topic, in three rounds", 1)[1].split("who does the work", 1)[0]
                self.assertIn("is `pull_request`, " + needle, paragraph)


class InitOpencodeEffortInEveryOption(unittest.TestCase):
    """The opencode question of round 3 shows the effort in every option (issue 84)."""

    def setUp(self):
        text = (ROOT / "commands" / "init.md").read_text(encoding="utf-8")
        step = " ".join(text.split("## 4.")[1].split("## 5.")[0].split())
        self.round3 = step.split("### Round 3", 1)[1]
        self.question = self.round3.split("**opencode** (`opencode_model` and `opencode_effort`)", 1)[1]
        self.question = self.question.split("Do not ask about", 1)[0]

    def test_round_3_has_no_follow_up(self):
        self.assertNotIn("follow-up", self.round3)

    def test_a_listed_model_takes_the_current_effort_else_high(self):
        self.assertIn("with the current `opencode_effort` if one is set, else `high`", self.question)

    def test_the_current_option_shows_its_effort_or_none(self):
        self.assertIn('with the current `opencode_effort`, or "no effort" when none is set', self.question)

    def test_opencodes_own_default_carries_no_effort(self):
        self.assertIn('"opencode\'s own default", with no effort', self.question)
        self.assertIn("an effort without a model is ignored", self.question)

    def test_other_takes_an_optional_effort_and_the_variants_cannot_be_checked(self):
        self.assertIn("optionally followed by an effort", self.question)
        self.assertIn("`none`, or nothing, means no effort", self.question)
        self.assertIn("cannot list the variants", self.question)

    def test_the_report_names_the_effort_of_a_run(self):
        report = " ".join((ROOT / "commands" / "init.md").read_text(encoding="utf-8")
                          .split("## 7. Report", 1)[1].split())
        self.assertIn("`claude-agent/sonnet#high`", report)
        self.assertIn('or "no effort"', report)

    def test_readme_and_website_propose_high_in_the_same_words(self):
        paragraphs = []
        for name in ("README.md", "quarto/pages/configuration.qmd"):
            flat = " ".join((ROOT / name).read_text(encoding="utf-8").split())
            paragraph = flat.split("When `opencode` is installed", 1)[1].split("nothing is asked or written.", 1)[0]
            with self.subTest(name=name):
                self.assertIn("proposed with the current effort, else `high`", paragraph)
                self.assertNotIn("free text", paragraph)
                self.assertNotIn("none by default", paragraph)
            paragraphs.append(paragraph)
        self.assertEqual(paragraphs[0], paragraphs[1])


class InitRecommendsKeepingTheConfigOut(unittest.TestCase):
    """`/issue-pilot:init` recommends `.issue-pilot.json` kept out of git and the
    issues directory versioned, on every hosting (issue 92)."""

    def setUp(self):
        text = (ROOT / "commands" / "init.md").read_text(encoding="utf-8")
        round1 = " ".join(text.split("### Round 1", 1)[1].split("### Round 2", 1)[0].split())
        rest = round1.split("3. **`.issue-pilot.json`**", 1)[1]
        self.q3, self.q4 = rest.split("4. **The issues directory**", 1)

    def test_question_3_recommends_kept_out_and_not_versioned_on_github(self):
        self.assertIn("Recommended: **kept out**, on every hosting, GitHub included", self.q3)
        self.assertNotIn("Recommended: versioned on GitHub", self.q3)

    def test_question_3_gives_the_models_as_the_reason(self):
        self.assertIn("models and effort", self.q3)
        self.assertIn("everyone", self.q3)
        self.assertIn("shares the same models on purpose", self.q3)

    def test_question_3_still_names_both_choices_and_the_exclude_file(self):
        for needle in ("versioned", "kept out", ".git/info/exclude"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.q3)

    def test_question_3_offers_the_current_state_first_on_a_configured_repository(self):
        self.assertIn("offer the current state first, marked as current", self.q3)

    def test_question_4_recommends_versioned_without_pointing_at_question_3(self):
        self.assertIn("Recommended: **versioned**", self.q4)
        self.assertNotIn("same choice as question 3", self.q4)


class PlanCommandForceOption(unittest.TestCase):
    """`/issue-pilot:plan --force` (review fix-2): documented, and the file still loads."""

    def setUp(self):
        self.text = (ROOT / "commands" / "plan.md").read_text(encoding="utf-8")

    def test_the_frontmatter_still_loads_and_the_hint_names_the_option(self):
        self.assertEqual(problems(self.text), [])
        hint = [l for l in frontmatter_lines(self.text) if l.startswith("argument-hint: ")][0]
        self.assertIn("--force", hint)
        self.assertEqual(hint.split(": ", 1)[1][0], '"')

    def test_the_body_says_what_force_is_and_that_a_plan_is_refused_with_a_run(self):
        flat = " ".join(self.text.split())
        self.assertIn("A plan is refused while a run is open", flat)
        self.assertIn("/issue-pilot:fix", flat)
        self.assertIn("--force", flat)
        self.assertIn("is not part of the request", flat)
        self.assertIn("`--force` alone is still an empty request", flat)


class BugCommand(unittest.TestCase):
    """`/issue-pilot:bug` (issue 88) reports a bug to INGEOTEC/issue-pilot, with consent.

    It is a prompt: these pin what the prompt promises, not what a model does with it.
    """

    def setUp(self):
        self.text = (ROOT / "commands" / "bug.md").read_text(encoding="utf-8")
        self.flat = " ".join(self.text.split())

    def test_the_frontmatter_loads_and_has_a_description(self):
        self.assertEqual(problems(self.text), [])
        lines = frontmatter_lines(self.text)
        self.assertTrue(any(l.startswith("description: ") for l in lines))
        hint = [l for l in lines if l.startswith("argument-hint: ")][0]
        self.assertEqual(hint.split(": ", 1)[1][0], '"')       # quoted: `[` is not a plain scalar

    def test_it_files_the_issue_in_the_public_repository_with_the_bug_label(self):
        for needle in ("INGEOTEC/issue-pilot", "--label bug", "gh issue create",
                       "issues/new?labels=bug", "urllib.parse.quote", "public"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.flat)

    def test_nothing_is_sent_before_the_user_chooses_to_send_it(self):
        self.assertIn("AskUserQuestion", self.text)
        self.assertIn("Nothing is sent before the user chooses", self.flat)
        self.assertIn("Cancelling sends nothing", self.flat)
        self.assertIn("unattended session", self.flat)

    def test_it_reads_the_os_without_the_hostname(self):
        self.assertIn("uname -sr", self.text)
        self.assertNotIn("uname -a", self.text)

    def test_the_log_excerpt_is_asked_separately_and_the_notes_and_titles_stay_out(self):
        self.assertIn("**separately**", self.flat)
        self.assertIn("Never offer a whole log file", self.flat)
        self.assertIn("**Never** include the phase 1 notes, issue titles", self.flat)

    def test_it_is_exempt_from_the_configuration_check(self):
        self.assertNotIn('pilot_config.py" check', self.text)
        self.assertIn("do **not** run the configuration check", self.flat)

    def test_the_scripts_it_runs_are_found_through_the_plugin_root(self):
        for script in ("pilot_config.py\" version", "issues_state.py\" status"):
            with self.subTest(script=script):
                self.assertIn("${CLAUDE_PLUGIN_ROOT}/scripts/" + script, self.text)

    # Review fix-1 of issue 88: the smoke test on the three hosts found these two.
    def test_the_draft_file_is_made_with_a_template_that_has_no_path_in_it(self):
        # Copilot CLI refuses, with nobody to approve, a shell path it cannot see
        # (`mktemp "${TMPDIR:-/tmp}/..."`), so an unattended session had no draft file.
        self.assertIn("mktemp -t issue-pilot-bug.XXXXXX.md", self.text)
        self.assertNotIn("${TMPDIR", self.text)
        self.assertIn("without\na path or a shell variable in it", self.text)

    def test_the_duplicate_search_runs_only_when_gh_is_authenticated(self):
        # Claude Code ran `gh issue list` after `gh auth status` had failed.
        self.assertIn("Only if `gh auth status` succeeded, run", self.flat)
        self.assertIn("no duplicate search was made", self.flat)

    def test_it_adds_no_script(self):
        self.assertNotIn("bug", " ".join(p.name for p in (ROOT / "scripts").glob("*.py")))


class CheckerTests(unittest.TestCase):
    """The rule itself must catch what it exists to catch."""

    def test_an_unquoted_flow_sequence_hint_is_caught(self):
        # close.md's old hint: YAML reads it as a list, not a string.
        found = problems(doc("description: Close it", "argument-hint: [--force]"))
        self.assertEqual(len(found), 1)
        self.assertIn("argument-hint", found[0])

    def test_an_unquoted_description_with_a_second_colon_is_caught(self):
        # pr.md's old description.
        found = problems(doc(
            "description: Finish an issue-pilot run: open its pull request, "
            "or land it the way the project is configured"))
        self.assertEqual(len(found), 1)
        self.assertIn("description", found[0])

    def test_the_quoted_forms_of_those_two_lines_pass(self):
        self.assertEqual(problems(doc(
            'description: "Finish an issue-pilot run: open its pull request"',
            'argument-hint: "[--force]"')), [])

    def test_other_ways_of_breaking_a_scalar_are_caught(self):
        for value in ("a # comment", "ends with:", "* anchor", "- item", "? key",
                      "& anchor", "! tag", "| block", "> fold", "@at", "%dir",
                      "{a: b}", '"unclosed', "'it's'", '"say "hi""', ""):
            with self.subTest(value=value):
                self.assertTrue(problems(doc("description: " + value)), value)

    def test_plain_scalars_the_commands_use_pass(self):
        for value in ("<what you want built> | --update <issue number>",
                      "<issue numbers, e.g. 165 166 170>",
                      "Record a finding (or a pull request), or, with no text, notes",
                      "'quoted ''twice'''", '"escaped \\" quote"'):
            with self.subTest(value=value):
                self.assertEqual(problems(doc("description: " + value)), [], value)

    def test_a_line_that_is_not_key_value_is_caught(self):
        self.assertTrue(problems(doc("description: ok", "stray text")))

    def test_a_file_without_a_frontmatter_block_is_caught(self):
        with self.assertRaises(AssertionError):
            problems("no frontmatter\n")
        with self.assertRaises(AssertionError):
            problems("---\ndescription: never closed\n")


class CodexInTheCommandFiles(unittest.TestCase):
    """Codex CLI is the fourth host and engine in the command files (issue 101).

    The files are edited once for every host: only the sentences that list the hosts,
    their question tools and the engines name Codex."""

    def text(self, name):
        return (ROOT / "commands" / f"{name}.md").read_text(encoding="utf-8")

    def flat(self, name):
        return " ".join(self.text(name).split())

    def round3(self):
        step = " ".join(self.text("init").split("## 4.")[1].split("## 5.")[0].split())
        return step.split("### Round 3", 1)[1]

    def test_init_detects_codex_with_the_engines_command(self):
        flat = self.flat("init")
        self.assertIn("what a shell can learn about the four engines", flat)
        for needle in ("`codex` is on `PATH`", "ids `codex app-server` lists",
                       "`default_model`", "starts no Codex session"):
            self.assertIn(needle, flat)
        self.assertNotIn("the three engines", flat)

    def test_init_asks_for_codex_last_and_only_when_it_is_installed(self):
        round3 = self.round3()
        positions = [round3.index(name) for name in
                     ("**Claude Code** (`model` and `effort`)",
                      "**GitHub Copilot CLI** (`copilot_model` and `copilot_effort`)",
                      "**opencode** (`opencode_model` and `opencode_effort`)",
                      "**Codex CLI** (`codex_model` and `codex_effort`)")]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("Claude, Copilot CLI, opencode, Codex CLI (four at most)", round3)
        self.assertIn("asked only if `codex.installed` is `true`", round3)
        self.assertNotIn("three at most", round3)

    def test_the_four_engines_stay_in_one_round(self):
        round3 = self.round3()
        self.assertIn("All four engines go in the same question round", round3)
        self.assertIn("four questions is the limit of one call of the question tool", round3)
        self.assertNotIn("follow-up", round3)
        self.assertIn("Codex CLI: id1, id2", round3)

    def test_the_codex_question_offers_its_own_default_first_and_writes_nothing_for_it(self):
        question = self.round3().split("**Codex CLI** (`codex_model` and `codex_effort`)", 1)[1]
        question = question.split("Do not ask about", 1)[0]
        self.assertLess(question.index("Codex's own default"), question.index("the first ids of `codex.models`"))
        self.assertIn('**"Codex\'s own default"**, recommended, which writes neither key', question)
        self.assertIn("only when something other than the default was chosen", question)
        self.assertIn("`codex.default_model`", question)
        self.assertIn("`low`, `medium`, `high`, `xhigh` or `max`", question)
        self.assertIn("names the model and the effort together", question)
        self.assertIn("with the current `codex_effort` if one is set, else `high`", question)
        self.assertIn("cannot check", question)

    def test_a_typed_codex_id_is_checked_before_writing(self):
        text = self.text("init")
        self.assertIn('pilot_config.py" codex-models --check <id>', text)
        self.assertLess(text.index("codex-models --check"), text.index("## 5. Write it"))

    def test_init_writes_and_reports_the_codex_keys(self):
        text = self.text("init")
        write = " ".join(text.split("## 5. Write it", 1)[1].split("## 6.", 1)[0].split())
        self.assertIn("`codex_model`, `codex_effort`", write)
        report = " ".join(text.split("## 7. Report", 1)[1].split())
        for needle in ("Codex CLI), each saying", "`codex_model` and `codex_effort`",
                       "Codex's own model", "the Codex settings were not asked about"):
            self.assertIn(needle, report)

    def test_init_says_codex_has_no_question_tool(self):
        flat = self.flat("init")
        self.assertIn("Codex CLI has none, so there the questions of a round go in one "
                      "plain-text message, numbered", flat)

    def test_run_names_the_engine_and_the_keys(self):
        run = self.text("run")
        hint = [l for l in frontmatter_lines(run) if l.startswith("argument-hint: ")][0]
        self.assertIn("--engine claude|copilot|opencode|codex", hint)
        self.assertEqual(problems(run), [])
        flat = self.flat("run")
        for needle in ("--engine <claude|copilot|opencode|codex>", "`codex_model` and `codex_effort`",
                       "or by Codex CLI", "`--engine codex`", "`copilot`, `opencode` or `codex` by the engine"):
            self.assertIn(needle, flat)

    def test_bug_reports_codexs_version_and_setting(self):
        flat = self.flat("bug")
        self.assertIn("`codex --version`", flat)
        self.assertIn("`opencode_model` and `codex_model` are set", flat)
        self.assertIn("`ask_user` in Copilot CLI and `question` in opencode; Codex CLI has none", flat)

    def test_usage_shows_codexs_windows_and_what_the_guard_cannot_do_there(self):
        flat = self.flat("usage")
        for needle in ("`codex_rate_limits`", "`5h` and `7d`", "`source` — `oauth_usage`, `headers`, `copilot_plan`, "
                       "`codex_rate_limits`, or `null`", "no usage spent", "runs hooks only once the user has trusted them",
                       "The driver takes this same reading itself, between sessions"):
            self.assertIn(needle, flat)
        self.assertIn("read-only", flat)

    def test_plan_and_fix_say_codex_has_no_question_tool_and_nothing_else_changed(self):
        for name in ("plan", "fix"):
            with self.subTest(command=name):
                flat = self.flat(name)
                self.assertIn("`ask_user` in Copilot CLI; Codex CLI has none, so there ask every "
                              "question in one plain-text message, numbered, and wait for the reply", flat)
                self.assertEqual(problems(self.text(name)), [])

    def test_the_codex_skills_say_the_same_in_codex_spelling(self):
        # The skills are generated from the files above (tests/test_codex_commands.py pins
        # that); here only that what was said about Codex reached them.
        skills = ROOT / "codex" / "skills"
        run = (skills / "issue-pilot-run" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("--engine <claude|copilot|opencode|codex>", run)
        init = (skills / "issue-pilot-init" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("**Codex CLI** (`codex_model` and `codex_effort`)", init)
        self.assertNotIn("/issue-pilot:", init)


if __name__ == "__main__":
    unittest.main()
