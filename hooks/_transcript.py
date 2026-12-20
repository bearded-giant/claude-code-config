from __future__ import annotations

import json
import os


def _decode_arg(val):
    if isinstance(val, str):
        try:
            return json.loads(val)
        except ValueError:
            return val
    return val


def normalize_agy_tool_call(call: dict) -> tuple[str, dict]:
    name = call.get("name") or ""
    raw_args = call.get("args") or {}
    args = (
        {k: _decode_arg(v) for k, v in raw_args.items()}
        if isinstance(raw_args, dict)
        else {}
    )
    if name == "run_command":
        return "Bash", {"command": args.get("CommandLine") or ""}
    if name == "read_file":
        return "Read", {"file_path": args.get("Path") or ""}
    if name == "write_file":
        return "Write", {
            "file_path": args.get("Path") or "",
            "content": args.get("Content") or "",
        }
    if name == "edit_file":
        out = {"file_path": args.get("Path") or ""}
        if "Replacement" in args:
            out["new_string"] = args["Replacement"]
        if isinstance(args.get("Edits"), list):
            out["edits"] = [
                {
                    "old_string": e.get("Target", ""),
                    "new_string": e.get("Replacement", ""),
                }
                for e in args["Edits"]
                if isinstance(e, dict)
            ]
        return ("MultiEdit" if "edits" in out else "Edit"), out
    if name == "ask_question":
        return "AskUserQuestion", args
    if name == "schedule":
        return "CronCreate", args
    if name == "call_mcp_tool":
        server = args.get("ServerName") or ""
        tool = args.get("ToolName") or ""
        mcp_args = args.get("Arguments")
        return f"mcp__{server}__{tool}", (
            mcp_args if isinstance(mcp_args, dict) else {}
        )
    return name, args


def last_assistant_text(transcript_path: str) -> str:
    texts: list[str] = []
    try:
        with open(os.path.expanduser(transcript_path), encoding="utf-8") as fh:
            for line in fh:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(entry, dict):
                    continue
                kind = entry.get("type")
                if kind in ("user", "USER_INPUT", "GENERIC"):
                    texts = []
                elif kind == "assistant":
                    content = (entry.get("message") or {}).get("content")
                    if isinstance(content, str):
                        texts.append(content)
                    elif isinstance(content, list):
                        texts.extend(
                            c.get("text", "")
                            for c in content
                            if isinstance(c, dict) and c.get("type") == "text"
                        )
                elif kind == "PLANNER_RESPONSE":
                    content = entry.get("content")
                    if isinstance(content, str) and content:
                        # reset on each standalone planner response (e.g. Stop retry) so only the latest reply is checked
                        texts = [content]
    except OSError:
        return ""
    return "\n".join(t for t in texts if t)


def is_agy_prompt(rec: dict) -> bool:
    return rec.get("type") == "USER_INPUT"


def agy_records_to_claude_like(records: list[dict]) -> list[dict]:
    # pair sequential GENERIC tool outputs back to the preceding PLANNER_RESPONSE tool_calls
    out: list[dict] = []
    pending: list[tuple[str, str, dict]] = []
    seq = 0
    for rec in records:
        kind = rec.get("type")
        ts = rec.get("created_at") or rec.get("timestamp") or ""
        if kind == "USER_INPUT":
            pending = []
            out.append(
                {
                    "type": "user",
                    "timestamp": ts,
                    "message": {"content": rec.get("content") or ""},
                }
            )
        elif kind == "PLANNER_RESPONSE":
            blocks: list[dict] = []
            content = rec.get("content")
            if isinstance(content, str) and content:
                blocks.append({"type": "text", "text": content})
            pending = []
            for tc in rec.get("tool_calls") or []:
                if not isinstance(tc, dict):
                    continue
                seq += 1
                tid = f"agy_{seq}"
                name, inp = normalize_agy_tool_call(tc)
                blocks.append(
                    {"type": "tool_use", "id": tid, "name": name, "input": inp}
                )
                pending.append((tid, name, inp))
            if blocks:
                out.append(
                    {
                        "type": "assistant",
                        "timestamp": ts,
                        "message": {"content": blocks},
                    }
                )
        elif kind == "GENERIC" and pending:
            tid, _, _ = pending.pop(0)
            out.append(
                {
                    "type": "user",
                    "timestamp": ts,
                    "message": {
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": tid,
                                "content": rec.get("content") or "",
                                "is_error": rec.get("status") == "ERROR",
                            }
                        ]
                    },
                }
            )
    return out
