"""Per-repository configuration, and the precedence between its three sources.

The point of these tests is the precedence: a project setting must beat the
default, and a single run's environment must beat the project.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time
import unittest

from support import ROOT, SCRIPTS, STUBS, PilotTestCase


class Configuration(PilotTestCase):
    def get(self, key, env=None):
        return self.run_script("pilot_config.py", "get", key,
                               env=env).stdout.strip()

    def test_defaults_apply_with_no_config_file(self):
        self.assertEqual(self.get("model"), "sonnet")
        self.assertEqual(self.get("branch_prefix"), "issues")
        self.assertEqual(self.get("max_attempts"), "3")

    def test_unset_settings_print_nothing(self):
        # The shell reads these with $(...); an unset one has to be empty, not
        # the word "None".
        self.assertEqual(self.get("test_command"), "")
        self.assertEqual(self.get("base_branch"), "")
        self.assertEqual(self.get("issue_labels"), "")

    def test_the_project_file_overrides_the_defaults(self):
        self.write_config({"model": "opus", "test_command": "make test"})
        self.assertEqual(self.get("model"), "opus")
        self.assertEqual(self.get("test_command"), "make test")

    def test_the_environment_overrides_the_project_file(self):
        self.write_config({"model": "opus"})
        self.assertEqual(self.get("model", env={"ISSUE_PILOT_MODEL": "haiku"}),
                         "haiku")

    def test_typed_settings_survive_the_environment(self):
        self.assertEqual(self.get("max_attempts",
                                  env={"ISSUE_PILOT_MAX_ATTEMPTS": "5"}), "5")
        self.assertEqual(self.get("pr_draft",
                                  env={"ISSUE_PILOT_PR_DRAFT": "true"}), "True")
        self.assertEqual(self.get("issue_labels",
                                  env={"ISSUE_PILOT_ISSUE_LABELS": "a, b"}), "a,b")

    # The two engines, and the model settings each of them reads (issue 57).
    def test_the_engine_has_no_default_and_prints_nothing(self):
        self.assertEqual(self.get("engine"), "")

    def test_each_engine_has_defaults_of_its_own(self):
        self.assertEqual((self.get("model"), self.get("effort")), ("sonnet", "high"))
        self.assertEqual((self.get("copilot_model"), self.get("copilot_effort")),
                         ("claude-sonnet-5.5", "high"))

    def test_a_setting_of_one_engine_never_leaks_into_the_other(self):
        self.write_config({"model": "opus", "effort": "low"})
        self.assertEqual((self.get("copilot_model"), self.get("copilot_effort")),
                         ("claude-sonnet-5.5", "high"))
        self.write_config({"model": "opus", "effort": "low",
                           "copilot_model": "gpt-6.2-sol", "copilot_effort": "off"})
        self.assertEqual((self.get("model"), self.get("effort")), ("opus", "low"))

    def test_the_new_settings_have_their_environment_overrides(self):
        self.assertEqual(self.get("engine", env={"ISSUE_PILOT_ENGINE": "copilot"}), "copilot")
        self.assertEqual(self.get("copilot_model", env={"ISSUE_PILOT_COPILOT_MODEL": "x"}), "x")
        self.assertEqual(self.get("copilot_effort", env={"ISSUE_PILOT_COPILOT_EFFORT": "off"}), "off")
        # ...and ISSUE_PILOT_MODEL is the Claude engine's alone.
        self.assertEqual(self.get("copilot_model", env={"ISSUE_PILOT_MODEL": "haiku"}),
                         "claude-sonnet-5.5")

    def test_the_engine_is_validated_and_the_others_are_not(self):
        self.write_config({"test_command": "true", "engine": "gemini"})
        out = self.run_script("pilot_config.py", "check", check=False)
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("engine", out.stderr + out.stdout)
        self.write_config({"test_command": "true", "engine": "copilot",
                           "copilot_model": "anything-at-all", "copilot_effort": "off"})
        self.assertEqual(self.run_script("pilot_config.py", "check", check=False).returncode, 0)

    def test_copilot_max_credits_has_no_default_and_an_environment_override(self):
        self.assertEqual(self.get("copilot_max_credits"), "")
        self.write_config({"copilot_max_credits": 200})
        self.assertEqual(self.get("copilot_max_credits"), "200")
        self.assertEqual(self.get("copilot_max_credits",
                                  env={"ISSUE_PILOT_COPILOT_MAX_CREDITS": "50"}), "50")

    def test_copilot_max_credits_is_validated(self):
        for value, ok in ((30, True), (200, True), (29, False), (0, False), (-5, False),
                          ("100", False), (True, False), (31.5, False)):
            with self.subTest(value=value):
                self.write_config({"test_command": "true", "copilot_max_credits": value})
                code = self.run_script("pilot_config.py", "check", check=False).returncode
                self.assertEqual(code == 0, ok)

    def test_the_new_settings_are_described(self):
        out = self.run_script("pilot_config.py", "show", "--describe").stdout
        for key in ("engine", "copilot_model", "copilot_effort", "copilot_max_credits"):
            self.assertRegex(out, r"(?m)^%s\n" % key)

    # The third engine (issue 69): two settings that only it reads.
    def test_the_opencode_settings_are_described_and_have_no_default(self):
        out = self.run_script("pilot_config.py", "show", "--describe").stdout
        for key in ("opencode_model", "opencode_effort"):
            self.assertRegex(out, r"(?m)^%s\n" % key)
            self.assertEqual(self.get(key), "")

    def test_the_opencode_settings_and_their_overrides(self):
        self.write_config({"test_command": "true", "engine": "opencode",
                           "opencode_model": "claude-agent/sonnet", "opencode_effort": "high"})
        self.assertEqual(self.get("engine"), "opencode")
        self.assertEqual((self.get("opencode_model"), self.get("opencode_effort")),
                         ("claude-agent/sonnet", "high"))
        self.assertEqual(self.get("opencode_model", env={"ISSUE_PILOT_OPENCODE_MODEL": "ollama/x"}),
                         "ollama/x")
        self.assertEqual(self.get("opencode_effort", env={"ISSUE_PILOT_OPENCODE_EFFORT": "low"}),
                         "low")
        # ...and they are not the other engines' settings.
        self.assertEqual((self.get("model"), self.get("effort"), self.get("copilot_model")),
                         ("sonnet", "high", "claude-sonnet-5.5"))
        self.assertEqual(self.get("model", env={"ISSUE_PILOT_OPENCODE_MODEL": "ollama/x"}), "sonnet")

    def test_opencode_standalone_is_off_by_default_and_overridable(self):
        out = self.run_script("pilot_config.py", "show", "--describe").stdout
        self.assertRegex(out, r"(?m)^opencode_standalone\n")
        self.write_config({"test_command": "true"})
        self.assertEqual(self.get("opencode_standalone"), "False")
        self.write_config({"test_command": "true", "opencode_standalone": True})
        self.assertEqual(self.get("opencode_standalone"), "True")
        self.assertEqual(self.get("opencode_standalone",
                                  env={"ISSUE_PILOT_OPENCODE_STANDALONE": "false"}), "False")
        self.write_config({"test_command": "true"})
        for value in ("true", "1", "yes", "on"):
            self.assertEqual(self.get("opencode_standalone",
                                      env={"ISSUE_PILOT_OPENCODE_STANDALONE": value}), "True")

    def test_check_refuses_an_opencode_standalone_that_is_not_a_boolean(self):
        self.write_config({"test_command": "true", "opencode_standalone": True})
        self.assertEqual(self.run_script("pilot_config.py", "check", check=False).returncode, 0)
        for bad in ("yes", "true", 1, None):
            with self.subTest(value=bad):
                self.write_config({"test_command": "true", "opencode_standalone": bad})
                out = self.run_script("pilot_config.py", "check", check=False)
                self.assertNotEqual(out.returncode, 0)
                self.assertIn("opencode_standalone", out.stderr + out.stdout)

    def test_check_accepts_opencode_and_refuses_what_is_not_an_engine(self):
        self.write_config({"test_command": "true", "engine": "opencode",
                           "opencode_model": "ollama/qwen3:4b-instruct#low", "opencode_effort": "high"})
        self.assertEqual(self.run_script("pilot_config.py", "check", check=False).returncode, 0)
        self.write_config({"test_command": "true", "engine": "nope"})
        out = self.run_script("pilot_config.py", "check", check=False)
        self.assertNotEqual(out.returncode, 0)
        for engine in ("claude", "copilot", "opencode"):
            self.assertIn(engine, out.stderr + out.stdout)

    def test_check_refuses_an_empty_opencode_model_or_effort(self):
        for key in ("opencode_model", "opencode_effort"):
            for bad in ("", "  ", 3):
                with self.subTest(key=key, value=bad):
                    self.write_config({"test_command": "true", key: bad})
                    out = self.run_script("pilot_config.py", "check", check=False)
                    self.assertNotEqual(out.returncode, 0)
                    self.assertIn(key, out.stderr + out.stdout)

    def test_watch_is_on_by_default(self):
        self.assertEqual(self.get("watch"), "True")

    def test_watch_can_be_turned_off_by_the_project_file(self):
        self.write_config({"watch": False})
        self.assertEqual(self.get("watch"), "False")

    def test_watch_can_be_turned_off_by_the_environment(self):
        self.assertEqual(self.get("watch", env={"ISSUE_PILOT_WATCH": "0"}), "False")
        self.write_config({"watch": True})
        self.assertEqual(self.get("watch", env={"ISSUE_PILOT_WATCH": "0"}), "False")

    def test_an_unknown_setting_is_rejected(self):
        out = self.run_script("pilot_config.py", "get", "nonsense", check=False)
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("unknown setting", out.stderr)

    def test_an_unknown_key_in_the_file_warns_but_does_not_stop_a_run(self):
        self.write_config({"modle": "opus"})
        out = self.run_script("pilot_config.py", "get", "model")
        self.assertIn("modle", out.stderr)
        self.assertEqual(out.stdout.strip(), "sonnet")

    def test_a_broken_config_file_says_where(self):
        (self.repo / ".issue-pilot.json").write_text("{not json")
        out = self.run_script("pilot_config.py", "show", check=False)
        self.assertNotEqual(out.returncode, 0)
        self.assertIn(".issue-pilot.json", out.stderr)

    def test_the_base_branch_falls_back_to_the_default_branch_on_github(self):
        out = self.run_script("pilot_config.py", "base-branch",
                              env={"FAKE_GH_DEFAULT_BRANCH": "develop"})
        self.assertEqual(out.stdout.strip(), "develop")

    def test_a_configured_base_branch_does_not_ask_github(self):
        self.write_config({"base_branch": "release"})
        out = self.run_script("pilot_config.py", "base-branch",
                              env={"FAKE_GH_DEFAULT_BRANCH": "develop"})
        self.assertEqual(out.stdout.strip(), "release")

    def check(self, **env):
        return self.run_script("pilot_config.py", "check", check=False, env=env)

    def test_check_refuses_a_repository_with_no_configuration(self):
        out = self.check()
        self.assertEqual(out.returncode, 1)
        self.assertIn("is missing", out.stderr)
        self.assertIn("/issue-pilot:init", out.stderr)

    def test_check_accepts_a_configuration_that_says_what_green_means(self):
        self.write_config({"test_command": "pytest -q"})
        out = self.check()
        self.assertEqual(out.returncode, 0)
        self.assertIn(".issue-pilot.json", out.stdout)

    def test_check_refuses_a_configuration_without_a_test_command(self):
        # Everything else has a sensible fallback; this one does not.
        self.write_config({"model": "opus"})
        out = self.check()
        self.assertEqual(out.returncode, 1)
        self.assertIn("test_command", out.stderr)

    def test_check_refuses_a_typo_that_the_runtime_would_tolerate(self):
        self.write_config({"test_command": "true", "modle": "opus"})
        out = self.check()
        self.assertEqual(out.returncode, 1)
        self.assertIn("modle", out.stderr)

    def test_check_refuses_a_file_that_is_not_json(self):
        (self.repo / ".issue-pilot.json").write_text("{not json")
        out = self.check()
        self.assertEqual(out.returncode, 1)
        self.assertIn("not valid JSON", out.stderr)

    def test_the_tracker_settings_have_their_defaults(self):
        self.assertEqual(self.get("tracker"), "github")
        self.assertEqual(self.get("issues_dir"), "issues")
        self.assertEqual(self.get("landing"), "pull_request")
        shown = json.loads(self.run_script("pilot_config.py", "show").stdout)
        self.assertEqual((shown["tracker"], shown["issues_dir"], shown["landing"]),
                         ("github", "issues", "pull_request"))

    def test_the_environment_overrides_the_tracker(self):
        self.write_config({"test_command": "true", "tracker": "github"})
        self.assertEqual(self.get("tracker", env={"ISSUE_PILOT_TRACKER": "local"}), "local")

    def test_check_refuses_an_unknown_tracker(self):
        self.write_config({"test_command": "true", "tracker": "jira"})
        out = self.check()
        self.assertEqual(out.returncode, 1)
        self.assertIn("tracker", out.stderr)
        self.assertIn("jira", out.stderr)

    def test_check_refuses_an_unknown_landing(self):
        self.write_config({"test_command": "true", "landing": "yolo"})
        out = self.check()
        self.assertEqual(out.returncode, 1)
        self.assertIn("landing", out.stderr)

    def test_check_refuses_an_issues_dir_that_leaves_the_repository(self):
        for bad in ("/tmp/issues", "../issues", "a/../../b", "", "  ", 7):
            with self.subTest(issues_dir=bad):
                self.write_config({"test_command": "true", "issues_dir": bad})
                out = self.check()
                self.assertEqual(out.returncode, 1)
                self.assertIn("issues_dir", out.stderr)

    def test_check_accepts_the_valid_values(self):
        for landing in ("pull_request", "merge", "push", "branch"):
            self.write_config({"test_command": "true", "tracker": "local",
                               "issues_dir": "docs/tickets", "landing": landing,
                               "base_branch": "main"})
            self.assertEqual(self.check().returncode, 0, landing)

    def test_check_refuses_an_empty_copilot_model_and_names_the_setting(self):
        for bad in ("", "  ", 7, None, ["gpt-6"]):
            with self.subTest(copilot_model=bad):
                self.write_config({"test_command": "true", "copilot_model": bad})
                out = self.check()
                self.assertEqual(out.returncode, 1)
                self.assertIn("copilot_model", out.stderr)

    def test_check_refuses_a_copilot_effort_that_is_not_an_accepted_level(self):
        for bad in ("", "extreme", "High", 3, None):
            with self.subTest(copilot_effort=bad):
                self.write_config({"test_command": "true", "copilot_effort": bad})
                out = self.check()
                self.assertEqual(out.returncode, 1)
                self.assertIn("copilot_effort", out.stderr)

    def test_check_accepts_every_copilot_effort_level_and_any_model_id(self):
        # The id is not checked against Copilot's list here: `check` runs on every
        # command and must work on a machine with no Copilot CLI.
        for level in ("off", "none", "minimal", "low", "medium", "high", "xhigh", "max"):
            with self.subTest(copilot_effort=level):
                self.write_config({"test_command": "true", "copilot_model": "no-such-model",
                                   "copilot_effort": level})
                self.assertEqual(self.check().returncode, 0)

    def test_notes_marker_is_absent_by_default_and_read_back_as_written(self):
        self.write_config({"test_command": "true"})
        self.assertEqual(self.run_script("pilot_config.py", "get", "notes_marker").stdout, "")
        self.assertIsNone(json.loads(self.run_script("pilot_config.py", "show").stdout)["notes_marker"])
        self.assertEqual(self.check().returncode, 0)
        self.write_config({"test_command": "true", "notes_marker": "\\COMMENT{"})
        self.assertEqual(self.run_script("pilot_config.py", "get", "notes_marker").stdout.strip(),
                         "\\COMMENT{")
        self.assertEqual(self.check().returncode, 0)

    def test_check_refuses_a_notes_marker_that_is_not_a_single_line_string(self):
        for bad in ("", 7, None, ["x"], "a\nb", "a\rb"):
            with self.subTest(notes_marker=bad):
                self.write_config({"test_command": "true", "notes_marker": bad})
                out = self.check()
                self.assertEqual(out.returncode, 1)
                self.assertIn("notes_marker", out.stderr)

    def test_notes_marker_can_be_set_for_one_run_by_the_environment(self):
        self.write_config({"test_command": "true"})
        out = self.run_script("pilot_config.py", "get", "notes_marker",
                              env={"ISSUE_PILOT_NOTES_MARKER": "TODO(pilot):"})
        self.assertEqual(out.stdout.strip(), "TODO(pilot):")

    def fake_gh_that_logs(self):
        """A `gh` that records any call and fails; returns the log's path."""
        log = self.repo.parent / "gh-calls.log"
        gh = self.bindir / "gh"
        gh.write_text("#!/bin/sh\necho \"$@\" >> %s\nexit 1\n" % log)
        gh.chmod(0o755)
        return log

    def test_uses_github_for_the_three_configurations(self):
        def uses():
            return self.run_script("pilot_config.py", "uses-github").stdout.strip()
        self.assertEqual(uses(), "yes")
        self.write_config({"test_command": "true", "tracker": "local"})
        self.assertEqual(uses(), "yes")
        self.write_config({"test_command": "true", "tracker": "local", "landing": "merge"})
        self.assertEqual(uses(), "no")
        self.write_config({"test_command": "true", "tracker": "github", "landing": "merge"})
        self.assertEqual(uses(), "yes")

    def test_remote_prints_origin_only_when_it_exists(self):
        self.assertEqual(self.run_script("pilot_config.py", "remote").stdout, "origin\n")
        self._git("remote", "remove", "origin")
        out = self.run_script("pilot_config.py", "remote")
        self.assertEqual((out.returncode, out.stdout), (0, ""))

    def test_without_github_the_base_branch_never_calls_gh(self):
        log = self.fake_gh_that_logs()
        self.write_config({"test_command": "true", "tracker": "local", "landing": "merge",
                           "base_branch": "release"})
        out = self.run_script("pilot_config.py", "base-branch")
        self.assertEqual(out.stdout.strip(), "release")
        self.write_config({"test_command": "true", "tracker": "local", "landing": "merge"})
        self._git("checkout", "-q", "-b", "wip")
        out = self.run_script("pilot_config.py", "base-branch")
        self.assertEqual(out.stdout.strip(), "wip")
        out = self.run_script("pilot_config.py", "default-branch")
        self.assertEqual(out.stdout, "\n")
        self.assertFalse(log.exists() and log.read_text())

    def test_with_github_a_gh_that_cannot_answer_falls_back_to_head(self):
        log = self.fake_gh_that_logs()
        out = self.run_script("pilot_config.py", "base-branch")
        self.assertEqual(out.stdout.strip(), "main")
        self.assertTrue(log.read_text())

    def test_check_wants_a_base_branch_when_there_is_no_github(self):
        problem = "base_branch is not set, and without GitHub there is nothing to ask for a default"
        self.write_config({"test_command": "true", "tracker": "local", "landing": "merge"})
        out = self.check()
        self.assertEqual(out.returncode, 1)
        self.assertIn(problem, out.stderr)
        self.write_config({"test_command": "true", "tracker": "local", "landing": "merge",
                           "base_branch": "  "})
        self.assertIn(problem, self.check().stderr)
        self.write_config({"test_command": "true", "tracker": "local", "landing": "merge",
                           "base_branch": "main"})
        self.assertEqual(self.check().returncode, 0)
        # With GitHub there is a default to ask for, so nothing is missing.
        self.write_config({"test_command": "true"})
        self.assertEqual(self.check().returncode, 0)
        self.write_config({"test_command": "true", "tracker": "local"})
        self.assertEqual(self.check().returncode, 0)

    def test_detect_proposes_the_projects_own_test_command(self):
        (self.repo / "Makefile").write_text("test:\n\tpytest\n")
        proposal = json.loads(self.run_script("pilot_config.py", "detect").stdout)
        self.assertEqual(proposal["test_command"], "make test")

    def test_detect_falls_back_through_the_ecosystems(self):
        cases = [
            ({"package.json": '{"scripts": {"test": "jest"}}'}, "npm test"),
            ({"pyproject.toml": "[project]\nname = 'x'\n"}, "pytest -q"),
            ({"Cargo.toml": "[package]\n"}, "cargo test"),
            ({"go.mod": "module x\n"}, "go test ./..."),
        ]
        for files, expected in cases:
            with self.subTest(expected=expected):
                for name, body in files.items():
                    (self.repo / name).write_text(body)
                proposal = json.loads(
                    self.run_script("pilot_config.py", "detect").stdout)
                self.assertEqual(proposal["test_command"], expected)
                for name in files:
                    (self.repo / name).unlink()

    def test_detect_admits_when_it_cannot_tell(self):
        proposal = json.loads(self.run_script("pilot_config.py", "detect").stdout)
        self.assertIsNone(proposal["test_command"])
        self.assertEqual(proposal["base_branch"], "main")

    def test_state_lives_under_issue_pilot_home(self):
        out = self.run_script("pilot_config.py", "path")
        self.assertTrue(out.stdout.strip().startswith(str(self.home)))


