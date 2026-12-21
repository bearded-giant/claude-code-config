from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "codex_babysit_loop", REPO / "scripts/codex_babysit_loop.py"
)
assert SPEC and SPEC.loader
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)


def test_tick_queues_only_a_change_with_its_poll_line(monkeypatch):
    calls = []

    def fake(cmd, **_):
        calls.append(cmd)
        out = POLL_LINE if cmd[1] == str(mod.POLL) else ""
        return subprocess.CompletedProcess(cmd, 0, stdout=out)

    monkeypatch.setattr(mod.subprocess, "run", fake)
    POLL_LINE = "idle demo#1: no change since 10:00 (tick 1/6)\n"
    assert mod.tick("https://x/pull/1", "T1").startswith("idle")
    assert len(calls) == 1
    POLL_LINE = "changed demo#1: head a->b\n"
    mod.tick("https://x/pull/1", "T1")
    queue = calls[-1]
    assert queue[:4] == ["codex", "queue", "--thread", "T1"]
    assert queue[5] == "$babysit https://x/pull/1\nPoll: changed demo#1: head a->b"
    assert "--resume" in queue


def test_start_once_then_stop(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(mod, "STATE", tmp_path / ".codex" / "babysit-loops")
    target = "https://x/pull/2"
    first = mod.start(target, "T2", 3600, 1)
    assert first.startswith("babysit loop started")
    pidfile, _ = mod.paths(target)
    pid = int(pidfile.read_text())
    for _ in range(50):
        if mod.alive(pidfile):
            break
        time.sleep(0.05)
    assert mod.alive(pidfile) == pid
    assert "already running" in mod.start(target, "T2", 3600, 1)
    assert mod.stop(target).startswith("babysit loop stopped")
    os.waitpid(pid, 0)
    assert not pidfile.exists()
    assert mod.stop(target).startswith("no babysit loop running")


def test_needs_a_thread(monkeypatch):
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    res = subprocess.run(
        [sys.executable, str(REPO / "scripts/codex_babysit_loop.py"), "x"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 2 and "CODEX_THREAD_ID" in res.stderr
