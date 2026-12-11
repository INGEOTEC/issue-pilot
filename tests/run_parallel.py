#!/usr/bin/env python3
"""Run the test suite in parallel, with nothing but the standard library.

`python3 -m unittest discover -s tests -t tests` runs every test one after the
other and takes the better part of an hour, because most of the tests start the
real driver with fake `claude`/`gh` stubs, and each of those spawns dozens of git
and python processes.  The work is mostly waiting on those processes, so it
spreads well over the cores.

This runner discovers exactly the tests `unittest discover` finds, groups them
into units (a test class; a class with many tests is cut into slices), and runs
each unit as its own `python -m unittest` process, `os.cpu_count()` at a time.
It keeps no state between runs: the order the units start in -- longest first,
so the last ones to finish are short -- comes from the number of tests in the
unit, weighted by a fixed per-module cost (`MODULE_COST`).

Why separate processes: a unit that dies (`os._exit`, a signal, the OOM killer)
takes nothing but itself down, and is reported by name instead of hiding in a
half-printed result.

    python3 tests/run_parallel.py            # all the tests, one unit per core
    python3 tests/run_parallel.py -j 1       # the units one at a time
    python3 tests/run_parallel.py -v         # every test's name, per unit
    python3 tests/run_parallel.py --list     # the units, in the order they start

`ISSUE_PILOT_TEST_JOBS` sets the default for `-j`.  `python3 -m unittest
discover -s tests -t tests` still works and stays the reference command: use it
for one file, one test (`-k`) or a debugger.
"""
import argparse
import concurrent.futures
import os
import pathlib
import re
import signal
import subprocess
import sys
import threading
import time
import unittest

HERE = pathlib.Path(__file__).resolve().parent

# Seconds per test, relative, measured per file (each alone, all at once).  Only
# the ordering depends on it; a module missing here costs 1.
MODULE_COST = {
    "test_run_land": 13.0,
    "test_copilot_engine": 11.0,
    "test_issues_run": 8.0,
    "test_claude_contract": 5.5,
    "test_pr_checks": 3.5,
    "test_config_land": 3.5,
    "test_usage_guard": 3.0,
    "test_issues_state": 2.5,
    "test_issues_tracker": 2.5,
    "test_pilot_config": 1.2,
}

# A class with more tests than this is cut into slices of at most this size, so
# no single unit dominates the wall time.  Each slice pays the class's setUpClass.
MAX_UNIT_TESTS = 40

# What `unittest.main` is given when a unit is started: the start directory goes
# first on sys.path (what `discover -t` does) without touching the environment.
UNIT_CODE = (
    "import sys, unittest; sys.path.insert(0, sys.argv[1]); "
    "unittest.main(module=None, argv=['python -m unittest'] + sys.argv[2:])"
)

RAN = re.compile(r"^Ran (\d+) tests? in ", re.M)
RESULT = re.compile(r"^(OK|FAILED)(?: \(([^)]*)\))?\s*$", re.M)


class Unit:
    """A set of test ids that run in one process."""

    def __init__(self, name, ids, cost):
        self.name = name
        self.ids = ids
        self.cost = cost
        self.expected = len(ids)
        self.reason = None      # why it counts as failed, when it did not report
        self.returncode = None
        self.output = ""
        self.ran = 0
        self.counts = {}        # failures, errors, skipped, ...
        self.seconds = 0.0

    @property
    def passed(self):
        return (self.reason is None and self.returncode == 0
                and not self.counts.get("failures") and not self.counts.get("errors")
                and not self.counts.get("unexpected successes"))


