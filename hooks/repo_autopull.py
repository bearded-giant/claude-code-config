#!/usr/bin/env python3
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HOME = Path.home()
REPOS = [
    HOME / "dev/claude-code-config",
    HOME / "dotfiles",
    HOME / "dev/lua/do-it.nvim",
    HOME / "dev/giant-tooling",
]
STATE = HOME / ".claude/state"
STAMP = STATE / "repo_autopull.stamp"
RESULTS = STATE / "repo_autopull.json"
LOG = STATE / "repo_autopull.log"
INTERVAL_S = 600
GIT_ENV = {
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_SSH_COMMAND": "ssh -o BatchMode=yes -o ConnectTimeout=10",
}


def git(repo, *args, timeout=30):
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        env={**os.environ, **GIT_ENV},
        check=False,
    )


def out(repo, *args):
    r = git(repo, *args)
    return r.stdout.strip() if r.returncode == 0 else ""


def default_branch(repo, remote):
    head = out(repo, "symbolic-ref", "--short", f"refs/remotes/{remote}/HEAD")
    if head:
        return head.split("/", 1)[1]
    for name in ("main", "master"):
        if out(repo, "rev-parse", "--verify", "-q", f"refs/remotes/{remote}/{name}"):
            return name
    return ""


def pull(repo):
    name = repo.name
    if not (repo / ".git").exists():
        return None
    branch = out(repo, "symbolic-ref", "--short", "HEAD")
    upstream = out(repo, "rev-parse", "--abbrev-ref", "@{u}")
    if not branch or not upstream:
        return {"repo": name, "action": "skip", "detail": "no branch or upstream"}
    remote = upstream.split("/", 1)[0]
    if branch != default_branch(repo, remote):
        return {"repo": name, "action": "skip", "detail": f"on {branch}"}
    fetched = git(repo, "fetch", "-q", remote, timeout=60)
    if fetched.returncode != 0:
        return {"repo": name, "action": "fail", "detail": "fetch failed"}
    counts = out(repo, "rev-list", "--left-right", "--count", "HEAD...@{u}").split()
    ahead, behind = (int(c) for c in counts) if len(counts) == 2 else (0, 0)
    if behind == 0:
        return {"repo": name, "action": "current", "detail": ""}
    if ahead:
        return {"repo": name, "action": "skip", "detail": f"diverged {ahead} ahead, {behind} behind {upstream}"}
    if out(repo, "status", "--porcelain", "--untracked-files=no"):
        return {"repo": name, "action": "skip", "detail": f"dirty, {behind} behind {upstream}"}
    before = out(repo, "rev-parse", "--short", "HEAD")
    merged = git(repo, "merge", "-q", "--ff-only", "@{u}")
    if merged.returncode != 0:
        return {"repo": name, "action": "fail", "detail": merged.stderr.strip()[:200]}
    after = out(repo, "rev-parse", "--short", "HEAD")
    return {"repo": name, "action": "pulled", "detail": f"{before}..{after} ({behind} commits)"}


def worker():
    results = []
    for repo in REPOS:
        try:
            r = pull(repo)
        except Exception as e:  # pylint: disable=broad-exception-caught
            r = {"repo": repo.name, "action": "fail", "detail": str(e)[:200]}
        if r:
            results.append(r)
    STATE.mkdir(parents=True, exist_ok=True)
    tmp = RESULTS.with_suffix(".tmp")
    tmp.write_text(json.dumps({"ts": time.time(), "results": results}))
    tmp.replace(RESULTS)
    stamp = time.strftime("%F %T")
    with open(LOG, "a", encoding="utf-8") as log:
        for r in results:
            if r["action"] != "current":
                log.write(f"{stamp} {r['repo']}: {r['action']} {r['detail']}\n")


def report():
    try:
        data = json.loads(RESULTS.read_text())
        RESULTS.unlink()
    except (OSError, ValueError):
        return
    lines = [
        f"  {r['repo']}: {r['action']} {r['detail']}".rstrip()
        for r in data.get("results", [])
        if r.get("action") != "current"
    ]
    if lines:
        print("repo autopull (last run):\n" + "\n".join(lines))


def due():
    try:
        return time.time() - STAMP.stat().st_mtime >= INTERVAL_S
    except FileNotFoundError:
        return True


def main():
    report()
    if not due():
        return
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        STAMP.touch()
        with open(LOG, "a", encoding="utf-8") as log:
            subprocess.Popen(  # pylint: disable=consider-using-with
                [sys.executable, str(Path(__file__).resolve()), "--run"],
                cwd=str(HOME),
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
            )
    except Exception:  # pylint: disable=broad-exception-caught
        pass


if __name__ == "__main__":
    if sys.argv[1:] == ["--run"]:
        worker()
    else:
        main()
