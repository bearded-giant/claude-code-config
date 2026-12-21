#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

POLL = Path(__file__).with_name("babysit_poll.py")
STATE = Path.home() / ".codex" / "babysit-loops"


def paths(target: str) -> tuple[Path, Path]:
    key = hashlib.sha1(target.encode()).hexdigest()[:16]
    return STATE / f"{key}.pid", STATE / f"{key}.log"


def alive(pidfile: Path) -> int | None:
    try:
        pid = int(pidfile.read_text().strip())
        os.kill(pid, 0)
    except (OSError, ValueError):
        return None
    # a reused pid must never be signalled
    cmd = subprocess.run(
        ["ps", "-p", str(pid), "-o", "command="],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    return pid if Path(__file__).name in cmd else None


def tick(target: str, thread: str) -> str:
    line = subprocess.run(
        [sys.executable, str(POLL), target],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    ).stdout.strip()
    if line.startswith("changed"):
        # the poll line rides along: a later poll inside $babysit would read the change as idle
        subprocess.run(
            [
                "codex",
                "queue",
                "--thread",
                thread,
                "--message",
                f"$babysit {target}\nPoll: {line}",
                "--resume",
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    return line


def run(target: str, thread: str, interval: int, hours: float) -> None:
    pidfile, _ = paths(target)
    end = time.time() + hours * 3600
    while True:
        time.sleep(interval)
        if time.time() > end or alive(pidfile) != os.getpid():
            break
        print(time.strftime("%Y-%m-%d %H:%M"), tick(target, thread), flush=True)
    if alive(pidfile) == os.getpid():
        pidfile.unlink(missing_ok=True)


def start(target: str, thread: str, interval: int, hours: float) -> str:
    pidfile, log = paths(target)
    pid = alive(pidfile)
    if pid:
        return f"babysit loop already running for {target} (pid {pid})"
    STATE.mkdir(parents=True, exist_ok=True)
    with open(log, "a", encoding="utf-8") as out:
        proc = subprocess.Popen(
            [
                sys.executable,
                str(Path(__file__).resolve()),
                "--run",
                "--thread",
                thread,
                "--interval",
                str(interval),
                "--max-hours",
                str(hours),
                target,
            ],
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=out,
            start_new_session=True,
        )
    pidfile.write_text(str(proc.pid))
    return f"babysit loop started for {target}: pid {proc.pid}, every {interval}s for up to {hours:g}h, log {log}"


def stop(target: str) -> str:
    pidfile, _ = paths(target)
    pid = alive(pidfile)
    pidfile.unlink(missing_ok=True)
    if not pid:
        return f"no babysit loop running for {target}"
    os.kill(pid, signal.SIGTERM)
    return f"babysit loop stopped for {target} (pid {pid})"


def main() -> int:
    p = argparse.ArgumentParser(
        description="Codex has no scheduler: poll a babysat MR/PR and queue $babysit into the Codex thread when it changes."
    )
    p.add_argument("target", nargs="?", default="", help="worktree path or MR/PR url")
    p.add_argument("--thread", default=os.environ.get("CODEX_THREAD_ID", ""))
    p.add_argument("--interval", type=int, default=300)
    p.add_argument("--max-hours", type=float, default=72)
    p.add_argument("--stop", action="store_true")
    p.add_argument("--run", action="store_true", help=argparse.SUPPRESS)
    a = p.parse_args()
    target = a.target.strip() or os.getcwd()
    if a.stop:
        print(stop(target))
        return 0
    if not a.thread:
        print(
            "no Codex thread: pass --thread or run inside Codex (CODEX_THREAD_ID)",
            file=sys.stderr,
        )
        return 2
    if a.run:
        run(target, a.thread, a.interval, a.max_hours)
        return 0
    print(start(target, a.thread, a.interval, a.max_hours))
    return 0


if __name__ == "__main__":
    sys.exit(main())