GITHUB_URL = "https://github.com/example/repo.git"
OVERLEAF_URL = "https://git.overleaf.com/abc123"


class ExistingConfiguration(PilotTestCase):
    """`current`, `detect` and `write`: what init keeps, proposes and writes.

    Added by a review fix (fix-3): init used to leave to the session both
    reading the existing file and writing the new one, so whatever the session
    did not remember was lost.
    """

    BASE = {"test_command": "make test", "base_branch": "main"}

    def pc(self, *args, check=True, env=None):
        return self.run_script("pilot_config.py", *args, check=check, env=env)

    def current(self):
        return json.loads(self.pc("current").stdout)

    def detect(self):
        return json.loads(self.pc("detect").stdout)

    def file_text(self):
        return (self.repo / ".issue-pilot.json").read_text()

    def write(self, values, check=True):
        path = self.repo.parent / "values.json"
        path.write_text(json.dumps(values))
        return self.pc("write", "--values-file", str(path), check=check)

    def tex(self, body, name="main.tex"):
        (self.repo / name).write_text(body)
        self._git("add", name)
        self._git("commit", "-qm", "add " + name)

    # --- current ---------------------------------------------------------

    def test_current_is_empty_with_no_file(self):
        self.assertEqual(self.current(), {})

    def test_current_prints_what_the_file_holds_and_nothing_else(self):
        self.write_config({"test_command": "make test", "watch": False})
        self.assertEqual(self.current(), {"test_command": "make test", "watch": False})

    def test_current_ignores_the_environment(self):
        self.write_config({"model": "opus"})
        out = self.pc("current", env={"ISSUE_PILOT_MODEL": "haiku"})
        self.assertEqual(json.loads(out.stdout), {"model": "opus"})

    def test_current_fails_on_a_broken_file_or_one_that_is_not_an_object(self):
        (self.repo / ".issue-pilot.json").write_text("{not json")
        out = self.pc("current", check=False)
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("not valid JSON", out.stderr)
        (self.repo / ".issue-pilot.json").write_text("[1]")
        out = self.pc("current", check=False)
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("expected a JSON object", out.stderr)

    # --- detect starts from the file ------------------------------------

    def test_detect_with_no_file_has_nothing_detected_apart_from_the_proposal(self):
        (self.repo / "Makefile").write_text("test:\n\tpytest\n")
        proposal = self.detect()
        self.assertEqual(proposal["test_command"], "make test")
        self.assertEqual(proposal["detected"], {})

    def test_detect_proposes_the_existing_values_and_reports_what_it_detected(self):
        (self.repo / "Makefile").write_text("test:\n\tpytest\n")
        self.write_config({"test_command": "python3 -m unittest", "model": "opus",
                           "branch_prefix": "work", "watch": False})
        proposal = self.detect()
        self.assertEqual(proposal["test_command"], "python3 -m unittest")
        self.assertEqual(proposal["model"], "opus")
        self.assertEqual(proposal["branch_prefix"], "work")
        self.assertIs(proposal["watch"], False)
        self.assertEqual(proposal["effort"], "high")           # neither: the default
        self.assertEqual(proposal["base_branch"], "main")      # neither: detected
        self.assertEqual(proposal["detected"], {"test_command": "make test",
                                                "model": "sonnet", "branch_prefix": "issues",
                                                "watch": True})

    def test_detect_lists_no_detected_value_for_a_setting_that_agrees_with_the_proposal(self):
        self.write_config({"test_command": "true", "notes_marker": "NOTE("})
        proposal = self.detect()
        self.assertEqual(proposal["notes_marker"], "NOTE(")
        self.assertIsNone(proposal["detected"].get("notes_marker"))

    def test_detect_fails_on_a_broken_existing_file(self):
        (self.repo / ".issue-pilot.json").write_text("{not json")
        out = self.pc("detect", check=False)
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("not valid JSON", out.stderr)

    # --- the notes_marker proposal --------------------------------------

    def marker(self):
        return self.detect()["notes_marker"]

    def test_notes_marker_is_proposed_for_each_form_of_definition(self):
        forms = ["\\newcommand{\\COMMENT}[1]{#1}", "\\newcommand\\COMMENT[1]{#1}",
                 "\\renewcommand{\\COMMENT}[1]{#1}", "\\providecommand{\\COMMENT}[1]{#1}",
                 "\\DeclareRobustCommand{\\COMMENT}[1]{#1}",
                 "\\newcommand*{\\COMMENT}[1]{#1}"]
        for form in forms:
            with self.subTest(form=form):
                self.tex(form + "\n")
                self.assertEqual(self.marker(), "\\COMMENT{")
                self._git("rm", "-qf", "main.tex")
                self._git("commit", "-qm", "rm")

    def test_notes_marker_uses_the_name_found_and_looks_in_sty_and_cls(self):
        for name, ext in (("TODO", "sty"), ("NOTE", "cls"), ("FIXME", "tex")):
            with self.subTest(name=name):
                self.tex("\\newcommand{\\%s}[1]{}\n" % name, "x." + ext)
                self.assertEqual(self.marker(), "\\%s{" % name)
                self._git("rm", "-qf", "x." + ext)
                self._git("commit", "-qm", "rm")

    def test_notes_marker_is_proposed_from_a_file_in_a_subdirectory(self):
        (self.repo / "sections").mkdir()
        self.tex("\\newcommand{\\TODO}[1]{}\n", "sections/a.tex")
        self.assertEqual(self.marker(), "\\TODO{")

    def test_the_same_name_defined_twice_is_still_one_name(self):
        self.tex("\\newcommand{\\COMMENT}[1]{}\n", "a.tex")
        self.tex("\\renewcommand{\\COMMENT}[1]{}\n", "b.tex")
        self.assertEqual(self.marker(), "\\COMMENT{")

    def test_no_marker_is_proposed_when_nothing_is_defined_and_nothing_is_in_use(self):
        self.tex("\\section{Intro}\n\\newcommand{\\comment}[1]{}\n")
        self.assertIsNone(self.marker())

    def test_no_marker_is_proposed_for_other_names_or_spellings(self):
        self.tex("\\newcommand{\\comment}[1]{}\n\\newcommand{\\COMMENTS}[1]{}\n"
                 "\\newcommand{\\MYTODO}[1]{}\n")
        self.assertIsNone(self.marker())

    def test_no_marker_is_proposed_when_two_names_are_defined(self):
        self.tex("\\newcommand{\\COMMENT}[1]{}\n\\newcommand{\\TODO}[1]{}\n")
        self.assertIsNone(self.marker())

    def test_no_marker_is_proposed_from_a_file_that_is_not_latex_or_not_tracked(self):
        (self.repo / "notes.md").write_text("\\newcommand{\\COMMENT}[1]{}\n")
        self._git("add", "notes.md")
        (self.repo / "untracked.tex").write_text("\\newcommand{\\COMMENT}[1]{}\n")
        self.assertIsNone(self.marker())

    def test_no_marker_and_no_failure_with_no_tex_file_at_all(self):
        proposal = self.detect()
        self.assertIn("notes_marker", proposal)
        self.assertIsNone(proposal["notes_marker"])

    def test_no_marker_and_no_failure_when_git_grep_cannot_run(self):
        # Not a git repository for `git grep`: the repository root is wrong.
        sys.path.insert(0, str(SCRIPTS))
        import pilot_config
        self.assertIsNone(pilot_config.detect_notes_marker(self.repo.parent / "nowhere"))

    def test_a_configured_marker_wins_over_the_detected_one(self):
        self.tex("\\newcommand{\\COMMENT}[1]{}\n")
        self.write_config({"test_command": "true", "notes_marker": "\\TODO{"})
        proposal = self.detect()
        self.assertEqual(proposal["notes_marker"], "\\TODO{")
        self.assertEqual(proposal["detected"]["notes_marker"], "\\COMMENT{")

    # --- notes in use, in any kind of file (review fix-4) ----------------

    def notes(self):
        return self.detect()["notes"]

    def test_a_qmd_with_a_note_proposes_the_marker_from_its_use(self):
        self.tex("# Results\n\n\\COMMENT{split this paragraph}\n", "report.qmd")
        proposal = self.detect()
        self.assertEqual(proposal["notes_marker"], "\\COMMENT{")
        self.assertEqual(proposal["notes"], {"suggested": "\\COMMENT{", "found": "\\COMMENT{",
                                             "source": "use"})

    def test_a_note_in_a_comment_of_a_program_is_found_too(self):
        self.tex("x = 1\n# \\TODO{use a log scale}\n", "analysis.py")
        proposal = self.detect()
        self.assertEqual(proposal["notes_marker"], "\\TODO{")
        self.assertEqual(proposal["notes"]["found"], "\\TODO{")
        self.assertEqual(proposal["notes"]["source"], "use")
        self.assertEqual(proposal["notes"]["suggested"], "\\COMMENT{")

    def test_a_latex_definition_still_reports_its_source_as_definition(self):
        self.tex("\\newcommand{\\NOTE}[1]{}\n\\NOTE{a use as well}\n")
        notes = self.notes()
        self.assertEqual((notes["found"], notes["source"]), ("\\NOTE{", "definition"))

    def test_the_definition_wins_over_a_different_name_in_use(self):
        self.tex("\\newcommand{\\COMMENT}[1]{}\n")
        self.tex("\\TODO{something}\n", "a.qmd")
        self.assertEqual(self.marker(), "\\COMMENT{")

    def test_two_names_in_use_propose_nothing(self):
        self.tex("\\COMMENT{one}\n", "a.qmd")
        self.tex("\\TODO{two}\n", "b.md")
        proposal = self.detect()
        self.assertIsNone(proposal["notes_marker"])
        self.assertEqual(proposal["notes"], {"suggested": "\\COMMENT{", "found": None,
                                             "source": None})

    def test_the_same_name_used_in_several_files_is_one_name(self):
        self.tex("\\COMMENT{one}\n", "a.qmd")
        self.tex("# \\COMMENT{two}\n", "b.py")
        self.assertEqual(self.marker(), "\\COMMENT{")

    def test_no_note_at_all_proposes_nothing_and_still_suggests_the_conventional_one(self):
        self.tex("plain text\n", "a.qmd")
        proposal = self.detect()
        self.assertIsNone(proposal["notes_marker"])
        self.assertEqual(proposal["notes"], {"suggested": "\\COMMENT{", "found": None,
                                             "source": None})

    def test_an_opening_brace_is_part_of_what_counts_as_a_note(self):
        self.tex("\\COMMENTS and \\COMMENT alone and \\COMMENT[x]\n", "a.qmd")
        self.assertIsNone(self.marker())

    def test_the_configured_value_in_the_config_file_is_not_a_find(self):
        self.write_config({"test_command": "true", "notes_marker": "\\COMMENT{"})
        self._git("add", ".issue-pilot.json")           # tracked, and `git grep` would see it
        proposal = self.detect()
        self.assertEqual(proposal["notes_marker"], "\\COMMENT{")          # the existing value
        self.assertIsNone(proposal["notes"]["found"])

    def test_an_untracked_file_is_not_a_find(self):
        (self.repo / "draft.qmd").write_text("\\COMMENT{not tracked}\n")
        self.assertIsNone(self.notes()["found"])

    def test_with_the_local_tracker_the_issues_directory_is_not_searched(self):
        (self.repo / "issues").mkdir()
        self.tex("\\COMMENT{quoted in an issue body}\n", "issues/0001-a.md")
        self.write_config({"test_command": "true", "tracker": "local"})
        self.assertIsNone(self.notes()["found"])
        self.tex("\\COMMENT{a real note}\n", "a.qmd")
        self.assertEqual(self.notes()["found"], "\\COMMENT{")

    def test_a_directory_named_issues_is_searched_with_another_tracker(self):
        (self.repo / "issues").mkdir()
        self.tex("\\COMMENT{a note}\n", "issues/a.qmd")
        self.write_config({"test_command": "true", "tracker": "github"})
        self.assertEqual(self.notes()["found"], "\\COMMENT{")

    def test_a_marker_already_in_the_file_stays_the_proposal_whatever_is_found(self):
        self.tex("\\TODO{a note}\n", "a.qmd")
        self.write_config({"test_command": "true", "notes_marker": "NOTE("})
        proposal = self.detect()
        self.assertEqual(proposal["notes_marker"], "NOTE(")
        self.assertEqual(proposal["notes"]["found"], "\\TODO{")
        self.assertEqual(proposal["detected"]["notes_marker"], "\\TODO{")

    def test_notes_is_not_a_setting(self):
        self.write_config(self.BASE)
        before = self.file_text()
        out = self.write(dict(self.BASE, notes={"found": None}), check=False)
        self.assertEqual(out.returncode, 2)
        self.assertIn("notes", out.stderr)
        self.assertEqual(self.file_text(), before)
        self.assertNotIn("notes", json.loads(self.pc("show").stdout))
        self.assertNotEqual(self.pc("get", "notes", check=False).returncode, 0)

    # --- write -----------------------------------------------------------

    def test_write_creates_the_file_with_the_settings_that_are_always_there(self):
        out = self.write(self.BASE)
        data = json.loads(self.file_text())
        self.assertEqual(data, {"base_branch": "main", "test_command": "make test",
                                "model": "sonnet", "effort": "high",
                                "tracker": "github", "landing": "pull_request"})
        self.assertEqual(list(data), ["base_branch", "test_command", "model", "effort",
                                      "tracker", "landing"])      # the order of DEFAULTS
        self.assertIn('added model: "sonnet"', out.stdout)
        self.assertEqual(self.pc("check").returncode, 0)

    def test_write_does_not_add_the_engine_settings_by_itself(self):
        self.write(self.BASE)
        data = json.loads(self.file_text())
        for key in ("engine", "copilot_model", "copilot_effort", "copilot_max_credits"):
            self.assertNotIn(key, data)

    def test_write_adds_the_copilot_settings_when_it_is_given_them_and_nothing_else(self):
        self.write_config(dict(self.BASE, model="opus", effort="medium", tracker="github",
                               landing="pull_request", notes_marker="\\COMMENT{", watch=False))
        before = json.loads(self.file_text())
        out = self.write({"copilot_model": "gpt-5.6-sol", "copilot_effort": "medium"})
        data = json.loads(self.file_text())
        self.assertEqual(data["copilot_model"], "gpt-5.6-sol")
        self.assertEqual(data["copilot_effort"], "medium")
        self.assertEqual({k: v for k, v in data.items() if not k.startswith("copilot_")}, before)
        self.assertEqual(out.stdout.splitlines(), ['added copilot_model: "gpt-5.6-sol"',
                                                   'added copilot_effort: "medium"'])
        self.assertEqual(self.pc("check").returncode, 0)

    def test_write_adds_the_opencode_settings_only_when_given_and_null_removes_them(self):
        # Review fix-1 (issue 71's init question): an acceptance criterion with no test.
        self.write_config(dict(self.BASE, model="opus", effort="medium", tracker="github",
                               landing="pull_request"))
        before = json.loads(self.file_text())
        self.write({"test_command": "make check"})
        data = json.loads(self.file_text())
        self.assertNotIn("opencode_model", data)
        self.assertNotIn("opencode_effort", data)
        out = self.write({"opencode_model": "claude-agent/sonnet", "opencode_effort": "high"})
        data = json.loads(self.file_text())
        self.assertEqual((data["opencode_model"], data["opencode_effort"]),
                         ("claude-agent/sonnet", "high"))
        self.assertEqual(out.stdout.splitlines(), ['added opencode_model: "claude-agent/sonnet"',
                                                   'added opencode_effort: "high"'])
        self.assertEqual(self.pc("check").returncode, 0)
        # Choosing opencode's own default again removes both (null in the values file).
        self.write({"opencode_model": None, "opencode_effort": None})
        data = json.loads(self.file_text())
        self.assertNotIn("opencode_model", data)
        self.assertNotIn("opencode_effort", data)
        self.assertEqual({k: v for k, v in data.items() if k != "test_command"},
                         {k: v for k, v in before.items() if k != "test_command"})

    def test_write_refuses_an_empty_opencode_model(self):
        out = self.write(dict(self.BASE, opencode_model=""), check=False)
        self.assertEqual(out.returncode, 2)
        self.assertIn("opencode_model", out.stderr)

    def test_write_over_a_file_with_values_that_name_neither_adds_neither(self):
        self.write_config(dict(self.BASE, model="opus", effort="medium", tracker="github",
                               landing="pull_request"))
        out = self.write({"test_command": "make check"})
        data = json.loads(self.file_text())
        self.assertNotIn("copilot_model", data)
        self.assertNotIn("copilot_effort", data)
        self.assertNotIn("copilot_", out.stdout)

    def test_write_refuses_a_copilot_effort_that_is_not_a_level(self):
        out = self.write(dict(self.BASE, copilot_effort="extreme"), check=False)
        self.assertEqual(out.returncode, 2)
        self.assertIn("copilot_effort", out.stderr)
        self.assertFalse((self.repo / ".issue-pilot.json").exists())

    def test_write_formats_the_file_and_keeps_non_ascii(self):
        self.write(dict(self.BASE, test_command="echo ñ"))
        text = self.file_text()
        self.assertTrue(text.endswith("}\n"))
        self.assertIn('\n  "test_command": "echo ñ",\n', text)

    def test_write_adds_issues_dir_with_a_local_tracker(self):
        self.write(dict(self.BASE, tracker="local", landing="merge"))
        self.assertEqual(json.loads(self.file_text())["issues_dir"], "issues")
        self.write(dict(self.BASE, issues_dir="tickets"))
        self.assertEqual(json.loads(self.file_text())["issues_dir"], "tickets")

    def test_write_merges_and_keeps_what_it_was_not_given(self):
        self.write_config({"test_command": "make test", "base_branch": "main",
                           "notes_marker": "\\COMMENT{", "branch_prefix": "work",
                           "watch": False, "max_attempts": 5, "pr_draft": True,
                           "issue_labels": ["a", "b"]})
        out = self.write({"test_command": "python3 -m unittest", "model": "opus"})
        data = json.loads(self.file_text())
        self.assertEqual(data["test_command"], "python3 -m unittest")
        self.assertEqual(data["model"], "opus")
        self.assertEqual(data["notes_marker"], "\\COMMENT{")
        self.assertEqual(data["branch_prefix"], "work")
        self.assertIs(data["watch"], False)
        self.assertEqual((data["max_attempts"], data["pr_draft"], data["issue_labels"]),
                         (5, True, ["a", "b"]))
        self.assertIn('changed test_command: "make test" -> "python3 -m unittest"', out.stdout)
        self.assertIn('added model: "opus"', out.stdout)
        self.assertNotIn("notes_marker", out.stdout)
        self.assertNotIn("watch", out.stdout)

    def test_write_removes_a_key_given_as_null(self):
        self.write_config(dict(self.BASE, notes_marker="\\COMMENT{"))
        out = self.write({"notes_marker": None})
        self.assertNotIn("notes_marker", json.loads(self.file_text()))
        self.assertIn('removed notes_marker (was "\\\\COMMENT{")', out.stdout)

    def test_write_says_unchanged_when_nothing_changes(self):
        self.write(self.BASE)
        before = self.file_text()
        out = self.write({"model": "sonnet"})
        self.assertEqual(out.stdout.strip(), "unchanged")
        self.assertEqual(self.file_text(), before)

    def test_write_refuses_an_invalid_result_and_leaves_the_file_as_it_was(self):
        self.write_config(self.BASE)
        before = self.file_text()
        for values, needle in (({"tracker": "jira"}, "tracker"),
                               ({"landing": "yolo"}, "landing"),
                               ({"issues_dir": "../out"}, "issues_dir"),
                               ({"notes_marker": ""}, "notes_marker"),
                               ({"notes_marker": "a\nb"}, "notes_marker"),
                               ({"test_command": None}, "test_command")):
            with self.subTest(values=values):
                out = self.write(values, check=False)
                self.assertEqual(out.returncode, 2)
                self.assertIn(needle, out.stderr)
                self.assertEqual(self.file_text(), before)

    def test_write_refuses_an_unknown_key_and_names_it(self):
        self.write_config(self.BASE)
        before = self.file_text()
        out = self.write({"modle": "opus"}, check=False)
        self.assertEqual(out.returncode, 2)
        self.assertIn("modle", out.stderr)
        self.assertEqual(self.file_text(), before)

    def test_write_refuses_an_unknown_key_already_in_the_file(self):
        self.write_config(dict(self.BASE, modle="opus"))
        before = self.file_text()
        out = self.write({"model": "opus"}, check=False)
        self.assertEqual(out.returncode, 2)
        self.assertIn("modle", out.stderr)
        self.assertEqual(self.file_text(), before)

    def test_write_refuses_a_broken_existing_file_without_touching_it(self):
        (self.repo / ".issue-pilot.json").write_text("{not json")
        out = self.write(self.BASE, check=False)
        self.assertEqual(out.returncode, 2)
        self.assertIn("not valid JSON", out.stderr)
        self.assertEqual(self.file_text(), "{not json")

    def test_write_refuses_a_values_file_that_is_not_an_object_or_not_json(self):
        path = self.repo.parent / "values.json"
        for body in ("[1]", "{nope", ""):
            with self.subTest(body=body):
                path.write_text(body)
                out = self.pc("write", "--values-file", str(path), check=False)
                self.assertEqual(out.returncode, 2)
                self.assertFalse((self.repo / ".issue-pilot.json").exists())
        out = self.pc("write", "--values-file", str(path) + ".missing", check=False)
        self.assertEqual(out.returncode, 2)

    def test_a_marker_with_backslashes_survives_the_round_trip(self):
        self.write(dict(self.BASE, notes_marker="\\COMMENT{"))
        self.assertEqual(self.pc("get", "notes_marker").stdout.strip(), "\\COMMENT{")
        self.assertIn('"notes_marker": "\\\\COMMENT{"', self.file_text())

    def test_write_leaves_no_temporary_file_behind(self):
        self.write(self.BASE)
        self.write({"model": "opus"})
        self.assertEqual(sorted(p.name for p in self.repo.iterdir() if p.name.startswith(".issue-pilot")),
                         [".issue-pilot.json"])

    def test_a_second_write_keeps_the_file_mode(self):
        self.write(self.BASE)
        path = self.repo / ".issue-pilot.json"
        path.chmod(0o640)
        self.write({"model": "opus"})
        self.assertEqual(path.stat().st_mode & 0o777, 0o640)


