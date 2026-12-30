"""What the usage guard does with a reading.

The guard's whole job is to tell apart a window it can wait out from one it
cannot, so that is what these tests pin down.  `curl` is replaced by a stub that
writes whatever headers the test wants, which is the only way to reach the
interesting branches without waiting five hours for a real window to fill.
"""
import json
import pathlib
import shutil
import subprocess
import time
import unittest

from support import PilotTestCase

GUARD = pathlib.Path(__file__).resolve().parent.parent / "hooks" / "usage-guard.sh"


class UsageGuard(PilotTestCase):
    def setUp(self):
        super().setUp()
        self.install_stub("curl")
        self.env["USAGE_GUARD_INTERVAL"] = "0"   # measure on every call
        self.home.mkdir(parents=True, exist_ok=True)

    def guard(self, *args, headers="", code="200", **env):
        return subprocess.run(
            ["bash", str(GUARD), *args], capture_output=True, text=True,
            env={**self.env, "FAKE_HEADERS": headers, "FAKE_CODE": code, **env})

    @staticmethod
    def headers(**windows):
        """headers(**{'5h': (0.1, 3600)}) -> the raw header block."""
        lines = ["HTTP/1.1 200 OK"]
        for window, (utilization, reset_in) in windows.items():
            import time
            lines.append(f"anthropic-ratelimit-unified-{window}-utilization: {utilization}")
            lines.append(f"anthropic-ratelimit-unified-{window}-reset: {int(time.time()) + reset_in}")
        return "\r\n".join(lines) + "\r\n\r\n"

    @property
    def halt_file(self):
        return self.home / "usage-guard.halt"

    def test_check_reports_every_window_the_api_mentions(self):
        out = self.guard("--check", headers=self.headers(**{
            "5h": (0.1, 3600), "7d": (0.42, 200000), "overage": (0.0, 900000)}))
        windows = {w["window"]: w for w in json.loads(out.stdout)["windows"]}
        self.assertEqual(set(windows), {"5h", "7d", "overage"})
        self.assertEqual(windows["5h"]["percent"], 10)
        self.assertEqual(windows["7d"]["percent"], 42)

    def test_check_never_blocks(self):
        out = self.guard("--check", headers=self.headers(**{"7d": (0.99, 500000)}))
        self.assertEqual(out.returncode, 0)
        self.assertFalse(self.halt_file.exists())

    def test_a_percentage_is_understood_as_well_as_a_fraction(self):
        out = self.guard("--check", headers=self.headers(**{"5h": (37, 3600)}))
        windows = json.loads(out.stdout)["windows"]
        self.assertEqual(windows[0]["percent"], 37)

    def test_a_quiet_window_lets_the_tool_call_through(self):
        out = self.guard(headers=self.headers(**{"5h": (0.1, 3600),
                                                 "7d": (0.2, 200000)}))
        self.assertEqual(out.returncode, 0)
        self.assertFalse(self.halt_file.exists())

    def test_a_nearly_exhausted_weekly_window_halts_instead_of_sleeping(self):
        # Sleeping until a weekly reset is not a pause, it is a hang.
        out = self.guard(headers=self.headers(**{"5h": (0.1, 3600),
                                                 "7d": (0.95, 300000)}))
        self.assertEqual(out.returncode, 2)          # 2 blocks the tool call
        self.assertIn("7d", out.stderr)
        self.assertTrue(self.halt_file.exists())
        self.assertIn("7d", self.halt_file.read_text())

    def test_the_long_window_action_can_be_turned_off(self):
        out = self.guard(headers=self.headers(**{"7d": (0.95, 300000)}),
                         USAGE_GUARD_LONG_ACTION="ignore")
        self.assertEqual(out.returncode, 0)
        self.assertFalse(self.halt_file.exists())

    def test_a_recorded_halt_stops_an_autonomous_session_at_once(self):
        # No probe, no five-minute grace: the very next tool call is refused.
        self.halt_file.write_text("7d window at 95%\n")
        out = self.guard(code="500", ISSUE_PILOT_RUN="1")
        self.assertEqual(out.returncode, 2)
        self.assertIn("halted", out.stderr)
        self.assertIn("--clear", out.stderr)

    def test_a_recorded_halt_leaves_an_interactive_session_alone(self):
        # A person can read the halt in /issue-pilot:status and decide; a hook that
        # locked them out of Claude Code entirely would be worse than no guard.
        self.halt_file.write_text("7d window at 95%\n")
        out = self.guard(headers=self.headers(**{"5h": (0.1, 3600)}))
        self.assertEqual(out.returncode, 0)

    def test_clear_forgets_a_halt(self):
        self.guard(headers=self.headers(**{"7d": (0.95, 300000)}))
        self.assertTrue(self.halt_file.exists())
        out = self.guard("--clear")
        self.assertEqual(out.returncode, 0)
        self.assertFalse(self.halt_file.exists())

    def test_a_short_window_over_threshold_waits_it_out(self):
        # MAX_WAIT is what bounds the sleep, so the test sets it to a second
        # and asserts on the log rather than on the clock.
        out = self.guard(headers=self.headers(**{"5h": (0.9, 1)}),
                         USAGE_GUARD_MAX_WAIT="1")
        self.assertEqual(out.returncode, 0)
        self.assertIn("throttling", (self.home / "usage-guard.log").read_text())

    def test_a_failed_probe_never_breaks_the_session(self):
        for code in ("401", "500", "429"):
            with self.subTest(code=code):
                out = self.guard(headers="HTTP/1.1 %s\r\n\r\n" % code, code=code)
                self.assertEqual(out.returncode, 0)

    def test_without_credentials_it_gets_out_of_the_way(self):
        env = dict(self.env)
        env.pop("CLAUDE_CODE_OAUTH_TOKEN")
        # HOME too, or it would find the developer's own credentials file.
        out = subprocess.run(["bash", str(GUARD)], capture_output=True, text=True,
                             env={**env, "HOME": str(self.home)})
        self.assertEqual(out.returncode, 0)

    # ---- --check reports the verdict of the same code hook mode acts on

    def check(self, headers, **env):
        out = self.guard("--check", headers=headers, **env)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)      # exactly one object, or this raises

    def verdicts(self, report):
        return {w["window"]: w for w in report["windows"]}

    def test_check_calls_a_quiet_short_and_a_quiet_long_window_ok(self):
        windows = self.verdicts(self.check(self.headers(**{
            "5h": (0.1, 3600), "7d": (0.2, 300000)})))
        self.assertEqual((windows["5h"]["scope"], windows["5h"]["verdict"],
                          windows["5h"]["wait_seconds"]), ("short", "ok", 0))
        self.assertEqual((windows["7d"]["scope"], windows["7d"]["verdict"],
                          windows["7d"]["wait_seconds"]), ("long", "ok", 0))

    def test_check_reports_a_wait_without_waiting_or_halting(self):
        out = self.guard("--check", headers=self.headers(**{"5h": (0.9, 3600)}))
        self.assertEqual(out.returncode, 0)
        window = json.loads(out.stdout)["windows"][0]
        self.assertEqual((window["scope"], window["verdict"]), ("short", "wait"))
        self.assertGreater(window["wait_seconds"], 0)
        self.assertFalse(self.halt_file.exists())

    def test_check_reports_a_halt_without_writing_one(self):
        out = self.guard("--check", headers=self.headers(**{"7d": (0.95, 300000)}))
        self.assertEqual(out.returncode, 0)
        window = json.loads(out.stdout)["windows"][0]
        self.assertEqual((window["scope"], window["verdict"]), ("long", "halt"))
        self.assertFalse(self.halt_file.exists())

    def test_the_long_action_shows_in_the_verdict(self):
        for action in ("warn", "ignore", "halt"):
            with self.subTest(action=action):
                report = self.check(self.headers(**{"7d": (0.95, 300000)}),
                                    USAGE_GUARD_LONG_ACTION=action)
                self.assertEqual(report["windows"][0]["verdict"], action)
                self.assertEqual(report["thresholds"]["long_action"], action)

    def test_lowering_the_threshold_flips_ok_to_wait(self):
        headers = self.headers(**{"5h": (0.5, 3600)})
        before = self.check(headers)
        after = self.check(headers, USAGE_GUARD_THRESHOLD="40")
        self.assertEqual(before["windows"][0]["verdict"], "ok")
        self.assertEqual(before["thresholds"]["short"], 70)
        self.assertEqual(after["windows"][0]["verdict"], "wait")
        self.assertEqual(after["thresholds"]["short"], 40)

    def test_the_long_threshold_and_max_wait_are_reported_as_applied(self):
        report = self.check(self.headers(**{"7d": (0.8, 300000)}),
                            USAGE_GUARD_LONG_THRESHOLD="75",
                            USAGE_GUARD_MAX_WAIT="1000")
        self.assertEqual(report["thresholds"], {
            "short": 70, "long": 75, "long_action": "halt", "max_wait": 1000})
        self.assertEqual(report["windows"][0]["verdict"], "halt")

    def test_wait_seconds_is_capped_by_max_wait(self):
        window = self.check(self.headers(**{"5h": (0.9, 3600)}),
                            USAGE_GUARD_MAX_WAIT="5000")["windows"][0]
        self.assertEqual(window["scope"], "short")
        self.assertTrue(3600 < window["wait_seconds"] <= 3660)
        capped = self.check(self.headers(**{"5h": (0.9, 3600)}),
                            USAGE_GUARD_MAX_WAIT="3600")["windows"][0]
        self.assertEqual(capped["wait_seconds"], 3600)

    def test_a_halt_on_record_is_inside_the_json(self):
        self.assertIsNone(self.check(self.headers(**{"5h": (0.1, 3600)}))["halt"])
        self.halt_file.write_text("7d window at 95%\n")
        report = self.check(self.headers(**{"5h": (0.1, 3600)}))
        self.assertEqual(report["halt"], "7d window at 95%")

    def test_check_with_nothing_measured_is_still_one_object(self):
        out = self.guard("--check", headers="HTTP/1.1 429\r\n\r\n", code="429")
        self.assertEqual(out.returncode, 0)
        self.assertEqual(json.loads(out.stdout)["windows"], [])

    def test_check_without_credentials_keeps_its_error_object(self):
        env = dict(self.env)
        env.pop("CLAUDE_CODE_OAUTH_TOKEN")
        out = subprocess.run(["bash", str(GUARD), "--check"], capture_output=True,
                             text=True, env={**env, "HOME": str(self.home)})
        self.assertEqual(out.returncode, 0)
        report = json.loads(out.stdout)
        self.assertIn("error", report)
        self.assertNotIn("windows", report)

    def test_both_modes_classify_a_reading_the_same_way(self):
        headers = self.headers(**{"7d": (0.95, 300000)})
        self.assertEqual(self.check(headers)["windows"][0]["verdict"], "halt")
        out = self.guard(headers=headers)
        self.assertEqual(out.returncode, 2)
        self.assertTrue(self.halt_file.exists())
        # and the other way round: what --check calls ok, hook mode lets through
        self.halt_file.unlink()
        quiet = self.headers(**{"7d": (0.2, 300000)})
        self.assertEqual(self.check(quiet)["windows"][0]["verdict"], "ok")
        self.assertEqual(self.guard(headers=quiet).returncode, 0)
        self.assertFalse(self.halt_file.exists())

    def test_the_usage_command_runs_the_guard_and_measures_nothing_itself(self):
        text = (GUARD.parent.parent / "commands" / "usage.md").read_text()
        self.assertIn("usage-guard.sh\" --check", text)
        self.assertNotIn("curl", text)
        self.assertNotIn("anthropic-ratelimit", text)

    # ---- review fix-1: the Keychain as a credential, /api/oauth/usage as a reading

    @staticmethod
    def iso(seconds_from_now):
        import datetime
        when = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(
            seconds=seconds_from_now)
        return when.isoformat()

    def oauth_body(self, limits=True, session=12, weekly=4, scoped=3,
                   weekly_reset=500000):
        """The /api/oauth/usage answer, trimmed to what the guard reads."""
        body = {
            "five_hour": {"utilization": float(session), "resets_at": self.iso(3600)},
            "seven_day": {"utilization": float(weekly), "resets_at": self.iso(weekly_reset)},
            "seven_day_opus": None,
            "extra_usage": {"is_enabled": True, "utilization": None},
            "spend": {},
        }
        if limits:
            body["limits"] = [
                {"kind": "session", "group": "session", "percent": session,
                 "resets_at": self.iso(3600), "scope": None, "is_active": True},
                {"kind": "weekly_all", "group": "weekly", "percent": weekly,
                 "resets_at": self.iso(weekly_reset), "scope": None, "is_active": False},
                {"kind": "weekly_scoped", "group": "weekly", "percent": scoped,
                 "resets_at": self.iso(weekly_reset),
                 "scope": {"model": {"id": None, "display_name": "Fable"},
                           "surface": None}, "is_active": False},
            ]
        return json.dumps(body)

    def curl_run(self, *args, **env):
        self.curl_log = self.home / "curl.log"
        out = self.guard(*args, FAKE_CURL_LOG=str(self.curl_log), **env)
        self.assertEqual(out.returncode in (0, 2), True, out.stderr)
        return out

    def curl_calls(self):
        """Which endpoints were hit, in order."""
        if not self.curl_log.exists():
            return []
        return ["oauth" if "/api/oauth/usage" in line else "messages"
                for line in self.curl_log.read_text().splitlines()]

    def oauth_check(self, body=None, **env):
        body = self.oauth_body() if body is None else body
        out = self.curl_run("--check", FAKE_OAUTH_CODE="200", FAKE_OAUTH_BODY=body, **env)
        return json.loads(out.stdout)

    def test_oauth_usage_is_read_and_normalised_without_a_model_request(self):
        report = self.oauth_check()
        windows = self.verdicts(report)
        self.assertEqual(set(windows), {"5h", "7d", "7d_fable"})
        self.assertEqual([windows[n]["percent"] for n in ("5h", "7d", "7d_fable")],
                         [12, 4, 3])
        self.assertTrue(abs(windows["5h"]["seconds_until_reset"] - 3600) <= 10)
        self.assertTrue(abs(windows["7d"]["seconds_until_reset"] - 500000) <= 10)
        self.assertEqual(report["source"], "oauth_usage")
        self.assertEqual({w["verdict"] for w in report["windows"]}, {"ok"})
        self.assertEqual(self.curl_calls(), ["oauth"])

    def test_without_limits_the_top_level_windows_are_used(self):
        report = self.oauth_check(self.oauth_body(limits=False))
        windows = self.verdicts(report)
        self.assertEqual(set(windows), {"5h", "7d"})
        self.assertEqual((windows["5h"]["percent"], windows["7d"]["percent"]), (12, 4))
        self.assertEqual(report["source"], "oauth_usage")

    def test_a_token_that_cannot_read_oauth_usage_falls_back_to_the_headers(self):
        for code in ("403", "401"):
            with self.subTest(code=code):
                self.skip_file.unlink(missing_ok=True)   # one refusal per subtest
                out = self.curl_run("--check", FAKE_OAUTH_CODE=code,
                                    FAKE_HEADERS=self.headers(**{"5h": (0.3, 3600)}))
                report = json.loads(out.stdout)
                self.assertEqual(report["source"], "headers")
                self.assertEqual(report["windows"][0]["percent"], 30)
                self.assertEqual(self.curl_calls(), ["oauth", "messages"])
                self.curl_log.unlink()

    # ---- a usage endpoint that refuses the token is left alone, and the headers answer

    @property
    def skip_file(self):
        return self.home / "usage-guard.oauth-skip"

    @property
    def backoff_file(self):
        return self.home / "usage-guard.backoff"

    @staticmethod
    def fingerprint(token):
        import hashlib
        return hashlib.sha256(token.encode()).hexdigest()[:12]

    def refused(self, code="429", retry=120, **env):
        """A --check where the usage endpoint refuses and the headers answer."""
        out = self.curl_run(
            "--check", FAKE_OAUTH_CODE=code,
            FAKE_OAUTH_HEADERS="HTTP/1.1 %s\r\nretry-after: %s\r\n\r\n" % (code, retry),
            FAKE_HEADERS=self.headers(**{"5h": (0.3, 3600)}), **env)
        return json.loads(out.stdout)

    def forget_calls(self):
        (self.home / "curl.log").unlink(missing_ok=True)

    def test_a_rate_limited_usage_endpoint_falls_back_to_the_headers(self):
        import time
        before = int(time.time())
        report = self.refused("429", 120)
        self.assertEqual(report["source"], "headers")
        self.assertEqual(report["windows"][0]["percent"], 30)
        self.assertEqual(self.curl_calls(), ["oauth", "messages"])
        # The endpoint's 429 is the endpoint's, not the headers probe's.
        self.assertFalse(self.backoff_file.exists())
        until, fp = self.skip_file.read_text().split()
        self.assertTrue(before + 120 <= int(until) <= int(time.time()) + 120)
        self.assertEqual(fp, self.fingerprint("test-token"))

    def test_after_a_refusal_the_endpoint_is_not_asked_again(self):
        for code in ("429", "403", "401"):
            with self.subTest(code=code):
                self.skip_file.unlink(missing_ok=True)
                self.refused(code, 3600)
                self.forget_calls()
                for _ in range(2):
                    report = self.refused(code, 3600)
                    self.assertEqual(report["source"], "headers")
                    self.assertEqual(report["windows"][0]["percent"], 30)
                    self.assertEqual(self.curl_calls(), ["messages"] * 1)
                    self.forget_calls()

    def test_a_refusal_of_401_or_403_is_remembered_for_a_day_by_default(self):
        import time
        self.refused("403")
        until = int(self.skip_file.read_text().split()[0])
        self.assertTrue(abs(until - (time.time() + 86400)) <= 10)

    def test_the_retry_variable_sets_how_long_a_403_is_remembered(self):
        import time
        self.refused("403", USAGE_GUARD_OAUTH_RETRY="600")
        until = int(self.skip_file.read_text().split()[0])
        self.assertTrue(abs(until - (time.time() + 600)) <= 10)

    def test_a_429_without_retry_after_is_remembered_for_half_an_hour(self):
        import time
        out = self.curl_run("--check", FAKE_OAUTH_CODE="429", FAKE_OAUTH_HEADERS="HTTP/1.1 429\r\n\r\n",
                            FAKE_HEADERS=self.headers(**{"5h": (0.3, 3600)}))
        self.assertEqual(json.loads(out.stdout)["source"], "headers")
        until = int(self.skip_file.read_text().split()[0])
        self.assertTrue(abs(until - (time.time() + 1800)) <= 10)

    def test_the_record_expires(self):
        for how in ("retry-after 0", "retry variable 0", "past record"):
            with self.subTest(how=how):
                self.skip_file.unlink(missing_ok=True)
                if how == "retry-after 0":
                    self.refused("429", 0)
                elif how == "retry variable 0":
                    self.refused("403", USAGE_GUARD_OAUTH_RETRY="0")
                else:
                    self.skip_file.write_text("%d %s\n" % (
                        int(__import__("time").time()) - 5, self.fingerprint("test-token")))
                self.forget_calls()
                report = self.refused("403", 3600)
                self.assertEqual(self.curl_calls(), ["oauth", "messages"])
                self.assertEqual(report["source"], "headers")
                self.forget_calls()

    def test_a_different_token_ignores_the_record(self):
        import time
        self.skip_file.write_text("%d %s\n" % (int(time.time()) + 3600,
                                                self.fingerprint("another-token")))
        report = self.refused("403")
        self.assertEqual(self.curl_calls(), ["oauth", "messages"])
        self.assertEqual(report["source"], "headers")

    def test_a_malformed_record_counts_as_no_record(self):
        for text in ("", "garbage", "abc def", "99999999999\n", "-5 x"):
            with self.subTest(text=text):
                self.skip_file.write_text(text)
                self.refused("403")
                self.assertEqual(self.curl_calls(), ["oauth", "messages"])
                self.forget_calls()

    def test_a_readable_answer_from_the_usage_endpoint_clears_the_record(self):
        import time
        self.skip_file.write_text("%d %s\n" % (int(time.time()) - 5, self.fingerprint("test-token")))
        report = self.oauth_check()
        self.assertEqual(report["source"], "oauth_usage")
        self.assertFalse(self.skip_file.exists())
        self.assertEqual(self.curl_calls(), ["oauth"])

    def test_hook_mode_acts_on_the_headers_when_the_usage_endpoint_is_rate_limited(self):
        out = self.curl_run(FAKE_OAUTH_CODE="429",
                            FAKE_OAUTH_HEADERS="HTTP/1.1 429\r\nretry-after: 3600\r\n\r\n",
                            FAKE_HEADERS=self.headers(**{"5h": (0.1, 3600), "7d": (0.95, 300000)}))
        self.assertEqual(out.returncode, 2)
        self.assertTrue(self.halt_file.exists())
        self.assertIn("7d", self.halt_file.read_text())
        self.assertEqual(self.curl_calls(), ["oauth", "messages"])
        self.assertFalse(self.backoff_file.exists())

    def test_hook_mode_logs_a_quiet_headers_reading_and_names_the_endpoint(self):
        out = self.curl_run(FAKE_OAUTH_CODE="429",
                            FAKE_OAUTH_HEADERS="HTTP/1.1 429\r\nretry-after: 3600\r\n\r\n",
                            FAKE_HEADERS=self.headers(**{"5h": (0.1, 3600)}))
        self.assertEqual(out.returncode, 0)
        log = (self.home / "usage-guard.log").read_text()
        self.assertIn("usage endpoint rate limited (429)", log)
        self.assertIn("reading via headers", log)

    def test_a_429_from_the_headers_probe_still_parks_hook_mode(self):
        import time
        out = self.curl_run(FAKE_OAUTH_CODE="403", FAKE_CODE="429",
                            FAKE_HEADERS="HTTP/1.1 429\r\nretry-after: 600\r\n\r\n")
        self.assertEqual(out.returncode, 0)
        until = int(self.backoff_file.read_text())
        self.assertTrue(abs(until - (time.time() + 600)) <= 10)
        self.assertIn("headers probe rate limited (429)",
                      (self.home / "usage-guard.log").read_text())
        self.forget_calls()
        # Within the backoff the next call probes nothing at all.
        out = self.curl_run(FAKE_OAUTH_CODE="403", FAKE_CODE="429")
        self.assertEqual(out.returncode, 0)
        self.assertEqual(self.curl_calls(), [])

    def test_a_pinned_oauth_source_ignores_the_record_and_never_falls_back(self):
        import time
        record = "%d %s\n" % (int(time.time()) + 3600, self.fingerprint("test-token"))
        self.skip_file.write_text(record)
        out = self.curl_run("--check", USAGE_GUARD_SOURCE="oauth", FAKE_OAUTH_CODE="200",
                            FAKE_OAUTH_BODY=self.oauth_body())
        self.assertEqual(json.loads(out.stdout)["source"], "oauth_usage")
        self.assertEqual(self.curl_calls(), ["oauth"])
        self.assertEqual(self.skip_file.read_text(), record)      # neither read nor written
        self.forget_calls()
        out = self.curl_run("--check", USAGE_GUARD_SOURCE="oauth", FAKE_OAUTH_CODE="429",
                            FAKE_HEADERS=self.headers(**{"5h": (0.3, 3600)}))
        self.assertEqual(json.loads(out.stdout)["windows"], [])
        self.assertEqual(self.curl_calls(), ["oauth"])
        self.assertEqual(self.skip_file.read_text(), record)

    # Review fix-1 (found after issue 32): pinned to the usage endpoint there is no
    # other reading, so its 429 still parks the guard.
    def test_a_pinned_oauth_source_backs_off_on_a_429(self):
        import time
        env = dict(USAGE_GUARD_SOURCE="oauth", FAKE_OAUTH_CODE="429",
                   FAKE_OAUTH_HEADERS="HTTP/1.1 429\r\nretry-after: 600\r\n\r\n")
        out = self.curl_run(**env)
        self.assertEqual(out.returncode, 0)
        self.assertEqual(self.curl_calls(), ["oauth"])
        until = int(self.backoff_file.read_text())
        self.assertTrue(abs(until - (time.time() + 600)) <= 10)
        self.assertFalse(self.skip_file.exists())
        log = (self.home / "usage-guard.log").read_text()
        self.assertIn("usage endpoint rate limited (429); not probing again for 600s", log)
        self.assertNotIn("not asking it again", log)
        self.forget_calls()
        self.assertEqual(self.curl_run(**env).returncode, 0)
        self.assertEqual(self.curl_calls(), [])

    def test_a_pinned_oauth_source_does_not_claim_to_remember_a_403(self):
        out = self.curl_run(USAGE_GUARD_SOURCE="oauth", FAKE_OAUTH_CODE="403")
        self.assertEqual(out.returncode, 0)
        log = (self.home / "usage-guard.log").read_text()
        self.assertIn("usage endpoint answered HTTP 403; letting the call through", log)
        self.assertNotIn("not asking it again", log)
        self.assertFalse(self.backoff_file.exists())
        self.assertFalse(self.skip_file.exists())

    def test_a_readable_usage_answer_clears_the_backoff(self):
        import time
        self.backoff_file.write_text(str(int(time.time()) + 3600))
        out = self.curl_run("--check", USAGE_GUARD_SOURCE="oauth", FAKE_OAUTH_CODE="200",
                            FAKE_OAUTH_BODY=self.oauth_body())
        self.assertEqual(json.loads(out.stdout)["source"], "oauth_usage")
        self.assertFalse(self.backoff_file.exists())

    def test_a_pinned_oauth_source_does_not_write_a_record(self):
        self.curl_run("--check", USAGE_GUARD_SOURCE="oauth", FAKE_OAUTH_CODE="429")
        self.assertFalse(self.skip_file.exists())

    def test_a_pinned_headers_source_never_asks_the_usage_endpoint(self):
        self.curl_run("--check", USAGE_GUARD_SOURCE="headers", FAKE_OAUTH_CODE="429",
                      FAKE_HEADERS=self.headers(**{"5h": (0.3, 3600)}))
        self.assertEqual(self.curl_calls(), ["messages"])
        self.assertFalse(self.skip_file.exists())

    def test_check_gives_no_reason_with_a_reading(self):
        report = self.refused("429")
        self.assertIsNone(report["reason"])
        self.skip_file.unlink()
        self.assertIsNone(self.oauth_check()["reason"])

    def test_check_says_which_endpoint_refused_when_both_fail(self):
        out = self.curl_run("--check", FAKE_OAUTH_CODE="429",
                            FAKE_OAUTH_HEADERS="HTTP/1.1 429\r\nretry-after: 2457\r\n\r\n",
                            FAKE_CODE="500", FAKE_HEADERS="HTTP/1.1 500\r\n\r\n")
        report = json.loads(out.stdout)
        self.assertEqual(report["windows"], [])
        self.assertIn("usage endpoint rate limited (HTTP 429), retry in 2457s", report["reason"])
        self.assertIn("headers probe answered HTTP 500", report["reason"])
        for key in ("source", "thresholds", "windows", "halt"):
            self.assertIn(key, report)

    def test_the_reason_covers_an_endpoint_left_alone_and_a_pinned_source(self):
        self.refused("403")
        out = self.curl_run("--check", FAKE_CODE="500", FAKE_HEADERS="HTTP/1.1 500\r\n\r\n")
        reason = json.loads(out.stdout)["reason"]
        self.assertIn("usage endpoint left alone", reason)
        self.assertIn("headers probe answered HTTP 500", reason)
        out = self.curl_run("--check", USAGE_GUARD_SOURCE="oauth", FAKE_OAUTH_CODE="403")
        self.assertIn("usage endpoint answered HTTP 403", json.loads(out.stdout)["reason"])

    def test_no_file_the_guard_writes_holds_the_token(self):
        self.refused("403")
        self.curl_run(FAKE_OAUTH_CODE="429", FAKE_CODE="429",
                      FAKE_HEADERS="HTTP/1.1 429\r\nretry-after: 600\r\n\r\n")
        # curl.log is the stub's own record of its arguments, not the guard's.
        files = [f for f in self.home.iterdir() if f.is_file() and f.name != "curl.log"]
        self.assertTrue(files)
        for f in files:
            self.assertNotIn("test-token", f.read_text(), f.name)
            self.assertNotIn("test-tok", f.read_text(), f.name)

    def test_the_source_can_be_pinned_to_the_headers(self):
        out = self.curl_run("--check", USAGE_GUARD_SOURCE="headers",
                            FAKE_OAUTH_CODE="200", FAKE_OAUTH_BODY=self.oauth_body(),
                            FAKE_HEADERS=self.headers(**{"5h": (0.3, 3600)}))
        report = json.loads(out.stdout)
        self.assertEqual(report["source"], "headers")
        self.assertEqual(self.curl_calls(), ["messages"])

    def test_the_source_can_be_pinned_to_oauth_usage(self):
        out = self.curl_run("--check", USAGE_GUARD_SOURCE="oauth", FAKE_OAUTH_CODE="403",
                            FAKE_HEADERS=self.headers(**{"5h": (0.3, 3600)}))
        report = json.loads(out.stdout)
        self.assertEqual(report["windows"], [])
        self.assertIsNone(report["source"])
        self.assertEqual(self.curl_calls(), ["oauth"])

    def test_both_readings_classify_the_same_numbers_the_same_way(self):
        via_oauth = self.oauth_check(self.oauth_body(session=85), USAGE_GUARD_MAX_WAIT="5000")
        via_headers = self.check(self.headers(**{"5h": (0.85, 3600)}),
                                 USAGE_GUARD_MAX_WAIT="5000")
        a, b = self.verdicts(via_oauth)["5h"], self.verdicts(via_headers)["5h"]
        self.assertEqual(a["verdict"], "wait")
        for key in ("percent", "scope", "verdict"):
            self.assertEqual(a[key], b[key])
        self.assertTrue(abs(a["wait_seconds"] - b["wait_seconds"]) <= 10)

    def test_hook_mode_halts_on_a_reading_from_oauth_usage(self):
        out = self.curl_run(FAKE_OAUTH_CODE="200",
                            FAKE_OAUTH_BODY=self.oauth_body(weekly=95))
        self.assertEqual(out.returncode, 2)
        self.assertTrue(self.halt_file.exists())
        self.assertIn("7d", self.halt_file.read_text())
        self.assertEqual(self.curl_calls(), ["oauth"])
        self.assertIn("reading via oauth usage", (self.home / "usage-guard.log").read_text())

    def test_hook_mode_says_which_reading_it_used_for_the_headers(self):
        self.guard(headers=self.headers(**{"5h": (0.1, 3600)}))
        self.assertIn("reading via headers", (self.home / "usage-guard.log").read_text())

    # ---- the macOS Keychain, always through the stubs: never the real one

    def keychain_env(self, uname="Darwin", found="1", token=None):
        self.install_stub("uname")
        self.install_stub("security")
        empty = self.home / "empty-home"
        empty.mkdir(exist_ok=True)
        self.security_log = self.home / "security.log"
        secret = json.dumps({"claudeAiOauth": {"accessToken": "keychain-token"}})
        env = dict(self.env)
        env.pop("CLAUDE_CODE_OAUTH_TOKEN", None)
        if token:
            env["CLAUDE_CODE_OAUTH_TOKEN"] = token
        env.update({"HOME": str(empty), "FAKE_UNAME": uname, "FAKE_SECURITY_FOUND": found,
                    "FAKE_SECURITY_SECRET": secret,
                    "FAKE_SECURITY_LOG": str(self.security_log)})
        self.env = env

    def security_calls(self):
        return (self.security_log.read_text().splitlines()
                if self.security_log.exists() else [])

    def test_the_keychain_supplies_the_token_on_macos(self):
        self.keychain_env()
        out = self.guard("--check", headers=self.headers(**{"5h": (0.3, 3600)}))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout)["windows"][0]["percent"], 30)
        calls = self.security_calls()
        self.assertEqual(len(calls), 1)
        self.assertIn("find-generic-password", calls[0])
        self.assertIn("Claude Code-credentials", calls[0])
        self.assertIn("-w", calls[0].split())

    def test_the_keychain_is_never_consulted_outside_macos(self):
        self.keychain_env(uname="Linux")
        out = self.guard("--check", headers=self.headers(**{"5h": (0.3, 3600)}))
        self.assertIn("error", json.loads(out.stdout))
        self.assertEqual(self.security_calls(), [])

    def test_a_missing_keychain_item_is_the_no_credentials_path(self):
        self.keychain_env(found="0")
        out = self.guard("--check", headers=self.headers(**{"5h": (0.3, 3600)}))
        self.assertEqual(out.returncode, 0)
        self.assertIn("error", json.loads(out.stdout))

    def test_a_keychain_secret_that_is_not_credentials_is_the_no_credentials_path(self):
        self.keychain_env()
        self.env["FAKE_SECURITY_SECRET"] = "not json"
        out = self.guard("--check", headers=self.headers(**{"5h": (0.3, 3600)}))
        self.assertEqual(out.returncode, 0)
        self.assertIn("error", json.loads(out.stdout))

    def test_a_token_variable_wins_without_asking_the_keychain(self):
        self.keychain_env(token="from-the-environment")
        out = self.guard("--check", headers=self.headers(**{"5h": (0.3, 3600)}))
        self.assertEqual(json.loads(out.stdout)["windows"][0]["percent"], 30)
        self.assertEqual(self.security_calls(), [])

    def test_the_usage_command_names_the_source_and_both_readings(self):
        text = (GUARD.parent.parent / "commands" / "usage.md").read_text()
        self.assertIn("source", text)
        self.assertIn("oauth_usage", text)
        self.assertIn("headers", text)


