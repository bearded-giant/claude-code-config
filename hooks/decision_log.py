#!/usr/bin/env python3
import datetime as dt
import fcntl
import importlib.util
import json
import os
import re
import sys
from pathlib import Path

BYPASS_ENV = "DECISION_LOG"
HEADER = "| # | decision | options | choice | by | why |\n|---|---|---|---|---|---|\n"
ROW_NUM = re.compile(r"^\|\s*(\d+)\s*\|", re.MULTILINE)
UPDATED = re.compile(r"^updated: .*$", re.MULTILINE)
# a pasted auth code or key is one long unbroken run; the log is synced and indexed
TOKEN = re.compile(r"[A-Za-z0-9_#.+/=-]{32,}")


def load(name):
    spec = importlib.util.spec_from_file_location(
        name, Path(__file__).with_name(f"{name}.py")
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def cell(text):
    return re.sub(r"\s+", " ", str(text or "")).replace("|", "\\|").strip()


def log_path(root):
    base = Path(root) / ".giantmem"
    if not base.is_dir():
        return None, None
    feature = load("doit_session_prime").active_feature(root)
    if feature:
        return base / "features" / feature / "decisions.md", ("feature", feature)
    return base / "context" / "decisions.md", ("repo", Path(root).name)


def scaffold(key, value, today):
    return (
        f"---\ntype: notes\n{key}: {value}\nstatus: living\nlifecycle: durable\n"
        f"created: {today}\nupdated: {today}\n---\n\n# Decisions\n\n{HEADER}"
    )


def rows(payload, by):
    answers = payload.get("answers") or {}
    notes = payload.get("annotations") or {}
    out = []
    for q in payload.get("questions") or []:
        text = q.get("question") if isinstance(q, dict) else None
        if not text or text not in answers:
            continue
        options = " / ".join(
            f"{o.get('label')}: {o.get('description')}"
            for o in q.get("options") or []
            if isinstance(o, dict)
        )
        decision = f"[{q['header']}] {text}" if q.get("header") else text
        why = (notes.get(text) or {}).get("notes") or ""
        choice = answers[text]
        if TOKEN.fullmatch(choice.strip()):
            choice = "<redacted>"
        out.append([decision, options, choice, by, why])
    return out


def append(path, ident, new_rows, today):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+", encoding="utf-8") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        fh.seek(0)
        text = fh.read() or scaffold(ident[0], ident[1], today)
        if HEADER.splitlines()[0] not in text:
            text = text.rstrip("\n") + "\n\n" + HEADER
        n = max((int(m) for m in ROW_NUM.findall(text)), default=0)
        text = UPDATED.sub(f"updated: {today}", text, count=1).rstrip("\n") + "\n"
        for i, row in enumerate(new_rows, start=n + 1):
            text += "| " + " | ".join([str(i)] + [cell(c) for c in row]) + " |\n"
        fh.seek(0)
        fh.truncate()
        fh.write(text)


def main():
    if os.environ.get(BYPASS_ENV, "").lower() == "off":
        return
    try:
        data = json.load(sys.stdin) or {}
    except ValueError:
        return
    if data.get("tool_name") != "AskUserQuestion":
        return
    payload = data.get("tool_response")
    if not isinstance(payload, dict) or not payload.get("answers"):
        payload = data.get("tool_input") or {}
    cwd = data.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    path, ident = log_path(load("doit_session_prime").git_root(cwd))
    if not path:
        return
    today = dt.date.today().isoformat()
    by = f"user, asked {today} (session {(data.get('session_id') or '')[:8]})"
    new_rows = rows(payload, by)
    if new_rows:
        append(path, ident, new_rows, today)


if __name__ == "__main__":
    main()
