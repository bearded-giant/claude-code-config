#!/usr/bin/env python3
import json
import os
import platform
import subprocess
import sys
from pathlib import Path

LOG = Path.home() / ".claude/state/worktree_deps.log"
# a login shell carries the worktree functions and the node/pnpm toolchain (~/.claude-devbox.sh)
PREFIX = "prefix=$(wt_projects 2>/dev/null | awk -v b=\"$(dirname \"$1\")\" '$2 == b { print $1; exit }'); type wt_ensure_deps >/dev/null 2>&1 || exit 2; "
CHECK = PREFIX + 'wt_deps_current "$prefix" "$1"'
ENSURE = PREFIX + 'echo "$(date "+%F %T") $1"; wt_ensure_deps "$prefix" "$1" 2>&1 | tail -20; echo "$(date "+%F %T") done rc=${PIPESTATUS[0]}"'


def toplevel(cwd):
    r = subprocess.run(["git", "-C", cwd, "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=False)
    return r.stdout.strip() if r.returncode == 0 else ""


# box sessions start in worktrees the box never set up (clone script, discord start, carried lockfile changes)
def main():
    if platform.system() != "Linux":
        return
    try:
        event = json.load(sys.stdin)
    except ValueError:
        event = {}
    top = toplevel(event.get("cwd") or os.getcwd())
    if not top:
        return
    check = subprocess.run(["bash", "-lc", CHECK, "_", top], capture_output=True, timeout=30, check=False)
    if check.returncode != 1:
        return
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as log:
        subprocess.Popen(  # pylint: disable=consider-using-with
            ["bash", "-lc", ENSURE, "_", top],
            cwd=top,
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
        )
    msg = (
        f"Dependencies for {top} are missing or behind its lockfiles, so they are installing in the background "
        "(log: ~/.claude/state/worktree_deps.log, finished when it prints `done rc=0`). "
        "Check that line before running tests, builds or local tools here."
    )
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": msg}}))


if __name__ == "__main__":
    main()