class CopilotGuard(PilotTestCase):
    """The guard under GitHub Copilot CLI: the plan's AI-credit budget as one
    long window, and a refusal that reaches the model with its explanation.

    Under Claude Code none of this is reached (tests/test_claude_contract.py and
    the cases above pin that); these are new cases beside them, never edits.
    """

    TOKEN = "ghp_not-a-real-token-0123456789"

    def setUp(self):
        super().setUp()
        self.install_stub("curl")
        self.curl_log = self.home / "curl.log"
        self.home.mkdir(parents=True, exist_ok=True)
        self.env.update({"USAGE_GUARD_INTERVAL": "0", "FAKE_CURL_LOG": str(self.curl_log),
                         "ISSUE_PILOT_ENGINE": "copilot", "GH_TOKEN": self.TOKEN})
        for name in ("COPILOT_GITHUB_TOKEN", "GITHUB_TOKEN"):
            self.env.pop(name, None)

    @property
    def halt_file(self):
        return self.home / "usage-guard.halt"

    @staticmethod
    def body(remaining=58.0, reset_in=20 * 86400, unlimited=False):
        import datetime
        when = (datetime.datetime.now(datetime.timezone.utc)
                + datetime.timedelta(seconds=reset_in))
        return json.dumps({
            "quota_reset_date_utc": when.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            "quota_snapshots": {
                "chat": {"unlimited": True},
                "completions": {"unlimited": True},
                "premium_interactions": {
                    "percent_remaining": remaining, "entitlement": 1500,
                    "remaining": int(15 * remaining), "unlimited": unlimited,
                    "overage_permitted": False}}})

    def guard(self, *args, body=None, code="200", env=None, guard=GUARD, **extra):
        served = {"FAKE_COPILOT_BODY": body if body is not None else self.body(),
                  "FAKE_COPILOT_CODE": code}
        return subprocess.run(
            ["bash", str(guard), *args], capture_output=True, text=True,
            stdin=subprocess.DEVNULL, env={**self.env, **served, **(env or {}), **extra})

    def check(self, **kwargs):
        out = self.guard("--check", **kwargs)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def curl_calls(self):
        return self.curl_log.read_text().splitlines() if self.curl_log.exists() else []

    def deny(self, out):
        """The JSON a Copilot hook denies a call with, parsed."""
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stderr, "")
        found = json.loads(out.stdout)["hookSpecificOutput"]
        self.assertEqual(found["hookEventName"], "PreToolUse")
        self.assertEqual(found["permissionDecision"], "deny")
        return found["permissionDecisionReason"]

    # ---- the reading

    def test_check_reads_the_plan_budget_as_one_long_window(self):
        report = self.check(body=self.body(58.0))
        self.assertEqual(report["source"], "copilot_plan")
        (window,) = report["windows"]
        self.assertEqual((window["window"], window["percent"], window["scope"],
                          window["verdict"]), ("plan", 42, "long", "ok"))
        self.assertAlmostEqual(window["seconds_until_reset"], 20 * 86400, delta=120)
        self.assertIsNone(report["reason"])

    def test_the_token_is_on_no_command_line(self):
        self.check()
        calls = self.curl_calls()
        self.assertEqual(len(calls), 1)
        self.assertIn("/copilot_internal/user", calls[0])
        self.assertNotIn(self.TOKEN, calls[0])
        self.assertNotIn(self.TOKEN, (self.home / "usage-guard.log").read_text()
                         if (self.home / "usage-guard.log").exists() else "")

    def test_the_tokens_are_taken_in_copilots_order(self):
        # Whichever is first wins; the stub cannot see stdin, so assert on the
        # fact that one request was made with each being the only one set.
        for name in ("COPILOT_GITHUB_TOKEN", "GH_TOKEN", "GITHUB_TOKEN"):
            with self.subTest(name=name):
                for other in ("COPILOT_GITHUB_TOKEN", "GH_TOKEN", "GITHUB_TOKEN"):
                    self.env.pop(other, None)
                self.env[name] = "x"
                self.curl_log.unlink(missing_ok=True)
                self.assertEqual(self.check()["source"], "copilot_plan")
                self.assertEqual(len(self.curl_calls()), 1)

    def test_a_base_url_can_be_given(self):
        self.check(USAGE_GUARD_GITHUB_API="https://ghe.example.invalid/api/v3")
        self.assertIn("https://ghe.example.invalid/api/v3/copilot_internal/user",
                      self.curl_calls()[0])

    def test_without_a_token_gh_is_asked(self):
        self.install_stub("gh")
        del self.env["GH_TOKEN"]
        report = self.check(FAKE_GH_COPILOT_USER=self.body(70.0))
        self.assertEqual(report["windows"][0]["percent"], 30)
        self.assertEqual(report["source"], "copilot_plan")
        self.assertEqual(self.curl_calls(), [])

    def paste_dir(self):
        """`paste` and `tail`, which path_without_gh() leaves out and --check uses."""
        tools = pathlib.Path(self.tmp.name) / "tools-extra"
        tools.mkdir(exist_ok=True)
        for name in ("paste", "tail", "sleep"):
            if not (tools / name).exists():
                (tools / name).symlink_to(shutil.which(name))
        return str(tools)

    def test_no_token_and_no_gh_is_no_reading_with_a_reason(self):
        del self.env["GH_TOKEN"]
        self.env["PATH"] = self.path_without_gh() + ":" + self.paste_dir()
        report = self.check()
        self.assertEqual(report["windows"], [])
        self.assertIsNone(report["source"])
        self.assertIn("gh", report["reason"])
        self.assertEqual(self.guard(ISSUE_PILOT_RUN="1").stdout, "")

    def test_what_cannot_be_read_lets_the_call_through(self):
        cases = {
            "unlimited": dict(body=self.body(unlimited=True)),
            "not 200": dict(code="500"),
            "forbidden": dict(code="403"),
            "not json": dict(body="<html>"),
            "no snapshot": dict(body=json.dumps({"quota_snapshots": {}})),
        }
        for name, served in cases.items():
            with self.subTest(case=name):
                report = self.check(**served)
                self.assertEqual(report["windows"], [])
                self.assertTrue(report["reason"])
                out = self.guard(**served)
                self.assertEqual((out.returncode, out.stdout), (0, ""))
                self.assertFalse(self.halt_file.exists())

    def test_a_429_parks_the_probe_for_its_retry_after(self):
        out = self.guard(code="429", FAKE_COPILOT_HEADERS="HTTP/1.1 429\r\nretry-after: 600\r\n\r\n")
        self.assertEqual(out.returncode, 0)
        until = int((self.home / "usage-guard.backoff").read_text())
        import time
        self.assertAlmostEqual(until, time.time() + 600, delta=30)
        # Parked: the next call makes no request at all.
        before = len(self.curl_calls())
        self.assertEqual(self.guard().returncode, 0)
        self.assertEqual(len(self.curl_calls()), before)

    def test_no_claude_credential_is_looked_for_and_nothing_goes_to_anthropic(self):
        empty = self.home / "empty-home"
        empty.mkdir()
        self.env.pop("CLAUDE_CODE_OAUTH_TOKEN", None)
        self.env["HOME"] = str(empty)
        self.install_stub("security")
        self.assertEqual(self.check()["source"], "copilot_plan")
        self.assertTrue(all("anthropic.com" not in c for c in self.curl_calls()))
        self.assertTrue(all("/copilot_internal/user" in c for c in self.curl_calls()))

    # ---- choosing the reading

    def test_the_engine_setting_beats_the_host(self):
        headers = UsageGuard.headers(**{"5h": (0.1, 3600)})
        out = self.guard("--check", env={"ISSUE_PILOT_ENGINE": "claude", "COPILOT_HOOK_DEPTH": "1",
                                         "COPILOT_CLI": "1"}, FAKE_HEADERS=headers)
        report = json.loads(out.stdout)
        self.assertEqual(report["source"], "headers")
        self.assertTrue(any("v1/messages" in c for c in self.curl_calls()))

    def test_with_no_engine_a_copilot_hook_host_selects_copilot(self):
        del self.env["ISSUE_PILOT_ENGINE"]
        out = self.guard(env={"COPILOT_HOOK_DEPTH": "1", "COPILOT_CLI": "1"})
        self.assertEqual(out.returncode, 0)
        self.assertEqual(len(self.curl_calls()), 1)
        self.assertIn("/copilot_internal/user", self.curl_calls()[0])

    def test_with_no_engine_a_copilot_shell_selects_copilot_in_check_mode(self):
        del self.env["ISSUE_PILOT_ENGINE"]
        report = self.check(env={"COPILOT_CLI": "1"})
        self.assertEqual(report["source"], "copilot_plan")

    def test_a_claude_session_started_from_a_copilot_shell_keeps_the_claude_reading(self):
        del self.env["ISSUE_PILOT_ENGINE"]
        headers = UsageGuard.headers(**{"5h": (0.1, 3600)})
        for args, extra in (((), {"COPILOT_CLI": "1"}),                    # no COPILOT_HOOK_DEPTH
                            (("--check",), {"COPILOT_CLI": "1", "CLAUDECODE": "1"})):
            with self.subTest(args=args):
                self.curl_log.unlink(missing_ok=True)
                out = self.guard(*args, env=extra, FAKE_HEADERS=headers)
                self.assertEqual(out.returncode, 0)
                self.assertTrue(any("v1/messages" in c or "oauth/usage" in c
                                    for c in self.curl_calls()))
                self.assertFalse(any("copilot_internal" in c for c in self.curl_calls()))

    def test_the_source_can_be_pinned_to_copilot(self):
        del self.env["ISSUE_PILOT_ENGINE"]
        self.assertEqual(self.check(USAGE_GUARD_SOURCE="copilot")["source"], "copilot_plan")

    # ---- the verdicts and the refusals

    def test_a_nearly_exhausted_budget_halts_and_the_denial_carries_the_explanation(self):
        out = self.guard(body=self.body(8.0), env={"COPILOT_HOOK_DEPTH": "1"})
        reason = self.deny(out)
        self.assertIn("plan window at 92%", reason)
        self.assertIn("cannot be waited out", reason)
        self.assertIn("do not retry", reason)
        self.assertIn("plan window", self.halt_file.read_text())

    def test_check_reports_that_halt_without_writing_one(self):
        window = self.check(body=self.body(8.0))["windows"][0]
        self.assertEqual((window["percent"], window["scope"], window["verdict"]),
                         (92, "long", "halt"))
        self.assertFalse(self.halt_file.exists())

    def test_the_long_action_applies_to_the_plan_too(self):
        for action in ("warn", "ignore"):
            with self.subTest(action=action):
                out = self.guard(body=self.body(8.0), env={"COPILOT_HOOK_DEPTH": "1"},
                                 USAGE_GUARD_LONG_ACTION=action)
                self.assertEqual((out.returncode, out.stdout), (0, ""))
                self.assertFalse(self.halt_file.exists())

    def test_the_long_threshold_is_the_one_that_applies(self):
        # 30% remaining is 70% used.
        window = self.check(body=self.body(30.0), USAGE_GUARD_LONG_THRESHOLD="80")["windows"][0]
        self.assertEqual(window["verdict"], "ok")
        window = self.check(body=self.body(30.0), USAGE_GUARD_LONG_THRESHOLD="70")["windows"][0]
        self.assertEqual(window["verdict"], "halt")

    def test_a_halt_on_record_denies_at_once_through_the_json_under_a_copilot_hook(self):
        self.halt_file.write_text("plan window at 92%\n")
        out = self.guard(code="500", env={"COPILOT_HOOK_DEPTH": "1", "ISSUE_PILOT_RUN": "1"})
        reason = self.deny(out)
        self.assertIn("this run is halted -- plan window at 92%", reason)
        self.assertIn("--clear", reason)
        self.assertEqual(self.curl_calls(), [])

    def test_the_same_halt_is_exit_2_and_stderr_when_the_hook_is_not_copilots(self):
        self.halt_file.write_text("plan window at 92%\n")
        out = self.guard(code="500", env={"ISSUE_PILOT_RUN": "1"})
        self.assertEqual(out.returncode, 2)
        self.assertEqual(out.stdout, "")
        self.assertIn("issue-pilot usage guard: this run is halted", out.stderr)

    def test_a_new_halt_is_exit_2_when_the_hook_is_not_copilots(self):
        out = self.guard(body=self.body(5.0))
        self.assertEqual(out.returncode, 2)
        self.assertEqual(out.stdout, "")
        self.assertIn("plan window", out.stderr)

    def test_an_interactive_session_is_left_alone_by_a_recorded_halt(self):
        self.halt_file.write_text("plan window at 92%\n")
        out = self.guard(env={"COPILOT_HOOK_DEPTH": "1"})
        self.assertEqual((out.returncode, out.stdout), (0, ""))

    # ---- the Claude guard does not depend on the Copilot files

    def copy_without(self, *names):
        plugin = pathlib.Path(self.tmp.name) / "plugin"
        shutil.copytree(GUARD.parent.parent / "hooks", plugin / "hooks")
        shutil.copytree(GUARD.parent.parent / "scripts", plugin / "scripts",
                        ignore=shutil.ignore_patterns("__pycache__"))
        for name in names:
            (plugin / name).unlink()
        return plugin / "hooks" / "usage-guard.sh"

    def test_without_its_copilot_part_the_claude_guard_works_as_ever(self):
        guard = self.copy_without("hooks/usage-guard-copilot.sh")
        del self.env["ISSUE_PILOT_ENGINE"]
        headers = UsageGuard.headers(**{"7d": (0.95, 300000)})
        out = self.guard(guard=guard, FAKE_HEADERS=headers)
        self.assertEqual(out.returncode, 2)
        self.assertIn("7d", out.stderr)
        # ...and a Copilot run, with nothing to read it with, is let through.
        out = self.guard(guard=guard, env={"ISSUE_PILOT_ENGINE": "copilot"})
        self.assertEqual((out.returncode, out.stdout), (0, ""))
        report = json.loads(self.guard("--check", guard=guard,
                                       env={"ISSUE_PILOT_ENGINE": "copilot"}).stdout)
        self.assertIn("error", report)

    def test_without_pilot_host_the_guard_is_the_claude_guard(self):
        guard = self.copy_without("scripts/pilot_host.py")
        del self.env["ISSUE_PILOT_ENGINE"]
        headers = UsageGuard.headers(**{"7d": (0.95, 300000)})
        out = self.guard(guard=guard, env={"COPILOT_HOOK_DEPTH": "1", "COPILOT_CLI": "1"},
                         FAKE_HEADERS=headers)
        self.assertEqual(out.returncode, 2)       # exit 2 and stderr, not the JSON
        self.assertEqual(out.stdout, "")
        self.assertTrue(any("v1/messages" in c or "oauth/usage" in c for c in self.curl_calls()))


