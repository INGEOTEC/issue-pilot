#!/usr/bin/env python3
"""What GitHub says about the checks of the pull request a run recorded.

`/issue-pilot:fix` is accepted after a pull request only when that pull request
is open, at the commit the run branch is at, and at least one of its checks
fails.  Whether that is so is decided here, in code with tests, and not by a
model reading a command file: `inspect` returns a fixed `verdict`, and
everything the fix needs to know about the failure (which checks, and the tail
of their failed logs) comes back in the same dict, so the autonomous session
never has to query GitHub itself.

Verdicts, in the order they are decided (after `gh_failed`):
  merged         the pull request is already merged
  closed         the pull request is closed
  head_mismatch  GitHub's head is not the commit the local run branch is at
  failing        open, same head, at least one failing check (pending ones may
                 coexist: a failure is established and waiting adds nothing)
  pending        no failing check, at least one still running
  not_failing    checks exist, none failing, none running
  no_checks      the pull request has no checks at all
  gh_failed      `gh` is missing, not authenticated, failed, timed out, or
                 printed something that is not JSON

CLI
  pr_checks.py inspect <number> --head <sha>
        Prints the `inspect` dict as JSON.  Exit 0 whatever the verdict, 1 only
        for `gh_failed`.  For debugging; issues_state.py calls `inspect`.
"""
import argparse
import datetime
import json
import re
import subprocess
import sys

# `statusCheckRollup` has two kinds of entry, told apart by `__typename`:
# a `CheckRun` (GitHub Actions and other apps) has a `conclusion` once it has
# completed, and a `StatusContext` (the older commit-status API) has a `state`.
FAILING_CONCLUSIONS = {"FAILURE", "TIMED_OUT", "STARTUP_FAILURE", "ACTION_REQUIRED"}
FAILING_STATES = {"FAILURE", "ERROR"}        # StatusContext
PENDING_STATES = {"PENDING", "EXPECTED"}     # StatusContext
LOG_TAIL_LINES = 150      # per failing job
LOG_LINE_CHARS = 500      # longer lines are cut
LOG_MAX_JOBS = 5          # failing jobs beyond this are listed without a log
GH_TIMEOUT = 60

PR_FIELDS = "number,url,state,headRefOid,headRefName,statusCheckRollup"
JOB_URL = re.compile(r"/actions/runs/(\d+)/job/(\d+)")


class GhError(Exception):
    """`gh` could not answer; the message says why, in one line."""


def now():
    return datetime.datetime.now(datetime.timezone.utc).replace(
        microsecond=0).isoformat()


def run_gh(*args):
    try:
        out = subprocess.run(["gh", *args], capture_output=True, text=True,
                             timeout=GH_TIMEOUT)
    except FileNotFoundError:
        raise GhError("the GitHub CLI (gh) is not installed")
    except subprocess.TimeoutExpired:
        raise GhError(f"gh {' '.join(args[:2])} timed out after {GH_TIMEOUT}s")
    if out.returncode != 0:
        detail = (out.stderr or out.stdout).strip().splitlines()
        raise GhError(f"gh {' '.join(args[:2])} failed ({out.returncode})" +
                      (f": {detail[-1]}" if detail else ""))
    return out.stdout


def fetch(number):
    """The pull request as `gh pr view` reports it, parsed."""
    text = run_gh("pr", "view", str(number), "--json", PR_FIELDS)
    try:
        data = json.loads(text)
    except ValueError:
        raise GhError("gh pr view did not print JSON")
    if not isinstance(data, dict):
        raise GhError("gh pr view did not print a JSON object")
    return data


