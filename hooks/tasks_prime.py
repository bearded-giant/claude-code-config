#!/usr/bin/env python3
import argparse
import contextlib
import csv
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

LISTS_DIR = os.path.expanduser("~/.local/share/nvim/doit/lists")
# outside the repo so a worktree can be removed without stranding its handoff
AREAS = os.path.join(
    os.path.expanduser(os.environ.get("OBSIDIAN_VAULT", "~/Recharge-Notes")),
    "areas",
)
VAULT_NAMES = os.path.join(
    os.path.dirname(os.path.dirname(os.path.realpath(__file__))),
    "config",
    "vault-names.csv",
)
MAX_ITEMS = 15
MAX_HANDOFFS = 6
# do-it.nvim's create_list / rename_list reject longer names
MAX_LIST_NAME = 24
ORG_PREFIX = "recharge-"
BOX = re.compile(r"^(\s*)[-*] \[([ xX])\] (.*)$")
HANDLE = re.compile(r"^(\d+\.\d+[a-z]?)\s+(.*)$")
TAG = re.compile(r"\s*\((dep|mr|sha|me:|decide:)\s+([^)]*)\)")
DEP_HANDLE = re.compile(r"\d+\.\d+[a-z]?")
VALID = {
    "dep": lambda v: bool(DEP_HANDLE.search(v)),
    "mr": lambda v: bool(re.fullmatch(r"[\w.-]+[#!]\d+", v.strip())),
    "sha": lambda v: bool(re.fullmatch(r"[0-9a-f]{7,40}", v.strip())),
    "me:": lambda v: bool(re.fullmatch(r"daily \S+", v.strip())),
    "decide:": lambda v: bool(v.strip()),
}
PLACEHOLDER = re.compile(r"^1\.1 \.\.\.\s*$")
SCAFFOLD = """---
type: tasks
repo: {repo}
status: draft
lifecycle: durable
created: {day}
updated: {day}
---

# Tasks

## 1. Work

"""


