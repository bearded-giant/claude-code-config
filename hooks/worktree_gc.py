#!/usr/bin/env python3
import os
import subprocess
import time
from pathlib import Path

CONFIGS = Path.home() / "dotfiles/shell/scripts/worktrees"
STATE = Path.home() / ".claude/state"
STAMP = STATE / "worktree_gc.stamp"
LOG = STATE / "worktree_gc.log"
INTERVAL_S = 1800

SCRIPT = (
    'for f in "$WT_CONFIGS"/wt-*.sh; do source "$f" >/dev/null 2>&1; done; '
    "wt_gc 2>&1 | grep -v ': keep,' | sed \"s/^/$(date '+%F %T') /\""
)


def due() -> bool:
    try:
        return time.time() - STAMP.stat().st_mtime >= INTERVAL_S
    except FileNotFoundError:
        return True


def main() -> None:
    if not CONFIGS.is_dir() or not due():
        return
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        STAMP.touch()
        env = {k: v for k, v in os.environ.items() if k != "TMUX"}
        env["WT_CONFIGS"] = str(CONFIGS)
        with open(LOG, "a", encoding="utf-8") as log:
            # cwd home: a gc process sitting in the session's worktree would read as a user of it
            subprocess.Popen(  # pylint: disable=consider-using-with
                ["/bin/bash", "-c", SCRIPT],
                cwd=str(Path.home()),
                env=env,
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
            )
    except Exception:  # pylint: disable=broad-exception-caught
        pass


if __name__ == "__main__":
    main()
