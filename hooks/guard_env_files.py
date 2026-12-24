#!/usr/bin/env python3
"""
PreToolUse Guard Hook for Claude Code
Hook: PreToolUse (matcher: Read, Edit, Write, MultiEdit)

Gates .env-family files behind a prompt. Bash is not covered by the matcher, so
`cat .env` walks straight past this: a speed bump on tool-driven access, not a
security boundary.

A Write that creates a file git ignores passes: nothing is read, overwritten or
committable. A headless session has nobody to answer the prompt, so without this
it could never save a credential where the user asked for it.

MODE = "ask"   -> permissionDecision ask (a real prompt, if the harness honours
                  it under defaultMode bypassPermissions)
MODE = "block" -> legacy top-level decision, which bypassPermissions does not
                  override; use this if "ask" turns out to be advisory

NOTE: Uses only Python standard library (no external dependencies)
"""

import fnmatch
import json
import os
import subprocess
import sys

MODE = "ask"

ENV_PATTERNS = [".env", ".env.*", "*.env", ".envrc"]

# committed placeholders, secret-free by convention; prompting on them is noise
EXEMPT = {".env.example", ".env.sample", ".env.template", ".env.dist"}


def is_env_file(file_path: str) -> bool:
    name = os.path.basename(file_path)
    if name in EXEMPT:
        return False
    return any(fnmatch.fnmatch(name, pattern) for pattern in ENV_PATTERNS)


def is_ignored_new_file(file_path: str, tool_name: str) -> bool:
    if tool_name != "Write" or os.path.lexists(file_path):
        return False
    path = os.path.abspath(file_path)
    parent = os.path.dirname(path)
    while not os.path.isdir(parent):
        parent = os.path.dirname(parent)
    try:
        check = subprocess.run(
            ["git", "-C", parent, "check-ignore", "-q", "--", path],
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return check.returncode == 0


def payload(file_path: str, tool_name: str) -> dict:
    name = os.path.basename(file_path)
    if tool_name == "Read":
        reason = (
            f"{name} is an environment file and may hold secrets. "
            "Reading it puts its contents in the transcript."
        )
    else:
        reason = f"{name} is an environment file and may hold live credentials."
    if MODE == "block":
        return {"decision": "block", "reason": reason}
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "ask",
            "permissionDecisionReason": reason,
        }
    }


def main():
    try:
        input_data = json.load(sys.stdin)

        tool_input = input_data.get("tool_input", {})
        file_path = tool_input.get("file_path", "")
        if not file_path:
            return

        tool_name = input_data.get("tool_name", "")
        if is_env_file(file_path) and not is_ignored_new_file(file_path, tool_name):
            print(json.dumps(payload(file_path, tool_name)))

    except Exception:  # pylint: disable=broad-exception-caught
        pass


if __name__ == "__main__":
    main()