def classify(rollup):
    """Split `statusCheckRollup` into `(failing, pending, other)`.

    Each is a list of `{"name", "workflow", "url", "result"}`.  Skipped,
    neutral, cancelled and successful checks are `other`: none of them says the
    code is wrong.
    """
    failing, pending, other = [], [], []
    for entry in rollup or []:
        if entry.get("__typename") == "StatusContext":
            state = (entry.get("state") or "").upper()
            check = {"name": entry.get("context") or "?", "workflow": None,
                     "url": entry.get("targetUrl"), "result": state or "UNKNOWN"}
            bucket = (failing if state in FAILING_STATES else
                      pending if state in PENDING_STATES else other)
        else:
            status = (entry.get("status") or "").upper()
            conclusion = (entry.get("conclusion") or "").upper()
            check = {"name": entry.get("name") or "?",
                     "workflow": entry.get("workflowName") or None,
                     "url": entry.get("detailsUrl"),
                     "result": conclusion if status == "COMPLETED" and conclusion
                     else (status or "UNKNOWN")}
            bucket = (pending if status != "COMPLETED" else
                      failing if conclusion in FAILING_CONCLUSIONS else other)
        bucket.append(check)
    return failing, pending, other


def label_of(check):
    return f"{check['workflow']} / {check['name']}" if check.get("workflow") else check["name"]


def failed_log(check):
    """`(log, note)` for a failing check: the tail of its failed log, or why not.

    Never raises and never refuses anything: a log that cannot be had is a note
    on the fix, not a reason to turn the fix away.
    """
    match = JOB_URL.search(check.get("url") or "")
    if not match:
        return None, "no log: the check is not a GitHub Actions job"
    run, job = match.groups()
    try:
        text = run_gh("run", "view", run, "--job", job, "--log-failed")
    except GhError as exc:
        return None, f"no log: {exc}"
    lines = [line[:LOG_LINE_CHARS] for line in text.splitlines()]
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines:
        return None, "no log: gh printed no failed log for the job"
    return "\n".join(lines[-LOG_TAIL_LINES:]), None


def inspect(number, local_head):
    """Decide what the pull request's checks say.  See the module docstring."""
    try:
        pr = fetch(number)
    except GhError as exc:
        return {"verdict": "gh_failed", "number": number, "error": str(exc)}

    failing, pending, other = classify(pr.get("statusCheckRollup"))
    result = {"verdict": None, "number": pr.get("number", number), "url": pr.get("url"),
              "state": pr.get("state"), "head": pr.get("headRefOid"),
              "local_head": local_head, "pending": [c["name"] for c in pending]}

    if pr.get("state") == "MERGED":
        result["verdict"] = "merged"
    elif pr.get("state") == "CLOSED":
        result["verdict"] = "closed"
    elif not local_head or pr.get("headRefOid") != local_head:
        result["verdict"] = "head_mismatch"
    elif failing:
        result["verdict"] = "failing"
        for k, check in enumerate(failing):
            if k < LOG_MAX_JOBS:
                check["log"], check["log_note"] = failed_log(check)
            else:
                check["log"] = None
                check["log_note"] = (f"no log: only the first {LOG_MAX_JOBS} "
                                     "failing jobs get one")
        result["checks"] = failing
        result["checked_at"] = now()
    elif pending:
        result["verdict"] = "pending"
    elif other:
        result["verdict"] = "not_failing"
    else:
        result["verdict"] = "no_checks"
    return result


def without_logs(evidence):
    """The evidence with each check's log dropped, for printing."""
    slim = dict(evidence)
    slim["checks"] = [{k: v for k, v in c.items() if k not in ("log", "log_note")}
                      for c in evidence.get("checks", [])]
    return slim


def render(evidence):
    """The markdown section appended to a fix description."""
    out = [f"## Failing checks on pull request #{evidence['number']}",
           f"{evidence['url']}, head {evidence['head']}, checked {evidence['checked_at']}",
           ""]
    for check in evidence["checks"]:
        line = f"- {label_of(check)}: {check['result']}"
        if check.get("url"):
            line += f" — {check['url']}"
        out.append(line)
    for check in evidence["checks"]:
        out += ["", f"### {label_of(check)}"]
        if check.get("log"):
            out += ["```text", check["log"], "```"]
        else:
            out.append(check.get("log_note") or "no log")
    return "\n".join(out) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("inspect")
    p.add_argument("number", type=int)
    p.add_argument("--head", required=True, help="the commit the local run branch is at")
    args = ap.parse_args()
    result = inspect(args.number, args.head)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    sys.exit(1 if result["verdict"] == "gh_failed" else 0)


if __name__ == "__main__":
    main()