# A trimmed copy of `copilot help config` (Copilot CLI 1.0.124): an entry before
# `model`, the `model` entry, and an entry after it.
COPILOT_HELP_CONFIG = """\
Configuration Settings:

  `allowedUrls`: URLs that may be fetched without asking.
    - "https://example.com"
    - "https://example.org"

  `model`: AI model to use for Copilot CLI, can be overridden with --model flag. Refer to `copilot help providers`.
    - "claude-sonnet-5.5"
    - "claude-sonnet-5"
    - "gpt-6.2-sol"
    - "claude-sonnet-5.5"
    - "gemini-4-neon"

  `effortLevel`: Reasoning effort level.
    - "low"
    - "high"
"""


class OpencodeModels(PilotTestCase):
    """`pilot_config.py opencode-models` (issue 71): whether opencode is installed and what
    it lists.  Always against tests/stubs/opencode, which answers `models` and starts
    nothing; a real `opencode` is never on the PATH, and HOME is an empty directory."""

    LIST = ["claude-agent/fable", "claude-agent/haiku", "claude-agent/opus",
            "claude-agent/sonnet", "ollama/qwen3:4b-instruct", "opencode/big-pickle"]

    def setUp(self):
        super().setUp()
        self.home_dir = self.repo.parent / "empty-home"
        self.home_dir.mkdir()
        self.env["HOME"] = str(self.home_dir)
        self.without = self.path_without_gh().replace(str(self.bindir), str(self.repo.parent / "nowhere"))

    def with_stub(self):
        self.install_stub("opencode")

    def info(self, check=True, env=None):
        return json.loads(self.run_script("pilot_config.py", "opencode-models",
                                          check=check, env=env).stdout)

    def queries(self):
        path = pathlib.Path(str(self.opencode_log) + ".queries")
        return path.read_text().splitlines() if path.exists() else []

    def test_it_lists_the_models_in_the_order_opencode_prints_them(self):
        self.with_stub()
        self.assertEqual(self.info(), {"installed": True, "models": self.LIST})

    def test_it_only_asks_for_the_list_and_starts_no_session(self):
        self.with_stub()
        self.info()
        self.assertEqual(self.queries(), ["models"])
        self.assertEqual(self.opencode_calls(), [])

    def test_only_provider_model_lines_count_and_there_are_no_duplicates(self):
        self.with_stub()
        out = self.info(env={"FAKE_OPENCODE_MODELS": "\n".join(
            ["", "  a/b  ", "not a model", "a/b", "/x", "# comment", "e/f:g"])})
        self.assertEqual(out["models"], ["a/b", "e/f:g"])

    def test_without_opencode_it_says_so_and_exits_zero(self):
        self.env["PATH"] = self.without
        out = self.run_script("pilot_config.py", "opencode-models")
        self.assertEqual(json.loads(out.stdout), {"installed": False, "models": []})

    def test_the_installers_directory_is_looked_in_too(self):
        self.env["PATH"] = self.without
        binary = self.home_dir / ".opencode" / "bin" / "opencode"
        binary.parent.mkdir(parents=True)
        binary.write_text((STUBS / "opencode").read_text())
        binary.chmod(0o755)
        self.assertEqual(self.info(), {"installed": True, "models": self.LIST})

    def test_a_file_there_that_is_not_executable_is_not_opencode(self):
        self.env["PATH"] = self.without
        binary = self.home_dir / ".opencode" / "bin" / "opencode"
        binary.parent.mkdir(parents=True)
        binary.write_text("#!/bin/sh\n")
        self.assertEqual(self.info(), {"installed": False, "models": []})

    def test_an_opencode_that_fails_gives_no_models_and_exits_zero(self):
        self.with_stub()
        self.assertEqual(self.info(env={"FAKE_OPENCODE_MODELS_FAIL": "1"}),
                         {"installed": True, "models": []})

    def test_an_opencode_that_hangs_is_given_up_on_after_the_timeout(self):
        self.with_stub()
        self.assertEqual(self.info(env={"FAKE_OPENCODE_MODELS_SLEEP": "30",
                                        "ISSUE_PILOT_OPENCODE_TIMEOUT": "1"}),
                         {"installed": True, "models": []})

    def check_id(self, model_id, **kwargs):
        return self.run_script("pilot_config.py", "opencode-models", "--check", model_id,
                               check=False, **kwargs)

    def test_check_accepts_an_id_of_the_list_with_or_without_a_variant(self):
        self.with_stub()
        for model in ("claude-agent/sonnet", "ollama/qwen3:4b-instruct", "claude-agent/haiku#high"):
            with self.subTest(model=model):
                out = self.check_id(model)
                self.assertEqual((out.returncode, out.stdout), (0, ""))

    def test_check_refuses_an_id_that_is_not_in_the_list_and_names_the_command(self):
        self.with_stub()
        out = self.check_id("claude-agent/nope")
        self.assertEqual(out.returncode, 2)
        self.assertIn("claude-agent/nope", out.stderr)
        self.assertIn("opencode models", out.stderr)
        self.assertEqual(len(out.stderr.strip().splitlines()), 1)

    def test_check_passes_with_a_note_when_the_list_is_not_available(self):
        self.with_stub()
        out = self.check_id("x/y", env={"FAKE_OPENCODE_MODELS_FAIL": "1"})
        self.assertEqual((out.returncode, out.stdout), (0, ""))
        self.assertIn("x/y was not checked", out.stderr)
        self.env["PATH"] = self.without
        self.assertEqual(self.check_id("x/y").returncode, 0)


