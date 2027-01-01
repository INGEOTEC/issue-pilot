#!/usr/bin/env python3
"""Start the Bash driver in a POSIX session and print its PID.

Exit 3 means the runtime cannot establish this session and Bash can use its
legacy launcher. A spawn error is fatal, so Bash never launches a second driver.
"""
import os
import signal
import subprocess
import sys


def supports_session(bash_pid):
    # Native Windows has no setsid. The POSIX compatibility layers on Windows
    # are unverified, and a native Python PID need not be a Git Bash PID.
    return (os.name == "posix"
            and not sys.platform.startswith(("cygwin", "msys"))
            and callable(getattr(os, "setsid", None))
            and getattr(signal, "SIGHUP", None) is not None
            and os.getppid() == bash_pid)


def main(bash_pid, log, script, *args):
    if not supports_session(int(bash_pid)):
        return 3
    try:
        # Keep nohup's hangup protection. Popen preserves SIG_IGN for SIGHUP
        # when it execs Bash, and setsid keeps the driver out of the caller's group.
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        with open(log, "w") as output:
            driver = subprocess.Popen(["bash", script, *args],
                                      stdin=subprocess.DEVNULL, stdout=output,
                                      stderr=subprocess.STDOUT, start_new_session=True)
    except OSError as exc:
        print(f"error: could not launch the detached driver; log: {log}: {exc}",
              file=sys.stderr)
        return 1
    print(driver.pid)
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