class OpencodeGuard(PilotTestCase):
    """The guard stands aside for a run on opencode: no reading, nothing blocked,
    no request.  New cases beside the Claude and Copilot ones, never edits of them."""

    def setUp(self):
        super().setUp()
        self.install_stub("curl")
        self.curl_log = self.home / "curl.log"
        self.home.mkdir(parents=True, exist_ok=True)
        self.env.update({"USAGE_GUARD_INTERVAL": "0", "FAKE_CURL_LOG": str(self.curl_log),
                         "ISSUE_PILOT_ENGINE": "opencode"})

    def guard(self, *args, **env):
        return subprocess.run(
            ["bash", str(GUARD), *args], capture_output=True, text=True,
            stdin=subprocess.DEVNULL,
            env={**self.env, "FAKE_HEADERS": UsageGuard.headers(**{"5h": (99.0, 3600)}),
                 "FAKE_CODE": "200", **env})

    def test_a_window_at_99_percent_blocks_nothing_in_hook_mode(self):
        out = self.guard()
        self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", ""))
        self.assertFalse(self.curl_log.exists())

    def test_check_mode_says_why_there_is_no_reading_and_asks_for_nothing(self):
        out = self.guard("--check")
        self.assertEqual(out.returncode, 0, out.stderr)
        report = json.loads(out.stdout)
        self.assertIn("opencode", report["error"])
        self.assertNotIn("windows", report)
        self.assertFalse(self.curl_log.exists())

    def test_a_halt_on_record_is_not_enforced_on_an_opencode_session(self):
        (self.home / "usage-guard.halt").write_text("a Claude window\n")
        out = self.guard(ISSUE_PILOT_RUN="1")
        self.assertEqual((out.returncode, out.stderr), (0, ""))

    def test_the_claude_engine_is_still_read(self):
        out = self.guard("--check", ISSUE_PILOT_ENGINE="claude")
        self.assertIn("windows", json.loads(out.stdout))
        self.assertTrue(self.curl_log.exists())


