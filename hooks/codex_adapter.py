#!/usr/bin/env python3
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import agy_adapter as shared
import session_bundle
from _transcript import _decode_arg

STATES = {
    "SessionStart": "ready",
    "UserPromptSubmit": "submit",
    "PermissionRequest": "ask",
    "PostToolUse": "busy",
    "SubagentStart": "agent+",
    "SubagentStop": "agent-",
    "Stop": "ready",
    "Interrupt": "ready",
    "SessionEnd": "off",
}
HOOKS = {
    "SessionStart": (
        "workspace_session_hook ensure_personal_claude claude_context session_prime "
        "tasks_prime daily_note memory_ingest worktree_gc repo_autopull worktree_deps"
    ),
    "UserPromptSubmit": "standing_constraints giantmem_recall auto_mode",
    "SubagentStart": "subagent_context",
    "Stop": "debug_stop_check open_edges_gate doit_ref_gate created_links_gate auto_mode tasks_md_gate",
}


def patch_calls(command):
    sections = re.split(
        r"(?m)^\*\*\* (Add File|Update File|Delete File|Move to): ", command
    )
    for action, section in zip(sections[1::2], sections[2::2]):
        path, _, diff = section.partition("\n")
        lines = [line[1:] for line in diff.splitlines() if line.startswith("+")]
        write = action == "Add File"
        yield (
            "Write" if write else "Edit",
            {
                "file_path": path.strip(),
                "content" if write else "new_string": "\n".join(lines),
            },
        )


def tool_calls(data):
    name = data.get("tool_name", "")
    args = data.get("tool_input") or {}
    if name == "apply_patch":
        yield from patch_calls(args.get("command") or args.get("patch") or "")
    elif name == "exec_command":
        yield "Bash", {"command": args.get("cmd", "")}
    else:
        yield shared.translate_tool_call({"name": name, "args": args})


def routed_hooks(data, hooks=HOOKS):
    event = data["hook_event_name"]
    if event not in ("PreToolUse", "PostToolUse"):
        yield data, hooks.get(event, "").split()
        return
    for name, args in tool_calls(data):
        payload = {**data, "tool_name": name, "tool_input": args}
        hooks = ""
        if name in ("Edit", "Write", "MultiEdit"):
            hooks = (
                "guard_protected_paths guard_env_files claude_context"
                if event == "PreToolUse"
                else "live_index caveman_artifact_nudge code_comment_nudge handoff_stamp daily_note"
            )
        elif event == "PreToolUse" and (name == "Bash" or name.startswith("mcp__")):
            hooks = "artifact_gate voice_gate"
        elif event == "PostToolUse" and name == "Bash":
            hooks = "greptile_rereview daily_note handoff_stamp"
        yield payload, shared.filter_cmd_hooks(hooks.split(), payload)


def transcript_records(path):
    if not path or not Path(path).is_file():
        return
    with open(path, encoding="utf-8") as stream:
        for line in stream:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict) or entry.get("type") != "response_item":
                continue
            item = entry.get("payload") or {}
            kind = item.get("type")
            if kind == "message" and item.get("role") in ("assistant", "user"):
                role = item["role"]
                content = "\n".join(
                    part.get("text", "") for part in item.get("content", [])
                )
                if role == "user" and content.startswith("<environment_context>"):
                    continue
            elif kind in ("function_call", "custom_tool_call"):
                name = item.get("name", "")
                args = _decode_arg(item.get("arguments"))
                args = args if isinstance(args, dict) else {}
                if name in ("shell_command", "exec_command"):
                    name, args = (
                        "Bash",
                        {"command": args.get("cmd") or args.get("command", "")},
                    )
                role = "assistant"
                content = [
                    {
                        "type": "tool_use",
                        "id": item.get("call_id"),
                        "name": name,
                        "input": args,
                    }
                ]
            elif kind in ("function_call_output", "custom_tool_call_output"):
                role = "user"
                content = [
                    {
                        "type": "tool_result",
                        "tool_use_id": item.get("call_id"),
                        "content": item.get("output", ""),
                    }
                ]
            else:
                continue
            yield {
                "type": role,
                "timestamp": entry.get("timestamp"),
                "message": {"content": content},
            }


def dispatch(data, hooks=HOOKS):
    event = data["hook_event_name"]
    texts, reasons = [], []
    for payload, names in routed_hooks(data, hooks):
        raw = json.dumps(payload)
        for hook in names:
            chunk = shared.run_hook(hook, raw, data.get("cwd", ""))
            text, control = shared._extract_text_and_control(chunk)
            if text:
                texts.append(text)
            if control and control.get("decision") in (
                "block",
                "deny",
                "ask",
                "force_ask",
            ):
                reason = control.get("reason") or f"Blocked by {hook}"
                if event == "PreToolUse":
                    return {
                        "hookSpecificOutput": {
                            "hookEventName": event,
                            "permissionDecision": "deny",
                            "permissionDecisionReason": reason,
                        }
                    }
                reasons.append(reason)
    if event == "Stop" and reasons and not data.get("stop_hook_active"):
        return {"decision": "block", "reason": "\n\n".join(reasons)}
    if texts and event != "Stop":
        return {
            "hookSpecificOutput": {
                "hookEventName": event,
                "additionalContext": "\n\n".join(texts),
            }
        }
    return {}


def start_daemon():
    binary = Path.home() / ".local/bin/giantmem"
    if binary.is_file():
        try:
            subprocess.run(
                [str(binary), "daemon", "start"],
                capture_output=True,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass


def handle(data):
    if shared.is_tidelock_run(data):
        return {}
    event = data["hook_event_name"]
    data = {**data, "provider": "codex"}
    state = STATES.get(event)
    if event == "SessionStart":
        start_daemon()
    if event == "UserPromptSubmit":
        data["prompt"] = re.sub(
            r"^\$(auto|babysit)(?=\s|$)", r"/\1", data.get("prompt", "")
        )
    if event == "PreToolUse" and "request_user_input" in data.get("tool_name", ""):
        state = "ask"
    if event == "Stop":
        with tempfile.NamedTemporaryFile(mode="w", suffix=".jsonl") as stream:
            last = None
            for record in transcript_records(data.get("transcript_path")):
                print(json.dumps(record), file=stream)
                last = record["message"]["content"]
            final = data.get("last_assistant_message")
            if final and final != last:
                print(
                    json.dumps({"type": "assistant", "message": {"content": final}}),
                    file=stream,
                )
            stream.flush()
            result = dispatch({**data, "transcript_path": stream.name})
            sid, cwd = data.get("session_id", ""), data.get("cwd", "")
            if last is not None and cwd and session_bundle.SID.fullmatch(sid):
                try:
                    session_bundle.capture(
                        session_bundle.slug_from_cwd(cwd),
                        sid,
                        [],
                        True,
                        transcript=Path(stream.name),
                        provider="codex",
                        cwd=cwd,
                    )
                except (OSError, subprocess.SubprocessError):
                    pass
        if result.get("decision") == "block":
            return result
    else:
        result = dispatch(data)
    if state:
        model = re.sub(r"[^a-z0-9._-]+", "-", (data.get("model") or "").lower())[:32]
        shared.update_tmux(state, model, json.dumps(data), provider="codex")
    return result


if __name__ == "__main__":
    print(json.dumps(handle(json.load(sys.stdin))))
