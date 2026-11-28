"""What the run's pull request says about its checks, decided in code.

`inspect` is what lets `fix-add` accept a correction after a pull request, so
every verdict it can return is pinned here through the fake `gh`, and so is what
the evidence carries: which checks, and how much of their failed logs.
"""
import json
import os
import sys
import unittest
from unittest import mock

from support import SCRIPTS, PilotTestCase

sys.path.insert(0, str(SCRIPTS))
import pr_checks  # noqa: E402

HEAD = "a" * 40
OTHER = "b" * 40


def run_check(name, status="COMPLETED", conclusion="SUCCESS", job=None, workflow="CI",
              url=None):
    return {"__typename": "CheckRun", "name": name, "workflowName": workflow,
            "status": status, "conclusion": conclusion,
            "detailsUrl": url or (f"https://github.com/o/r/actions/runs/9/job/{job}"
                                  if job else "https://example.com/elsewhere")}


def job_check(job):
    """A normalised failing check, as `classify` hands it to `failed_log`."""
    return pr_checks.classify([run_check("t", conclusion="FAILURE", job=job)])[0][0]


def context(name, state):
    return {"__typename": "StatusContext", "context": name, "state": state,
            "targetUrl": f"https://ci.example.com/{name}"}


def pull_request(checks, state="OPEN", head=HEAD, number=7):
    return {"number": number, "url": f"https://github.com/o/r/pull/{number}",
            "state": state, "headRefOid": head, "headRefName": "issues-1",
            "statusCheckRollup": checks}