class OpencodeOnClaudeAgent(OpencodeGuard):
    """With the explicit signal (ISSUE_PILOT_OPENCODE_PROVIDER=claude-agent) the guard reads
    the Claude windows for an opencode session, exactly as for a Claude one; without it
    -- every case of OpencodeGuard, inherited and run again -- nothing changes."""

    def signalled(self, *args, **env):
        return self.guard(*args, ISSUE_PILOT_OPENCODE_PROVIDER="claude-agent", **env)

    @staticmethod
    def report(out):
        """The --check JSON without the countdowns, which move with the clock."""
        report = json.loads(out.stdout)
        for window in report["windows"]:
            window.pop("seconds_until_reset")
            window.pop("wait_seconds")
        return report

    def test_check_takes_the_claude_reading_with_the_signal(self):
        out = self.signalled("--check")
        report = json.loads(out.stdout)
        self.assertEqual(report["windows"][0]["window"], "5h")
        self.assertEqual(report["windows"][0]["percent"], 99)
        self.assertEqual(report["source"], "headers")
        self.assertTrue(self.curl_log.exists())

    def test_check_is_the_same_as_for_a_claude_session(self):
        claude = self.guard("--check", ISSUE_PILOT_ENGINE="claude")
        self.assertEqual(self.report(self.signalled("--check")), self.report(claude))

    def test_any_other_provider_still_stands_aside(self):
        for provider in ("ollama", "opencode", "", "Claude-Agent", "claude-agent/sonnet"):
            with self.subTest(provider=provider):
                out = self.guard("--check", ISSUE_PILOT_OPENCODE_PROVIDER=provider)
                self.assertIn("opencode", json.loads(out.stdout)["error"])
                self.assertFalse(self.curl_log.exists())

    def test_a_short_window_over_its_threshold_waits_as_for_claude(self):
        out = self.signalled(USAGE_GUARD_MAX_WAIT="1", USAGE_GUARD_THRESHOLD="70",
                             FAKE_HEADERS=UsageGuard.headers(**{"5h": (0.99, 1)}))
        self.assertEqual(out.returncode, 0)
        self.assertIn("throttling", (self.home / "usage-guard.log").read_text())

    def test_a_long_window_halts_and_the_refusal_is_exit_2_with_the_text(self):
        out = self.signalled(FAKE_HEADERS=UsageGuard.headers(**{"7d": (0.97, 500000)}))
        self.assertEqual(out.returncode, 2)
        self.assertIn("issue-pilot usage guard", out.stderr)
        self.assertEqual(out.stdout, "")                 # not the JSON of Copilot's hook
        self.assertTrue((self.home / "usage-guard.halt").exists())

    def test_a_halt_on_record_stops_a_session_of_a_run_and_not_a_persons(self):
        (self.home / "usage-guard.halt").write_text("the 7d window\n")
        run = self.signalled(ISSUE_PILOT_RUN="1", FAKE_HEADERS=UsageGuard.headers(**{"5h": (0.1, 3600)}))
        self.assertEqual(run.returncode, 2)
        self.assertIn("this run is halted", run.stderr)
        person = self.signalled(FAKE_HEADERS=UsageGuard.headers(**{"5h": (0.1, 3600)}))
        self.assertEqual(person.returncode, 0)

    def test_the_signal_changes_nothing_for_the_other_engines(self):
        quiet = UsageGuard.headers(**{"5h": (0.1, 3600)})
        for engine in ("claude", ""):
            with self.subTest(engine=engine):
                with_signal = self.guard("--check", ISSUE_PILOT_ENGINE=engine,
                                         ISSUE_PILOT_OPENCODE_PROVIDER="claude-agent", FAKE_HEADERS=quiet)
                without = self.guard("--check", ISSUE_PILOT_ENGINE=engine, FAKE_HEADERS=quiet)
                self.assertEqual(self.report(with_signal), self.report(without))
        # And it does not turn Copilot's reading into Claude's.
        out = self.guard("--check", ISSUE_PILOT_ENGINE="copilot", ISSUE_PILOT_OPENCODE_PROVIDER="claude-agent",
                         FAKE_HEADERS=quiet)
        self.assertNotEqual(json.loads(out.stdout).get("source"), "headers")


