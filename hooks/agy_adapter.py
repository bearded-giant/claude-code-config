#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
from contextlib import redirect_stdout, suppress
from pathlib import Path

HOOKS = Path(__file__).resolve().parent
PROMPT_STATE_DIR = Path(os.environ.get("TMPDIR", "/tmp")) / "agy-prompt-state"
NUDGE_QUEUE_DIR = Path(os.environ.get("TMPDIR", "/tmp")) / "agy-hook-queue"

VOICE_MCP_SUFFIXES = {
    "slack_send_message": "mcp__plugin_slack_slack__slack_send_message",
    "slack_send_message_draft": "mcp__plugin_slack_slack__slack_send_message_draft",
    "slack_schedule_message": "mcp__plugin_slack_slack__slack_schedule_message",
    "addCommentToJiraIssue": "mcp__plugin_kai_atlassian__addCommentToJiraIssue",
}

DECISION_RANK = {"allow": 1, "ask": 2, "force_ask": 3, "deny": 4}


def _load_sibling(name: str):
    spec = importlib.util.spec_from_file_location(f"_agy_{name}", HOOKS / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _safe_id(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "", value or "") or "global"


def _git_branch_fast(cwd: str) -> str:
    if not cwd:
        return ""
    cur = Path(cwd)
    for parent in (cur, *cur.parents):
        dotgit = parent / ".git"
        if not dotgit.exists():
            continue
        head_file = dotgit / "HEAD"
        if dotgit.is_file():
            try:
                raw = dotgit.read_text(encoding="utf-8").strip()
            except OSError:
                return ""
            if raw.startswith("gitdir:"):
                gdir = Path(raw.split(":", 1)[1].strip())
                if not gdir.is_absolute():
                    gdir = (parent / gdir).resolve()
                head_file = gdir / "HEAD"
        try:
            head = head_file.read_text(encoding="utf-8").strip()
        except OSError:
            return ""
        if head.startswith("ref: refs/heads/"):
            return head[len("ref: refs/heads/") :]
        return ""
    return ""


def is_tidelock_run(data: dict) -> bool:
    if os.environ.get("TIDELOCK_RUN"):
        return True
    paths = [data.get("cwd") or ""]
    ws = data.get("workspacePaths")
    if isinstance(ws, list):
        paths.extend(str(p) for p in ws if p)
    for p in paths:
        if "/.claude/worktrees/" in p.replace("\\", "/"):
            return True
    return _git_branch_fast(data.get("cwd") or "").startswith("tidelock/")


def normalize_model_label(model_name: str) -> str:
    raw = (model_name or "").strip().lower()
    if not raw or raw == "auto":
        return ""
    for token in (
        "neon",
        "carbon",
        "argon",
        "hydrogen",
        "flash",
        "pro",
        "opus",
        "sonnet",
        "haiku",
    ):
        if token in raw:
            return token
    return re.sub(r"[^a-z0-9._-]+", "-", raw).strip("-")[:24]


def translate_tool_call(tool_call: dict) -> tuple[str, dict]:
    name = tool_call.get("name") or ""
    args = tool_call.get("args")
    args = args if isinstance(args, dict) else {}
    if name == "read_file":
        return "Read", {"file_path": args.get("Path") or ""}
    if name == "write_file":
        return "Write", {
            "file_path": args.get("Path") or "",
            "content": args.get("Content") or "",
        }
    if name == "edit_file":
        out: dict = {"file_path": args.get("Path") or ""}
        if "Replacement" in args:
            out["new_string"] = args.get("Replacement") or ""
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
    if name == "run_command":
        return "Bash", {"command": args.get("CommandLine") or ""}
    if name == "ask_question":
        return "AskUserQuestion", args
    if name == "call_mcp_tool":
        server = args.get("ServerName") or ""
        tool = args.get("ToolName") or ""
        mcp_args = args.get("Arguments")
        mcp_args = mcp_args if isinstance(mcp_args, dict) else {}
        mapped = VOICE_MCP_SUFFIXES.get(tool) or f"mcp__{server}__{tool}"
        return mapped, mcp_args
    for suffix, claude_name in VOICE_MCP_SUFFIXES.items():
        if name == suffix or name.endswith((f"_{suffix}", f"__{suffix}")):
            return claude_name, args
    return name, args


def to_claude_payload(event: str, data: dict) -> dict:
    cwd = data.get("cwd") or ""
    if not cwd:
        ws = data.get("workspacePaths")
        if isinstance(ws, list) and ws:
            cwd = str(ws[0])
    conv_id = data.get("conversationId") or ""
    transcript_path = data.get("transcriptPath") or ""
    if not transcript_path and conv_id:
        transcript_path = str(
            Path.home()
            / ".gemini"
            / "antigravity-cli"
            / "brain"
            / conv_id
            / ".system_generated"
            / "logs"
            / "transcript.jsonl"
        )
    claude_event = "UserPromptSubmit" if event == "PreInvocation" else event
    payload: dict = {
        "session_id": conv_id,
        "provider": "agy",
        "cwd": cwd,
        "transcript_path": transcript_path,
        "hook_event_name": claude_event,
        "prompt": data.get("lastUserInput") or "",
        "stop_hook_active": bool(data.get("continuationActive"))
        or int(data.get("executionNum") or 0) > 1,
        "source": "startup" if event == "SessionStart" else "",
    }
    tc = data.get("toolCall")
    if isinstance(tc, dict):
        tool_name, tool_input = translate_tool_call(tc)
        payload["tool_name"] = tool_name
        payload["tool_input"] = tool_input
        if data.get("error"):
            payload["tool_response"] = {"error": data["error"]}
    return payload


def is_new_user_prompt(conv_id: str, prompt: str) -> bool:
    if not prompt:
        return False
    digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16]
    state_file = PROMPT_STATE_DIR / f"{_safe_id(conv_id)}.json"
    try:
        prev = json.loads(state_file.read_text(encoding="utf-8")).get("digest", "")
    except (OSError, ValueError):
        prev = ""
    if prev == digest:
        return False
    try:
        PROMPT_STATE_DIR.mkdir(parents=True, exist_ok=True)
        state_file.write_text(json.dumps({"digest": digest}), encoding="utf-8")
    except OSError:
        pass
    return True


