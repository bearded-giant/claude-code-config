#!/usr/bin/env python3
"""Inspect active and recent Gemini 4 background jobs (also usable in tmux status bars)."""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import time

STATE_FILE = (
    pathlib.Path(os.environ.get("CLAUDE_CONFIG_DIR", "~/.claude")).expanduser()
    / "state"
    / "gemini-jobs.json"
)


def main() -> None:
    parser = argparse.ArgumentParser(description="Check Gemini bridge background jobs.")
    parser.add_argument(
        "--tmux",
        action="store_true",
        help="Print compact count of running jobs for tmux status bar.",
    )
    parser.add_argument(
        "--limit", type=int, default=10, help="Number of recent jobs to display."
    )
    args = parser.parse_args()

    if not STATE_FILE.exists():
        if not args.tmux:
            print("No Gemini background jobs recorded yet.")
        return

    jobs = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    active = [
        j
        for j in jobs.values()
        if j.get("status") in ("queued", "in_progress", "running")
    ]

    if args.tmux:
        if active:
            print(f"G4:{len(active)}")
        return

    ordered = sorted(jobs.values(), key=lambda j: j.get("started_at", 0), reverse=True)[
        : args.limit
    ]

    for j in ordered:
        elapsed = int(
            (j.get("finished_at") or time.time()) - j.get("started_at", time.time())
        )
        print(
            f"[{j.get('status', '?'):9s}] {j.get('interaction_id')} "
            f"({j.get('model')}, {elapsed}s) -> {j.get('output_file')}"
        )


if __name__ == "__main__":
    main()
