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


class GateMode(RequireRequest):
    """`require_request.py gate`: the hook's verdict for a host with no prompt hook
    (opencode), from facts alone.  Every refusal is compared with what the hook
    itself says for the equivalent prompt: one code, one set of messages.

    Reuses RequireRequest's throwaway ISSUE_PILOT_HOME and git repository.
    """

    TEXT = "<what you want built>"       # what `gate` puts where the request's text goes

    def gate(self, *args):
        return subprocess.run([sys.executable, str(HOOK), "gate", *args], cwd=self.repo,
                              capture_output=True, text=True, env=self.env,
                              stdin=subprocess.DEVNULL)

    def same_as_the_hook(self, args, prompt):
        gated, hooked = self.gate(*args), self.hook({"prompt": prompt})
        self.assertEqual((gated.returncode, gated.stdout, gated.stderr),
                         (hooked.returncode, hooked.stderr, ""))
        return gated

    def write_run(self, status, pull_request=None):
        state = {"branch": "issues-7-8", "status": status, "blocked": None}
        if pull_request is not None:
            state["pull_request"] = pull_request
        path = self.state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state))

    def test_a_plan_with_nothing_said_is_refused_with_the_hooks_message(self):
        out = self.same_as_the_hook(("plan",), "/issue-pilot:plan")
        self.assertEqual(out.returncode, 2)
        self.assertIn("needs to be told what to plan", out.stdout)

    def test_force_or_update_alone_are_not_a_request(self):
        self.same_as_the_hook(("plan", "--force"), "/issue-pilot:plan --force")
        self.assertEqual(self.gate("plan", "--force").returncode, 2)

    def test_a_plan_with_text_in_a_repository_with_no_run_passes_silently(self):
        for args in (("plan", "--text"), ("plan", "--update"), ("plan", "--force", "--text"),
                     ("plan", "--force", "--update")):
            with self.subTest(args=args):
                out = self.gate(*args)
                self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", ""))

    def test_an_open_run_refuses_a_plan_and_force_goes_past_it(self):
        self.write_run({"7": "done", "8": "done"})
        out = self.same_as_the_hook(("plan", "--text"), "/issue-pilot:plan " + self.TEXT)
        self.assertEqual(out.returncode, 2)
        self.assertIn("issues-7-8", out.stdout)
        self.assertIn("/issue-pilot:plan --force " + self.TEXT, out.stdout)
        self.same_as_the_hook(("plan", "--update"), "/issue-pilot:plan --update 1")
        for args in (("plan", "--force", "--text"), ("plan", "--force", "--update")):
            with self.subTest(args=args):
                out = self.gate(*args)
                self.assertEqual((out.returncode, out.stdout), (0, ""))

    def test_aside_passes_the_gate_with_a_run_open_and_alone_is_empty(self):
        self.write_run({"7": "done", "8": "pending"})
        for args in (("plan", "--aside", "--text"), ("plan", "--aside", "--update"),
                     ("plan", "--force", "--aside", "--text"), ("plan", "--aside", "--force", "--update")):
            with self.subTest(args=args):
                out = self.gate(*args)
                self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", ""))
        for args in (("plan", "--aside"), ("plan", "--aside", "--force")):
            with self.subTest(args=args):
                out = self.gate(*args)
                self.assertEqual(out.returncode, 2)
                self.assertIn("needs to be told what to plan", out.stdout)
        self.same_as_the_hook(("plan", "--aside"), "/issue-pilot:plan --aside")

    def test_the_open_run_refusal_through_the_gate_names_aside(self):
        self.write_run({"7": "done"})
        out = self.same_as_the_hook(("plan", "--text"), "/issue-pilot:plan " + self.TEXT)
        self.assertIn("/issue-pilot:plan --aside " + self.TEXT, out.stdout)

    def test_aside_means_nothing_to_a_fix(self):
        out = self.gate("fix", "--aside")
        self.assertEqual(out.returncode, 2)
        self.assertIn("needs to be told what the review found", out.stdout)
        self.write_run({"7": "done"})
        out = self.gate("fix", "--aside", "--text")
        self.assertEqual((out.returncode, out.stdout), (0, ""))

    def test_a_run_under_way_is_refused_with_its_own_message(self):
        self.write_run({"7": "done", "8": "pending"})
        out = self.same_as_the_hook(("plan", "--text"), "/issue-pilot:plan " + self.TEXT)
        self.assertIn("under way", out.stdout)

    def test_a_landed_run_does_not_refuse_a_plan(self):
        self.write_run({"7": "done"}, pull_request={"kind": "merge"})
        out = self.gate("plan", "--text")
        self.assertEqual((out.returncode, out.stdout), (0, ""))

    def test_a_fix_with_text_and_no_run_is_refused_with_the_hooks_message(self):
        out = self.same_as_the_hook(("fix", "--text"), "/issue-pilot:fix " + self.TEXT)
        self.assertEqual(out.returncode, 2)
        self.assertIn("has no finished run to fix", out.stdout)
        self.assertIn("/issue-pilot:plan " + self.TEXT, out.stdout)

    def test_a_fix_with_text_passes_when_a_run_waits_for_it(self):
        self.write_run({"7": "done"})
        out = self.gate("fix", "--text")
        self.assertEqual((out.returncode, out.stdout), (0, ""))

    def test_a_fix_with_text_on_a_landed_run_is_refused(self):
        self.write_run({"7": "done"}, pull_request={"kind": "merge"})
        out = self.same_as_the_hook(("fix", "--text"), "/issue-pilot:fix " + self.TEXT)
        self.assertEqual(out.returncode, 2)

    def test_an_empty_fix_follows_notes_marker_as_the_hook_does(self):
        out = self.same_as_the_hook(("fix",), "/issue-pilot:fix")
        self.assertEqual(out.returncode, 2)
        self.assertIn("needs to be told what the review found", out.stdout)
        (self.repo / ".issue-pilot.json").write_text(json.dumps({"notes_marker": "TODO:"}))
        out = self.gate("fix")
        self.assertEqual((out.returncode, out.stdout), (0, ""))
        self.assertEqual(self.hook({"prompt": "/issue-pilot:fix"}).returncode, 0)

    def test_force_and_update_mean_nothing_to_a_fix(self):
        # As given to the hook, `--force` is text: the gate must not turn it into some.
        out = self.gate("fix", "--force")
        self.assertEqual(out.returncode, 2)
        self.assertIn("needs to be told what the review found", out.stdout)

    def test_a_bad_call_is_a_usage_error_and_never_a_refusal(self):
        for args in ((), ("run",), ("plan", "--bogus"), ("plan", "some request")):
            with self.subTest(args=args):
                out = self.gate(*args)
                self.assertEqual((out.returncode, out.stdout), (64, ""))
                self.assertIn("usage", out.stderr)

    def test_without_arguments_the_script_is_still_the_hook(self):
        out = self.hook({"prompt": "/issue-pilot:plan"})
        self.assertEqual(out.returncode, 2)
        self.assertIn("needs to be told what to plan", out.stderr)