class ClaudeGuardIgnoresTheOpencodeSignal(PilotTestCase):
    """ISSUE_PILOT_OPENCODE_PROVIDER can be inherited by a Claude Code session (it is an
    environment variable); unless the engine is opencode it must change nothing, in hook
    mode, in --check and in --clear.  Added by the review of the run that gave opencode
    its plugin (review fix-1): the Claude Code behaviour is pinned here against the signal."""

    SIGNAL = {"ISSUE_PILOT_OPENCODE_PROVIDER": "claude-agent"}
    headers = staticmethod(UsageGuard.headers)

    def setUp(self):
        super().setUp()
        self.install_stub("curl")
        self.env["USAGE_GUARD_INTERVAL"] = "0"
        self.home.mkdir(parents=True, exist_ok=True)

    guard = UsageGuard.guard
    halt_file = UsageGuard.halt_file

    def both(self, *args, engine=None, **kwargs):
        """The same call with and without the inherited signal, for the engine given."""
        env = {} if engine is None else {"ISSUE_PILOT_ENGINE": engine}
        plain = self.guard(*args, **env, **kwargs)
        signalled = self.guard(*args, **env, **self.SIGNAL, **kwargs)
        return plain, signalled

    def test_hook_mode_is_the_same_with_the_signal_for_claude_and_for_no_engine(self):
        cases = {"quiet": self.headers(**{"5h": (0.1, 3600)}),
                 "long window": self.headers(**{"7d": (0.95, 300000)}),
                 "short window": self.headers(**{"5h": (0.9, 1)})}
        for engine in (None, "claude"):
            for name, headers in cases.items():
                with self.subTest(engine=engine, case=name):
                    self.halt_file.unlink(missing_ok=True)
                    plain, signalled = self.both(engine=engine, headers=headers, USAGE_GUARD_MAX_WAIT="1")
                    self.assertEqual((plain.returncode, plain.stdout, plain.stderr),
                                     (signalled.returncode, signalled.stdout, signalled.stderr))
        self.halt_file.unlink(missing_ok=True)
        plain = self.guard(headers=cases["long window"])
        self.assertEqual((plain.returncode, plain.stdout), (2, ""))       # the Claude verdict itself

    def test_check_is_the_same_with_the_signal_for_claude_and_for_no_engine(self):
        headers = self.headers(**{"5h": (0.1, 3600), "7d": (0.42, 200000)})
        for engine in (None, "claude"):
            with self.subTest(engine=engine):
                plain, signalled = self.both("--check", engine=engine, headers=headers)
                self.assertEqual(plain.returncode, 0)
                a, b = json.loads(plain.stdout), json.loads(signalled.stdout)
                for report in (a, b):
                    for window in report["windows"]:
                        window.pop("seconds_until_reset", None)
                        window.pop("wait_seconds", None)
                self.assertEqual(a, b)
                self.assertNotIn("error", a)

    def test_a_halt_on_record_and_clear_are_the_same_with_the_signal(self):
        for engine in (None, "claude"):
            with self.subTest(engine=engine):
                self.halt_file.write_text("7d window at 95%\n")
                plain, signalled = self.both(engine=engine, code="500", ISSUE_PILOT_RUN="1")
                self.assertEqual(plain.returncode, 2)
                self.assertEqual((plain.returncode, plain.stderr), (signalled.returncode, signalled.stderr))
                cleared = self.guard("--clear", **self.SIGNAL,
                                     **({} if engine is None else {"ISSUE_PILOT_ENGINE": engine}))
                self.assertEqual(cleared.returncode, 0)
                self.assertFalse(self.halt_file.exists())

    def test_it_still_exits_0_when_it_cannot_measure_with_the_signal_inherited(self):
        for engine in (None, "claude"):
            with self.subTest(engine=engine):
                out = self.guard(code="500", headers="", **self.SIGNAL,
                                 **({} if engine is None else {"ISSUE_PILOT_ENGINE": engine}))
                self.assertEqual((out.returncode, out.stderr), (0, ""))


