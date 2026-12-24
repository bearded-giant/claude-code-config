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
SCOPE_OUT = (
    " If this turn's commits do not belong to this file's scope, say so in one line "
    "and stop again. TASKS_MD_GATE=off bypasses."
)
REASON = (
    "This turn shipped code ({what}) but the feature `{feature}` tasks.md was not "
    "touched this turn: {path}. Check off the tasks that landed, add the tasks this "
    "work created or found (follow-ups, review findings, deferred pieces), then stop. "
    "tasks.md is the record this lane is tracked by." + SCOPE_OUT
)
OPEN_LINES = (
    "This turn committed ({what}) but the worktree tasks file was not touched this "
    "turn: {path}. Close the lines that landed with their (sha …) tag, add the lines "
    "this work created or found, then stop." + SCOPE_OUT
)
NO_LINES = (
    "This turn made {n} commits ({what}) and the worktree tasks file {state}: {path}. "
    "Record this turn's work as lines, closed with their (sha …) tag where landed"
    "{create}, then stop." + SCOPE_OUT
)
MERGED = (
    "The open line `{line}` in {path} names {ref}, which merged{when}. Close it "
    "(check the box, keep the mr tag), or add a sub-bullet saying why it stays open "
    "(more PRs to come). `TASKS_MD_GATE=off` bypasses."
)
STATE = Path(
    os.environ.get("TASKS_GATE_STATE")
    or Path.home() / ".local" / "state" / "claude-lanewatch" / "tasks_gate.json"
)


def run(*args, timeout=8):
    try:
        r = subprocess.run(
            list(args), capture_output=True, text=True, timeout=timeout, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout if r.returncode == 0 else ""


def in_scope(session):
    try:
        listed = (
            json.loads(CONFIG.read_text(encoding="utf-8")).get("tmux_sessions") or []
        )
    except (OSError, ValueError):
        listed = []
    if session in listed:
        return True
    return (
        run("tmux", "show-option", "-qv", "-t", session, "@lanewatch").strip() == "on"
    )


def remote_slug(root):
    url = run("git", "-C", root, "remote", "get-url", "origin").strip()
    m = re.search(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?$", url)
    return m.group(1) if m else ""


def load():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save(st):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(st), encoding="utf-8")


def _load(name):
    spec = importlib.util.spec_from_file_location(name, HOOKS / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def prime():
    return _load("tasks_prime")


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
    records = []
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict):
            records.append(e)
    if any(r.get("type") in ("USER_INPUT", "PLANNER_RESPONSE") for r in records):
        records = _load("_transcript").agy_records_to_claude_like(records)
    for e in records:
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


def merged(items, path, slug):
    repo = slug.split("/")[-1].lower()
    st = load()
    for item in items:
        m = re.fullmatch(r"([\w.-]+)#(\d+)", item["mr"])
        if item["done"] or not m or m.group(1).lower() != repo:
            continue
        key = f"{path}:{item['handle']}:{slug}#{m.group(2)}"
        if key in st:
            continue
        # the Stop dispatch times out at 10s, so one gh call per stop at most
        view = run(
            "gh",
            "pr",
            "view",
            m.group(2),
            "-R",
            slug,
            "--json",
            "state,mergedAt",
            timeout=4,
        )
        try:
            pr = json.loads(view)
        except ValueError:
            return None
        if not isinstance(pr, dict) or pr.get("state") != "MERGED":
            return None
        st[key] = pr.get("mergedAt") or True
        save(st)
        when = f" at {pr['mergedAt']}" if pr.get("mergedAt") else ""
        return MERGED.format(
            line=item["raw"], path=path, ref=f"{m.group(1)}#{m.group(2)}", when=when
        )
    return None


def block(reason):
    print(json.dumps({"decision": "block", "reason": reason}))


def lines_reason(p, feature, path, shipped, start):
    if start is None or not shipped:
        return None
    root = path.parents[3] if feature else path.parents[1]
    worktree_file = root / ".giantmem" / "tasks.md"
    # a plain clone's feature file covers every session there, so either file counts
    if any(f.exists() and f.stat().st_mtime >= start for f in {path, worktree_file}):
        return None
    what = ", ".join(dict.fromkeys(shipped))
    if feature:
        return REASON.format(what=what, feature=feature, path=path)
    commits = [c for c in shipped if c.endswith("commit")]
    try:
        items = p.parse_tasks(path.read_text(encoding="utf-8")) if path.exists() else []
    except OSError:
        return None
    has_open = any(not i["done"] for i in items)
    if has_open and commits:
        return OPEN_LINES.format(what=what, path=path)
    if not has_open and len(commits) >= 2:
        create = (
            ""
            if path.exists()
            else f"; create it first: python3 ~/.claude/hooks/tasks_prime.py --init --cwd {root}"
        )
        state = "has no open line" if path.exists() else "does not exist"
        return NO_LINES.format(
            n=len(commits), what=what, state=state, path=path, create=create
        )
    return None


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
    cwd = data.get("cwd") or os.getcwd()
    p = prime()
    feature, path = p.tasks_file(cwd)
    if path is None:
        return
    start, shipped = turn(data.get("transcript_path") or "")
    reason = lines_reason(p, feature, path, shipped, start)
    if reason:
        block(reason)
        return
    pane = os.environ.get("TMUX_PANE")
    if not pane or not path.exists():
        return
    if not in_scope(run("tmux", "display", "-p", "-t", pane, "#S").strip()):
        return
    slug = remote_slug(cwd)
    try:
        text = path.read_text(encoding="utf-8") if slug else ""
    except OSError:
        return
    reason = merged(p.parse_tasks(text), path, slug) if text else None
    if reason:
        block(reason)


if __name__ == "__main__":
    main()