def is_new_turn(conv_id: str, agy_data: dict, prompt: str) -> bool:
    if "invocationNum" in agy_data or "initialNumSteps" in agy_data:
        if int(agy_data.get("invocationNum") or 0) > 0:
            return False
        step = agy_data.get("initialNumSteps")
        key = f"{step}:{prompt}" if step is not None else prompt
        return is_new_user_prompt(conv_id, key)
    return is_new_user_prompt(conv_id, prompt)


def enqueue_nudge(conv_id: str, text: str) -> None:
    if not text.strip():
        return
    try:
        NUDGE_QUEUE_DIR.mkdir(parents=True, exist_ok=True)
        qfile = NUDGE_QUEUE_DIR / f"{_safe_id(conv_id)}.jsonl"
        with open(qfile, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"text": text.strip()}) + "\n")
    except OSError:
        pass


def drain_nudges(conv_id: str) -> list[str]:
    qfile = NUDGE_QUEUE_DIR / f"{_safe_id(conv_id)}.jsonl"
    if not qfile.exists():
        return []
    items: list[str] = []
    try:
        lines = qfile.read_text(encoding="utf-8").splitlines()
        qfile.unlink(missing_ok=True)
        for line in lines:
            try:
                obj = json.loads(line)
                if isinstance(obj, dict) and obj.get("text"):
                    items.append(obj["text"])
            except ValueError:
                continue
    except OSError:
        pass
    return items


