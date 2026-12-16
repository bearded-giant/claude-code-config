#!/usr/bin/env python3
import fcntl
import json
import os
import platform
import shutil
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
CONFIG_REPO = HOME / "dev/claude-code-config"
BOX = os.environ.get("VPS_HOST", "devbox")
STATE = HOME / ".claude/state"
STAMP = STATE / "repo_autopull.stamp"
RESULTS = STATE / "repo_autopull.json"
LOG = STATE / "repo_autopull.log"
LOCK = STATE / "repo_autopull.lock"
INTERVAL_S = 600
KEEP = 20
LABEL = "repo-autopull"
SYSTEMD_DIR = HOME / ".config/systemd/user"
LAUNCHD_DIR = HOME / "Library/LaunchAgents"
LAUNCHD_ID = f"com.beardedgiant.{LABEL}"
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


def machine_local(repo):
    try:
        lines = (repo / ".carry-skip").read_text(encoding="utf-8").splitlines()
    except OSError:
        return set()
    return {s for s in (line.strip() for line in lines) if s and not s.startswith("#")}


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
    local = machine_local(repo)
    changed = [line[3:] for line in git(repo, "status", "--porcelain", "--untracked-files=no").stdout.splitlines()]
    if any(p not in local for p in changed):
        return {"repo": name, "action": "skip", "detail": f"dirty, {behind} behind {upstream}"}
    before = out(repo, "rev-parse", "--short", "HEAD")
    # each machine rewrites its .carry-skip files; they step aside for the merge and come back after it
    kept = {p: (repo / p).read_bytes() for p in changed if (repo / p).is_file()}
    try:
        if kept:
            git(repo, "checkout", "--", *kept)
        merged = git(repo, "merge", "-q", "--ff-only", "@{u}")
    finally:
        for p, data in kept.items():
            (repo / p).write_bytes(data)
    if merged.returncode != 0:
        return {"repo": name, "action": "fail", "detail": merged.stderr.strip()[:200]}
    after = out(repo, "rev-parse", "--short", "HEAD")
    detail = f"{before}..{after} ({behind} commits){restow(repo)}"
    return {"repo": name, "action": "pulled", "detail": detail}


# a pull can add top-level entries that ~/.claude only gets once stow links them
def restow(repo):
    if repo != CONFIG_REPO or not shutil.which("stow"):
        return ""
    r = subprocess.run(
        ["stow", "--restow", "-d", str(repo.parent), "-t", str(HOME / ".claude"), repo.name],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return "" if r.returncode == 0 else f", restow failed: {r.stderr.strip()[:200]}"


def unreported():
    try:
        return json.loads(RESULTS.read_text()).get("results", [])
    except (OSError, ValueError):
        return []


def worker():
    STATE.mkdir(parents=True, exist_ok=True)
    with open(LOCK, "w", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return
        STAMP.touch()
        results = []
        for repo in REPOS:
            try:
                r = pull(repo)
            except Exception as e:  # pylint: disable=broad-exception-caught
                r = {"repo": repo.name, "action": "fail", "detail": str(e)[:200]}
            if r and r["action"] != "current":
                results.append(r)
        if results:
            merged = (unreported() + results)[-KEEP:]
            tmp = RESULTS.with_suffix(".tmp")
            tmp.write_text(json.dumps({"ts": time.time(), "results": merged}))
            tmp.replace(RESULTS)
            stamp = time.strftime("%F %T")
            with open(LOG, "a", encoding="utf-8") as log:
                for r in results:
                    log.write(f"{stamp} {r['repo']}: {r['action']} {r['detail']}\n")
    try:
        ensure_timer()
    except Exception:  # pylint: disable=broad-exception-caught
        pass


def run_cmd():
    return [sys.executable, str(Path(__file__).resolve()), "--run"]


def ensure_timer():
    if platform.system() == "Darwin":
        plist = LAUNCHD_DIR / f"{LAUNCHD_ID}.plist"
        if plist.exists():
            return
        args = "".join(f"<string>{a}</string>" for a in run_cmd())
        LAUNCHD_DIR.mkdir(parents=True, exist_ok=True)
        plist.write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
            '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
            f'<plist version="1.0"><dict><key>Label</key><string>{LAUNCHD_ID}</string>'
            f"<key>ProgramArguments</key><array>{args}</array>"
            f"<key>StartInterval</key><integer>{INTERVAL_S}</integer>"
            f"<key>StandardOutPath</key><string>{LOG}</string>"
            f"<key>StandardErrorPath</key><string>{LOG}</string>"
            "</dict></plist>\n"
        )
        subprocess.run(
            ["launchctl", "bootstrap", f"gui/{os.getuid()}", str(plist)],
            capture_output=True,
            check=False,
        )
        return
    if not shutil.which("systemctl"):
        return
    timer = SYSTEMD_DIR / f"{LABEL}.timer"
    if timer.exists():
        return
    SYSTEMD_DIR.mkdir(parents=True, exist_ok=True)
    (SYSTEMD_DIR / f"{LABEL}.service").write_text(
        "[Unit]\nDescription=fast-forward own repos\n\n[Service]\nType=oneshot\n"
        f"ExecStart={' '.join(run_cmd())}\n"
    )
    timer.write_text(
        "[Unit]\nDescription=fast-forward own repos\n\n[Timer]\n"
        f"OnBootSec=2min\nOnUnitActiveSec={INTERVAL_S // 60}min\n\n"
        "[Install]\nWantedBy=timers.target\n"
    )
    for args in (["daemon-reload"], ["enable", "--now", f"{LABEL}.timer"]):
        subprocess.run(["systemctl", "--user", *args], capture_output=True, check=False)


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
                run_cmd(),
                cwd=str(HOME),
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
            )
    except Exception:  # pylint: disable=broad-exception-caught
        pass


# the box's timer would take up to INTERVAL_S to see a push; this pulls it there now
def box_pull(event):
    if platform.system() != "Darwin":
        return False
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from greptile_rereview import push_dir  # pylint: disable=import-outside-toplevel

    command = (event.get("tool_input") or {}).get("command", "")
    d = push_dir(command, event.get("cwd") or os.getcwd())
    top = out(Path(d), "rev-parse", "--show-toplevel") if d else ""
    if not top or Path(top).resolve() not in {r.resolve() for r in REPOS}:
        return False
    STATE.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as log:
        log.write(f"{time.strftime('%F %T')} {Path(top).name}: push, pulling on {BOX}\n")
        log.flush()
        subprocess.Popen(  # pylint: disable=consider-using-with
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", BOX, "python3 ~/.claude/hooks/repo_autopull.py --run"],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
        )
    return True


if __name__ == "__main__":
    if sys.argv[1:] == ["--run"]:
        worker()
    elif sys.argv[1:] == ["--push"]:
        try:
            box_pull(json.load(sys.stdin))
        except Exception:  # pylint: disable=broad-exception-caught
            pass
    else:
        main()