# The subclass only adds tests: do not run the parent's a second time.
for _name in [n for n in dir(RequireRequest)
              if n.startswith("test_") and n not in GateMode.__dict__]:
    setattr(GateMode, _name, None)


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


class PlanWhileARunIsOpen(RequireRequest):
    """Review fix-2: a plan is refused while a run has not landed.

    Reuses RequireRequest's throwaway ISSUE_PILOT_HOME and git repository; the
    inherited tests are not repeated here (unittest would run them again, so
    they are cleared below).
    """

    def write_run(self, status, pull_request=None, blocked=None):
        state = {"branch": "issues-7-8", "status": status, "blocked": blocked}
        if pull_request is not None:
            state["pull_request"] = pull_request
        path = self.state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state))

    PROMPTS = ("/issue-pilot:plan add a flag", "/issue-pilot:plan --update 5")

    def test_a_finished_unlanded_run_refuses_a_plan(self):
        self.write_run({"7": "done", "8": "done"})
        for prompt in self.PROMPTS:
            with self.subTest(prompt=prompt):
                out = self.hook({"prompt": prompt})
                self.assertEqual(out.returncode, 2)
                self.assertIn("issues-7-8", out.stderr)
                self.assertIn("finished", out.stderr)
                self.assertIn("/issue-pilot:fix", out.stderr)
                self.assertIn("/issue-pilot:pr", out.stderr)
                self.assertIn("checks out the base branch", out.stderr)
                self.assertIn("/issue-pilot:plan --force " + prompt.split(":plan ", 1)[1],
                              out.stderr)

    def test_a_run_with_something_pending_or_blocked_refuses_a_plan(self):
        for status, blocked in (({"7": "done", "8": "pending"}, None),
                                ({"7": "done", "8": "blocked"}, {"issue": 8})):
            self.write_run(status, blocked=blocked)
            for prompt in self.PROMPTS:
                with self.subTest(status=status, prompt=prompt):
                    out = self.hook({"prompt": prompt})
                    self.assertEqual(out.returncode, 2)
                    self.assertIn("issues-7-8", out.stderr)
                    self.assertIn("under way", out.stderr)
                    self.assertIn("/issue-pilot:status", out.stderr)
                    self.assertNotIn("/issue-pilot:pr ", out.stderr)

    def test_the_text_is_repeated_untouched(self):
        self.write_run({"7": "done"})
        out = self.hook({"prompt": "/issue-pilot:plan keep {braces} here"})
        self.assertEqual(out.returncode, 2)
        self.assertIn("--force keep {braces} here", out.stderr)

    def test_no_open_run_lets_a_plan_through(self):
        cases = {
            "no state file": lambda: None,
            "a pull request": lambda: self.write_run({"7": "done"}, {"number": 9}),
            "a merge landing": lambda: self.write_run(
                {"7": "done"}, {"number": 9, "kind": "merge"}),
            "a push landing": lambda: self.write_run(
                {"7": "done"}, {"kind": "push"}),
            "a branch landing": lambda: self.write_run(
                {"7": "pending"}, {"kind": "branch"}),
            "a malformed state": lambda: self.write_state(raw="{not json"),
            "a state that is not an object": lambda: self.write_state(raw="[1]"),
        }
        for name, setup in cases.items():
            if self.state_path().exists():
                self.state_path().unlink()
            setup()
            for prompt in self.PROMPTS:
                with self.subTest(case=name, prompt=prompt):
                    out = self.hook({"prompt": prompt})
                    self.assertEqual((out.returncode, out.stderr), (0, ""))

    def test_outside_a_git_repository_a_plan_goes_through(self):
        self.write_run({"7": "done"})
        plain = self.home.parent / "plain"
        plain.mkdir()
        for cwd in (str(plain), str(plain / "missing")):
            out = self.hook({"prompt": "/issue-pilot:plan add a flag", "cwd": cwd})
            self.assertEqual((out.returncode, out.stderr), (0, ""))

    def test_force_goes_through_whatever_the_state(self):
        prompts = ("/issue-pilot:plan --force add a flag",
                   "/issue-pilot:plan --force --update 5",
                   "/issue-pilot:plan --force\nadd a flag")
        states = {
            "finished": lambda: self.write_run({"7": "done"}),
            "pending": lambda: self.write_run({"7": "pending"}),
            "landed": lambda: self.write_run({"7": "done"}, {"number": 9}),
            "malformed": lambda: self.write_state(raw="{not json"),
            "none": lambda: None,
        }
        for name, setup in states.items():
            if self.state_path().exists():
                self.state_path().unlink()
            setup()
            for prompt in prompts:
                with self.subTest(state=name, prompt=prompt):
                    out = self.hook({"prompt": prompt})
                    self.assertEqual((out.returncode, out.stderr), (0, ""))

    def test_force_alone_is_still_an_empty_request(self):
        for setup in (lambda: None, lambda: self.write_run({"7": "done"})):
            setup()
            for prompt in ("/issue-pilot:plan --force", "/issue-pilot:plan  --force  ",
                           "/issue-pilot:plan --force --update"):
                with self.subTest(prompt=prompt):
                    out = self.hook({"prompt": prompt})
                    self.assertEqual(out.returncode, 2)
                    self.assertIn("needs to be told what to plan", out.stderr)

    def test_force_is_only_the_exact_leading_word(self):
        self.write_run({"7": "done"})
        for prompt in ("/issue-pilot:plan add a --force flag",
                       "/issue-pilot:plan --forceful change"):
            with self.subTest(prompt=prompt):
                self.assertEqual(self.hook({"prompt": prompt}).returncode, 2)

    def test_the_refusal_suggests_aside_with_the_same_text(self):
        for status in ({"7": "done"}, {"7": "pending"}):
            self.write_run(status)
            for prompt in self.PROMPTS:
                with self.subTest(status=status, prompt=prompt):
                    out = self.hook({"prompt": prompt})
                    text = prompt.split(":plan ", 1)[1]
                    self.assertIn("/issue-pilot:plan --aside " + text, out.stderr)
                    self.assertLess(out.stderr.index("--aside"), out.stderr.index("--force"))

    def test_aside_goes_through_while_a_run_is_open(self):
        prompts = ("/issue-pilot:plan --aside add a flag",
                   "/issue-pilot:plan --aside --update 5",
                   "/issue-pilot:plan --force --aside add a flag",
                   "/issue-pilot:plan --aside --force add a flag",
                   "/issue-pilot:plan --aside --force --update 5",
                   "/issue-pilot:plan --aside\nadd a flag")
        for setup in (lambda: self.write_run({"7": "done"}), lambda: self.write_run({"7": "pending"}),
                      lambda: self.write_run({"7": "done"}, {"number": 9}), lambda: None):
            setup()
            for prompt in prompts:
                with self.subTest(prompt=prompt):
                    out = self.hook({"prompt": prompt})
                    self.assertEqual((out.returncode, out.stderr), (0, ""))

    def test_aside_alone_is_still_an_empty_request(self):
        for setup in (lambda: None, lambda: self.write_run({"7": "done"})):
            setup()
            for prompt in ("/issue-pilot:plan --aside", "/issue-pilot:plan  --aside  ",
                           "/issue-pilot:plan --aside --update", "/issue-pilot:plan --force --aside",
                           "/issue-pilot:plan --aside --force", "/issue-pilot:plan --aside --force --update"):
                with self.subTest(prompt=prompt):
                    out = self.hook({"prompt": prompt})
                    self.assertEqual(out.returncode, 2)
                    self.assertIn("needs to be told what to plan", out.stderr)

    def test_aside_is_only_the_exact_leading_word(self):
        self.write_run({"7": "done"})
        for prompt in ("/issue-pilot:plan add an --aside flag",
                       "/issue-pilot:plan --asides change"):
            with self.subTest(prompt=prompt):
                self.assertEqual(self.hook({"prompt": prompt}).returncode, 2)

    def test_only_plan_is_gated(self):
        self.write_run({"7": "done"})
        for prompt in ("/issue-pilot:fix the flag is ignored", "/issue-pilot:run 1",
                       "/issue-pilot:pr", "/issue-pilot:status", "/issue-pilot:close",
                       "/issue-pilot:usage", "/issue-pilot:init"):
            with self.subTest(prompt=prompt):
                self.assertEqual(self.hook({"prompt": prompt}).returncode, 0)

    def test_the_check_creates_nothing(self):
        self.write_run({"7": "done"})
        before = sorted(p.relative_to(self.home) for p in self.home.rglob("*"))
        self.hook({"prompt": "/issue-pilot:plan add a flag"})
        self.assertEqual(sorted(p.relative_to(self.home) for p in self.home.rglob("*")),
                         before)