if __name__ == "__main__":
    unittest.main()


class CodexGuard(PilotTestCase):
    """The Codex reading (issues 97 and 100): the plan's two windows from `codex
    app-server`, through tests/stubs/codex and $FAKE_CODEX_RATE_LIMITS; a halt file
    and a state file of its own; never the Claude reading, never a request to
    Anthropic.  New cases beside the Claude and Copilot ones, never edits of them."""

    def setUp(self):
        super().setUp()
        self.install_stub("codex")
        self.install_stub("curl")
        self.curl_log = self.home / "curl.log"
        self.home.mkdir(parents=True, exist_ok=True)
        self.env.update({"USAGE_GUARD_INTERVAL": "0", "FAKE_CURL_LOG": str(self.curl_log),
                         "ISSUE_PILOT_ENGINE": "codex"})
        self.halt = self.home / "usage-guard-codex.halt"
        self.claude_halt = self.home / "usage-guard.halt"

    @staticmethod
    def limits(five=(10, 3600), seven=(10, 200000), five_minutes=300, seven_minutes=10080,
               swap=False):
        """The `result` of account/rateLimits/read, as a JSON string; a window of None is null."""
        def window(spec, minutes):
            if spec is None:
                return None
            return {"usedPercent": spec[0], "windowDurationMins": minutes,
                    "resetsAt": int(time.time()) + spec[1]}
        primary, secondary = window(five, five_minutes), window(seven, seven_minutes)
        if swap:
            primary, secondary = secondary, primary
        return json.dumps({"ordinaryUsageAllowed": True,
                           "rateLimits": {"limitId": "codex", "primary": primary,
                                          "secondary": secondary, "planType": "plus"}})

    def guard(self, *args, limits=None, **env):
        env = {"FAKE_CODEX_RATE_LIMITS": limits if limits is not None else self.limits(), **env}
        env = {k: v for k, v in env.items() if v is not None}
        return subprocess.run(["bash", str(GUARD), *args], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, env={**self.env, **env})

    def check(self, **kwargs):
        out = self.guard("--check", **kwargs)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_check_prints_the_two_windows_in_the_shape_of_the_other_readings(self):
        report = self.check(limits=self.limits(five=(12.4, 3600), seven=(40.6, 200000)))
        self.assertEqual(report["source"], "codex_rate_limits")
        self.assertIsNone(report["reason"])
        self.assertEqual([(w["window"], w["percent"], w["scope"], w["verdict"])
                          for w in report["windows"]],
                         [("5h", 12, "short", "ok"), ("7d", 41, "long", "ok")])
        for window, seconds in zip(report["windows"], (3600, 200000)):
            self.assertLessEqual(abs(window["seconds_until_reset"] - seconds), 5)
        self.assertEqual(set(report), {"source", "thresholds", "windows", "halt", "reason"})
        self.assertFalse(self.curl_log.exists())

    def test_windows_are_named_by_their_length_not_their_position(self):
        report = self.check(limits=self.limits(five=(10, 3600), seven=(20, 200000), swap=True))
        self.assertEqual([(w["window"], w["percent"]) for w in report["windows"]],
                         [("5h", 10), ("7d", 20)])
        for minutes, name in ((60, "5h"), (1440, "5h"), (1441, "7d"), (43200, "7d")):
            with self.subTest(minutes=minutes):
                report = self.check(limits=self.limits(five=(5, 3600), seven=None,
                                                       five_minutes=minutes))
                self.assertEqual([w["window"] for w in report["windows"]], [name])

    def test_the_five_hour_window_over_the_threshold_is_waited_out(self):
        report = self.check(limits=self.limits(five=(70, 1800)))
        five = report["windows"][0]
        self.assertEqual((five["verdict"], five["scope"]), ("wait", "short"))
        self.assertGreaterEqual(five["wait_seconds"], 1800)
        below = self.check(limits=self.limits(five=(69, 1800)))["windows"][0]
        self.assertEqual(below["verdict"], "ok")

    def test_the_weekly_window_over_the_long_threshold_halts(self):
        report = self.check(limits=self.limits(seven=(90, 300000)))
        self.assertEqual(report["windows"][1]["verdict"], "halt")
        self.assertEqual(self.check(limits=self.limits(seven=(89, 300000)))["windows"][1]["verdict"],
                         "ok")

    def test_the_thresholds_are_the_guards_own(self):
        report = self.check(limits=self.limits(five=(50, 600), seven=(50, 300000)),
                            USAGE_GUARD_THRESHOLD="40", USAGE_GUARD_LONG_THRESHOLD="45")
        self.assertEqual([w["verdict"] for w in report["windows"]], ["wait", "halt"])

    def test_a_null_window_is_left_out(self):
        report = self.check(limits=self.limits(five=(10, 3600), seven=None))
        self.assertEqual([w["window"] for w in report["windows"]], ["5h"])
        report = self.check(limits=self.limits(five=None, seven=(10, 200000)))
        self.assertEqual([w["window"] for w in report["windows"]], ["7d"])

    def test_a_window_without_a_number_is_left_out(self):
        body = {"rateLimits": {"primary": {"usedPercent": "high", "windowDurationMins": 300,
                                           "resetsAt": int(time.time()) + 100},
                               "secondary": {"usedPercent": 5, "windowDurationMins": 10080}}}
        out = self.check(limits=json.dumps(body))
        self.assertEqual(out["windows"], [])
        self.assertIsNone(out["source"])
        self.assertIn("no rate-limit window", out["reason"])

    def test_no_reading_for_each_reason_says_so_and_lets_the_call_through(self):
        no_window = json.dumps({"rateLimits": {"primary": None, "secondary": None}})
        for name, kwargs, reason in (
                ("no windows", {"limits": no_window}, "no rate-limit window"),
                ("no answer", {"FAKE_CODEX_APP_SERVER": "fail"}, "did not answer"),
                ("silent server", {"FAKE_CODEX_APP_SERVER": "silent", "ISSUE_PILOT_CODEX_TIMEOUT": "1"},
                 "did not answer"),
                ("an error answer", {"limits": ""}, "did not answer")):
            with self.subTest(case=name):
                if name == "an error answer":
                    kwargs = {"limits": "", "FAKE_CODEX_RATE_LIMITS": None}
                report = self.check(**kwargs)
                self.assertEqual(report["windows"], [])
                self.assertIn(reason, report["reason"])
                hook = self.guard(**kwargs)
                self.assertEqual((hook.returncode, hook.stdout, hook.stderr), (0, "", ""))

    def test_without_codex_there_is_no_reading_and_the_call_goes_through(self):
        (self.bindir / "codex").unlink()
        tools = pathlib.Path(self.tmp.name) / "tools-extra"
        tools.mkdir(exist_ok=True)
        for name in ("paste", "tail", "sleep"):       # path_without_gh() leaves them out
            if not (tools / name).exists():
                (tools / name).symlink_to(shutil.which(name))
        self.env["PATH"] = self.path_without_gh() + ":" + str(tools)
        report = self.check()
        self.assertEqual(report["windows"], [])
        self.assertIn("not installed", report["reason"])
        hook = self.guard()
        self.assertEqual((hook.returncode, hook.stdout, hook.stderr), (0, "", ""))

    def test_hook_mode_logs_the_source_and_never_calls_anthropic(self):
        out = self.guard()
        self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", ""))
        self.assertIn("reading via codex rate limits", (self.home / "usage-guard.log").read_text())
        self.assertFalse(self.curl_log.exists())

    def test_a_weekly_window_over_the_threshold_halts_a_session_in_the_claude_form(self):
        out = self.guard(limits=self.limits(seven=(95, 300000)))
        self.assertEqual(out.returncode, 2)
        self.assertIn("7d window at 95%", out.stderr)
        self.assertIn("7d window at 95%", self.halt.read_text())
        self.assertFalse(self.claude_halt.exists())

    def test_a_short_window_over_the_threshold_sleeps_up_to_the_cap(self):
        started = time.monotonic()
        out = self.guard(limits=self.limits(five=(80, 1)), USAGE_GUARD_MAX_WAIT="1")
        self.assertEqual(out.returncode, 0)
        self.assertLess(time.monotonic() - started, 30)
        self.assertIn("throttling: 5h window at 80%", (self.home / "usage-guard.log").read_text())

    def test_a_codex_halt_stops_a_codex_session_but_a_claude_halt_does_not(self):
        self.claude_halt.write_text("a Claude window\n")
        self.assertEqual(self.guard(ISSUE_PILOT_RUN="1").returncode, 0)
        self.halt.write_text("codex 7d window at 95% (threshold 90%)\n")
        out = self.guard(ISSUE_PILOT_RUN="1")
        self.assertEqual(out.returncode, 2)
        self.assertIn("codex 7d window at 95%", out.stderr)

    def test_a_codex_halt_is_shown_by_check_and_does_not_stop_an_interactive_session(self):
        self.halt.write_text("codex 7d window at 95% (threshold 90%)\n")
        self.assertIn("codex 7d window", self.check()["halt"])
        self.assertEqual(self.guard().returncode, 0)

    def test_a_codex_halt_never_stops_a_claude_session(self):
        self.halt.write_text("codex 7d window at 95%\n")
        out = self.guard(ISSUE_PILOT_ENGINE="claude", ISSUE_PILOT_RUN="1",
                         FAKE_HEADERS=UsageGuard.headers(**{"5h": (0.1, 3600)}), FAKE_CODE="200")
        self.assertEqual((out.returncode, out.stderr), (0, ""))
        self.assertIsNone(self.check(ISSUE_PILOT_ENGINE="claude",
                                     FAKE_HEADERS=UsageGuard.headers(**{"5h": (0.1, 3600)}),
                                     FAKE_CODE="200")["halt"])

    def test_clear_removes_both_halt_files(self):
        self.halt.write_text("codex\n")
        self.claude_halt.write_text("claude\n")
        out = self.guard("--clear")
        self.assertEqual(out.returncode, 0)
        self.assertFalse(self.halt.exists())
        self.assertFalse(self.claude_halt.exists())

    def test_the_interval_gate_of_codex_is_not_the_claude_one(self):
        # A fresh Claude check must not hide a due Codex check, and the reverse.
        self.env["USAGE_GUARD_INTERVAL"] = "3600"
        (self.home / "usage-guard.state").write_text(str(int(time.time())))
        out = self.guard(limits=self.limits(seven=(95, 300000)))
        self.assertEqual(out.returncode, 2)                      # the Codex check was due
        out = self.guard(limits=self.limits(seven=(95, 300000)))
        self.assertEqual(out.returncode, 0)                      # now it is inside its interval
        self.assertTrue((self.home / "usage-guard-codex.state").exists())

    def test_the_source_can_be_pinned_to_codex(self):
        report = self.check(ISSUE_PILOT_ENGINE=None, USAGE_GUARD_SOURCE="codex")
        self.assertEqual(report["source"], "codex_rate_limits")
        self.assertFalse(self.curl_log.exists())

    def test_the_claude_engine_still_takes_the_claude_path_with_codex_installed(self):
        out = self.guard("--check", ISSUE_PILOT_ENGINE="claude", FAKE_CODE="200",
                         FAKE_HEADERS=UsageGuard.headers(**{"5h": (0.2, 3600)}),
                         CLAUDE_CODE_OAUTH_TOKEN="tok")
        report = json.loads(out.stdout)
        self.assertNotEqual(report.get("source"), "codex_rate_limits")
        self.assertTrue(self.curl_log.exists())

    def test_the_claude_engine_never_reads_codex_even_with_a_codex_halt_and_reading(self):
        out = self.guard("--check", ISSUE_PILOT_ENGINE="claude", FAKE_CODE="200",
                         FAKE_HEADERS=UsageGuard.headers(**{"5h": (0.2, 3600)}),
                         limits=self.limits(seven=(99, 300000)))
        self.assertEqual(json.loads(out.stdout)["windows"][0]["window"], "5h")
        self.assertEqual(len(json.loads(out.stdout)["windows"]), 1)

    def test_codex_is_asked_for_nothing_but_the_rate_limits(self):
        self.guard("--check")
        self.assertEqual(self.codex_calls(), [["app-server"]])

    # -- the guard as codex/hooks.json launches it, and `--check` from a Codex shell (issue 101)

    def hook_command(self):
        """The PreToolUse command of codex/hooks.json, with ${PLUGIN_ROOT} as Codex gives it."""
        root = GUARD.parent.parent
        hooks = json.loads((root / "codex" / "hooks.json").read_text())["hooks"]
        command = hooks["PreToolUse"][0]["hooks"][0]["command"]
        return command.replace("${PLUGIN_ROOT}", str(root))

    def bare(self, *args, limits=None, **env):
        """The guard with no engine and no source in the environment, as a shell that
        Codex did not give an issue-pilot variable would have it."""
        env = {"FAKE_CODEX_RATE_LIMITS": limits if limits is not None else self.limits(), **env}
        base = {k: v for k, v in self.env.items()
                if k not in ("ISSUE_PILOT_ENGINE", "USAGE_GUARD_SOURCE")}
        return subprocess.run(["bash", str(GUARD), *args], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, env={**base, **env})

    def codex_hook(self, limits=None, **env):
        """Run that command as Codex would: no engine, no source and no CODEX_* marker in
        the environment (Codex sets none for a hook), only the command line saying so."""
        env = {"FAKE_CODEX_RATE_LIMITS": limits if limits is not None else self.limits(), **env}
        base = {k: v for k, v in self.env.items()
                if k not in ("ISSUE_PILOT_ENGINE", "USAGE_GUARD_SOURCE")}
        return subprocess.run(["bash", "-c", self.hook_command()], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, env={**base, **env})

    def test_the_hook_of_the_codex_plugin_reads_codex_never_claude(self):
        out = self.codex_hook()
        self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", ""))
        self.assertIn("reading via codex rate limits", (self.home / "usage-guard.log").read_text())
        self.assertFalse(self.curl_log.exists())
        self.assertEqual(self.codex_calls(), [["app-server"]])
        self.assertTrue((self.home / "usage-guard-codex.state").exists())
        self.assertFalse((self.home / "usage-guard.state").exists())

    def test_the_hook_of_the_codex_plugin_waits_a_short_window_out(self):
        started = time.monotonic()
        out = self.codex_hook(limits=self.limits(five=(80, 1)), USAGE_GUARD_MAX_WAIT="1")
        self.assertEqual(out.returncode, 0)
        self.assertLess(time.monotonic() - started, 30)
        self.assertIn("throttling: 5h window at 80%", (self.home / "usage-guard.log").read_text())
        self.assertFalse(self.curl_log.exists())

    def test_the_hook_of_the_codex_plugin_halts_into_the_codex_halt_file(self):
        out = self.codex_hook(limits=self.limits(seven=(95, 300000)))
        self.assertEqual(out.returncode, 2)
        self.assertIn("7d window at 95%", out.stderr)
        self.assertIn("7d window at 95%", self.halt.read_text())
        self.assertFalse(self.claude_halt.exists())

    def test_the_hook_of_the_codex_plugin_lets_the_call_through_with_no_reading(self):
        for name, kwargs in (("no answer", {"FAKE_CODEX_APP_SERVER": "fail"}),
                             ("no window", {"limits": json.dumps({"rateLimits": {"primary": None,
                                                                                  "secondary": None}})})):
            with self.subTest(case=name):
                out = self.codex_hook(**kwargs)
                self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", ""))
                self.assertFalse(self.halt.exists())
        self.assertFalse(self.curl_log.exists())

    def test_check_from_a_codex_shell_with_no_engine_shows_codexs_windows(self):
        # CODEX_THREAD_ID is what a Codex shell has (codex-cli 0.180.0, 2026-12-30).
        out = self.bare("--check", CODEX_THREAD_ID="thread-1")
        self.assertEqual(out.returncode, 0, out.stderr)
        report = json.loads(out.stdout)
        self.assertEqual(report["source"], "codex_rate_limits")
        self.assertEqual([w["window"] for w in report["windows"]], ["5h", "7d"])
        self.assertFalse(self.curl_log.exists())
        # and without the marker, no engine means Claude's reading, as it always did
        self.bare("--check", FAKE_CODE="200", CLAUDE_CODE_OAUTH_TOKEN="tok",
                  FAKE_HEADERS=UsageGuard.headers(**{"5h": (0.2, 3600)}))
        self.assertTrue(self.curl_log.exists())

    def test_check_from_a_codex_shell_with_the_claude_engine_shows_claudes_windows(self):
        out = self.guard("--check", ISSUE_PILOT_ENGINE="claude", CODEX_THREAD_ID="thread-1",
                         FAKE_CODE="200", FAKE_HEADERS=UsageGuard.headers(**{"5h": (0.2, 3600)}),
                         CLAUDE_CODE_OAUTH_TOKEN="tok")
        report = json.loads(out.stdout)
        self.assertNotEqual(report.get("source"), "codex_rate_limits")
        self.assertEqual([w["window"] for w in report["windows"]], ["5h"])
        self.assertTrue(self.curl_log.exists())

    def test_check_with_another_marker_too_or_a_pinned_source_is_not_decided_by_the_shell(self):
        # An ambiguous shell is no answer; and a source pinned to Claude's reading stays.
        for env in ({"CODEX_THREAD_ID": "t", "CLAUDECODE": "1"},
                    {"CODEX_THREAD_ID": "t", "USAGE_GUARD_SOURCE": "headers"}):
            with self.subTest(env=env):
                self.curl_log.unlink(missing_ok=True)
                out = self.bare("--check", FAKE_CODE="200",
                                FAKE_HEADERS=UsageGuard.headers(**{"5h": (0.2, 3600)}),
                                CLAUDE_CODE_OAUTH_TOKEN="tok", **env)
                self.assertNotEqual(json.loads(out.stdout).get("source"), "codex_rate_limits")
                self.assertTrue(self.curl_log.exists())

    def test_hook_mode_is_not_decided_by_the_shell_marker(self):
        # pilot_host.py hook never answers codex, and neither does this: only the
        # command line of codex/hooks.json selects the Codex reading in hook mode.
        out = self.bare(CODEX_THREAD_ID="thread-1", FAKE_CODE="200",
                        FAKE_HEADERS=UsageGuard.headers(**{"5h": (0.2, 3600)}),
                        CLAUDE_CODE_OAUTH_TOKEN="tok")
        self.assertEqual(out.returncode, 0)
        self.assertTrue(self.curl_log.exists())
        self.assertFalse((self.home / "usage-guard-codex.state").exists())
