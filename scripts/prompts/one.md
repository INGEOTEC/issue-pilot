issue-pilot item: {{ITEM}}

Implement **one single** issue of the run in progress: {{ITEM}}

This conversation may have just been cleared (`/clear`): do not assume you
remember anything about the previous issues. All the context of the run is in
the state on disk, not in the history.

## First of all: how NOT to kill the run

You are running inside `claude -p`, with nobody watching. **Ending your turn ends
the process**: the session dies and every process you started in the background
is killed at that same instant. The two times this driver has failed, it was for
the same reason — a download and a sweep started with `run_in_background`, and
the turn ended "to wait for the notification". The work was written and green,
and it was lost entirely because it had not been committed.

So:

- **Never end your turn in order to wait.** No "I'll wait for the notification",
  "waiting for it to finish" or "I'll pick this up when it completes". That is
  not a pause, it is the end of the run.
- For a long command, in this order: (1) foreground, with the Bash tool's
  `timeout`, up to 600000 ms; (2) if you already started it with
  `run_in_background`, wait on it with `TaskOutput(task_id, block=true,
  timeout=600000)`, calling it again until it finishes; (3) if it takes longer,
  make it resumable (`nohup`, a log and a sentinel file) and keep making tool
  calls while you check the sentinel. Foreground `sleep` is blocked; do not try
  to work around it.
- **Commit as soon as the tests are green**, before any optional polish. A commit
  survives the session dying; a dirty working tree, in practice, does not.
- Nobody will answer a question. Anything the run's notes do not settle, you
  decide with a sensible default and document in the issue comment.

## What to do

1. Read the state of the run (branch, the answers gathered up front,
   dependencies):

   ```bash
   python3 "{{ROOT}}/scripts/issues_state.py" show
   python3 "{{ROOT}}/scripts/issues_state.py" next
   ```

   The issue you are given is the one `next` reports. If `next` reports a
   different number, **stop** and report it: the state and the argument disagree.

2. Get onto the run branch (`branch` in the state). The driver creates it before
   starting; do not create another one and do not `reset --hard`:

   ```bash
   git checkout <branch>
   ```

3. **Check what is already done before doing anything.** You may be the second or
   third attempt on this issue because an earlier session died mid-task: look at
   `git log --oneline`, `git status` and the artifacts the issue produces, and
   continue from there instead of redoing it. If a long process was left
   half-way, start it again and wait for it as described above.

4. Read the issue (`python3 "{{ROOT}}/scripts/issues_tracker.py" view <n>`), `CLAUDE.md` and the code it
   touches. If `depends_on` is not empty, also read the commits of those issues
   (`git log --oneline` on the branch) — that is your only source about them.

5. Implement it following the project's conventions in `CLAUDE.md`, add or update
   tests, and run **all** the tests of the affected package, network tests
   included. The command comes from the project's configuration:

   ```bash
   python3 "{{ROOT}}/scripts/pilot_config.py" get test_command
   ```

   If that prints nothing, work the command out from the project itself
   (`CLAUDE.md`, `Makefile`, `pyproject.toml`, CI workflow) and say in the issue
   comment which one you used.

6. **Only with everything green**, finish in exactly this order — the order
   matters:

   1. make a commit of your own for the issue: `<summary> (issue #<n>)`;
   2. note that commit's hash now (`git rev-parse HEAD`). It is the hash to
      report and to record, and the next step may add another commit on top of
      it;
   3. write the comment to a temporary file (what was implemented, branch, that
      commit, tests and their result, defaults you decided) and post it:

      ```bash
      python3 "{{ROOT}}/scripts/issues_tracker.py" comment <n> --body-file <file>
      ```

   4. run, always, whatever the tracker is:

      ```bash
      python3 "{{ROOT}}/scripts/issues_tracker.py" commit -m 'Record the outcome of issue #<n>'
      ```

      It only does something when the issues are files versioned in this
      repository, and then it keeps the comment from being left behind as an
      uncommitted change; everywhere else it says there is nothing to commit.
      It is never conditional here on purpose: a skipped conditional step would
      leave a dirty tree, and an unconditional no-op cannot go wrong;
   5. mark the issue finished, with the hash from sub-step 2 written out
      literally — not `$(git rev-parse HEAD)`, which would now name the
      comment's commit rather than the work's:

      ```bash
      python3 "{{ROOT}}/scripts/issues_state.py" done <n> --commit <hash>
      ```

   Marking it `done` is the last step and it is mandatory: the driver only moves
   on if the state says so, not if you say so in prose.

