#!/usr/bin/env python3
import importlib.util
import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

HOOKS = Path(__file__).resolve().parent
CONFIG = HOOKS.parent / "config" / "context_reset.json"
SHIP = re.compile(
    r"\b(git\s+(?:-C\s+\S+\s+)?(?:commit|push)|gh\s+pr\s+create|glab\s+mr\s+create)\b"
)
REASON = (
    "This turn shipped code ({what}) but the feature `{feature}` tasks.md was not "
    "touched this turn: {path}. Check off the tasks that landed, add the tasks this "
    "work created or found (follow-ups, review findings, deferred pieces), then stop. "
    "tasks.md is the record this lane is tracked by. `TASKS_MD_GATE=off` bypasses."
)


def sessions():
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8")).get("tmux_sessions") or []
    except (OSError, ValueError):
        return []


def option(session):
    try:
        return subprocess.run(
            ["tmux", "show-option", "-qv", "-t", session, "@overwatch"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def prime():
    spec = importlib.util.spec_from_file_location(
        "tasks_prime", HOOKS / "tasks_prime.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def epoch(ts):
    try:
        # python 3.9 fromisoformat rejects a trailing Z
        utc = ts.replace("Z", "+00:00")
        return datetime.fromisoformat(utc).timestamp()
    except (AttributeError, ValueError):
        return None


def turn(transcript):
    start, shipped = None, []
    try:
        lines = (
            Path(os.path.expanduser(transcript))
            .read_text(encoding="utf-8")
            .splitlines()
        )
    except OSError:
        return None, []
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if not isinstance(e, dict):
            continue
        content = (e.get("message") or {}).get("content")
        if e.get("type") == "user" and not e.get("isMeta"):
            kinds = (
                [c.get("type") for c in content if isinstance(c, dict)]
                if isinstance(content, list)
                else []
            )
            if isinstance(content, str) or (kinds and "tool_result" not in kinds):
                start, shipped = epoch(e.get("timestamp")), []
        elif e.get("type") == "assistant" and isinstance(content, list):
            for c in content:
                if (
                    isinstance(c, dict)
                    and c.get("type") == "tool_use"
                    and c.get("name") == "Bash"
                ):
                    m = SHIP.search(str((c.get("input") or {}).get("command", "")))
                    if m:
                        shipped.append(" ".join(m.group(1).split()))
    return start, shipped


def main():
    if os.environ.get("TASKS_MD_GATE") == "off":
        return
    if os.environ.get("CLAUDE_CODE_ENTRYPOINT", "cli").startswith("sdk"):
        return
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        return
    if data.get("stop_hook_active"):
        return
    pane = os.environ.get("TMUX_PANE")
    if not pane:
        return
    try:
        sess = subprocess.run(
            ["tmux", "display", "-p", "-t", pane, "#S"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return
    if sess not in sessions() and option(sess) != "on":
        return
    start, shipped = turn(data.get("transcript_path") or "")
    if start is None or not shipped:
        return
    feature, path = prime().tasks_file(data.get("cwd") or os.getcwd())
    if not feature or path.stat().st_mtime >= start:
        return
    what = ", ".join(dict.fromkeys(shipped))
    print(
        json.dumps(
            {
                "decision": "block",
                "reason": REASON.format(what=what, feature=feature, path=path),
            }
        )
    )


if __name__ == "__main__":
    main()