def git_root(cwd: str) -> str:
    try:
        out = subprocess.run(
            ["git", "-C", cwd, "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except Exception:
        pass
    return cwd


def tmux_window():
    if not os.environ.get("TMUX"):
        return None
    pane = os.environ.get("TMUX_PANE")
    target = ["-t", pane] if pane else []
    try:
        out = subprocess.run(
            ["tmux", "display-message", "-p", *target, "#S:#W"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except Exception:
        pass
    return None


def interactive() -> bool:
    # claude -p sets sdk-cli even when its parent session is cli
    return not os.environ.get("CLAUDE_CODE_ENTRYPOINT", "cli").startswith("sdk")


def stamp_pane(session_id=None, tasks_path=None) -> None:
    pane = os.environ.get("TMUX_PANE")
    if not os.environ.get("TMUX") or not pane:
        return
    opts = []
    # the devbox daemon's restart resumes the pane's transcript by this id
    if session_id:
        opts.append(["set-option", "-pq", "-t", pane, "@claude_session_id", session_id])
    # set while the file is missing too: the chip tests for it
    if tasks_path:
        opts.append(["set-option", "-wq", "-t", pane, "@tasks_file", str(tasks_path)])
    if not opts:
        return
    cmd = ["tmux", *opts[0]]
    for opt in opts[1:]:
        cmd += [";", *opt]
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.run(cmd, capture_output=True, timeout=2, check=False)


def hook_input():
    try:
        data = json.loads(sys.stdin.read() or "null")
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def current_branch(root: str):
    try:
        out = subprocess.run(
            ["git", "-C", root, "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except Exception:
        pass
    return None


def active_feature(root: str):
    path = os.path.join(root, ".giantmem", "features", "features.json")
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    active = [
        (name, meta)
        for name, meta in data.items()
        if isinstance(meta, dict) and meta.get("status") == "in_progress"
    ]
    if not active:
        return None
    # several features can be in_progress at once; the one on this branch wins
    branch = current_branch(root)
    for name, meta in active:
        if branch and meta.get("branch") == branch:
            return name
    return active[0][0]


def split_tags(body: str):
    tags = {"deps": [], "mr": "", "sha": "", "me": "", "decide": ""}

    def strip(t):
        key, val = t.group(1), t.group(2)
        # a parenthetical that only looks like a tag stays in the label: (sha 256 support)
        if not VALID[key](val):
            return t.group(0)
        if key == "dep":
            tags["deps"] += DEP_HANDLE.findall(val)
        else:
            field = key.rstrip(":")
            tags[field] = tags[field] or val.strip()
        return ""

    return TAG.sub(strip, body).strip(), tags


def parse_tasks(text: str) -> list:
    items = []
    for n, line in enumerate(text.splitlines(), 1):
        m = BOX.match(line)
        if not m or PLACEHOLDER.match(m.group(3)):
            continue
        raw = m.group(3).strip()
        h = HANDLE.match(raw)
        label, tags = split_tags(h.group(2) if h else raw)
        items.append(
            {
                "done": m.group(2) != " ",
                "handle": h.group(1) if h else "",
                "text": label,
                "raw": raw,
                **tags,
                "line_no": n,
            }
        )
    return items


def ready(items: list) -> list:
    closed = {i["handle"] for i in items if i["done"] and i["handle"]}
    return [
        i
        for i in items
        if not (i["done"] or i["me"] or i["decide"])
        and all(d in closed for d in i["deps"])
    ]


def next_item(items: list):
    return next((i for i in items if not i["done"]), None)


def tasks_file(root: str):
    # git_root falls back to the cwd outside a repo, so this checks on its own
    try:
        out = subprocess.run(
            ["git", "-C", root, "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None, None
    top = out.stdout.strip()
    if out.returncode or not top:
        return None, None
    base = Path(top) / ".giantmem"
    try:
        feats = json.loads(
            (base / "features" / "features.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        feats = {}
    live = (
        [
            k
            for k, v in feats.items()
            if isinstance(v, dict) and v.get("status") == "in_progress"
        ]
        if isinstance(feats, dict)
        else []
    )
    branch = current_branch(top)
    name = next((k for k in live if feats[k].get("branch") == branch), None)
    if name is None and len(live) == 1:
        name = live[0]
    path = base / "features" / name / "tasks.md" if name else None
    if path and path.exists():
        return name, path
    return None, base / "tasks.md"


def init_tasks(root: str):
    feat, path = tasks_file(root)
    if path is None or feat or path.exists():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    day = time.strftime("%Y-%m-%d")
    path.write_text(
        SCAFFOLD.format(repo=project(str(path.parent.parent)), day=day),
        encoding="utf-8",
    )
    return path


def load_todos(path: str):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return None
    todos = data.get("todos") if isinstance(data, dict) else None
    return todos if isinstance(todos, list) else None


def load_index(list_name: str, cache: dict):
    if list_name not in cache:
        path = os.path.join(LISTS_DIR, f"{list_name}.json")
        # a deleted list means its twins are gone; an unreadable one proves nothing
        todos = load_todos(path) if os.path.isfile(path) else []
        cache[list_name] = (
            None
            if todos is None
            else {t.get("id"): t for t in todos if isinstance(t, dict)}
        )
    return cache[list_name]


def read_ready(path: str):
    try:
        with open(path, encoding="utf-8") as fh:
            head = fh.read(4096)
    except Exception:
        return None
    if not head.startswith("---"):
        return None
    meta = {}
    for line in head.split("\n")[1:]:
        if line.strip() == "---":
            break
        key, _, val = line.partition(":")
        meta[key.strip()] = val.strip().strip("'\"")
    if meta.get("status") != "ready":
        return None
    return path, meta.get("updated") or "?"


def common_dir(root: str) -> str:
    common = ""
    with contextlib.suppress(Exception):
        out = subprocess.run(
            [
                "git",
                "-C",
                root,
                "rev-parse",
                "--path-format=absolute",
                "--git-common-dir",
            ],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        if out.returncode == 0:
            common = out.stdout.strip()
    # a submodule's git dir sits in the superproject's .git/modules, whose parent names nothing
    return "" if f"{os.sep}.git{os.sep}modules{os.sep}" in common else common


def project(root: str) -> str:
    common = common_dir(root)
    # every worktree of cc-wt/.bare shares one common dir, so they share one project
    if common:
        name = os.path.basename(os.path.dirname(common))
    else:
        parent = os.path.basename(os.path.dirname(root))
        name = parent if parent.endswith("-wt") else os.path.basename(root)
    return name.removesuffix("--bare").removesuffix("-wt")


def worktree_name(root: str):
    common = common_dir(root)
    if common:
        main = os.path.realpath(os.path.dirname(common))
        return None if main == os.path.realpath(root) else os.path.basename(root)
    parent = os.path.basename(os.path.dirname(root))
    return os.path.basename(root) if parent.endswith("-wt") else None


def vault_names() -> dict:
    with (
        contextlib.suppress(OSError, KeyError),
        open(VAULT_NAMES, encoding="utf-8") as fh,
    ):
        return {r["remote"]: r["folder"] for r in csv.DictReader(fh)}
    return {}


def vault_project(root: str) -> str:
    url = ""
    with contextlib.suppress(Exception):
        out = subprocess.run(
            ["git", "-C", root, "remote", "get-url", "origin"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        if out.returncode == 0:
            url = out.stdout.strip()
    # the remote names a repo the same in every clone and worktree; checkout dirs drift (cc-wt, recharge-sidekick-wt)
    name = url.rstrip("/").removesuffix(".git")
    name = (re.split(r"[/:]", name)[-1] if name else project(root)).lower()
    return vault_names().get(name, name)


def handoffs_dir(root: str) -> str:
    return os.path.join(AREAS, vault_project(root), "handoffs")


def handoff_path(root: str, feat=None) -> str:
    base = handoffs_dir(root)
    if feat:
        return os.path.join(base, "features", f"{feat}.md")
    branch = current_branch(root) or os.path.basename(root)
    return os.path.join(base, f"{branch.replace('/', '-')}.md")


def ready_handoffs(root: str, feat):
    base = handoffs_dir(root)
    # branch-level fallback: work unrelated to the in_progress feature still hands off
    own = [handoff_path(root, feat)] if feat else []
    own.append(handoff_path(root))
    # other branches and features too, incl. ones whose worktree is gone
    entries = []
    for d in (base, os.path.join(base, "features")):
        with contextlib.suppress(OSError):
            entries += [
                (e.stat().st_mtime, e.path)
                for e in os.scandir(d)
                if e.name.endswith(".md") and e.path not in own
            ]
    others = [p for _, p in sorted(entries, reverse=True)]
    primary = next(filter(None, map(read_ready, own)), None)
    rest = [found for found in map(read_ready, others) if found][:MAX_HANDOFFS]
    return primary, rest


def repo_label(root: str) -> str:
    words = project(root).removeprefix(ORG_PREFIX).split("-")
    # the tmux chip shows the whole name, so shed trailing words rather than cut mid-word
    while len(words) > 1 and len("-".join(words)) > MAX_LIST_NAME:
        words.pop()
    name = "-".join(words)[:MAX_LIST_NAME].rstrip("-")
    # daily twins are labeled "<list>: ...", so a list named claude reads as a `claude:` burn item
    return "claude-repo" if name == "claude" else name


RULES = [
    "Rules:",
    "  - this file is the only work list: no doit repo list, no doit MCP",
    "  - work from it without being told: factor its open lines into anything you "
    "plan or resume; when the user's ask matches a line, say so and work it as that "
    "line. Do not auto-burn it and do not quiz the user about it at startup (/burn "
    "is the gate)",
    "  - add a line before starting any piece that will not land this turn; every "
    "SEQUENCE or deferred item is a line",
    "  - close a line the turn its commit lands, with (sha <7 hex>) or (mr <repo>#N); "
    "never delete or renumber a line",
    "  - dropped: close it, strike the text, append WONTFIX <reason>",
    "  - action only the user can do, past the daily bar: python3 "
    "~/.claude/scripts/owe.py add ...; tag the line (me: daily <id>)",
    "  - tasks_md_gate (Stop) blocks once when a turn commits without touching this "
    "file",
]


def waiting_done(items: list) -> list:
    # no daily list on this machine proves nothing, so nothing is reported gone
    if not os.path.isfile(os.path.join(LISTS_DIR, "daily.json")):
        return []
    daily = load_index("daily", {})
    if daily is None:
        return []
    out = []
    for item in items:
        if not item["me"]:
            continue
        todo_id = item["me"].split()[-1]
        label = f"{item['handle']} {item['text']}".strip()
        todo = daily.get(todo_id)
        if todo is None:
            out.append(f"  {label}: daily item {todo_id} is gone")
        elif todo.get("done"):
            out.append(f"  {label}: daily item {todo_id} is done")
    return out


def main() -> None:
    hook = hook_input()
    session_id = hook.get("session_id") if hook else None
    cwd = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    root = git_root(cwd)
    feat, path = tasks_file(root)

    tpath = (hook.get("transcript_path") or "") if hook else ""
    cli_bin = (
        "agy"
        if (
            (hook and hook.get("provider") == "agy")
            or "/antigravity-cli/brain/" in tpath.replace("\\", "/")
        )
        else "claude"
    )
    resume = (
        f"{cli_bin} --resume {session_id}" if session_id else f"{cli_bin} --continue"
    )
    window = tmux_window() or "none"
    if interactive():
        stamp_pane(session_id, path)
    lines = ["<system-reminder>", "tasks (the session work list; one file per scope):"]
    if path is None:
        lines.append("  file: none (not a git repo)")
    else:
        missing = (
            ""
            if path.exists()
            else " (missing; create: python3 ~/.claude/hooks/tasks_prime.py "
            f"--init --cwd {root})"
        )
        lines.append(f"  file: {path}{missing}")
        lines.append(
            f"  scope: feature {feat}"
            if feat
            else f"  scope: worktree {worktree_name(root) or project(root)}"
        )
    lines += [
        f"  session: {session_id or '?'}  tmux: {window}",
        f"  resume line for owed items: cd {root} && {resume}",
        (
            f"  giantmem link: giantmem://session/{session_id}"
            if session_id
            else "  giantmem link: (no session id)"
        ),
    ]
    primary, rest = ready_handoffs(root, active_feature(root))
    if primary:
        lines.append(
            f"  handoff ready: {primary[0]} (updated {primary[1]}). Read it FIRST, "
            "verify its state against git, act on Start here, then set status: done"
        )
    lines += [
        f"  other ready handoff: {p} (updated {u}); read it when resuming that work"
        for p, u in rest
    ]
    if path is None:
        print("\n".join(lines + ["</system-reminder>"]))
        return
    try:
        items = parse_tasks(path.read_text(encoding="utf-8")) if path.exists() else []
    except OSError:
        items = []
    open_ = [i for i in items if not i["done"]]
    lines.append(f"  open: {len(open_)} of {len(items)}")
    if open_:
        lines.append("OPEN (file order; the first is next):")
        lines += [f"  {i['raw']}" for i in open_[:MAX_ITEMS]]
        if len(open_) > MAX_ITEMS:
            lines.append(f"  ... {len(open_) - MAX_ITEMS} more in the file")
    waiting = waiting_done(open_)
    if waiting:
        lines.append("WAITING ON THE USER, NOW DONE (close these lines):")
        lines += waiting
    print("\n".join(lines + RULES + ["</system-reminder>"]))


def cli() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--meta", action="store_true")
    parser.add_argument("--handoff-path", action="store_true")
    parser.add_argument("--tasks-path", action="store_true")
    parser.add_argument("--init", action="store_true")
    parser.add_argument("--feature")
    parser.add_argument("--cwd")
    args = parser.parse_args()
    if not (args.meta or args.handoff_path or args.tasks_path or args.init):
        main()
        return
    root = git_root(args.cwd or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    if args.tasks_path or args.init:
        path = init_tasks(root) if args.init else tasks_file(root)[1]
        if path is None:
            sys.exit(f"not a git repo: {root}")
        print(path)
        return
    if args.handoff_path:
        print(handoff_path(root, args.feature))
        return
    feat, path = tasks_file(root)
    print(f"tasks: {path or '-'}")
    print(f"worktree: {worktree_name(root) or '-'}")
    print(f"feature: {feat or '-'}")


if __name__ == "__main__":
    # dispatch.py imports this module and calls main() under its own argv, so flags parse only here
    cli()