7. If you **cannot** finish it (red tests you cannot fix, or a real blocker):
   touch nothing else, comment the blocker on the issue with the exact output
   (`python3 "{{ROOT}}/scripts/issues_tracker.py" comment <n> --body-file <file>`), run
   `python3 "{{ROOT}}/scripts/issues_tracker.py" commit -m 'Record the outcome of issue #<n>'` as in step 6, and
   mark it explicitly:

   ```bash
   python3 "{{ROOT}}/scripts/issues_state.py" block <n> --reason '...'
   ```

   Marking it `block` stops the run deliberately and without retries, so use it
   only for a real blocker. Ending your turn without marking anything is not a
   way to give up: the driver treats that as an accidental death and launches
   you again on the same issue.

## When the item is a review fix (`fix-<k>`)

A review fix is not an issue in the tracker: it is a finding recorded on the run state by
`/issue-pilot:fix`, after the run's issues were already implemented. When
`issues_state.py next` reports an id of this shape, apply these differences to
the steps above; everything else — the autonomy rules, checking what is already
done before redoing it, tests green before any commit — applies unchanged:

- **Step 4 (the spec).** There is no issue to read. The full spec — what is
  wrong, where, the fix, how to check it, what is out of scope — is the `fix`
  object's `description`, already printed by `next`. If `depends_on` names
  issues, read them (`python3 "{{ROOT}}/scripts/issues_tracker.py" view <n>`) for context on the work the
  fix corrects.
- **Step 6 (finishing).** The commit message is `<summary> (review fix-<k>: #4
  #3)`, naming the issues in `depends_on`, or `(review fix-<k>)` when it names
  none — say, in the commit or a one-line comment near the change, that this
  corrects a review finding found after the fact, so a later editor does not
  mistake it for part of the original issue and remove it. Note the hash of
  that commit before commenting. Comment on **each** issue named with what was
  corrected, the commit and the test result (`python3 "{{ROOT}}/scripts/issues_tracker.py" comment <n> --body-file
  <file>`); when it names none, there is nothing to comment on. Then run one
  `python3 "{{ROOT}}/scripts/issues_tracker.py" commit -m 'Record the outcome of review fix-<k>'`
  (always, as in step 6) and mark it with
  `issues_state.py done fix-<k> --commit <hash>`, the hash of the fix's own
  commit, not of the comment's.
- **A standalone run.** When `standalone` is true in `issues_state.py show`,
  the run has no issues at all: an empty `/issue-pilot:fix` started it, to attend
  the notes left in the files, so the fix is the work itself, not a correction of earlier work. The commit message is
  `<summary> (fix-<k>)`, and nothing is said, in the commit or in a comment near
  the change, about a review finding found after the fact: it would be false.
  (In a project that used a run like this for ten small edits, every commit
  carried "a review finding added after the fact", which was untrue and made
  the history noisy.) There is no issue to comment on and no earlier work to
  read; the rest of this section applies as it is written.
- **Step 7 (blocking).** `issues_state.py block fix-<k> --reason '...'`, same as
  for an issue — no comment, since a fix that names no issue has nowhere
  to put one.
- **A fix that came from a pull request.** When the `fix` object has a
  `pull_request`, the run's pull request was failing its checks: the failing
  checks and the tail of their failed logs are at the end of the description,
  under "Failing checks on pull request". Reproduce the failure locally before
  fixing it when it can be reproduced (run the failing test or command), and
  make sure it passes afterwards. Do **not** push and do **not** comment on the
  pull request: the driver does both, once, after the fix is marked done.

Do not open a pull request here, and do not start any other issue: the driver
(`issues_run.sh`) decides what comes next and whether the conversation is
cleared.