class Engines(PilotTestCase):
    """`pilot_config.py engines` (issue 81): what init sees of the three engines at once.

    Fake `claude` and `copilot` executables and tests/stubs/opencode in a directory that
    is all the PATH holds besides the system tools; HOME is an empty directory.  Nothing
    here starts a session.
    """

    NOBODY = {"claude": {"installed": False},
              "copilot": {"installed": False, "models": [], "configured_model": None,
                          "configured_effort": None},
              "opencode": {"installed": False, "models": []},
              # The fourth engine (issue 97): on purpose, not by accident.
              "codex": {"installed": False, "models": [], "default_model": None}}

    def setUp(self):
        super().setUp()
        self.home_dir = self.repo.parent / "empty-home"
        self.home_dir.mkdir()
        self.env["HOME"] = str(self.home_dir)
        self.fake = self.repo.parent / "fake-engines"
        self.fake.mkdir()
        self.env["PATH"] = self.path_without_gh().replace(str(self.bindir), str(self.fake))

    def fake_claude(self):
        exe = self.fake / "claude"
        exe.write_text("#!/bin/sh\nexit 0\n")
        exe.chmod(0o755)

    def fake_copilot(self):
        (self.fake / "help.txt").write_text(COPILOT_HELP_CONFIG)
        exe = self.fake / "copilot"
        exe.write_text('#!/bin/sh\ncase "$*" in\n'
                       '  "help config") cat %s ;;\n'
                       '  "config model") echo gpt-5.6-sol ;;\n'
                       '  "config effortLevel") ;;\n'
                       '  *) exit 64 ;;\nesac\n' % (self.fake / "help.txt"))
        exe.chmod(0o755)

    def fake_opencode(self):
        target = self.fake / "opencode"
        shutil.copy(STUBS / "opencode", target)
        target.chmod(0o755)

    def run_json(self, command):
        return json.loads(self.run_script("pilot_config.py", command).stdout)

    def test_with_no_engine_installed_it_says_so_and_exits_zero(self):
        self.assertEqual(self.run_json("engines"), self.NOBODY)

    def test_with_the_three_installed_it_is_what_the_two_other_commands_print(self):
        self.fake_claude()
        self.fake_copilot()
        self.fake_opencode()
        out = self.run_json("engines")
        self.assertIs(out["claude"]["installed"], True)
        self.assertEqual(out["claude"], {"installed": True})
        self.assertEqual(out["copilot"], self.run_json("copilot-models"))
        self.assertEqual(out["opencode"], self.run_json("opencode-models"))
        self.assertIs(out["copilot"]["installed"], True)
        self.assertTrue(out["copilot"]["models"])
        self.assertTrue(out["opencode"]["models"])

    def test_with_only_claude_installed_the_other_two_are_not(self):
        self.fake_claude()
        self.assertEqual(self.run_json("engines"),
                         dict(self.NOBODY, claude={"installed": True}))


