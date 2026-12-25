**Before anything else, run this check**, and do not read or explore anything first:

```
python3 "{{LIB}}/hooks/require_request.py" gate plan [--force] [--aside] [--update] [--text]
```

Add `--force` if the request starts with `--force`, `--aside` if it starts with `--aside` (the two may come in either order), `--update` if it starts with `--update` (after any `--force` or `--aside`), and `--text` if anything else was written. Never put the text of the request on that command line. If the command exits with status 2, reply to the user with exactly what it printed (followed by one line saying that in opencode these commands are typed `/issue-pilot/<name>`), and stop: run nothing else, do not explore the repository, do not ask questions. If it exits 0, go on with the instructions below.
