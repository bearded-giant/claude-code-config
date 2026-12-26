#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from pathlib import Path

import agy_adapter as shared
import claude_context
import codex_adapter as codex

TOOLS = {
    "shell": "Bash",
    "read": "Read",
    "write": "Write",
    "edit": "Edit",
    "glob": "Glob",
    "grep": "Grep",
    "webfetch": "WebFetch",
    "websearch": "WebSearch",
    "question": "AskUserQuestion",
    "skill": "Skill",
    "subagent": "Agent",
}
KEYS = {
    "filePath": "file_path",
    "oldString": "old_string",
    "newString": "new_string",
    "replaceAll": "replace_all",
}
HOOKS = {
    **codex.HOOKS,
    "SessionStart": " ".join(
        hook for hook in codex.HOOKS["SessionStart"].split() if hook != "claude_context"
    ),
}


def config_dir():
    return Path(
        os.environ.get("OPENCODE_CONFIG_DIR") or Path.home() / ".config/opencode"
    )


def servers():
    try:
        names = json.loads((config_dir() / "opencode.jsonc").read_text())["mcp"][
            "servers"
        ]
    except (OSError, ValueError, KeyError, TypeError):
        return []
    return sorted(names, key=len, reverse=True)


def flat(value):
    return re.sub(r"[^A-Za-z0-9]", "_", value)


def translate(name, args):
    if name == "patch":
        return "apply_patch", {
            "command": args.get("patchText") or args.get("patch") or ""
        }
    if name in TOOLS:
        return TOOLS[name], {KEYS.get(key, key): value for key, value in args.items()}
    mapped, args = shared.translate_tool_call({"name": name, "args": args})
    if mapped == name:
        for server in servers():
            if flat(name).startswith(flat(server) + "_"):
                return f"mcp__{server}__{name[len(server) + 1 :]}", args
    return mapped, args


def startup_context(data):
    cwd = Path(data.get("cwd") or os.getcwd()).resolve()
    # opencode loads CLAUDE.md itself in every directory that has no AGENTS.md
    native = {
        os.path.realpath(folder / "CLAUDE.md")
        for folder in (cwd, *cwd.parents)
        if not (folder / "AGENTS.md").exists()
    }
    return claude_context.build_startup_context(
        str(cwd),
        data.get("session_id") or "",
        global_reals=claude_context._global_claude_realpaths() | native,
    )


def records(data):
    for item in data.get("transcript") or []:
        stamp = item.get("at")
        if "prompt" in item:
            yield {
                "type": "user",
                "timestamp": stamp,
                "message": {"content": item["prompt"]},
            }
            continue
        name, args = translate(item.get("tool") or "", item.get("input") or {})
        calls = (
            codex.patch_calls(args["command"])
            if name == "apply_patch"
            else [(name, args)]
        )
        for index, (call, call_args) in enumerate(calls):
            call_id = f"{item.get('id')}-{index}"
            yield {
                "type": "assistant",
                "timestamp": stamp,
                "message": {
                    "content": [
                        {
                            "type": "tool_use",
                            "id": call_id,
                            "name": call,
                            "input": call_args,
                        }
                    ]
                },
            }
            yield {
                "type": "user",
                "timestamp": stamp,
                "message": {
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": call_id,
                            "content": item.get("output") or "",
                        }
                    ]
                },
            }
    final = data.get("last_assistant_message")
    if final:
        yield {"type": "assistant", "message": {"content": final}}


def handle(data) -> dict:
    if shared.is_tidelock_run(data):
        return {}
    event = data["hook_event_name"]
    data = {**data, "provider": "opencode"}
    if event in ("PreToolUse", "PostToolUse"):
        data["tool_name"], data["tool_input"] = translate(
            data.get("tool_name") or "", data.get("tool_input") or {}
        )
    if event == "SessionStart":
        codex.start_daemon()
        result: dict = codex.dispatch(data, HOOKS)
        context = startup_context(data)
        if context:
            output: dict = result.setdefault(
                "hookSpecificOutput", {"hookEventName": event}
            )
            output["additionalContext"] = "\n\n".join(
                filter(None, (context, output.get("additionalContext")))
            )
        return result
    if event == "Stop":
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl") as stream:
            for record in records(data):
                print(json.dumps(record), file=stream)
            stream.flush()
            return codex.dispatch({**data, "transcript_path": stream.name}, HOOKS)
    return codex.dispatch(data, HOOKS)


if __name__ == "__main__":
    print(json.dumps(handle(json.load(sys.stdin))))