def run_hook(name: str, claude_raw: str, cwd: str = "") -> str:
    buf = io.StringIO()
    saved_stdin = sys.stdin
    saved_cwd = os.getcwd()
    saved_project_dir = os.environ.get("CLAUDE_PROJECT_DIR")
    try:
        if cwd:
            os.environ["CLAUDE_PROJECT_DIR"] = cwd
            if os.path.isdir(cwd):
                os.chdir(cwd)
        mod = _load_sibling(name)
        sys.stdin = io.StringIO(claude_raw)
        with redirect_stdout(buf):
            mod.main()
    except BaseException:  # noqa: BLE001
        with suppress(Exception):
            _load_sibling("_giantmem_log").log_exception(f"agy_adapter:{name}")
    finally:
        sys.stdin = saved_stdin
        with suppress(OSError):
            os.chdir(saved_cwd)
        if saved_project_dir is None:
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
        else:
            os.environ["CLAUDE_PROJECT_DIR"] = saved_project_dir
    return buf.getvalue().strip()


def _extract_text_and_control(chunk: str) -> tuple[str, dict | None]:
    if not chunk:
        return "", None
    try:
        obj = json.loads(chunk)
    except ValueError:
        return chunk, None
    if not isinstance(obj, dict):
        return chunk, None
    hso = obj.get("hookSpecificOutput")
    if isinstance(hso, dict):
        if "permissionDecision" in hso:
            return "", {
                "decision": hso.get("permissionDecision"),
                "reason": hso.get("permissionDecisionReason") or "",
            }
        parts = []
        if isinstance(obj.get("systemMessage"), str) and obj["systemMessage"].strip():
            parts.append(obj["systemMessage"].strip())
        ctx = hso.get("additionalContext")
        if isinstance(ctx, str) and ctx.strip():
            parts.append(ctx.strip())
        if parts or set(hso) <= {"hookEventName", "additionalContext", "sessionTitle"}:
            return "\n\n".join(parts), None
    if "decision" in obj:
        return "", obj
    return "", None


