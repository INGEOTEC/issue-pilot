## First of all: how NOT to kill the run

You are running inside `codex exec`, with nobody watching. **Ending your turn
ends the process**: the session dies and every process you started in the
background is killed with it. Runs of this driver have failed because a long job
was started in the background and the turn was ended "to wait for it": the work
was written and green, and it was lost entirely because it had not been
committed.

So:

- **Never end your turn in order to wait.** No "I'll wait for the notification",
  "waiting for it to finish" or "I'll pick this up when it completes". That is
  not a pause, it is the end of the run.
- For a long command, in this order: (1) run it in the foreground with the shell
  tool and a long timeout; (2) if the tool returns while the command is still
  running, keep polling that same command until it finishes, and do not end the
  turn before it has; (3) if it takes longer than that, make it resumable
  (`nohup`, a log and a sentinel file) and keep making tool calls while you check
  the sentinel.
- **Commit as soon as the tests are green**, before any optional polish. A commit
  survives the session dying; a dirty working tree, in practice, does not.
- **Never ask a question.** Nobody will answer it, and a turn that waits for an
  answer is the end of the run. Anything the run's notes do not settle, you
  decide with a sensible default and document in the issue comment.

