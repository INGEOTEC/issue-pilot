#!/usr/bin/env python3
r"""List the notes left in the tracked files of a project, for /issue-pilot:fix.

A note is a request the author wrote in place, next to the text it is about --
`\COMMENT{split this paragraph in two}` in a LaTeX document edited on Overleaf,
say.  What a note looks like is a project decision, written down once in
`.issue-pilot.json` as `notes_marker`, a LITERAL string (not a regular
expression, and not a syntax: this script knows nothing about LaTeX or any other
language).  Deciding from code, with tests, whether the files carry notes is what
lets an empty `/issue-pilot:fix` be accepted without leaving it to a session's
reading of the repository; reading a note, which can span lines, is the
session's job.

  notes_scan.py list [--ref REF]
      Prints a JSON array with one `{"path", "line", "text"}` per occurrence of
      the marker, in path then line order, found in the files tracked at REF
      (HEAD by default; a branch is read without checking it out).  `[]` when
      there are none.  Binary files are skipped, and so are `.issue-pilot.json`
      (it contains the marker) and, with the local tracker, everything under
      `issues_dir` (issue bodies quote notes).  Exit 0.
      Exit 3, with `notes_marker is not set` on stderr, when the project has no
      marker, so a caller tells "no notes" (0 and `[]`) from "not configured" by
      the status and not by prose.  Exit 1 when the scan cannot be carried out
      (not a repository, an unknown ref, a broken configuration).
"""
import argparse
import json
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pilot_config  # noqa: E402

NOT_CONFIGURED = 3


def excluded_paths(cfg):
    """Paths whose lines quote the marker without being notes."""
    paths = [pilot_config.CONFIG_FILENAME]
    if cfg.get("tracker") == "local":
        paths.append(str(cfg.get("issues_dir") or "issues").strip("/") + "/")
    return paths


def is_excluded(path, excluded):
    return any(path == e or (e.endswith("/") and path.startswith(e)) for e in excluded)


def scan(marker, ref="HEAD", root=None, excluded=(), timeout=None):
    """The occurrences of `marker`, as a list of dicts; raises RuntimeError."""
    cmd = ["git", "grep", "-n", "-I", "-F", "--no-color", "-e", marker, ref, "--"]
    try:
        out = subprocess.run(cmd, cwd=root, capture_output=True, text=True,
                             errors="replace", timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f"git grep could not run: {exc}")
    if out.returncode == 1:          # git grep: no match
        return []
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip() or f"git grep failed ({out.returncode})")
    notes = []
    prefix = ref + ":"
    for raw in out.stdout.splitlines():
        # `<ref>:<path>:<line>:<text>`; the ref has no colon in any name git
        # accepts, and the path is read up to the first `:<digits>:`.
        if not raw.startswith(prefix):
            continue
        rest = raw[len(prefix):]
        path, sep, tail = rest.partition(":")
        # A path may itself contain a colon; extend until what follows is a line number.
        while sep and not tail.split(":", 1)[0].isdigit():
            more, sep, tail = tail.partition(":")
            path += ":" + more
        line, _, text = tail.partition(":")
        if not sep or not line.isdigit() or is_excluded(path, excluded):
            continue
        notes.append({"path": path, "line": int(line), "text": text})
    notes.sort(key=lambda n: (n["path"], n["line"]))
    return notes


def cmd_list(args):
    cfg = pilot_config.load()
    marker = cfg.get("notes_marker")
    if marker is None or marker == "":
        print("notes_marker is not set", file=sys.stderr)
        sys.exit(NOT_CONFIGURED)
    if not isinstance(marker, str) or "\n" in marker or "\r" in marker:
        sys.exit("notes_marker must be a non-empty string on a single line")
    try:
        notes = scan(marker, args.ref, pilot_config.repo_root(), excluded_paths(cfg))
    except RuntimeError as exc:
        sys.exit(f"notes_scan: {exc}")
    print(json.dumps(notes, indent=2, ensure_ascii=False))


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list")
    p.add_argument("--ref", default="HEAD")
    p.set_defaults(func=cmd_list)
    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