class CodexSettings(PilotTestCase):
    """The settings only the Codex engine reads (issue 97): `engine: codex`,
    `codex_model` and `codex_effort`, checked, described, and overridable from the
    environment; and `codex-models`, always against tests/stubs/codex (`codex
    app-server` spends no usage; a real one is never on the PATH)."""

    def get(self, key, env=None):
        return self.run_script("pilot_config.py", "get", key, env=env).stdout.strip()

    def check(self):
        return self.run_script("pilot_config.py", "check", check=False)

    def test_the_engine_value_and_the_two_keys_have_no_default(self):
        self.assertEqual((self.get("codex_model"), self.get("codex_effort")), ("", ""))

    def test_the_environment_overrides_them(self):
        self.assertEqual(self.get("engine", env={"ISSUE_PILOT_ENGINE": "codex"}), "codex")
        self.assertEqual(self.get("codex_model", env={"ISSUE_PILOT_CODEX_MODEL": "gpt-x"}), "gpt-x")
        self.assertEqual(self.get("codex_effort", env={"ISSUE_PILOT_CODEX_EFFORT": "max"}), "max")
        # ...and the other engines' settings are not Codex's.
        self.write_config({"model": "opus", "copilot_model": "m", "opencode_model": "a/b"})
        self.assertEqual(self.get("codex_model"), "")

    def test_check_accepts_codex_and_the_settings_it_reads(self):
        self.write_config({"test_command": "true", "engine": "codex",
                           "codex_model": "any-model-at-all", "codex_effort": "high"})
        self.assertEqual(self.check().returncode, 0)

    def test_check_accepts_every_effort_in_the_list(self):
        for level in ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra",
                      "persistent"):
            with self.subTest(codex_effort=level):
                self.write_config({"test_command": "true", "codex_effort": level})
                self.assertEqual(self.check().returncode, 0)

    def test_check_refuses_an_effort_outside_the_list(self):
        for bad in ("extreme", "High", "off", 3, ""):
            with self.subTest(codex_effort=bad):
                self.write_config({"test_command": "true", "codex_effort": bad})
                out = self.check()
                self.assertEqual(out.returncode, 1)
                self.assertIn("codex_effort", out.stderr)

    def test_check_refuses_a_model_that_is_not_a_string(self):
        for bad in ("", "  ", 7, None, ["gpt-6"]):
            with self.subTest(codex_model=bad):
                self.write_config({"test_command": "true", "codex_model": bad})
                out = self.check()
                self.assertEqual(out.returncode, 1)
                self.assertIn("codex_model", out.stderr)

    def test_the_settings_are_described_and_the_engine_line_names_codex(self):
        out = self.run_script("pilot_config.py", "show", "--describe").stdout
        for key in ("codex_model", "codex_effort"):
            self.assertRegex(out, r"(?m)^%s\n" % key)
        self.assertRegex(out, r"(?m)^engine\n    .*codex")

    def test_the_example_file_has_the_two_keys_and_passes_check(self):
        example = json.loads((ROOT / ".issue-pilot.example.json").read_text())
        self.assertEqual((example["codex_model"], example["codex_effort"]), ("gpt-6.2-sol", "high"))
        self.write_config(example)
        self.assertEqual(self.check().returncode, 0)


