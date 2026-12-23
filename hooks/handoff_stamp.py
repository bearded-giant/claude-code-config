#!/usr/bin/env python3
import datetime as dt
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

VAULT = Path(os.environ.get("OBSIDIAN_VAULT", "~/Recharge-Notes")).expanduser()
ET = ZoneInfo("America/New_York")
FRONTMATTER = re.compile(r"\A---\n(.*?\n)---\n", re.DOTALL)
BASH_PATH = re.compile(r"[^\s'\"=;|&<>()]*handoffs/[^\s'\";|&<>()]*?\.md\b")
RECENT_SECONDS = 600


def vault_handoff(raw, cwd=None):
    path = Path(raw).expanduser()
    if not path.is_absolute() and cwd:
        path = Path(cwd) / path
    try:
        rel = path.resolve().relative_to((VAULT / "areas").resolve())
    except (OSError, ValueError):
        return None
    if rel.suffix != ".md" or "handoffs" not in rel.parts:
        return None
    return path


def handoff_path(data):
    if data.get("tool_name") not in ("Write", "Edit", "MultiEdit"):
        return None
    return vault_handoff((data.get("tool_input") or {}).get("file_path") or "")


def rewritten(path, now):
    try:
        mtime = path.stat().st_mtime
        updated = as_et(value_of(path.read_text(encoding="utf-8"), "updated"))
    except (OSError, UnicodeDecodeError):
        return False
    if now.timestamp() - mtime > RECENT_SECONDS:
        return False
    # a hook-stamped file has updated == mtime; a hand-typed value drifts from it
    return (
        updated is None
        or abs(dt.datetime.fromisoformat(updated).timestamp() - mtime) > 2
    )


def bash_handoffs(data, now):
    if data.get("tool_name") != "Bash":
        return []
    command = (data.get("tool_input") or {}).get("command") or ""
    # paths built at runtime ($(...), cd then a relative name) are not seen
    paths = (vault_handoff(raw, data.get("cwd")) for raw in BASH_PATH.findall(command))
    return [p for p in dict.fromkeys(paths) if p and rewritten(p, now)]


def value_of(text, key):
    m = FRONTMATTER.match(text or "")
    if not m:
        return None
    for line in m.group(1).splitlines():
        if line.startswith(f"{key}:"):
            return line.split(":", 1)[1].strip().strip("'\"") or None
    return None


def as_et(value):
    try:
        parsed = dt.datetime.fromisoformat(value or "")
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(ET).isoformat(timespec="seconds")


def stamp(text, original, now):
    m = FRONTMATTER.match(text)
    if not m:
        return None
    current, prior = value_of(text, "created"), value_of(original, "created")
    created = (
        now
        if original is None
        else as_et(prior) or as_et(current) or current or prior or now
    )
    lines = m.group(1).splitlines()
    for key, value in (("created", created), ("updated", now)):
        hit = [i for i, line in enumerate(lines) if line.startswith(f"{key}:")]
        if hit:
            lines[hit[0]] = f"{key}: {value}"
        else:
            lines.append(f"{key}: {value}")
    return "---\n" + "\n".join(lines) + "\n---\n" + text[m.end() :]


def read(path):
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def apply(path, text, original, now):
    stamped = stamp(text, original, now)
    if not stamped or stamped == text:
        return False
    path.write_text(stamped, encoding="utf-8")
    return True


def sync():
    script = Path(__file__).with_name("vault_sync.py")
    subprocess.run(
        [sys.executable, str(script)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=5,
        check=False,
    )


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return
    if not isinstance(data, dict) or data.get("hook_event_name") != "PostToolUse":
        return
    now = dt.datetime.now(ET)
    stamp_at = now.isoformat(timespec="seconds")
    done = []
    path = handoff_path(data)
    text = read(path) if path else None
    if text is not None:
        resp = data.get("tool_response")
        resp = resp if isinstance(resp, dict) else {}
        original = resp.get("originalFile")
        if resp.get("type") == "create":
            original = None
        elif not isinstance(original, str):
            original = text
        if apply(path, text, original, stamp_at):
            done.append(path)
    for path in bash_handoffs(data, now):
        text = read(path)
        if text is not None and apply(path, text, text, stamp_at):
            done.append(path)
    if not done:
        return
    if any("clear" not in p.parts for p in done):
        sync()
    where = ", ".join(str(p) for p in done)
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PostToolUse",
                    "additionalContext": f"handoff_stamp set created/updated (ET) in {where}; Read it before another Edit.",
                }
            }
        )
    )


if __name__ == "__main__":
    main()
