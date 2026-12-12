**This command runs in opencode.** Read what follows as part of the instructions below, and where it differs from them, it wins:

- Here the issue-pilot commands are typed `/issue-pilot/<name>`, not `/issue-pilot:<name>`. Wherever the instructions below, or the output of a script, say `/issue-pilot:<name>`, tell the user `/issue-pilot/<name>`.
- The tool that asks the user a question is called `question` here; the instructions call it `AskUserQuestion`.
- The issue-pilot plugin makes the checks a hook makes elsewhere. The check of the request (for `plan` and `fix`) was already made, before this prompt reached you: if you are reading this, the request was not refused. A usage guard also runs before tool calls when the model is a `claude-agent` one (a call it refuses comes back with its message: stop, do not retry); with any other model nothing watches usage. In an unattended run the `question` tool is refused.