def update_tmux(
    state: str, model_label: str, stdin_raw: str = "", provider: str = "agy"
) -> None:
    if not state or not os.environ.get("TMUX_PANE"):
        return
    env = dict(os.environ)
    env["CLAUDE_HARNESS_LABEL"] = provider
    if model_label:
        env["CLAUDE_MODEL_LABEL"] = model_label
    try:
        subprocess.run(
            ["bash", str(HOOKS / "claude_tmux_state.sh"), state],
            input=stdin_raw,
            text=True,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def filter_cmd_hooks(hooks: list[str], payload: dict) -> list[str]:
    if payload.get("tool_name") != "Bash":
        return hooks
    cmd = (payload.get("tool_input") or {}).get("command", "")
    selected: list[str] = []
    for h in hooks:
        if h == "greptile_rereview" and not ("git" in cmd and "push" in cmd):
            continue
        if h == "daily_note" and not ("note.py" in cmd and "new" in cmd):
            continue
        if h == "handoff_stamp" and "handoffs/" not in cmd:
            continue
        if h == "voice_gate" and not any(tok in cmd for tok in ("glab", "gh ", "curl")):
            continue
        if h == "artifact_gate" and not any(
            tok in cmd for tok in ("art publish", "art import", "import.ts")
        ):
            continue
        selected.append(h)
    return selected


def handle(
    event: str, hook_names: list[str], agy_data: dict, tmux_state: str = ""
) -> dict:
    if is_tidelock_run(agy_data):
        return {"decision": "allow"} if event == "PreToolUse" else {}

    conv_id = agy_data.get("conversationId") or "global"
    model_label = normalize_model_label(agy_data.get("modelName") or "")
    claude_payload = to_claude_payload(event, agy_data)
    cwd = claude_payload.get("cwd") or ""
    claude_raw = json.dumps(claude_payload)

    if event == "SessionStart":
        texts = []
        for h in hook_names:
            text, _ = _extract_text_and_control(run_hook(h, claude_raw, cwd))
            if text:
                texts.append(text)
        update_tmux(tmux_state, model_label, claude_raw)
        if not texts:
            return {}
        return {
            "injectSteps": [{"systemMessage": {"systemMessage": "\n\n".join(texts)}}]
        }

    if event == "PreInvocation":
        texts = drain_nudges(conv_id)
        new_prompt = is_new_turn(conv_id, agy_data, claude_payload.get("prompt", ""))
        if new_prompt:
            for h in hook_names:
                text, _ = _extract_text_and_control(run_hook(h, claude_raw, cwd))
                if text:
                    texts.append(text)
            update_tmux(tmux_state, model_label, claude_raw)
        if not texts:
            return {}
        return {
            "injectSteps": [{"systemMessage": {"systemMessage": "\n\n".join(texts)}}]
        }

    if event == "PreToolUse":
        update_tmux(tmux_state, model_label, claude_raw)
        best_decision = ""
        reasons: list[str] = []
        nudges: list[str] = []
        for h in filter_cmd_hooks(hook_names, claude_payload):
            if h == "claude_context" and best_decision not in ("", "allow"):
                continue
            text, ctrl = _extract_text_and_control(run_hook(h, claude_raw, cwd))
            if text:
                nudges.append(text)
            if not ctrl:
                continue
            dec = ctrl.get("decision") or ""
            if dec == "block":
                dec = "deny"
            if dec not in DECISION_RANK:
                continue
            if not best_decision or DECISION_RANK[dec] > DECISION_RANK[best_decision]:
                best_decision = dec
            reason = (ctrl.get("reason") or "").strip()
            if reason:
                reasons.append(reason)
        if not best_decision or best_decision == "allow":
            for n in nudges:
                enqueue_nudge(conv_id, n)
        if not best_decision:
            return {"decision": "allow"}
        out: dict = {"decision": best_decision}
        if reasons:
            out["reason"] = "\n\n".join(reasons)
        return out

    if event == "PostToolUse":
        for h in filter_cmd_hooks(hook_names, claude_payload):
            text, _ = _extract_text_and_control(run_hook(h, claude_raw, cwd))
            if text:
                enqueue_nudge(conv_id, text)
        update_tmux(tmux_state, model_label, claude_raw)
        return {}

    if event == "Stop":
        term = agy_data.get("terminationReason") or "NO_TOOL_CALL"
        if term != "NO_TOOL_CALL":
            update_tmux(tmux_state, model_label, claude_raw)
            return {}
        reasons = []
        for h in hook_names:
            _, ctrl = _extract_text_and_control(run_hook(h, claude_raw, cwd))
            if ctrl and ctrl.get("decision") == "block":
                reason = (ctrl.get("reason") or "").strip()
                if reason:
                    reasons.append(reason)
        if reasons:
            return {"decision": "continue", "reason": "\n\n".join(reasons)}
        update_tmux(tmux_state, model_label, claude_raw)
        return {}

    return {}


def main() -> None:
    argv = sys.argv[1:]
    event = ""
    tmux_state = ""
    hooks: list[str] = []
    i = 0
    while i < len(argv):
        if argv[i] == "--event" and i + 1 < len(argv):
            event = argv[i + 1]
            i += 2
        elif argv[i] == "--tmux" and i + 1 < len(argv):
            tmux_state = argv[i + 1]
            i += 2
        else:
            hooks.append(argv[i])
            i += 1
    raw = sys.stdin.read().strip()
    try:
        agy_data = json.loads(raw) if raw else {}
    except ValueError:
        agy_data = {}
    if not isinstance(agy_data, dict):
        agy_data = {}
    if not event:
        event = agy_data.get("hookEventName") or ""
    result = handle(event, hooks, agy_data, tmux_state=tmux_state)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