def _walk(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _walk(item)
        else:
            yield item


def discover(start_dir):
    """The ids `unittest discover -s <start_dir> -t <start_dir>` finds, in order."""
    sys.path.insert(0, str(start_dir))
    suite = unittest.TestLoader().discover(str(start_dir), top_level_dir=str(start_dir))
    ids = []
    for test in _walk(suite):
        ids.append(test.id())
    return ids


def build_units(ids):
    """Group the test ids by class, and cut the big classes into slices."""
    groups = {}
    for test_id in ids:
        module, _, rest = test_id.partition(".")
        if module == "unittest":
            # unittest.loader._FailedTest.<module>: the module does not import.
            # Running the module by name reproduces the ImportError in the unit.
            name = rest.split(".")[-1]
            groups.setdefault(name, (name, []))[1].append(name)
            continue
        cls = rest.rsplit(".", 1)[0]
        groups.setdefault(f"{module}.{cls}", (module, []))[1].append(test_id)
    units = []
    for name, (module, members) in groups.items():
        cost = MODULE_COST.get(module, 1.0)
        if len(members) <= MAX_UNIT_TESTS:
            units.append(Unit(name, members, len(members) * cost))
            continue
        slices = -(-len(members) // MAX_UNIT_TESTS)
        size = -(-len(members) // slices)
        for k in range(slices):
            part = members[k * size:(k + 1) * size]
            units.append(Unit(f"{name}[{k + 1}/{slices}]", part, len(part) * cost))
    # Longest first; the name keeps the order deterministic.
    units.sort(key=lambda u: (-u.cost, u.name))
    return units


class Runner:
    def __init__(self, start_dir, jobs, verbosity):
        self.start_dir = start_dir
        # Where `unittest discover -s tests -t tests` is run from: the parent of
        # the start directory (the repository root), whatever directory this
        # runner was started in.
        self.cwd = start_dir.parent
        self.jobs = jobs
        self.verbosity = verbosity
        self.lock = threading.Lock()
        self.processes = set()
        self.interrupted = False

    def run_unit(self, unit):
        if self.interrupted:
            return unit
        cmd = [sys.executable, "-c", UNIT_CODE, str(self.start_dir)]
        if self.verbosity > 1:
            cmd.append("-v")
        cmd += unit.ids
        started = time.monotonic()
        try:
            # Its own session, so that stopping a unit stops the driver
            # processes the unit started too.
            proc = subprocess.Popen(cmd, cwd=self.cwd, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    start_new_session=True)
        except OSError as err:
            unit.reason = f"could not start: {err}"
            return unit
        with self.lock:
            self.processes.add(proc)
        try:
            out, _ = proc.communicate()
        finally:
            with self.lock:
                self.processes.discard(proc)
        unit.seconds = time.monotonic() - started
        unit.returncode = proc.returncode
        unit.output = out.decode("utf-8", "replace")
        self.parse(unit)
        return unit

    @staticmethod
    def parse(unit):
        ran = RAN.findall(unit.output)
        result = RESULT.findall(unit.output)
        if not ran or not result:
            if unit.returncode is not None and unit.returncode < 0:
                try:
                    how = f"killed by {signal.Signals(-unit.returncode).name}"
                except ValueError:
                    how = f"killed by signal {-unit.returncode}"
            else:
                how = f"exited with status {unit.returncode}"
            unit.reason = f"the process died without reporting ({how})"
            return
        unit.ran = int(ran[-1])
        for item in result[-1][1].split(","):
            key, _, value = item.strip().partition("=")
            if value.isdigit():
                unit.counts[key] = int(value)
        if unit.ran != unit.expected:
            unit.reason = f"ran {unit.ran} of the {unit.expected} tests it was given"

    def stop_all(self):
        self.interrupted = True
        with self.lock:
            procs = list(self.processes)
        for proc in procs:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except OSError:
                pass
        deadline = time.monotonic() + 5
        for proc in procs:
            try:
                proc.wait(timeout=max(0.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except OSError:
                    pass


def report_unit(unit, done, total):
    status = "ok  " if unit.passed else "FAIL"
    extra = ""
    skipped = unit.counts.get("skipped")
    if skipped:
        extra = f", {skipped} skipped"
    print(f"[{done:>{len(str(total))}}/{total}] {status} {unit.name}  "
          f"({unit.ran} tests{extra}, {unit.seconds:.1f}s)", flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="run_parallel.py", description="Run the test suite in parallel.")
    parser.add_argument("-j", "--jobs", type=int, default=None, metavar="N",
                        help="units at a time (default: $ISSUE_PILOT_TEST_JOBS, or the "
                             "number of cores)")
    parser.add_argument("-v", "--verbose", action="count", default=0,
                        help="show every test's name (unittest -v), after its unit finishes")
    parser.add_argument("-s", "--start-directory", default=str(HERE), metavar="DIR",
                        help="where the test modules are (default: the directory of this "
                             "script); it is also the top-level directory, as in "
                             "`unittest discover -s DIR -t DIR`")
    parser.add_argument("--list", action="store_true",
                        help="print the units in the order they start, and exit")
    args = parser.parse_args(argv)

    jobs = args.jobs
    if jobs is None:
        env = os.environ.get("ISSUE_PILOT_TEST_JOBS", "").strip()
        if env:
            try:
                jobs = int(env)
            except ValueError:
                parser.error(f"ISSUE_PILOT_TEST_JOBS must be an integer, not {env!r}")
        else:
            jobs = os.cpu_count() or 1
    if jobs < 1:
        parser.error("the number of jobs must be at least 1")

    start_dir = pathlib.Path(args.start_directory).resolve()
    if not start_dir.is_dir():
        parser.error(f"not a directory: {args.start_directory}")

    # Discover from where the units will run, so importing a test module cannot
    # depend on the directory the runner was started in either.
    os.chdir(start_dir.parent)
    units = build_units(discover(start_dir))
    total_expected = sum(u.expected for u in units)
    if args.list:
        for unit in units:
            print(f"{unit.cost:8.1f}  {unit.expected:4d}  {unit.name}")
        print(f"{len(units)} units, {total_expected} tests")
        return 0
    if not units:
        print(f"No tests found in {start_dir}", file=sys.stderr)
        return 1

    runner = Runner(start_dir, jobs, args.verbose + 1)
    started = time.monotonic()
    finished = []
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=jobs)
    futures = [pool.submit(runner.run_unit, unit) for unit in units]
    try:
        for future in concurrent.futures.as_completed(futures):
            unit = future.result()
            finished.append(unit)
            report_unit(unit, len(finished), len(units))
            if args.verbose and unit.output:
                print(unit.output.rstrip("\n"), flush=True)
    except KeyboardInterrupt:
        print("\ninterrupted: stopping the running units", file=sys.stderr)
        runner.stop_all()
        pool.shutdown(wait=True, cancel_futures=True)
        return 130
    pool.shutdown()
    wall = time.monotonic() - started

    failed = [u for u in finished if not u.passed]
    for unit in failed:
        print("=" * 70)
        print(f"FAILED UNIT: {unit.name}")
        if unit.reason:
            print(f"  {unit.reason}")
        print("-" * 70)
        print(unit.output.rstrip("\n"))
    if failed:
        print("=" * 70)
        print("Failed units:")
        for unit in failed:
            print(f"  {unit.name}" + (f"  ({unit.reason})" if unit.reason else ""))

    ran = sum(u.ran for u in finished)
    failures = sum(u.counts.get("failures", 0) for u in finished)
    errors = sum(u.counts.get("errors", 0) for u in finished)
    skipped = sum(u.counts.get("skipped", 0) for u in finished)
    unreported = [u for u in finished if u.reason]
    print("-" * 70)
    print(f"Ran {ran} tests in {wall:.3f}s ({len(units)} units, -j {jobs})")
    print()
    if not failed:
        print("OK" + (f" (skipped={skipped})" if skipped else ""))
        return 0
    details = [f"failures={failures}", f"errors={errors}"]
    if unreported:
        details.append(f"units without a result={len(unreported)}")
    if skipped:
        details.append(f"skipped={skipped}")
    print(f"FAILED ({', '.join(details)})")
    return 1


if __name__ == "__main__":
    sys.exit(main())
