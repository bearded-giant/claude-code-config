#!/usr/bin/env python3
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HOOKS = Path(__file__).resolve().parent
CONFIG = HOOKS.parent / "config" / "context_reset.json"
STATE = Path(
    os.environ.get("LANE_DOIT_STATE")
    or Path.home() / ".local" / "state" / "claude-overwatch" / "doit_gate.json"
)
ITEM = re.compile(r"^\[(~)\] (.*?)\s*\[id:([^\]]+)\]\s*$")
PR_REF = re.compile(
    r"(?:github\.com/([\w.-]+/[\w.-]+)/pull/(\d+))|(?:\b([\w.-]+)#(\d+)\b)"
)
REASON = (
    "The in-progress doit item `{label}` names {ref}, which merged{when}, and its notes "
    "do not say so. Close it with complete_todo and a DONE note (list `{list}`), then "
    "start_todo the next item; or add a note saying why it stays open (more PRs to come). "
    "`LANE_DOIT_GATE=off` bypasses."
)


def prime():
    spec = importlib.util.spec_from_file_location(
        "doit_session_prime", HOOKS / "doit_session_prime.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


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
        run("tmux", "show-option", "-qv", "-t", session, "@overwatch").strip() == "on"
    )


def in_progress(list_name, worktree):
    out = run(
        "doit",
        "call",
        "list_todos",
        json.dumps({"list": list_name, "worktree": worktree, "filter": "in_progress"}),
    )
    item, notes = None, []
    for line in out.splitlines():
        m = ITEM.match(line)
        if m:
            if item:
                break
            label = re.sub(r"\s*\[(?:wt|feat):[^\]]*\]", "", m.group(2)).strip()
            item = {"label": label, "id": m.group(3)}
            continue
        if item and line.strip() != "notes:" and not line.startswith("    ------"):
            notes.append(line.strip())
    if not item:
        return None
    item["notes"] = "\n".join(notes)
    return item


def newest_pr(notes, repo):
    paragraphs = [p for p in re.split(r"\n\s*\n", notes) if p.strip()]
    for para in reversed(paragraphs):
        hits = list(PR_REF.finditer(para))
        if not hits:
            continue
        m = hits[-1]
        if m.group(1):
            slug, number = m.group(1), m.group(2)
        else:
            if m.group(3) != repo.split("/")[-1]:
                continue
            slug, number = repo, m.group(4)
        return slug, number, para
    return None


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


def main():
    if os.environ.get("LANE_DOIT_GATE") == "off":
        return
    if os.environ.get("CLAUDE_CODE_ENTRYPOINT", "cli").startswith("sdk"):
        return
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        return
    pane = os.environ.get("TMUX_PANE")
    if data.get("stop_hook_active") or not pane:
        return
    if not in_scope(run("tmux", "display", "-p", "-t", pane, "#S").strip()):
        return
    p = prime()
    root = p.git_root(data.get("cwd") or os.getcwd())
    if not root:
        return
    repo = remote_slug(root)
    list_name, worktree = p.list_name(root), p.worktree_name(root)
    item = in_progress(list_name, worktree)
    if not repo or not item or "claude:" not in item["label"]:
        return
    found = newest_pr(item["notes"], repo)
    if not found:
        return
    slug, number, para = found
    if re.search(
        r"\b(?:merged|landed|live|released|shipped|DONE)\b", para, re.IGNORECASE
    ):
        return
    key = f"{item['id']}:{slug}#{number}"
    st = load()
    if key in st:
        return
    view = run("gh", "pr", "view", number, "-R", slug, "--json", "state,mergedAt")
    try:
        pr = json.loads(view)
    except ValueError:
        return
    if pr.get("state") != "MERGED":
        return
    st[key] = pr.get("mergedAt") or True
    save(st)
    when = f" at {pr['mergedAt']}" if pr.get("mergedAt") else ""
    ref = f"{slug.split('/')[-1]}#{number}"
    print(
        json.dumps(
            {
                "decision": "block",
                "reason": REASON.format(
                    label=item["label"], ref=ref, when=when, list=list_name
                ),
            }
        )
    )


if __name__ == "__main__":
    main()