class CodexModels(PilotTestCase):
    """`pilot_config.py codex-models`: whether Codex CLI is installed, the models it
    lists that are not hidden, and its default."""

    def setUp(self):
        super().setUp()
        self.home_dir = self.repo.parent / "empty-home"
        self.home_dir.mkdir()
        self.env["HOME"] = str(self.home_dir)
        self.without = self.path_without_gh().replace(str(self.bindir), str(self.repo.parent / "nowhere"))

    def with_stub(self):
        self.install_stub("codex")

    def info(self, env=None):
        return json.loads(self.run_script("pilot_config.py", "codex-models", env=env).stdout)

    def test_it_lists_what_the_stub_offers_and_its_default(self):
        self.with_stub()
        self.assertEqual(self.info(), {"installed": True, "models": ["gpt-stub-a", "gpt-stub-b"],
                                       "default_model": "gpt-stub-a"})
        self.assertEqual(self.codex_calls(), [["app-server"]])

    def test_a_hidden_model_is_not_listed_but_may_be_the_default(self):
        self.with_stub()
        models = [{"id": "shown", "hidden": False, "isDefault": False},
                  {"id": "secret", "hidden": True, "isDefault": True},
                  {"id": "shown", "hidden": False}, {"hidden": False}]
        self.assertEqual(self.info(env={"FAKE_CODEX_MODELS": json.dumps(models)}),
                         {"installed": True, "models": ["shown"], "default_model": "secret"})

    def test_without_a_default_it_is_null(self):
        self.with_stub()
        models = [{"id": "x", "hidden": False}]
        self.assertIsNone(self.info(env={"FAKE_CODEX_MODELS": json.dumps(models)})["default_model"])

    def test_without_codex_it_says_so_and_exits_zero(self):
        self.env["PATH"] = self.without
        self.assertEqual(self.info(), {"installed": False, "models": [], "default_model": None})

    def test_a_silent_server_gives_no_models_within_the_timeout(self):
        self.with_stub()
        started = time.monotonic()
        self.assertEqual(self.info(env={"FAKE_CODEX_APP_SERVER": "silent",
                                        "ISSUE_PILOT_CODEX_TIMEOUT": "1"}),
                         {"installed": True, "models": [], "default_model": None})
        self.assertLess(time.monotonic() - started, 8)

    def test_a_failing_server_gives_no_models(self):
        self.with_stub()
        self.assertEqual(self.info(env={"FAKE_CODEX_APP_SERVER": "fail"}),
                         {"installed": True, "models": [], "default_model": None})

    def check_id(self, model_id, env=None):
        return self.run_script("pilot_config.py", "codex-models", "--check", model_id,
                               check=False, env=env)

    def test_check_accepts_a_listed_id(self):
        self.with_stub()
        out = self.check_id("gpt-stub-b")
        self.assertEqual((out.returncode, out.stdout), (0, ""))

    def test_check_refuses_an_unknown_id_with_exit_2(self):
        self.with_stub()
        out = self.check_id("nope")
        self.assertEqual(out.returncode, 2)
        self.assertIn("nope", out.stderr)
        self.assertIn("codex-models", out.stderr)

    def test_check_passes_with_a_note_when_the_list_is_not_available(self):
        self.with_stub()
        out = self.check_id("x", env={"FAKE_CODEX_APP_SERVER": "fail"})
        self.assertEqual((out.returncode, out.stdout), (0, ""))
        self.assertIn("x was not checked", out.stderr)

    def test_engines_reports_codex_as_this_command_does(self):
        self.with_stub()
        self.assertEqual(json.loads(self.run_script("pilot_config.py", "engines").stdout)["codex"],
                         self.info())


