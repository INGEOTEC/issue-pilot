"""The hook that refuses /issue-pilot:plan with nothing to plan.

The plan is written from what was said.  With nothing said there is nothing to
write it from, and a model asked anyway will produce something plausible -- the
one outcome this workflow exists to rule out.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

HOOK = pathlib.Path(__file__).resolve().parent.parent / "hooks" / "require_request.py"


class RequireRequest(unittest.TestCase):
    def setUp(self):
        # Nothing here may read or touch the real ~/.claude/issue-pilot: the
        # hook looks for the run state under ISSUE_PILOT_HOME, in the
        # repository the payload's `cwd` names.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = pathlib.Path(tmp.name).resolve()
        self.home = root / "pilot-home"
        self.repo = root / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith("ISSUE_PILOT_")}
        self.env["ISSUE_PILOT_HOME"] = str(self.home)

    def hook(self, payload, cwd=True):
        if not isinstance(payload, str):
            payload = dict(payload)
            if cwd:
                payload.setdefault("cwd", str(self.repo))
            payload = json.dumps(payload)
        return subprocess.run([sys.executable, str(HOOK)], input=payload,
                              capture_output=True, text=True, env=self.env)

    def state_path(self):
        slug = str(self.repo).strip("/").replace("/", "-")
        return self.home / "state" / f"issues-run-{slug}.json"

    def write_state(self, pull_request=None, raw=None):
        path = self.state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(raw if raw is not None
                        else json.dumps({"pull_request": pull_request}))

    def test_a_bare_command_is_refused_and_told_why(self):
        for prompt in ("/issue-pilot:plan", "/issue-pilot:plan   ",
                       "  /issue-pilot:plan\n"):
            with self.subTest(prompt=prompt):
                out = self.hook({"prompt": prompt})
                self.assertEqual(out.returncode, 2)          # 2 blocks the prompt
                self.assertIn("needs to be told what to plan", out.stderr)
                self.assertIn("/issue-pilot:plan add a", out.stderr)

    def test_update_without_an_issue_number_is_refused_too(self):
        out = self.hook({"prompt": "/issue-pilot:plan --update"})
        self.assertEqual(out.returncode, 2)

    def test_a_request_goes_through(self):
        for prompt in ("/issue-pilot:plan add a --format flag to export",
                       "/issue-pilot:plan --update 42",
                       "/issue-pilot:plan --update #42",
                       "/issue-pilot:plan\nsplit the reader out of the CLI"):
            with self.subTest(prompt=prompt):
                out = self.hook({"prompt": prompt})
                self.assertEqual(out.returncode, 0)
                self.assertEqual(out.stderr, "")

    def test_every_other_prompt_is_none_of_its_business(self):
        for prompt in ("/issue-pilot:run 1 2", "/issue-pilot:planning",
                       "/issue-pilot:issue-plan", "issue-plan", "hello", ""):
            with self.subTest(prompt=prompt):
                self.assertEqual(self.hook({"prompt": prompt}).returncode, 0)

    def test_a_bare_fix_is_refused_and_told_why(self):
        for prompt in ("/issue-pilot:fix", "/issue-pilot:fix   ",
                       "  /issue-pilot:fix\n"):
            with self.subTest(prompt=prompt):
                out = self.hook({"prompt": prompt})
                self.assertEqual(out.returncode, 2)          # 2 blocks the prompt
                self.assertIn("needs to be told what the review found", out.stderr)
                self.assertIn("/issue-pilot:fix the export flag", out.stderr)

    def test_a_fix_with_a_finding_goes_through(self):
        self.write_state(pull_request=None)
        for prompt in ("/issue-pilot:fix the export flag is ignored when --quiet is set",
                       "/issue-pilot:fix\nthe retry counter never resets"):
            with self.subTest(prompt=prompt):
                out = self.hook({"prompt": prompt})
                self.assertEqual(out.returncode, 0)
                self.assertEqual(out.stderr, "")

    def test_fix_has_no_update_exception(self):
        # --update rereads an existing issue; a fix has no issue to reread, so
        # this is just ordinary fix text and must go through, not be refused.
        self.write_state(pull_request=None)
        out = self.hook({"prompt": "/issue-pilot:fix --update 42"})
        self.assertEqual(out.returncode, 0)

    def test_fixing_is_not_the_fix_command(self):
        self.assertEqual(self.hook({"prompt": "/issue-pilot:fixing something"}).returncode, 0)

    def test_a_fix_with_no_run_state_is_refused_and_plan_suggested(self):
        # A fix with text corrects a run: it never starts one.
        out = self.hook({"prompt": "/issue-pilot:fix add a --format flag"})
        self.assertEqual(out.returncode, 2)
        self.assertIn("no finished run to fix", out.stderr)
        self.assertIn("/issue-pilot:plan add a --format flag", out.stderr)
        self.assertNotIn("already landed", out.stderr)

    def test_a_fix_text_with_braces_is_echoed_untouched(self):
        out = self.hook({"prompt": "/issue-pilot:fix handle {} and {x} in the name"})
        self.assertEqual(out.returncode, 2)
        self.assertIn("/issue-pilot:plan handle {} and {x} in the name", out.stderr)

    def test_a_fix_on_a_run_with_a_pull_request_goes_through(self):
        # Whether its checks are failing needs the network: that is fix-gate's
        # decision, made by the command, not by this hook.  A record with no
        # `kind` is a pull request.
        for record in ({"number": 9, "url": "https://example.com/9"},
                       {"number": 9, "url": "https://example.com/9", "kind": "pull_request"}):
            with self.subTest(record=record):
                self.write_state(pull_request=record)
                out = self.hook({"prompt": "/issue-pilot:fix add a --format flag"})
                self.assertEqual(out.returncode, 0)
                self.assertEqual(out.stderr, "")

    def test_a_fix_on_a_run_that_landed_another_way_is_refused(self):
        for kind in ("merge", "push", "branch"):
            with self.subTest(kind=kind):
                self.write_state(pull_request={"url": "described " + kind, "kind": kind})
                out = self.hook({"prompt": "/issue-pilot:fix add a --format flag"})
                self.assertEqual(out.returncode, 2)
                self.assertIn("/issue-pilot:plan add a --format flag", out.stderr)
                self.assertIn("already landed", out.stderr)

    def test_a_fix_on_a_run_without_a_pull_request_goes_through(self):
        # Finished, or with pending/blocked items: fix.md step 1 tells those apart.
        self.write_state(pull_request=None)
        out = self.hook({"prompt": "/issue-pilot:fix add a --format flag"})
        self.assertEqual(out.returncode, 0)
        self.assertEqual(out.stderr, "")

    def test_the_fix_is_looked_up_from_a_subdirectory_of_the_repository(self):
        self.write_state(pull_request={"number": 9, "kind": "merge"})
        sub = self.repo / "pkg" / "deep"
        sub.mkdir(parents=True)
        out = self.hook({"prompt": "/issue-pilot:fix x", "cwd": str(sub)})
        self.assertEqual(out.returncode, 2)

    def test_a_bare_fix_is_refused_from_a_subdirectory_too(self):
        sub = self.repo / "pkg" / "deep"
        sub.mkdir(parents=True)
        out = self.hook({"prompt": "/issue-pilot:fix", "cwd": str(sub)})
        self.assertEqual(out.returncode, 2)

    def test_any_doubt_about_the_repository_lets_a_fix_with_text_through(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        # No state at all would block in the repository, so these all show the
        # doubt is what lets the prompt through.
        cases = {
            "no cwd": {"prompt": "/issue-pilot:fix x"},
            "cwd null": {"prompt": "/issue-pilot:fix x", "cwd": None},
            "cwd not a string": {"prompt": "/issue-pilot:fix x", "cwd": 7},
            "cwd missing on disk": {"prompt": "/issue-pilot:fix x",
                                    "cwd": str(self.repo / "gone")},
            "cwd outside git": {"prompt": "/issue-pilot:fix x",
                                "cwd": outside.name},
        }
        for name, payload in cases.items():
            with self.subTest(case=name):
                out = self.hook(payload, cwd=False)
                self.assertEqual(out.returncode, 0)
                self.assertEqual(out.stderr, "")

    def test_a_state_file_it_cannot_read_lets_a_fix_through(self):
        for raw in ("{not json", "", "[]", "null"):
            with self.subTest(raw=raw):
                self.write_state(raw=raw)
                out = self.hook({"prompt": "/issue-pilot:fix x"})
                self.assertEqual(out.returncode, 0)
                self.assertEqual(out.stderr, "")

    def test_the_hook_never_creates_the_state_directory(self):
        self.hook({"prompt": "/issue-pilot:fix x"})
        self.hook({"prompt": "/issue-pilot:plan add a flag"})
        self.assertFalse(self.home.exists())

    def test_a_state_file_it_cannot_read_lets_a_fix_with_text_through(self):
        for raw in ("{not json", "", "[]", "null"):
            with self.subTest(raw=raw):
                self.write_state(raw=raw)
                out = self.hook({"prompt": "/issue-pilot:fix x"})
                self.assertEqual((out.returncode, out.stderr), (0, ""))

    def test_the_home_is_found_like_pilot_config_does(self):
        del self.env["ISSUE_PILOT_HOME"]
        self.env["CLAUDE_CONFIG_DIR"] = str(self.home.parent / "claude-dir")
        self.home = self.home.parent / "claude-dir" / "issue-pilot"
        self.write_state(pull_request={"number": 9, "kind": "merge"})
        self.assertEqual(self.hook({"prompt": "/issue-pilot:fix x"}).returncode, 2)

    def test_a_bare_fix_and_plan_do_not_depend_on_the_state(self):
        self.write_state(pull_request={"number": 9})
        self.assertEqual(self.hook({"prompt": "/issue-pilot:fix"}).returncode, 2)
        self.assertIn("needs to be told what the review found",
                      self.hook({"prompt": "/issue-pilot:fix"}).stderr)
        self.assertEqual(self.hook({"prompt": "/issue-pilot:plan add a flag"}).returncode, 0)

    # -- an empty fix, and the notes that can stand for the request ----------

    def commit_files(self, config=None, **files):
        """Commit `.issue-pilot.json` (when `config`) and the named files."""
        if config is not None:
            files[".issue-pilot.json"] = json.dumps(config)
        for name, text in files.items():
            (self.repo / name.replace("__", "/")).write_text(text)
        git = ["git", "-c", "user.email=t@example.com", "-c", "user.name=t"]
        subprocess.run(git + ["add", "-A"], cwd=self.repo, check=True, capture_output=True)
        subprocess.run(git + ["commit", "-qm", "x"], cwd=self.repo, check=True,
                       capture_output=True)

    def test_an_empty_fix_with_a_marker_goes_through_whether_or_not_a_note_exists(self):
        # The notes written on Overleaf are on the remote when the prompt is
        # typed; the command looks for them after syncing, not this hook.
        self.commit_files({"test_command": "true", "notes_marker": "\\COMMENT{"},
                          **{"paper.tex": "\\newcommand{\\COMMENT}[1]{[#1]}\n"})
        for prompt in ("/issue-pilot:fix", "/issue-pilot:fix   ", "  /issue-pilot:fix\n"):
            with self.subTest(prompt=prompt, notes="none"):
                out = self.hook({"prompt": prompt})
                self.assertEqual((out.returncode, out.stderr), (0, ""))
        (self.repo / "paper.tex").write_text("text \\COMMENT{shorten this}\n")
        self.assertEqual(self.hook({"prompt": "/issue-pilot:fix"}).returncode, 0)

    def test_an_empty_fix_with_a_marker_goes_through_in_a_repository_with_no_commit(self):
        (self.repo / ".issue-pilot.json").write_text(json.dumps({"notes_marker": "TODO:"}))
        self.assertEqual(self.hook({"prompt": "/issue-pilot:fix"}).returncode, 0)

    def test_the_marker_can_come_from_the_environment(self):
        self.commit_files({"test_command": "true"})
        self.env["ISSUE_PILOT_NOTES_MARKER"] = "TODO:"
        self.assertEqual(self.hook({"prompt": "/issue-pilot:fix"}).returncode, 0)

    def test_an_empty_fix_without_a_marker_is_refused_as_ever(self):
        self.commit_files({"test_command": "true"}, **{"paper.tex": "\\COMMENT{x}\n"})
        out = self.hook({"prompt": "/issue-pilot:fix"})
        self.assertEqual(out.returncode, 2)
        self.assertIn("needs to be told what the review found", out.stderr)

    def test_an_empty_fix_is_refused_whenever_the_setting_cannot_be_read(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        # No configuration, no repository, no cwd, a missing directory, an empty
        # marker: for an empty request doubt is a reason to block.
        cases = {"no configuration": ({"prompt": "/issue-pilot:fix"}, True),
                 "cwd outside git": ({"prompt": "/issue-pilot:fix", "cwd": outside.name}, False),
                 "cwd missing": ({"prompt": "/issue-pilot:fix",
                                  "cwd": str(self.repo / "gone")}, False),
                 "no cwd": ({"prompt": "/issue-pilot:fix"}, False)}
        for name, (payload, use_cwd) in cases.items():
            with self.subTest(case=name):
                out = self.hook(payload, cwd=use_cwd)
                self.assertEqual(out.returncode, 2)
                self.assertIn("needs to be told what the review found", out.stderr)
        for raw in ("{not json", json.dumps({"notes_marker": ""})):
            with self.subTest(configuration=raw):
                (self.repo / ".issue-pilot.json").write_text(raw)
                out = self.hook({"prompt": "/issue-pilot:fix"})
                self.assertEqual(out.returncode, 2)
                self.assertIn("needs to be told what the review found", out.stderr)

    def test_a_note_never_lets_an_empty_plan_through(self):
        self.commit_files({"test_command": "true", "notes_marker": "\\COMMENT{"},
                          **{"paper.tex": "\\COMMENT{x}\n"})
        out = self.hook({"prompt": "/issue-pilot:plan"})
        self.assertEqual(out.returncode, 2)
        self.assertIn("needs to be told what to plan", out.stderr)

    def test_a_fix_with_text_is_not_helped_by_a_marker_when_there_is_no_run(self):
        # The marker is for an empty fix; text still needs a run to correct.
        self.commit_files({"test_command": "true", "notes_marker": "\\COMMENT{"},
                          **{"paper.tex": "\\COMMENT{x}\n"})
        out = self.hook({"prompt": "/issue-pilot:fix shorten the introduction"})
        self.assertEqual(out.returncode, 2)
        self.assertIn("/issue-pilot:plan shorten the introduction", out.stderr)
        self.write_state(pull_request=None)
        out = self.hook({"prompt": "/issue-pilot:fix shorten the introduction"})
        self.assertEqual((out.returncode, out.stderr), (0, ""))

    def test_the_scan_leaves_nothing_behind(self):
        self.commit_files({"test_command": "true", "notes_marker": "\\COMMENT{"},
                          **{"paper.tex": "\\COMMENT{x}\n"})
        self.hook({"prompt": "/issue-pilot:fix"})
        self.assertFalse(self.home.exists())
        status = subprocess.run(["git", "status", "--porcelain"], cwd=self.repo,
                                capture_output=True, text=True).stdout
        self.assertEqual(status, "")

    def test_a_payload_it_cannot_read_never_blocks_anything(self):
        for payload in ("{not json", "", json.dumps({"no": "prompt"}),
                        json.dumps({"prompt": None})):
            with self.subTest(payload=payload):
                self.assertEqual(self.hook(payload).returncode, 0)


class CopilotHook(unittest.TestCase):
    """Under Copilot CLI (COPILOT_HOOK_DEPTH) exit 2 blocks nothing, so the hook
    answers with `additionalContext` instead; under Claude Code it is untouched."""

    ROOT = HOOK.parent.parent

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = pathlib.Path(tmp.name).resolve()
        self.tmp = root
        self.repo = root / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("ISSUE_PILOT_", "COPILOT_", "CLAUDE"))}
        self.env["ISSUE_PILOT_HOME"] = str(root / "pilot-home")

    def run_hook(self, prompt, hook=HOOK, **env):
        full = dict(self.env)
        for key, value in env.items():
            if value is None:
                full.pop(key, None)
            else:
                full[key] = value
        payload = json.dumps({"prompt": prompt, "cwd": str(self.repo)})
        return subprocess.run([sys.executable, str(hook)], input=payload,
                              capture_output=True, text=True, env=full)

    def copilot(self, prompt, **env):
        env.setdefault("COPILOT_HOOK_DEPTH", "1")
        return self.run_hook(prompt, **env)

    def context(self, out):
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stderr, "")
        data = json.loads(out.stdout)
        self.assertEqual(list(data), ["additionalContext"])
        return data["additionalContext"]

    def test_without_the_depth_marker_nothing_changes_even_with_copilot_cli(self):
        cases = {"/issue-pilot:plan": 2, "/issue-pilot:fix": 2,
                 "/issue-pilot:fix the flag is ignored": 2,
                 "/issue-pilot:status": 0, "/issue-pilot:plan add a flag": 0,
                 "hello": 0}
        for extra in ({}, {"COPILOT_CLI": "1"}, {"COPILOT_CLI": "1", "CLAUDECODE": "1"}):
            for prompt, code in cases.items():
                with self.subTest(prompt=prompt, env=extra):
                    out = self.run_hook(prompt, **extra)
                    self.assertEqual(out.returncode, code)
                    self.assertEqual(out.stdout, "")
                    self.assertEqual(bool(out.stderr), code == 2)

    def test_a_command_gets_the_plugin_root_as_context(self):
        root = str(self.tmp / "plugins" / "issue-pilot")
        text = self.context(self.copilot("/issue-pilot:status",
                                         CLAUDE_PLUGIN_ROOT=root))
        self.assertIn(root, text)
        self.assertIn("${CLAUDE_PLUGIN_ROOT}", text)

    def test_the_root_falls_back_to_the_parent_of_the_hooks_directory(self):
        text = self.context(self.copilot("/issue-pilot:status",
                                         CLAUDE_PLUGIN_ROOT=None))
        self.assertIn(str(self.ROOT), text)
        self.assertTrue((pathlib.Path(self.ROOT) / "scripts" / "pilot_config.py").is_file())

    def test_a_request_with_text_gets_the_root_not_a_refusal(self):
        for prompt in ("/issue-pilot:plan add a flag", "/issue-pilot:plan --update 4",
                       "/issue-pilot:init"):
            with self.subTest(prompt=prompt):
                text = self.context(self.copilot(prompt))
                self.assertIn("${CLAUDE_PLUGIN_ROOT}", text)
                self.assertNotIn("STOP", text)

    def test_a_bare_plan_is_refused_in_the_context(self):
        text = self.context(self.copilot("/issue-pilot:plan"))
        self.assertIn("needs to be told what to plan", text)
        self.assertIn("must not be carried out", text)
        self.assertIn("then stop", text)
        # The refusal replaces the plugin root; it is not added to it.
        self.assertNotIn("${CLAUDE_PLUGIN_ROOT}", text)

    def test_the_two_fix_refusals_are_in_the_context(self):
        text = self.context(self.copilot("/issue-pilot:fix"))
        self.assertIn("needs to be told what the review found", text)
        self.assertIn("must not be carried out", text)
        text = self.context(self.copilot("/issue-pilot:fix the flag is ignored"))
        self.assertIn("has no finished run to fix here", text)
        self.assertIn("/issue-pilot:plan the flag is ignored", text)
        self.assertIn("must not be carried out", text)

    def test_the_refusal_text_is_the_one_claude_code_prints(self):
        for prompt in ("/issue-pilot:plan", "/issue-pilot:fix",
                       "/issue-pilot:fix the flag is ignored"):
            with self.subTest(prompt=prompt):
                claude = self.run_hook(prompt)
                self.assertEqual(claude.returncode, 2)
                self.assertIn(claude.stderr.rstrip("\n"),
                              self.context(self.copilot(prompt)))

    def test_any_other_prompt_prints_nothing(self):
        for prompt in ("hello", "/other:plan", "please /issue-pilot:plan", ""):
            with self.subTest(prompt=prompt):
                out = self.copilot(prompt)
                self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", ""))

    def test_a_payload_it_cannot_read_prints_nothing_under_copilot(self):
        out = subprocess.run([sys.executable, str(HOOK)], input="{not json",
                              capture_output=True, text=True,
                              env=dict(self.env, COPILOT_HOOK_DEPTH="1"))
        self.assertEqual((out.returncode, out.stdout), (0, ""))

    def test_a_hook_that_cannot_import_the_host_module_behaves_as_under_claude(self):
        bare = self.tmp / "bare" / "hooks"
        bare.mkdir(parents=True)
        shutil.copy(HOOK, bare / "require_request.py")
        for prompt, code in (("/issue-pilot:plan", 2), ("/issue-pilot:status", 0)):
            with self.subTest(prompt=prompt):
                out = self.run_hook(prompt, hook=bare / "require_request.py",
                                    COPILOT_HOOK_DEPTH="1")
                self.assertEqual(out.returncode, code)
                self.assertEqual(out.stdout, "")


if __name__ == "__main__":
    unittest.main()
