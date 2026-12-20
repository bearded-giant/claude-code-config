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
AGY_STATE_DIR = Path(os.environ.get("TMPDIR", "/tmp")) / "agy-decision-log"
AGY_ANSWER = re.compile(r"^A(\d+):\s*(.*)$", re.MULTILINE)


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
    feature = load("tasks_prime").active_feature(root)
    if feature:
        return base / "features" / feature / "decisions.md", ("feature", feature)
    return base / "context" / "decisions.md", ("repo", Path(root).name)


def scaffold(key, value, today):
    return (
        f"---\ntype: notes\n{key}: {value}\nstatus: living\nlifecycle: durable\n"
        f"created: {today}\nupdated: {today}\n---\n\n# Decisions\n\n{HEADER}"
    )


def _format_options(raw_options):
    parts = []
    for o in raw_options or []:
        if isinstance(o, dict):
            parts.append(f"{o.get('label')}: {o.get('description')}")
        elif isinstance(o, str) and o.strip():
            parts.append(o.strip())
    return " / ".join(parts)


def rows(payload, by):
    answers = payload.get("answers") or {}
    notes = payload.get("annotations") or {}
    out = []
    for q in payload.get("questions") or []:
        text = q.get("question") if isinstance(q, dict) else None
        if not text or text not in answers:
            continue
        options = _format_options(q.get("options"))
        decision = f"[{q['header']}] {text}" if q.get("header") else text
        why = (notes.get(text) or {}).get("notes") or ""
        choice = answers[text]
        if TOKEN.fullmatch(choice.strip()):
            choice = "<redacted>"
        out.append([decision, options, choice, by, why])
    return out


def _agy_state_path(sid):
    safe = re.sub(r"[^A-Za-z0-9_-]", "", sid or "") or "global"
    return AGY_STATE_DIR / f"{safe}.json"


def agy_rows_from_transcript(transcript_path, sid, by):
    if not transcript_path:
        return []
    try:
        lines = (
            Path(os.path.expanduser(transcript_path))
            .read_text(encoding="utf-8")
            .splitlines()
        )
    except OSError:
        return []
    st_path = _agy_state_path(sid)
    try:
        seen = set(json.loads(st_path.read_text(encoding="utf-8")).get("steps") or [])
    except (OSError, ValueError):
        seen = set()
    pending = []
    out = []
    new_steps = set()
    for line_idx, line in enumerate(lines):
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        kind = rec.get("type")
        if kind == "USER_INPUT":
            pending = []
        elif kind == "PLANNER_RESPONSE":
            pending = []
            step = (
                rec["step_index"]
                if isinstance(rec.get("step_index"), int)
                else line_idx
            )
            for tc in rec.get("tool_calls") or []:
                if isinstance(tc, dict):
                    pending.append((step, tc))
        elif kind == "GENERIC" and pending:
            step, tc = pending.pop(0)
            if tc.get("name") != "ask_question" or step in seen:
                continue
            raw_q = (tc.get("args") or {}).get("questions")
            if isinstance(raw_q, str):
                try:
                    qs = json.loads(raw_q)
                except ValueError:
                    qs = []
            else:
                qs = raw_q if isinstance(raw_q, list) else []
            if not isinstance(qs, list) or not qs:
                continue
            parsed = {
                int(m.group(1)): m.group(2).strip()
                for m in AGY_ANSWER.finditer(rec.get("content") or "")
            }
            answers = {}
            for idx, q in enumerate(qs, start=1):
                if isinstance(q, dict) and q.get("question") and idx in parsed:
                    answers[q["question"]] = parsed[idx]
            if answers:
                out.extend(rows({"questions": qs, "answers": answers}, by))
                new_steps.add(step)
    if new_steps:
        try:
            st_path.parent.mkdir(parents=True, exist_ok=True)
            st_path.write_text(
                json.dumps({"steps": sorted(seen | new_steps)}), encoding="utf-8"
            )
        except OSError:
            pass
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
    event = data.get("hook_event_name") or ""
    cwd = data.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    sid = data.get("session_id") or ""
    today = dt.date.today().isoformat()
    by = f"user, asked {today} (session {sid[:8]})"
    if event == "Stop":
        if data.get("provider") != "agy" and "/antigravity-cli/brain/" not in (
            data.get("transcript_path") or ""
        ).replace("\\", "/"):
            return
        path, ident = log_path(load("tasks_prime").git_root(cwd))
        if not path:
            return
        new_rows = agy_rows_from_transcript(data.get("transcript_path") or "", sid, by)
        if new_rows:
            append(path, ident, new_rows, today)
        return
    if data.get("tool_name") != "AskUserQuestion":
        return
    payload = data.get("tool_response")
    if not isinstance(payload, dict) or not payload.get("answers"):
        payload = data.get("tool_input") or {}
    path, ident = log_path(load("tasks_prime").git_root(cwd))
    if not path:
        return
    new_rows = rows(payload, by)
    if new_rows:
        append(path, ident, new_rows, today)


if __name__ == "__main__":
    main()