class CopilotModels(PilotTestCase):
    """`pilot_config.py copilot-models`: what a shell can learn about Copilot CLI.

    Always against a fake `copilot` that answers the three read-only queries from
    files: nothing here starts a session.
    """

    def setUp(self):
        super().setUp()
        self.fake = self.repo.parent / "fake-copilot"
        self.fake.mkdir()
        # Only the fake on PATH: nothing of a real `copilot` may be found.
        self.env["PATH"] = self.path_without_gh().replace(str(self.bindir), str(self.fake))
        self.calls = self.repo.parent / "copilot-queries.log"

    def install(self, help_text=COPILOT_HELP_CONFIG, model="", effort="", body=None):
        (self.fake / "help.txt").write_text(help_text)
        (self.fake / "model.txt").write_text(model)
        (self.fake / "effort.txt").write_text(effort)
        script = body or (
            'case "$*" in\n'
            '  "help config") cat "$FAKE_DIR/help.txt" ;;\n'
            '  "config model") cat "$FAKE_DIR/model.txt" ;;\n'
            '  "config effortLevel") cat "$FAKE_DIR/effort.txt" ;;\n'
            '  *) echo "unexpected: $*" >&2; exit 64 ;;\n'
            'esac\n')
        exe = self.fake / "copilot"
        exe.write_text('#!/bin/sh\nFAKE_DIR=%s\necho "$*" >> %s\n%s' % (self.fake, self.calls, script))
        exe.chmod(0o755)

    def info(self, check=True, env=None):
        return json.loads(self.run_script("pilot_config.py", "copilot-models",
                                          check=check, env=env).stdout)

    def test_it_reports_the_models_of_the_model_entry_in_the_order_copilot_prints_them(self):
        self.install()
        info = self.info()
        self.assertIs(info["installed"], True)
        self.assertEqual(info["models"], ["claude-sonnet-5.5", "claude-sonnet-5",
                                          "gpt-6.2-sol", "gemini-4-neon"])
        self.assertEqual((info["configured_model"], info["configured_effort"]), (None, None))

    def test_it_reports_what_the_user_configured_in_copilot(self):
        self.install(model="gpt-5.6-sol\n", effort="  medium \n")
        info = self.info()
        self.assertEqual(info["configured_model"], "gpt-5.6-sol")
        self.assertEqual(info["configured_effort"], "medium")

    def test_nothing_configured_is_null_for_each_setting_apart(self):
        self.install(model="gpt-5.6-sol\n")
        info = self.info()
        self.assertEqual((info["configured_model"], info["configured_effort"]),
                         ("gpt-5.6-sol", None))

    def test_it_only_runs_the_three_read_only_queries(self):
        self.install()
        self.info()
        self.assertEqual(sorted(self.calls.read_text().splitlines()),
                         ["config effortLevel", "config model", "help config"])

    def test_without_copilot_on_the_path_it_says_so_and_exits_zero(self):
        out = self.run_script("pilot_config.py", "copilot-models")
        self.assertEqual(json.loads(out.stdout),
                         {"installed": False, "models": [], "configured_model": None,
                          "configured_effort": None})

    def test_a_copilot_that_fails_gives_no_models_and_exits_zero(self):
        self.install(body="exit 1\n")
        info = self.info()
        self.assertEqual((info["installed"], info["models"]), (True, []))
        self.assertEqual((info["configured_model"], info["configured_effort"]), (None, None))

    def test_a_copilot_that_hangs_is_given_up_on_after_the_timeout(self):
        self.install(body="sleep 30\n")
        info = self.info(env={"ISSUE_PILOT_COPILOT_TIMEOUT": "1"})
        self.assertEqual((info["installed"], info["models"]), (True, []))
        self.assertEqual((info["configured_model"], info["configured_effort"]), (None, None))

    def test_a_help_text_with_no_model_entry_gives_no_models(self):
        self.install(help_text="Configuration Settings:\n\n  `allowedUrls`: urls.\n"
                               '    - "https://example.com"\n')
        self.assertEqual(self.info()["models"], [])

    def test_stdin_is_closed_so_nothing_can_wait_for_input(self):
        # A copilot that reads its input before answering is not left waiting.
        self.install(body='cat >/dev/null\ncat "$FAKE_DIR/help.txt"\n')
        self.assertIn("gpt-6.2-sol", self.info(env={"ISSUE_PILOT_COPILOT_TIMEOUT": "5"})["models"])

    def check_id(self, model_id, **kwargs):
        return self.run_script("pilot_config.py", "copilot-models", "--check", model_id,
                               check=False, **kwargs)

    def test_check_accepts_an_id_of_the_list(self):
        self.install()
        out = self.check_id("gpt-6.2-sol")
        self.assertEqual(out.returncode, 0)
        self.assertEqual(out.stdout, "")

    def test_check_refuses_an_id_that_is_not_in_the_list_and_names_the_help(self):
        self.install()
        out = self.check_id("gpt-9")
        self.assertEqual(out.returncode, 2)
        self.assertIn("gpt-9", out.stderr)
        self.assertIn("copilot help config", out.stderr)
        self.assertEqual(len(out.stderr.strip().splitlines()), 1)
        # An id of another entry of the help text is not a model.
        self.assertEqual(self.check_id("https://example.com").returncode, 2)
        self.assertEqual(self.check_id("high").returncode, 2)

    def test_check_passes_with_a_note_when_the_list_is_not_available(self):
        for setup in (lambda: None, lambda: self.install(body="exit 1\n")):
            setup()
            out = self.check_id("anything")
            self.assertEqual(out.returncode, 0)
            self.assertIn("not available", out.stderr)
            self.assertEqual(out.stdout, "")


class Hosting(PilotTestCase):
    """Where the remote is, judged offline, and what init proposes because of it."""

    def setUp(self):
        super().setUp()
        self.gh_log = self.repo.parent / "gh-calls.log"
        gh = self.bindir / "gh"
        gh.write_text("#!/bin/sh\necho \"$@\" >> %s\nexit 1\n" % self.gh_log)
        gh.chmod(0o755)

    def hosting(self):
        return json.loads(self.run_script("pilot_config.py", "hosting").stdout)

    def detect(self):
        return json.loads(self.run_script("pilot_config.py", "detect").stdout)

    def no_gh_call(self):
        self.assertFalse(self.gh_log.exists() and self.gh_log.read_text())

    def test_a_github_url(self):
        self._git("remote", "set-url", "origin", GITHUB_URL)
        self.assertEqual(self.hosting(), {"origin": True, "github": True})

    def test_any_other_url(self):
        self._git("remote", "set-url", "origin", OVERLEAF_URL)
        self.assertEqual(self.hosting(), {"origin": True, "github": False})

    def test_no_remote(self):
        self._git("remote", "remove", "origin")
        self.assertEqual(self.hosting(), {"origin": False, "github": False})
        self.no_gh_call()

    def test_detect_proposes_github_and_a_pull_request_on_github(self):
        self._git("remote", "set-url", "origin", GITHUB_URL)
        proposal = self.detect()
        self.assertEqual((proposal["tracker"], proposal["landing"]), ("github", "pull_request"))

    def test_detect_proposes_local_and_merge_elsewhere_without_asking_gh(self):
        for setup in (lambda: self._git("remote", "set-url", "origin", OVERLEAF_URL),
                      lambda: self._git("remote", "remove", "origin")):
            setup()
            self._git("checkout", "-q", "-B", "wip")
            proposal = self.detect()
            self.assertEqual((proposal["tracker"], proposal["landing"]), ("local", "merge"))
            self.assertEqual(proposal["base_branch"], "wip")
            self.no_gh_call()


class NoGh(PilotTestCase):
    """A machine that has never heard of GitHub must still get past base_sync.sh.

    Corrects a review finding (fix-1, found after the fact): with the defaults
    and no `gh` installed, the base-branch lookup was a traceback.
    """

    def run_without_gh(self, *args):
        env = {"PATH": self.path_without_gh()}
        return self.run_script("pilot_config.py", *args, env=env)

    def test_the_base_branch_is_the_current_one(self):
        self._git("checkout", "-q", "-b", "wip")
        out = self.run_without_gh("base-branch")
        self.assertEqual(out.stdout.strip(), "wip")
        self.assertNotIn("Traceback", out.stderr)

    def test_the_default_branch_is_empty(self):
        out = self.run_without_gh("default-branch")
        self.assertEqual((out.returncode, out.stdout), (0, "\n"))
        self.assertNotIn("Traceback", out.stderr)


