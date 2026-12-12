**This command runs in opencode.** Read what follows as part of the instructions below, and where it differs from them, it wins:

- Here the issue-pilot commands are typed `/issue-pilot/<name>`, not `/issue-pilot:<name>`. Wherever the instructions below, or the output of a script, say `/issue-pilot:<name>`, tell the user `/issue-pilot/<name>`.
- The tool that asks the user a question is called `question` here; the instructions call it `AskUserQuestion`.
- No hook runs in opencode with this install (plain files; the issue-pilot plugin is what has hooks), so nothing pauses this session on a usage limit and no prompt is checked before it reaches you. The checks a hook would make are made by the instruction at the top, where there is one.
