#!/usr/bin/env python3
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

BYPASS_ENV = "AUTO_MODE_GATE"
STATE_DIR = Path("/tmp/claude-auto-mode")
DEFAULT_BRANCHES = {"main", "master", "stage", "develop", "HEAD"}
AUTO_PROMPT = re.compile(r"^/auto(?:\s+(.*))?$", re.DOTALL)
TO_LINE = re.compile(r"^To (\S+)\s*$")
# git push porcelain-ish summary: " <flag> <summary> <src> -> <dst>"; ! is rejected
REF_LINE = re.compile(r"^ ([ +*=]) .*?\S+ -> (\S+)")
RANK = re.compile(r"^(?:claude:\s*)?(?:\[[^\]]+\]\s*)?(\d+[a-z]*)\.\s")
DEPS = re.compile(r"\(dep on ([^)]*)\)\s*$", re.IGNORECASE)
WRAP_TYPED = "<command-name>/wrap</command-name>"


def load(name):
    spec = importlib.util.spec_from_file_location(
        name, Path(__file__).with_name(f"{name}.py")
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def state_path(session_id):
    return (
        STATE_DIR
        / f"{re.sub(r'[^A-Za-z0-9_-]', '', session_id or '') or 'global'}.json"
    )


def read_state(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def wrap_path(session_id):
    return state_path(session_id).with_suffix(".wrap")


def write_state(path, state):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state), encoding="utf-8")


def turn_on(session_id, scope):
    write_state(
        state_path(session_id),
        {
            "started": time.time(),
            "scope": scope or "(from conversation)",
            "shipped": [],
        },
    )
    wrap_path(session_id).unlink(missing_ok=True)


def turn_off(session_id, wrap=False):
    state_path(session_id).unlink(missing_ok=True)
    wrap_path(session_id).unlink(missing_ok=True)
    if wrap:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        wrap_path(session_id).write_text(str(time.time()), encoding="utf-8")


def reminder(session_id, state):
    return (
        f"AUTO MODE on (scope: {state.get('scope')}). Rules of engagement: `commands/auto.md`; hard stops: CLAUDE.md `### Autonomous mode`. "
        "Asks only before the `AUTO RUN STARTED` line; every call made without asking goes in the active feature's `decisions.md`. "
        f"Scope done: `python3 ~/.claude/hooks/auto_mode.py --off` (session {session_id}), then the `wrap` skill."
    )


def on_prompt(data):
    sid = data.get("session_id") or ""
    m = AUTO_PROMPT.match((data.get("prompt") or "").strip())
    if m:
        arg = (m.group(1) or "").strip()
        if arg.lower() == "off":
            turn_off(sid)
            print("AUTO MODE off.")
            return
        turn_on(sid, arg)
    state = read_state(state_path(sid))
    if state:
        print(reminder(sid, state))


def repo_of(remote):
    r = re.sub(r"^[a-z+]+://", "", remote)
    r = re.sub(r"^[^@/]+@", "", r)
    # glab -R rejects the scp form host:group/repo.git
    r = re.sub(r"^([^/:]+):(?:\d+/)?", r"\1/", r)
    return r.removesuffix(".git").rstrip("/")


def parse_pushes(text):
    remote, found = None, []
    for line in text.splitlines():
        to = TO_LINE.match(line)
        if to:
            remote = repo_of(to.group(1))
            continue
        ref = REF_LINE.match(line)
        if remote and ref:
            branch = ref.group(2).removeprefix("refs/heads/")
            if branch not in DEFAULT_BRANCHES:
                found.append((remote, branch))
    return found


def blocks_since(transcript, started):
    links = load("created_links_gate")
    for rec in links.records_of(os.path.expanduser(transcript)):
        if links.epoch(rec.get("timestamp") or "") < started:
            continue
        content = (rec.get("message") or {}).get("content")
        if isinstance(content, str):
            content = [{"type": "text", "text": content}]
        for b in content if isinstance(content, list) else []:
            if isinstance(b, dict):
                yield rec, b


def pushes_since(transcript, started):
    links = load("created_links_gate")
    uses, found = {}, []
    for _, b in blocks_since(transcript, started):
        if b.get("type") == "tool_use":
            uses[b.get("id")] = b.get("name")
        elif (
            b.get("type") == "tool_result"
            and not b.get("is_error")
            and uses.get(b.get("tool_use_id")) == "Bash"
        ):
            found.extend(parse_pushes(links.result_text(b.get("content"))))
    return list(dict.fromkeys(found))


def ran_wrap(transcript, since):
    return any(
        (
            b.get("type") == "tool_use"
            and b.get("name") == "Skill"
            and (b.get("input") or {}).get("skill") == "wrap"
        )
        or (
            rec.get("type") == "user"
            and b.get("type") == "text"
            and WRAP_TYPED in (b.get("text") or "")
        )
        for rec, b in blocks_since(transcript, since)
    )


