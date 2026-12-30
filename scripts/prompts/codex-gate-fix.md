**Before anything else, run this check**, and do not read or explore anything first:

```
python3 "{{LIB}}/hooks/require_request.py" gate fix [--text]
```

Add `--text` if anything was written after the name of this skill. Never put the text of the request on that command line. If the command exits with status 2, reply to the user with exactly what it printed (followed by one line saying that in Codex these commands are typed `$issue-pilot-<name>`), and stop: run nothing else, do not explore the repository, do not ask questions. If it exits 0, go on with the instructions below.
