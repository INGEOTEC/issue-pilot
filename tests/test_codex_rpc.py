"""scripts/codex_rpc.py, the one place that talks to `codex app-server`, against the stub.

Nothing here starts a real `codex`: tests/stubs/codex answers the JSON-RPC lines the
real server answered while planning (an `initialize`, an `initialized` notification
that gets no answer, a `model/list`), prints a notification before its first answer,
and can be told to stay silent or to fail.
"""
import json
import subprocess
import sys
import time
import unittest

from support import SCRIPTS, PilotTestCase


class RpcCase(PilotTestCase):
    def setUp(self):
        super().setUp()
        self.install_stub("codex")

    def models(self, env=None, timeout=60):
        started = time.monotonic()
        out = subprocess.run([sys.executable, str(SCRIPTS / "codex_rpc.py"), "models"],
                             cwd=self.repo, capture_output=True, text=True, timeout=timeout,
                             env={**self.env, **(env or {})})
        return out, time.monotonic() - started


class Models(RpcCase):
    def test_an_answer_is_the_result_of_model_list_as_json(self):
        out, _ = self.models()
        self.assertEqual(out.returncode, 0, out.stderr)
        result = json.loads(out.stdout)
        self.assertEqual([m["id"] for m in result["data"]], ["gpt-stub-a", "gpt-stub-b"])
        self.assertTrue(result["data"][0]["isDefault"])
        self.assertIsNone(result["nextCursor"])

    def test_the_notification_before_the_answer_is_skipped(self):
        # The stub prints a notification line before its first answer; the answer is
        # still the one with the awaited id.
        out, _ = self.models()
        self.assertEqual(out.returncode, 0)
        self.assertNotIn("remoteControl", out.stdout)

    def test_the_models_the_test_asks_for_are_the_ones_listed(self):
        out, _ = self.models(env={"FAKE_CODEX_MODELS": json.dumps(["one", "two", "three"])})
        self.assertEqual([m["id"] for m in json.loads(out.stdout)["data"]],
                         ["one", "two", "three"])

    def test_a_silent_server_returns_within_the_timeout_and_prints_nothing(self):
        out, took = self.models(env={"FAKE_CODEX_APP_SERVER": "silent",
                                     "ISSUE_PILOT_CODEX_TIMEOUT": "1"})
        self.assertEqual(out.returncode, 1)
        self.assertEqual(out.stdout, "")
        self.assertLess(took, 8)

    def test_a_failing_server_prints_nothing_and_exits_1(self):
        out, _ = self.models(env={"FAKE_CODEX_APP_SERVER": "fail"})
        self.assertEqual(out.returncode, 1)
        self.assertEqual(out.stdout, "")

    def test_no_codex_at_all_is_not_an_error_of_the_script(self):
        (self.bindir / "codex").unlink()
        out, _ = self.models(env={"PATH": str(self.bindir)})
        self.assertEqual(out.returncode, 1)
        self.assertEqual(out.stdout, "")
        self.assertNotIn("Traceback", out.stderr)

    def test_an_unknown_argument_is_a_usage_error(self):
        out = subprocess.run([sys.executable, str(SCRIPTS / "codex_rpc.py"), "nothing"],
                             capture_output=True, text=True, env=self.env)
        self.assertEqual(out.returncode, 2)
        self.assertIn("usage", out.stderr)


class Call(RpcCase):
    """`call` as a function: it never raises, whatever goes wrong."""

    def call(self, requests, env=None, timeout=5):
        code = ("import json, sys; sys.path.insert(0, %r); import codex_rpc; "
                "print(json.dumps(codex_rpc.call(%r, %r)))" % (str(SCRIPTS), requests, timeout))
        out = subprocess.run([sys.executable, "-c", code], cwd=self.repo, capture_output=True,
                             text=True, env={**self.env, **(env or {})}, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_one_request_gives_one_result(self):
        answers = self.call([["model/list", {}]])
        self.assertEqual(len(answers), 1)
        self.assertEqual(len(answers[0]["data"]), 2)

    def test_two_requests_give_two_results_in_order(self):
        answers = self.call([["model/list", {}], ["model/list", {}]])
        self.assertEqual(len(answers), 2)

    def test_an_error_answer_is_none(self):
        self.assertIsNone(self.call([["nothing/known", {}]]))

    def test_a_silent_server_is_none_within_the_timeout(self):
        started = time.monotonic()
        self.assertIsNone(self.call([["model/list", {}]], env={"FAKE_CODEX_APP_SERVER": "silent"},
                                    timeout=1))
        self.assertLess(time.monotonic() - started, 8)

    def test_the_default_timeout_is_ten_seconds_and_the_variable_overrides_it(self):
        code = ("import sys; sys.path.insert(0, %r); import codex_rpc; print(codex_rpc.codex_timeout())"
                % str(SCRIPTS))
        def timeout(value):
            env = dict(self.env)
            env.pop("ISSUE_PILOT_CODEX_TIMEOUT", None)
            if value is not None:
                env["ISSUE_PILOT_CODEX_TIMEOUT"] = value
            return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                                  env=env).stdout.strip()
        self.assertEqual(timeout(None), "10.0")
        self.assertEqual(timeout("2.5"), "2.5")
        self.assertEqual(timeout("nonsense"), "10.0")
        self.assertEqual(timeout("-3"), "10.0")


if __name__ == "__main__":
    unittest.main()
