**This command runs in opencode.** Read what follows as part of the instructions below, and where it differs from them, it wins:

- Here the issue-pilot commands are typed `/issue-pilot/<name>`, not `/issue-pilot:<name>`. Wherever the instructions below, or the output of a script, say `/issue-pilot:<name>`, tell the user `/issue-pilot/<name>`.
- The tool that asks the user a question is called `question` here; the instructions call it `AskUserQuestion`.
- No hook of issue-pilot runs in this session, so nothing pauses it on a usage limit. The check of the request that a hook makes elsewhere (for `plan` and `fix`) was already made, before this prompt reached you: if you are reading this, the request was not refused.