def wrap_owed(data, session_id):
    marker = wrap_path(session_id)
    try:
        since = float(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    # one block per run end, so a model that cannot comply never loops
    marker.unlink(missing_ok=True)
    return not ran_wrap(data.get("transcript_path") or "", since)


def has_mr(repo, branch):
    if repo.startswith("github.com/"):
        args = [
            "gh",
            "pr",
            "list",
            "-R",
            repo,
            "--head",
            branch,
            "--state",
            "all",
            "--json",
            "number",
        ]
    else:
        args = [
            "glab",
            "mr",
            "list",
            "-R",
            repo,
            "--source-branch",
            branch,
            "--all",
            "-F",
            "json",
        ]
    try:
        out = subprocess.run(
            args, capture_output=True, text=True, timeout=15, check=False
        )
        return bool(json.loads(out.stdout)) if out.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None


def ready_items(todos, mine=None):
    open_ranks = {
        m.group(1)
        for t in todos
        if isinstance(t, dict)
        and not t.get("done")
        and (m := RANK.match(t.get("text", "")))
    }
    ready = []
    for t in todos if mine is None else mine:
        if (
            not isinstance(t, dict)
            or t.get("done")
            or not t.get("text", "").startswith("claude:")
        ):
            continue
        text = t["text"]
        deps = DEPS.search(text)
        if deps and set(re.findall(r"#(\d+[a-z]*)", deps.group(1))) & open_ranks:
            continue
        ready.append(text)
    return ready


def session_todos(cwd):
    p = load("doit_session_prime")
    root = p.git_root(cwd)
    name = p.list_name(root)
    todos = [
        t
        for t in p.load_todos(os.path.join(p.LISTS_DIR, f"{name}.json")) or []
        if isinstance(t, dict)
    ]
    # the repo list is shared by parallel sessions; only this worktree's queue blocks this stop
    mine, _, _ = p.split_scope(todos, p.worktree_name(root), p.active_feature(root))
    return name, todos, mine


def on_stop(data):
    # one block per stop, so a model that cannot comply never loops
    if data.get("stop_hook_active") or os.environ.get(BYPASS_ENV, "").lower() == "off":
        return
    sid = data.get("session_id") or ""
    spath = state_path(sid)
    state = read_state(spath)
    if not (state or wrap_path(sid).exists()):
        return
    if not load("doit_session_prime").interactive():
        return
    if wrap_owed(data, sid):
        reason = (
            "auto_mode gate: the autonomous run ended (`--off` ran) and `wrap` has not run. "
            "Invoke the `wrap` skill now (Skill tool, skill `wrap`): its output is the run's exit report and tells the user the run is done."
        )
        print(json.dumps({"decision": "block", "reason": reason}))
        return
    if not state:
        return
    cwd = os.environ.get("CLAUDE_PROJECT_DIR") or data.get("cwd") or os.getcwd()
    name, todos, mine = session_todos(cwd)
    ready = ready_items(todos, mine)
    shipped = {tuple(s) for s in state.get("shipped", [])}
    unshipped = []
    for repo, branch in pushes_since(
        data.get("transcript_path") or "", float(state.get("started", 0))
    ):
        if (repo, branch) in shipped:
            continue
        found = has_mr(repo, branch)
        if found:
            shipped.add((repo, branch))
        elif found is False:
            unshipped.append((repo, branch))
    state["shipped"] = sorted(shipped)
    write_state(spath, state)
    if not ready and not unshipped:
        return
    lines = [
        f"auto_mode gate: autonomous mode is on (scope: {state.get('scope')}) and work is left."
    ]
    if ready:
        lines.append(f'Ready `claude:` items on "{name}" (no open deps):')
        lines += [f"  {t}" for t in ready]
        lines.append(
            "Work them. One that only the user can unblock: add a `gate` item naming the ask and dep the item on it."
        )
    if unshipped:
        lines.append("Pushed since auto mode started, no MR/PR:")
        lines += [f"  {repo} {branch}" for repo, branch in unshipped]
        lines.append("Run the ship-it chain on each; a pushed branch is not shipped.")
    lines.append(
        "Out of scope: end with one line saying which and why. "
        "Scope done: `python3 ~/.claude/hooks/auto_mode.py --off`, then report."
    )
    print(json.dumps({"decision": "block", "reason": "\n".join(lines)}))


def cli(argv):
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    if not sid:
        sys.exit(
            "auto_mode: CLAUDE_CODE_SESSION_ID unset; run from a Claude Code Bash call"
        )
    if argv[0] == "--on":
        turn_on(sid, " ".join(argv[1:]))
        print(reminder(sid, read_state(state_path(sid)) or {}))
    elif argv[0] == "--off":
        turn_off(sid, wrap=True)
        print(
            "AUTO MODE off. Invoke the `wrap` skill now: its output tells the user the run is done."
        )
    else:
        sys.exit("usage: auto_mode.py --on [scope] | --off")


def main():
    try:
        data = json.load(sys.stdin) or {}
    except ValueError:
        return
    if data.get("hook_event_name") == "Stop":
        on_stop(data)
    elif data.get("hook_event_name") == "UserPromptSubmit":
        on_prompt(data)


if __name__ == "__main__":
    if sys.argv[1:]:
        cli(sys.argv[1:])
    else:
        main()