class Exclude(PilotTestCase):
    def exclude(self, *paths, check=True):
        return self.run_script("pilot_config.py", "exclude", *paths, check=check)

    def tracking(self, path):
        return self.run_script("pilot_config.py", "tracking", path).stdout.strip()

    def excludes(self):
        path = self.repo / ".git" / "info" / "exclude"
        return path.read_text().splitlines() if path.exists() else []

    def test_a_file_and_a_directory_are_excluded_with_anchored_patterns(self):
        (self.repo / ".issue-pilot.json").write_text("{}")
        (self.repo / "issues").mkdir()
        (self.repo / "issues" / "0001-x.md").write_text("# x\n")
        out = self.exclude(".issue-pilot.json", "issues/")
        self.assertEqual(out.stdout.splitlines(),
                         ["excluded /.issue-pilot.json", "excluded /issues/"])
        self.assertIn("/.issue-pilot.json", self.excludes())
        self.assertIn("/issues/", self.excludes())
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual((self.tracking(".issue-pilot.json"), self.tracking("issues/"), self.tracking("issues")),
                         ("ignored", "ignored", "ignored"))

    def test_a_second_exclude_adds_nothing(self):
        self.exclude(".issue-pilot.json", "issues/")
        before = self.excludes()
        out = self.exclude(".issue-pilot.json", "issues/")
        self.assertEqual(out.stdout.splitlines(),
                         ["already excluded /.issue-pilot.json", "already excluded /issues/"])
        self.assertEqual(self.excludes(), before)

    def test_an_existing_directory_gets_a_directory_pattern_without_a_slash_given(self):
        (self.repo / "issues").mkdir()
        self.assertEqual(self.exclude("issues").stdout.strip(), "excluded /issues/")

    def test_the_info_directory_is_created_when_missing_and_existing_lines_are_kept(self):
        info = self.repo / ".git" / "info"
        for child in info.iterdir():
            child.unlink()
        info.rmdir()
        self.exclude("issues/")
        self.assertEqual(self.excludes(), ["/issues/"])
        self.exclude("notes.txt")
        self.assertEqual(self.excludes(), ["/issues/", "/notes.txt"])

    def test_a_pattern_is_added_after_a_last_line_with_no_newline(self):
        info = self.repo / ".git" / "info"
        info.mkdir(exist_ok=True)
        (info / "exclude").write_text("*.log")
        self.exclude("issues/")
        self.assertEqual(self.excludes(), ["*.log", "/issues/"])

    def test_a_path_git_tracks_is_refused_and_nothing_is_written(self):
        (self.repo / "issues").mkdir()
        (self.repo / "issues" / "0001-x.md").write_text("# x\n")
        self._git("add", "issues")
        self._git("commit", "-qm", "issue")
        before = self.excludes()
        out = self.exclude(".issue-pilot.json", "issues/", check=False)
        self.assertEqual(out.returncode, 2)
        self.assertIn("issues", out.stderr)
        self.assertIn("git rm -r --cached issues", out.stderr)
        # Not even the path that was fine: all or nothing.
        self.assertEqual(self.excludes(), before)
        self.assertEqual(self.tracking("issues/"), "versioned")

    def test_a_path_outside_the_repository_is_refused(self):
        out = self.exclude("../elsewhere", check=False)
        self.assertNotEqual(out.returncode, 0)
        self.assertEqual(self.excludes(), self.excludes())

    def test_tracking_says_versioned_for_anything_not_ignored(self):
        self.assertEqual(self.tracking("README.md"), "versioned")
        self.assertEqual(self.tracking("issues/"), "versioned")

    def test_everything_ignored_works_end_to_end_with_a_clean_status(self):
        # The configuration is written but not committed, and kept out of git:
        # the sync, the tracker and the stamp must all work with nothing to show.
        self.exclude(".issue-pilot.json", "issues/")
        (self.repo / ".issue-pilot.json").write_text(json.dumps(
            {"test_command": "true", "base_branch": "main", "tracker": "local", "landing": "merge"}))
        self._git("push", "-q", "origin", "main")
        self.assertEqual(self.run_script("pilot_config.py", "check").returncode, 0)
        sync = subprocess.run(["bash", str(SCRIPTS / "base_sync.sh")], cwd=self.repo,
                              capture_output=True, text=True, env=self.env)
        self.assertEqual(sync.returncode, 0, sync.stderr)
        body = self.repo.parent / "body.md"
        body.write_text("Body.\n")
        created = self.run_script("issues_tracker.py", "create", "--title", "First",
                                  "--body-file", str(body)).stdout.splitlines()
        self.assertEqual(created, ["1", "issues/0001-first.md"])
        stamp = self.run_script("issue_base.py", "stamp").stdout.strip()
        self.assertEqual(stamp, "_Planned against `main` at `%s`._" % self.git("rev-parse", "main"))
        self.assertEqual(self.git("status", "--porcelain"), "")
        committed = self.run_script("issues_tracker.py", "commit", "-m", "x").stdout.strip()
        self.assertEqual(committed, "nothing to commit: issues are not kept in git here")
        # The file survives a checkout to another branch and back.
        self._git("checkout", "-q", "-b", "elsewhere")
        self._git("checkout", "-q", "main")
        self.assertTrue((self.repo / "issues" / "0001-first.md").exists())


class NotesFile(PilotTestCase):
    """Where a run's answers live: per repository, and cleared on request."""

    def notes(self, *args, cwd=None):
        out = subprocess.run(
            [sys.executable, str(SCRIPTS / "pilot_config.py"), "notes-file", *args],
            cwd=cwd or self.repo, capture_output=True, text=True, env=self.env)
        self.assertEqual(out.returncode, 0, out.stderr)
        return pathlib.Path(out.stdout.strip())

    def other_repo(self):
        other = pathlib.Path(self.tmp.name) / "other" / "repo"
        other.mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=other, check=True, capture_output=True)
        return other

    def test_the_path_is_under_notes_and_names_the_repository_and_branch(self):
        path = self.notes("56")
        self.assertEqual(path.parent, self.home / "state" / "notes")
        slug = os.path.realpath(self.repo).strip("/").replace("/", "-")
        self.assertEqual(path.name, "%s-issues-56.txt" % slug)

    def test_two_repositories_get_two_paths(self):
        other = self.other_repo()
        self.assertNotEqual(self.notes("56"), self.notes("56", cwd=other))

    def test_the_engine_option_is_ignored_wherever_it_stands(self):
        plain = self.notes("12", "13")
        for args in (("--engine", "copilot", "12", "13"), ("12", "13", "--engine", "copilot"),
                     ("12", "--engine", "claude", "13"), ("--engine=copilot", "12", "13")):
            with self.subTest(args=args):
                self.assertEqual(self.notes(*args), plain)
        for args in (("--fresh", "--engine", "copilot", "12", "13"),
                     ("--engine", "copilot", "--fresh", "12", "13"),
                     ("--fresh", "12", "13", "--engine", "copilot")):
            with self.subTest(args=args):
                self.assertEqual(self.notes(*args), plain)

    def test_the_engine_option_does_not_change_the_branch_name(self):
        def branch(*args):
            return subprocess.run(
                [sys.executable, str(SCRIPTS / "pilot_config.py"), "branch-name", *args],
                cwd=self.repo, capture_output=True, text=True, env=self.env, check=True).stdout
        self.assertEqual(branch("--engine", "copilot", "12", "13"), branch("12", "13"))
        self.assertEqual(branch("12", "13", "--engine", "claude"), "issues-12-13\n")

    def test_plain_notes_file_deletes_nothing(self):
        path = self.notes("56")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("answers\n")
        legacy = self.home / "state" / "issues-notes-issues-56.txt"
        legacy.write_text("old\n")
        self.assertEqual(self.notes("56"), path)
        self.assertTrue(path.exists())
        self.assertTrue(legacy.exists())

    def test_fresh_removes_the_file_at_the_path(self):
        path = self.notes("56")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("answers of an earlier run\n")
        self.assertEqual(self.notes("--fresh", "56"), path)
        self.assertFalse(path.exists())
        self.assertTrue(path.parent.is_dir())

    def test_fresh_works_when_there_is_nothing_to_remove(self):
        path = self.notes("--fresh", "56")
        self.assertFalse(path.exists())
        self.assertTrue(path.parent.is_dir())

    def test_fresh_removes_the_legacy_files_and_spares_everything_else(self):
        state = self.home / "state"
        state.mkdir(parents=True, exist_ok=True)
        legacy = [state / "issues-notes-issues-56.txt", state / "issues-notes-issues-1-2.txt"]
        spared = [state / "issues-run-home-u-foo.json", state / "issues-driver-home-u-foo.json",
                  state / "guard.json", state / "issues-notes.txt", state / "notes-issues-56.txt"]
        for f in legacy + spared:
            f.write_text("x\n")
        a_directory = state / "issues-notes-a-directory.txt"
        a_directory.mkdir()
        (a_directory / "inner.txt").write_text("x\n")

        other_notes = state / "notes" / "somewhere-else-issues-56.txt"
        other_notes.parent.mkdir()
        other_notes.write_text("another repository\n")
        legacy_in_notes = state / "notes" / "issues-notes-issues-56.txt"
        legacy_in_notes.write_text("a new-format name that happens to look old\n")

        self.notes("--fresh", "56")

        for f in legacy:
            self.assertFalse(f.exists(), f)
        for f in spared + [other_notes, legacy_in_notes, a_directory / "inner.txt"]:
            self.assertTrue(f.exists(), f)

    def test_fresh_leaves_the_notes_of_another_repository_with_the_same_issues(self):
        other = self.other_repo()
        theirs = self.notes("--fresh", "56", cwd=other)
        theirs.write_text("their answers\n")
        mine = self.notes("--fresh", "56")
        self.assertNotEqual(mine, theirs)
        self.assertEqual(theirs.read_text(), "their answers\n")

    def test_the_drivers_interview_path_asks_for_a_fresh_notes_file(self):
        # Phase 1 needs a terminal, so it cannot be run here: check the call.
        text = (SCRIPTS / "issues_run.sh").read_text()
        self.assertIn('notes-file --fresh "${ARGS[@]}"', text)


class PilotHome(PilotTestCase):
    """`pilot_config.py home`: where the driver's files live, for the opencode plugin."""

    def home_of(self, **env):
        return self.run_script("pilot_config.py", "home", env=env).stdout.strip()

    def test_it_is_the_explicit_home_first(self):
        self.assertEqual(self.home_of(ISSUE_PILOT_HOME="/x/pilot", CLAUDE_CONFIG_DIR="/y"), "/x/pilot")

    def test_then_the_claude_config_dir_then_the_default(self):
        env = {k: v for k, v in self.env.items() if k != "ISSUE_PILOT_HOME"}
        out = subprocess.run([sys.executable, str(SCRIPTS / "pilot_config.py"), "home"], cwd=self.repo,
                             capture_output=True, text=True, env={**env, "CLAUDE_CONFIG_DIR": "/y"})
        self.assertEqual(out.stdout.strip(), "/y/issue-pilot")
        env.pop("CLAUDE_CONFIG_DIR", None)
        out = subprocess.run([sys.executable, str(SCRIPTS / "pilot_config.py"), "home"], cwd=self.repo,
                             capture_output=True, text=True, env={**env, "HOME": "/h"})
        self.assertEqual(out.stdout.strip(), "/h/.claude/issue-pilot")

    def test_it_creates_nothing_and_needs_no_configuration(self):
        new = pathlib.Path(self.tmp.name) / "new"
        self.assertEqual(self.home_of(ISSUE_PILOT_HOME=str(new)), str(new))
        self.assertFalse(new.exists())


if __name__ == "__main__":
    unittest.main()