# The subclass only adds tests: do not run the parent's a second time.
for _name in [n for n in dir(RequireRequest) if n.startswith("test_")]:
    setattr(PlanWhileARunIsOpen, _name, None)


class CopilotPlanWhileARunIsOpen(CopilotHook):
    def write_run(self, status, pull_request=None):
        slug = str(self.repo).strip("/").replace("/", "-")
        path = self.tmp / "pilot-home" / "state" / f"issues-run-{slug}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        state = {"branch": "issues-7-8", "status": status}
        if pull_request:
            state["pull_request"] = pull_request
        path.write_text(json.dumps(state))

    def test_the_refusal_is_the_stop_instruction_and_the_same_message(self):
        self.write_run({"7": "done"})
        claude = self.run_hook("/issue-pilot:plan add a flag")
        self.assertEqual(claude.returncode, 2)
        text = self.context(self.copilot("/issue-pilot:plan add a flag"))
        self.assertIn("must not be carried out", text)
        self.assertIn("then stop", text)
        self.assertIn(claude.stderr.rstrip("\n"), text)
        self.assertNotIn("${CLAUDE_PLUGIN_ROOT}", text)

    def test_force_and_a_landed_run_get_the_plugin_root_as_ever(self):
        self.write_run({"7": "done"})
        for prompt in ("/issue-pilot:plan --force add a flag",):
            text = self.context(self.copilot(prompt))
            self.assertIn("${CLAUDE_PLUGIN_ROOT}", text)
            self.assertNotIn("STOP", text)
        self.write_run({"7": "done"}, {"number": 3})
        text = self.context(self.copilot("/issue-pilot:plan add a flag"))
        self.assertNotIn("STOP", text)


