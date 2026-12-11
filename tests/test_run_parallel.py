"""The parallel runner, `tests/run_parallel.py`, on tiny temporary test modules.

None of these runs the real suite: each one builds a directory of a few
two-line test modules and points the runner at it with `-s`.
"""
import os
import pathlib
import subprocess
import sys
import tempfile
import textwrap
import unittest

RUNNER = pathlib.Path(__file__).resolve().parent / "run_parallel.py"

PASSING = """
import unittest

class Passing(unittest.TestCase):
    def test_one(self):
        pass

    def test_two(self):
        pass

    @unittest.skip("on purpose")
    def test_skipped(self):
        pass
"""

FAILING = """
import unittest

class Failing(unittest.TestCase):
    def test_breaks(self):
        self.assertEqual(1, 2, "the marker of the failing test")

    def test_fine(self):
        pass
"""

DYING = """
import os
import unittest

class Dying(unittest.TestCase):
    def test_dies(self):
        os._exit(3)
"""

KILLED = """
import os
import signal
import unittest

class Killed(unittest.TestCase):
    def test_killed(self):
        os.kill(os.getpid(), signal.SIGKILL)
"""

BROKEN_IMPORT = """
import a_module_that_does_not_exist
"""


class RunParallel(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tests = pathlib.Path(self.tmp.name)

    def module(self, name, source):
        (self.tests / f"test_{name}.py").write_text(textwrap.dedent(source))

    def run_runner(self, *args, env=None):
        environment = dict(os.environ)
        environment.pop("ISSUE_PILOT_TEST_JOBS", None)
        environment.update(env or {})
        return subprocess.run(
            [sys.executable, str(RUNNER), "-s", str(self.tests), *args],
            capture_output=True, text=True, timeout=120, env=environment, cwd=self.tmp.name)

    def test_passing_tests_exit_zero_and_are_counted(self):
        self.module("passing", PASSING)
        self.module("also", PASSING.replace("Passing", "Also"))
        run = self.run_runner()
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn("Ran 6 tests in ", run.stdout)
        self.assertIn("OK (skipped=2)", run.stdout)

    def test_a_failure_is_printed_with_its_traceback_and_exits_non_zero(self):
        self.module("passing", PASSING)
        self.module("failing", FAILING)
        run = self.run_runner()
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertIn("Ran 5 tests in ", run.stdout)
        self.assertIn("FAILED (failures=1, errors=0", run.stdout)
        self.assertIn("FAILED UNIT: test_failing.Failing", run.stdout)
        self.assertIn("Traceback (most recent call last)", run.stdout)
        self.assertIn("the marker of the failing test", run.stdout)
        self.assertNotIn("FAILED UNIT: test_passing", run.stdout)

    def test_a_unit_whose_process_dies_is_reported_by_name(self):
        self.module("passing", PASSING)
        self.module("dying", DYING)
        run = self.run_runner()
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertIn("FAILED UNIT: test_dying.Dying", run.stdout)
        self.assertIn("died without reporting", run.stdout)
        self.assertIn("units without a result=1", run.stdout)
        self.assertNotIn("FAILED UNIT: test_passing", run.stdout)
        # The tests of the other units still ran.
        self.assertIn("Ran 3 tests in ", run.stdout)

    def test_a_unit_killed_by_a_signal_says_which(self):
        self.module("killed", KILLED)
        run = self.run_runner()
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertIn("FAILED UNIT: test_killed.Killed", run.stdout)
        self.assertIn("killed by SIGKILL", run.stdout)

    def test_a_module_that_does_not_import_fails_the_run(self):
        self.module("passing", PASSING)
        self.module("broken", BROKEN_IMPORT)
        run = self.run_runner()
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertIn("test_broken", run.stdout)
        self.assertIn("a_module_that_does_not_exist", run.stdout)

    def test_no_tests_is_not_a_pass(self):
        run = self.run_runner()
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("No tests found", run.stderr)

    def test_the_same_tests_unittest_discover_runs(self):
        self.module("passing", PASSING)
        self.module("failing", FAILING)
        listing = self.run_runner("--list")
        self.assertEqual(listing.returncode, 0, listing.stderr)
        self.assertIn("2 units, 5 tests", listing.stdout)
        discover = subprocess.run(
            [sys.executable, "-m", "unittest", "discover", "-s", str(self.tests),
             "-t", str(self.tests)], capture_output=True, text=True, timeout=120)
        self.assertIn("Ran 5 tests", discover.stderr)

    def test_a_big_class_is_cut_into_slices_and_all_its_tests_still_run(self):
        methods = "\n".join(f"    def test_{k:03d}(self):\n        pass\n" for k in range(100))
        self.module("big", "import unittest\n\nclass Big(unittest.TestCase):\n" + methods)
        listing = self.run_runner("--list")
        self.assertIn("test_big.Big[1/3]", listing.stdout)
        self.assertIn("3 units, 100 tests", listing.stdout)
        run = self.run_runner("-j", "3")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn("Ran 100 tests in ", run.stdout)

    def test_the_biggest_units_start_first(self):
        self.module("small", PASSING)
        self.module("larger", PASSING.replace("Passing", "Larger") + """
    def test_three(self):
        pass

    def test_four(self):
        pass
""")
        lines = [line for line in self.run_runner("--list").stdout.splitlines() if "test_" in line]
        self.assertEqual([line.split()[-1] for line in lines],
                         ["test_larger.Larger", "test_small.Passing"])

    def test_dash_j_one_runs_the_units_one_at_a_time(self):
        # Every unit appends its start and end to one file; with -j 1 the
        # intervals never overlap, so the file reads start, end, start, end...
        trace = self.tests / "trace.txt"
        for name in ("a", "b", "c"):
            self.module(name, f"""
                import time
                import unittest

                class T{name}(unittest.TestCase):
                    def test_it(self):
                        with open({str(trace)!r}, "a") as f:
                            f.write("start\\n")
                        time.sleep(0.3)
                        with open({str(trace)!r}, "a") as f:
                            f.write("end\\n")
            """)
        run = self.run_runner("-j", "1")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual(trace.read_text().split(), ["start", "end"] * 3)
        self.assertIn("-j 1)", run.stdout)

    def test_the_environment_variable_sets_the_default_number_of_jobs(self):
        self.module("passing", PASSING)
        run = self.run_runner(env={"ISSUE_PILOT_TEST_JOBS": "2"})
        self.assertIn("-j 2)", run.stdout)
        explicit = self.run_runner("-j", "1", env={"ISSUE_PILOT_TEST_JOBS": "2"})
        self.assertIn("-j 1)", explicit.stdout)
        bad = self.run_runner(env={"ISSUE_PILOT_TEST_JOBS": "many"})
        self.assertEqual(bad.returncode, 2)
        self.assertIn("ISSUE_PILOT_TEST_JOBS", bad.stderr)
        self.assertEqual(self.run_runner("-j", "0").returncode, 2)

    def test_units_run_from_the_parent_of_the_start_directory_whatever_the_callers_cwd(self):
        # `unittest discover -s tests -t tests` is run from the repository root,
        # the parent of `tests/`; the runner must not depend on where it started.
        start = self.tests / "tests"
        start.mkdir()
        (start / "test_cwd.py").write_text(textwrap.dedent(f"""
            import os
            import unittest

            class Cwd(unittest.TestCase):
                def test_cwd(self):
                    self.assertEqual(os.path.realpath(os.getcwd()),
                                     os.path.realpath({str(self.tests)!r}))
        """))
        elsewhere = tempfile.TemporaryDirectory()
        self.addCleanup(elsewhere.cleanup)
        run = subprocess.run(
            [sys.executable, str(RUNNER), "-s", str(start)],
            capture_output=True, text=True, timeout=120, cwd=elsewhere.name)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn("Ran 1 tests in ", run.stdout)

    def test_dash_v_shows_each_tests_name(self):
        self.module("passing", PASSING)
        quiet = self.run_runner()
        self.assertNotIn("test_one", quiet.stdout)
        loud = self.run_runner("-v")
        self.assertEqual(loud.returncode, 0, loud.stdout + loud.stderr)
        self.assertIn("test_one (test_passing.Passing", loud.stdout)
        self.assertIn("test_skipped (test_passing.Passing", loud.stdout)

    def test_a_unit_of_a_failing_run_does_not_hide_the_passing_ones(self):
        self.module("passing", PASSING)
        self.module("failing", FAILING)
        run = self.run_runner()
        self.assertEqual(len([line for line in run.stdout.splitlines()
                              if line.lstrip().startswith("[") and " ok " in line]), 1)
        self.assertEqual(len([line for line in run.stdout.splitlines()
                              if line.lstrip().startswith("[") and "FAIL" in line]), 1)


if __name__ == "__main__":
    unittest.main()
