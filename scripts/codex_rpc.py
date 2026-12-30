#!/usr/bin/env python3
"""The one place that talks to `codex app-server`, Codex CLI's JSON-RPC server.

`codex app-server` speaks JSON-RPC, one JSON object per line, on stdin and
stdout, and spends no usage (measured on codex-cli 0.180.0, 2026-12-30).  The
exchange that works:

  1. send {"id":1,"method":"initialize","params":{"clientInfo":{...}}} and read
     lines until the one with "id":1;
  2. send {"method":"initialized"};
  3. send {"id":2,"method":"model/list","params":{}} and read lines until "id":2.

Lines without the awaited id are notifications (`remoteControl/status/changed`,
`skills/changed`) and are skipped.  Closing stdin makes the server exit.

    codex_rpc.py models        prints the `result` of `model/list` as JSON and exits
                               0, or prints nothing and exits 1
    codex_rpc.py rate-limits   the same for `account/rateLimits/read` (sent with no
                               `params`, as it was measured): the plan's five-hour and
                               weekly windows, `usedPercent` and `resetsAt` (Unix
                               seconds); costs no usage

`call` never raises: anything that goes wrong (no `codex`, a timeout, bad JSON,
an `error` answer) is `None`.  Standard library only; nothing here reads a file
under ~/.codex or calls an OpenAI endpoint: everything goes through the binary.
"""
import json
import os
import select
import subprocess
import sys
import time

CLIENT_INFO = {"name": "issue-pilot", "title": "issue-pilot", "version": "0"}


def codex_timeout():
    """Seconds the whole exchange may take; ISSUE_PILOT_CODEX_TIMEOUT overrides the 10."""
    try:
        value = float(os.environ.get("ISSUE_PILOT_CODEX_TIMEOUT", ""))
    except ValueError:
        return 10.0
    return value if value > 0 else 10.0


class _Failed(Exception):
    pass


def _send(proc, message):
    try:
        proc.stdin.write((json.dumps(message) + "\n").encode())
        proc.stdin.flush()
    except (OSError, ValueError):
        raise _Failed("could not write to codex app-server")


def _read_answer(proc, wanted, deadline, buffer):
    """The `result` of the line whose id is `wanted`; notifications are skipped."""
    fd = proc.stdout.fileno()
    while True:
        while b"\n" in buffer[0]:
            line, buffer[0] = buffer[0].split(b"\n", 1)
            if not line.strip():
                continue
            try:
                message = json.loads(line.decode("utf-8", "replace"))
            except ValueError:
                raise _Failed("codex app-server printed a line that is not JSON")
            if not isinstance(message, dict) or message.get("id") != wanted:
                continue
            if "error" in message or "result" not in message:
                raise _Failed("codex app-server answered with an error")
            return message["result"]
        left = deadline - time.monotonic()
        if left <= 0:
            raise _Failed("codex app-server did not answer in time")
        ready, _, _ = select.select([fd], [], [], left)
        if not ready:
            raise _Failed("codex app-server did not answer in time")
        chunk = os.read(fd, 65536)
        if not chunk:
            raise _Failed("codex app-server closed its output")
        buffer[0] += chunk


def call(requests, timeout=None):
    """Run `requests`, a list of (method, params), against a new `codex app-server`.

    A `params` of None is sent as no `params` at all.

    Returns the list of their `result`s, in order, or None when anything fails.
    One deadline covers the whole exchange.
    """
    proc = None
    try:
        deadline = time.monotonic() + (codex_timeout() if timeout is None else timeout)
        proc = subprocess.Popen(["codex", "app-server"], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        buffer = [b""]
        _send(proc, {"id": 1, "method": "initialize", "params": {"clientInfo": CLIENT_INFO}})
        _read_answer(proc, 1, deadline, buffer)
        _send(proc, {"method": "initialized"})
        results = []
        for number, (method, params) in enumerate(requests, start=2):
            message = {"id": number, "method": method}
            if params is not None:
                message["params"] = params
            _send(proc, message)
            results.append(_read_answer(proc, number, deadline, buffer))
        return results
    except Exception:
        return None
    finally:
        if proc is not None:
            try:
                proc.stdin.close()
            except Exception:
                pass
            try:
                proc.kill()
            except Exception:
                pass
            try:
                proc.wait(timeout=5)
            except Exception:
                pass
            try:
                proc.stdout.close()
            except Exception:
                pass


def models(timeout=None):
    """The `result` of `model/list` (a dict with `data`), or None."""
    answers = call([("model/list", {})], timeout)
    if not answers or not isinstance(answers[0], dict):
        return None
    return answers[0]


def rate_limits(timeout=None):
    """The `result` of `account/rateLimits/read` (a dict), or None."""
    answers = call([("account/rateLimits/read", None)], timeout)
    if not answers or not isinstance(answers[0], dict):
        return None
    return answers[0]


def main(argv):
    readers = {"models": models, "rate-limits": rate_limits}
    if len(argv) == 2 and argv[1] in readers:
        result = readers[argv[1]]()
        if result is None:
            return 1
        print(json.dumps(result))
        return 0
    sys.stderr.write("usage: codex_rpc.py models|rate-limits\n")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