class OpencodeRefusal(RequireRequest):
    """`require_request.py opencode-refusal`: what the opencode plugin sends instead of
    a refused command.  The message is the one hook mode printed; the wording around it
    is Copilot's, with one line for the way the commands are typed in opencode."""

    def refusal(self, message):
        return subprocess.run([sys.executable, str(HOOK), "opencode-refusal"], input=message,
                              capture_output=True, text=True, env=self.env)

    def test_it_wraps_the_message_the_hook_gave(self):
        hook = self.hook({"prompt": "/issue-pilot:plan"})
        self.assertEqual(hook.returncode, 2)
        out = self.refusal(hook.stderr)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("STOP. This issue-pilot request is refused and must not be carried out.", out.stdout)
        self.assertIn("then stop", out.stdout)
        self.assertIn(hook.stderr.rstrip("\n"), out.stdout)
        self.assertIn("In opencode these commands are typed `/issue-pilot/<name>`.", out.stdout)

    def test_the_message_and_the_note_sit_between_the_lines_to_repeat(self):
        out = self.refusal("a message\n").stdout
        lines = out.split("\n")
        first, last = lines.index("-----"), len(lines) - 1 - lines[::-1].index("-----")
        self.assertEqual(lines[first + 1:last],
                         ["a message", "In opencode these commands are typed `/issue-pilot/<name>`."])

    def test_it_has_the_same_text_as_the_copilot_refusal(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("require_request", HOOK)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(self.refusal("m").stdout,
                         module.COPILOT_REFUSAL_CONTEXT.format(message="m\n" + module.OPENCODE_REFUSAL_NOTE))

    def test_the_hook_mode_is_unchanged_for_the_plugin_to_call(self):
        # What the plugin sends on stdin: the prompt as typed in Claude, and the cwd.
        for prompt, code in (("/issue-pilot:plan ", 2), ("/issue-pilot:plan add a flag", 0),
                             ("/issue-pilot:fix the retry is wrong", 2), ("/issue-pilot:status ", 0)):
            with self.subTest(prompt=prompt):
                self.assertEqual(self.hook({"prompt": prompt}).returncode, code)


class CodexHook(RequireRequest):
    """`require_request.py --host codex` (issue 101): the hook of the Codex plugin.

    Codex sets no variable for a hook (codex-cli 0.180.0, 2026-12-30), so the host is
    said on the command line.  The payload is Claude's plus the prompt as typed, which
    names a skill: `$issue-pilot-plan <request>`.  Every refusal is compared with the
    hook's own for the `/issue-pilot:<name>` prompt: one code, one set of messages,
    plus one line on how the commands are typed in Codex.  Reuses RequireRequest's
    throwaway ISSUE_PILOT_HOME and git repository.
    """

    NOTE = "In Codex these commands are typed `$issue-pilot-<name>`."

    def codex(self, prompt, cwd=True, raw=None, extra=()):
        payload = raw
        if payload is None:
            payload = {"session_id": "s", "turn_id": "t", "transcript_path": "/x",
                       "hook_event_name": "UserPromptSubmit", "model": "gpt-5.6-luna",
                       "permission_mode": "default", "prompt": prompt}
            if cwd:
                payload["cwd"] = str(self.repo)
            payload = json.dumps(payload)
        return subprocess.run([sys.executable, str(HOOK), "--host", "codex", *extra],
                              input=payload, capture_output=True, text=True, env=self.env)

    def same_as_the_hook(self, codex_prompt, claude_prompt):
        mine, hooked = self.codex(codex_prompt), self.hook({"prompt": claude_prompt})
        self.assertEqual(hooked.returncode, 2, hooked.stderr)
        self.assertEqual((mine.returncode, mine.stdout), (2, ""))
        self.assertEqual(mine.stderr, hooked.stderr.rstrip("\n") + "\n\n" + self.NOTE + "\n")
        return mine

    def write_run(self, status, pull_request=None):
        state = {"branch": "issues-7-8", "status": status, "blocked": None}
        if pull_request is not None:
            state["pull_request"] = pull_request
        path = self.state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state))

    def quiet(self, prompt, **kwargs):
        out = self.codex(prompt, **kwargs)
        self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", ""), prompt)

    def test_a_plan_with_no_request_is_refused_with_the_hooks_message_and_the_note(self):
        for prompt in ("$issue-pilot-plan", "  $issue-pilot-plan   ", "$issue-pilot-plan\n"):
            with self.subTest(prompt=prompt):
                out = self.same_as_the_hook(prompt, "/issue-pilot:plan")
                self.assertIn("needs to be told what to plan", out.stderr)
        self.same_as_the_hook("$issue-pilot-plan --force", "/issue-pilot:plan --force")
        self.same_as_the_hook("$issue-pilot-plan --update", "/issue-pilot:plan --update")

    def test_a_plan_with_a_request_and_a_run_open_is_refused_and_force_or_aside_pass(self):
        self.write_run({"7": "done", "8": "pending"})
        out = self.same_as_the_hook("$issue-pilot-plan add a flag", "/issue-pilot:plan add a flag")
        self.assertIn("issues-7-8", out.stderr)
        self.same_as_the_hook("$issue-pilot-plan --update 5", "/issue-pilot:plan --update 5")
        self.quiet("$issue-pilot-plan --force add a flag")
        self.quiet("$issue-pilot-plan --aside add a flag")

    def test_a_fix_with_no_finding_is_refused(self):
        out = self.same_as_the_hook("$issue-pilot-fix", "/issue-pilot:fix")
        self.assertIn("needs to be told what the review found", out.stderr)

    def test_a_fix_with_text_and_no_run_is_refused_and_plan_is_suggested(self):
        out = self.same_as_the_hook("$issue-pilot-fix the flag is ignored",
                                    "/issue-pilot:fix the flag is ignored")
        self.assertIn("/issue-pilot:plan the flag is ignored", out.stderr)

    def test_the_prompts_that_are_allowed_exit_0_and_print_nothing(self):
        self.quiet("$issue-pilot-plan add a flag")
        self.write_run({"7": "done"})
        self.quiet("$issue-pilot-fix the flag is ignored")
        self.write_run({"7": "done"}, {"number": 9})
        self.quiet("$issue-pilot-plan add a flag")
        self.quiet("$issue-pilot-fix the flag is ignored")

    def test_the_request_may_follow_on_the_next_line(self):
        self.quiet("$issue-pilot-plan\nadd a flag")
        self.same_as_the_hook("$issue-pilot-plan\n  \n", "/issue-pilot:plan")

    def test_any_other_prompt_is_none_of_its_business(self):
        for prompt in ("", "hello", "$issue-pilot-run 7", "$issue-pilot-status", "$issue-pilot-pr",
                       "$issue-pilot-plans", "$issue-pilot-plan-x", "$issue-pilot-planning now",
                       "please $issue-pilot-plan", "/issue-pilot:plan", "/issue-pilot:fix",
                       "$plan", "$issue-pilot-fixes the thing"):
            with self.subTest(prompt=prompt):
                self.quiet(prompt)

    def test_the_claude_spelling_is_not_refused_here(self):
        # `--host codex` answers to what Codex sends; the other hosts have their own paths.
        self.quiet("/issue-pilot:plan")

    def test_broken_input_exits_0_and_prints_nothing(self):
        for raw in ("{not json", "", "[]", "null", "42", json.dumps({"no": "prompt"}),
                    json.dumps({"prompt": None}), json.dumps({"prompt": 7}),
                    json.dumps({"prompt": ["$issue-pilot-plan"]})):
            with self.subTest(raw=raw):
                out = self.codex(None, raw=raw)
                self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", ""))

    def test_a_payload_with_no_cwd_or_a_bad_one_never_blocks_a_fix_with_text(self):
        self.quiet("$issue-pilot-fix the flag is ignored", cwd=False)
        out = self.codex("$issue-pilot-fix the flag is ignored", raw=json.dumps({
            "prompt": "$issue-pilot-fix the flag is ignored", "cwd": "/no/such/directory"}))
        self.assertEqual((out.returncode, out.stderr), (0, ""))

    def test_an_exception_inside_the_verdict_exits_0_and_prints_nothing(self):
        # Load the hook with `verdict` raising, as a bug in it would.
        code = ("import importlib.util, io, json, sys\n"
                "spec = importlib.util.spec_from_file_location('rr', %r)\n"
                "rr = importlib.util.module_from_spec(spec); spec.loader.exec_module(rr)\n"
                "def boom(*a, **k): raise RuntimeError('boom')\n"
                "rr.verdict = boom\n"
                "sys.argv = ['require_request.py', '--host', 'codex']\n"
                "sys.stdin = io.StringIO(json.dumps({'prompt': '$issue-pilot-plan', 'cwd': '.'}))\n"
                "sys.exit(rr.main())\n") % str(HOOK)
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                             env=self.env)
        self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", ""))

    def test_the_hook_without_the_flag_is_what_it_was(self):
        # Claude Code's and Copilot's calls, and the other modes, are unchanged.
        out = self.hook({"prompt": "$issue-pilot-plan"})
        self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", ""))
        out = self.hook({"prompt": "/issue-pilot:plan"})
        self.assertEqual(out.returncode, 2)
        self.assertNotIn("Codex", out.stderr)
        self.assertEqual(subprocess.run([sys.executable, str(HOOK), "--host", "claude"],
                                        input=json.dumps({"prompt": "/issue-pilot:plan",
                                                          "cwd": str(self.repo)}),
                                        capture_output=True, text=True, env=self.env).returncode, 2)

    def test_the_text_of_the_request_is_repeated_untouched_in_a_suggestion(self):
        out = self.codex("$issue-pilot-fix keep {braces} here")
        self.assertEqual(out.returncode, 2)
        self.assertIn("/issue-pilot:plan keep {braces} here", out.stderr)

    def test_the_codex_hooks_file_runs_this_script_with_this_flag(self):
        hooks = json.loads((HOOK.parent.parent / "codex" / "hooks.json").read_text())["hooks"]
        command = hooks["UserPromptSubmit"][0]["hooks"][0]["command"]
        self.assertTrue(command.endswith('require_request.py" --host codex'), command)


# The subclass only adds tests: do not run the parent's a second time.
for _name in [n for n in dir(RequireRequest)
              if n.startswith("test_") and n not in CodexHook.__dict__]:
    setattr(CodexHook, _name, None)


if __name__ == "__main__":
    unittest.main()