class InProcess(PilotTestCase):
    """The module is imported, so `gh` is found on the PATH the test built."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.dict(os.environ, self.env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def serve(self, *pulls, logs=None):
        os.environ["FAKE_GH_PR_VIEW"] = json.dumps({str(p["number"]): p for p in pulls})
        os.environ["FAKE_GH_RUN_LOGS"] = json.dumps(logs or {})


class Classify(unittest.TestCase):
    def names(self, rollup):
        return [[c["name"] for c in bucket] for bucket in pr_checks.classify(rollup)]

    def test_every_failing_conclusion_fails(self):
        for conclusion in sorted(pr_checks.FAILING_CONCLUSIONS):
            with self.subTest(conclusion=conclusion):
                self.assertEqual(self.names([run_check("t", conclusion=conclusion)]),
                                 [["t"], [], []])

    def test_success_skipped_neutral_and_cancelled_are_not_failures(self):
        for conclusion in ("SUCCESS", "SKIPPED", "NEUTRAL", "CANCELLED", "STALE"):
            with self.subTest(conclusion=conclusion):
                self.assertEqual(self.names([run_check("t", conclusion=conclusion)]),
                                 [[], [], ["t"]])

    def test_a_check_that_has_not_completed_is_pending(self):
        for status in ("IN_PROGRESS", "QUEUED", "WAITING", "PENDING"):
            with self.subTest(status=status):
                self.assertEqual(self.names([run_check("t", status=status, conclusion="")]),
                                 [[], ["t"], []])

    def test_a_status_context_uses_its_own_states(self):
        for state in sorted(pr_checks.FAILING_STATES):
            self.assertEqual(self.names([context("c", state)]), [["c"], [], []])
        for state in sorted(pr_checks.PENDING_STATES):
            self.assertEqual(self.names([context("c", state)]), [[], ["c"], []])
        self.assertEqual(self.names([context("c", "SUCCESS")]), [[], [], ["c"]])

    def test_checks_are_normalised(self):
        failing, _, _ = pr_checks.classify([run_check("tests (3.10)", conclusion="FAILURE", job=5)])
        self.assertEqual(failing, [{"name": "tests (3.10)", "workflow": "CI",
                                    "url": "https://github.com/o/r/actions/runs/9/job/5",
                                    "result": "FAILURE"}])
        failing, _, _ = pr_checks.classify([context("ci/x", "ERROR")])
        self.assertEqual(failing, [{"name": "ci/x", "workflow": None,
                                    "url": "https://ci.example.com/ci/x", "result": "ERROR"}])

    def test_a_mixed_rollup_is_split_in_three(self):
        rollup = [run_check("a"), run_check("b", conclusion="TIMED_OUT"),
                  run_check("c", status="IN_PROGRESS", conclusion=""),
                  context("d", "FAILURE"), context("e", "PENDING")]
        self.assertEqual(self.names(rollup), [["b", "d"], ["c", "e"], ["a"]])

    def test_no_rollup_is_nothing_at_all(self):
        self.assertEqual(pr_checks.classify([]), ([], [], []))
        self.assertEqual(pr_checks.classify(None), ([], [], []))


class Inspect(InProcess):
    def verdict(self, pull, local=HEAD, logs=None):
        self.serve(pull, logs=logs)
        return pr_checks.inspect(7, local)

    def test_failing(self):
        out = self.verdict(pull_request([run_check("t", conclusion="FAILURE", job=5),
                                         run_check("ok")]), logs={"5": "boom\n"})
        self.assertEqual(out["verdict"], "failing")
        self.assertEqual((out["number"], out["url"], out["head"]),
                         (7, "https://github.com/o/r/pull/7", HEAD))
        self.assertEqual([c["name"] for c in out["checks"]], ["t"])
        self.assertEqual(out["checks"][0]["log"], "boom")
        self.assertIsNone(out["checks"][0]["log_note"])
        self.assertTrue(out["checked_at"])

    def test_failing_with_others_still_pending_is_failing(self):
        out = self.verdict(pull_request([run_check("t", conclusion="FAILURE"),
                                         run_check("slow", status="IN_PROGRESS", conclusion="")]))
        self.assertEqual(out["verdict"], "failing")
        self.assertEqual(out["pending"], ["slow"])

    def test_merged(self):
        self.assertEqual(self.verdict(pull_request([run_check("t", conclusion="FAILURE")],
                                                   state="MERGED"))["verdict"], "merged")

    def test_closed(self):
        self.assertEqual(self.verdict(pull_request([run_check("t", conclusion="FAILURE")],
                                                   state="CLOSED"))["verdict"], "closed")

    def test_a_different_head_is_a_mismatch_even_when_failing(self):
        out = self.verdict(pull_request([run_check("t", conclusion="FAILURE")]), local=OTHER)
        self.assertEqual(out["verdict"], "head_mismatch")
        self.assertEqual((out["head"], out["local_head"]), (HEAD, OTHER))

    def test_no_local_branch_is_a_mismatch(self):
        self.assertEqual(self.verdict(pull_request([run_check("t")]), local=None)["verdict"],
                         "head_mismatch")

    def test_pending(self):
        out = self.verdict(pull_request([run_check("a"), run_check("slow", status="QUEUED",
                                                                   conclusion="")]))
        self.assertEqual((out["verdict"], out["pending"]), ("pending", ["slow"]))

    def test_not_failing(self):
        self.assertEqual(self.verdict(pull_request([run_check("a"),
                                                    run_check("b", conclusion="SKIPPED")]))["verdict"],
                         "not_failing")

    def test_no_checks(self):
        self.assertEqual(self.verdict(pull_request([]))["verdict"], "no_checks")

    def test_gh_failing_is_its_own_verdict(self):
        self.serve(pull_request([]))
        out = pr_checks.inspect(99, HEAD)         # not served: gh exits 1
        self.assertEqual(out["verdict"], "gh_failed")
        self.assertIn("no pull request found", out["error"])

    def test_gh_missing_is_gh_failed(self):
        os.environ["PATH"] = self.path_without_gh()
        out = pr_checks.inspect(7, HEAD)
        self.assertEqual(out["verdict"], "gh_failed")
        self.assertIn("not installed", out["error"])

    def test_unparsable_output_is_gh_failed(self):
        with mock.patch.object(pr_checks, "run_gh", return_value="not json"):
            self.assertEqual(pr_checks.inspect(7, HEAD)["verdict"], "gh_failed")

    def test_a_timeout_is_gh_failed(self):
        import subprocess
        with mock.patch.object(pr_checks.subprocess, "run",
                               side_effect=subprocess.TimeoutExpired("gh", 1)):
            out = pr_checks.inspect(7, HEAD)
        self.assertEqual(out["verdict"], "gh_failed")
        self.assertIn("timed out", out["error"])

    def test_only_the_first_failing_jobs_get_a_log(self):
        n = pr_checks.LOG_MAX_JOBS + 2
        checks = [run_check(f"t{k}", conclusion="FAILURE", job=k + 1) for k in range(n)]
        out = self.verdict(pull_request(checks),
                           logs={str(k + 1): f"log {k}" for k in range(n)})
        got = [c["log"] for c in out["checks"]]
        self.assertEqual(got[:pr_checks.LOG_MAX_JOBS],
                         [f"log {k}" for k in range(pr_checks.LOG_MAX_JOBS)])
        self.assertEqual(got[pr_checks.LOG_MAX_JOBS:], [None, None])
        self.assertIn("first %d" % pr_checks.LOG_MAX_JOBS, out["checks"][-1]["log_note"])
        self.assertEqual(len(out["checks"]), n)


class FailedLog(InProcess):
    def test_a_long_log_is_cut_to_its_last_lines(self):
        self.serve(logs={"5": "\n".join(f"line {k}" for k in range(400)) + "\n"})
        log, note = pr_checks.failed_log(job_check(5))
        lines = log.splitlines()
        self.assertEqual(len(lines), pr_checks.LOG_TAIL_LINES)
        self.assertEqual(lines[-1], "line 399")
        self.assertEqual(lines[0], f"line {400 - pr_checks.LOG_TAIL_LINES}")
        self.assertIsNone(note)

    def test_a_long_line_is_cut(self):
        self.serve(logs={"5": "x" * 5000})
        log, _ = pr_checks.failed_log(job_check(5))
        self.assertEqual(len(log), pr_checks.LOG_LINE_CHARS)

    def test_a_job_whose_log_is_missing_is_noted(self):
        self.serve(logs={})
        log, note = pr_checks.failed_log(job_check(5))
        self.assertIsNone(log)
        self.assertIn("no log", note)

    def test_an_empty_log_is_noted(self):
        self.serve(logs={"5": "\n\n"})
        log, note = pr_checks.failed_log(job_check(5))
        self.assertIsNone(log)
        self.assertIn("no log", note)

    def test_a_check_that_is_not_an_actions_job_has_no_log_to_fetch(self):
        self.serve(logs={})
        for url in ("https://example.com/build/1", None,
                    "https://github.com/o/r/actions/runs/9"):
            with self.subTest(url=url):
                log, note = pr_checks.failed_log({"name": "t", "url": url})
                self.assertIsNone(log)
                self.assertIn("not a GitHub Actions job", note)

    def test_a_missing_log_does_not_stop_the_verdict(self):
        self.serve(pull_request([run_check("t", conclusion="FAILURE", job=5)]), logs={})
        out = pr_checks.inspect(7, HEAD)
        self.assertEqual(out["verdict"], "failing")
        self.assertIsNone(out["checks"][0]["log"])
        self.assertIn("no log", out["checks"][0]["log_note"])


class Render(unittest.TestCase):
    evidence = {
        "number": 7, "url": "https://github.com/o/r/pull/7", "head": HEAD,
        "checked_at": "2026-11-27T10:00:00+00:00",
        "checks": [
            {"name": "tests (3.10)", "workflow": "CI", "result": "FAILURE",
             "url": "https://github.com/o/r/actions/runs/9/job/5",
             "log": "AssertionError: boom", "log_note": None},
            {"name": "lint", "workflow": None, "result": "ERROR",
             "url": "https://ci.example.com/lint", "log": None,
             "log_note": "no log: the check is not a GitHub Actions job"},
        ],
    }

    def test_the_section_lists_the_checks_then_their_logs(self):
        text = pr_checks.render(self.evidence)
        self.assertEqual(text, "\n".join([
            "## Failing checks on pull request #7",
            f"https://github.com/o/r/pull/7, head {HEAD}, checked 2026-11-27T10:00:00+00:00",
            "",
            "- CI / tests (3.10): FAILURE — https://github.com/o/r/actions/runs/9/job/5",
            "- lint: ERROR — https://ci.example.com/lint",
            "",
            "### CI / tests (3.10)",
            "```text",
            "AssertionError: boom",
            "```",
            "",
            "### lint",
            "no log: the check is not a GitHub Actions job",
            ""]))

    def test_without_logs_drops_only_the_logs(self):
        slim = pr_checks.without_logs(self.evidence)
        self.assertEqual(slim["number"], 7)
        self.assertEqual([sorted(c) for c in slim["checks"]],
                         [["name", "result", "url", "workflow"]] * 2)
        self.assertIn("log", self.evidence["checks"][0])


class Cli(InProcess):
    def run_inspect(self, number="7", head=HEAD):
        return self.run_script("pr_checks.py", "inspect", number, "--head", head, check=False,
                               env={k: os.environ[k] for k in ("FAKE_GH_PR_VIEW", "FAKE_GH_RUN_LOGS")})

    def test_prints_the_verdict_and_exits_0_whatever_it_is(self):
        self.serve(pull_request([run_check("a")]))
        out = self.run_inspect()
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout)["verdict"], "not_failing")

    def test_exits_1_only_when_gh_failed(self):
        self.serve(pull_request([run_check("a")]))
        out = self.run_inspect(number="99")
        self.assertEqual(out.returncode, 1)
        self.assertEqual(json.loads(out.stdout)["verdict"], "gh_failed")


if __name__ == "__main__":
    unittest.main()
