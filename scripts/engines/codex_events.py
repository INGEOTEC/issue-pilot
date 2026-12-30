#!/usr/bin/env python3
"""Turn the JSON Lines `codex exec --json` prints into the readable text of a session log.

Reads stdin line by line and prints, flushing each line:

  * the `text` of an `agent_message` item;
  * for a completed `command_execution`: `$ <command>`, then its
    `aggregated_output`, then `(exit <code>)`;
  * `error: <message>` for an `error` event or item;
  * `turn failed: <message>` for `turn.failed`;
  * any line that is not JSON, unchanged (Codex prints some notices as plain text);
  * nothing for the other events (`thread.started`, `turn.started`,
    `item.started`, `tool_call` items, `turn.completed`, ...).

It never raises on a strange line: a line it cannot make sense of is skipped.
The raw events are kept by the engine next to the log, in `<log>.codex.jsonl`.
Standard library only.
"""
import json
import sys


def _text(value):
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def render(event):
    """The lines (a list of str) one parsed event prints."""
    if not isinstance(event, dict):
        return []
    kind = event.get("type")
    if kind in ("item.completed", "item.updated") and isinstance(event.get("item"), dict):
        if kind == "item.updated":
            return []
        return render_item(event["item"])
    if kind == "error":
        return ["error: %s" % _text(event.get("message", ""))]
    if kind == "turn.failed":
        error = event.get("error")
        message = error.get("message", "") if isinstance(error, dict) else error
        return ["turn failed: %s" % _text(message if message is not None else "")]
    return []


def render_item(item):
    kind = item.get("type")
    if kind == "agent_message":
        text = item.get("text")
        return [_text(text)] if text else []
    if kind == "command_execution":
        if item.get("status") not in (None, "completed", "failed", "declined"):
            return []
        lines = ["$ %s" % _text(item.get("command", ""))]
        output = item.get("aggregated_output")
        if output:
            lines.append(_text(output).rstrip("\n"))
        lines.append("(exit %s)" % _text(item.get("exit_code")))
        return lines
    if kind == "error":
        return ["error: %s" % _text(item.get("message", ""))]
    return []


def main():
    for raw in sys.stdin:
        line = raw.rstrip("\n")
        try:
            event = json.loads(line)
        except ValueError:
            event = None
        try:
            if event is None or not isinstance(event, dict):
                if line.strip():
                    print(line, flush=True)
                continue
            for out in render(event):
                print(out, flush=True)
        except Exception:
            continue
    return 0


if __name__ == "__main__":
    sys.exit(main())
