from __future__ import annotations

import importlib.util
import json
from pathlib import Path

HOOKS = Path(__file__).resolve().parent


def load_adapter():
    spec = importlib.util.spec_from_file_location(
        "agy_adapter", HOOKS / "agy_adapter.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_tidelock_worktree_allows_pretooluse_and_noops_other_events():
    mod = load_adapter()
    out = mod.handle(
        "PreToolUse",
        ["guard_env_files"],
        {
            "conversationId": "c1",
            "cwd": "/Users/bryan/dev/repo/.claude/worktrees/my-run",
            "toolCall": {
                "id": "t1",
                "name": "read_file",
                "args": {"Path": "/tmp/.env"},
            },
        },
    )
    assert out == {"decision": "allow"}
    assert (
        mod.handle(
            "SessionStart",
            ["session_prime"],
            {
                "conversationId": "c1",
                "cwd": "/Users/bryan/dev/repo/.claude/worktrees/my-run",
            },
        )
        == {}
    )


def test_tidelock_bare_worktree_allows_pretooluse():
    mod = load_adapter()
    out = mod.handle(
        "PreToolUse",
        ["guard_env_files"],
        {
            "conversationId": "c2",
            "cwd": "/Users/bryan/dev/app-wt/.bare/.claude/worktrees/run-1",
            "toolCall": {
                "id": "t1",
                "name": "read_file",
                "args": {"Path": "/tmp/.env"},
            },
        },
    )
    assert out == {"decision": "allow"}


def test_pretooluse_passthrough_returns_allow():
    mod = load_adapter()
    out = mod.handle(
        "PreToolUse",
        ["guard_env_files"],
        {
            "conversationId": "c-pass",
            "cwd": "/tmp",
            "toolCall": {
                "id": "t1",
                "name": "read_file",
                "args": {"Path": "/tmp/app/main.py"},
            },
        },
    )
    assert out == {"decision": "allow"}


def test_normalize_model_label():
    mod = load_adapter()
    assert mod.normalize_model_label("gemini-4-neon") == "neon"
    assert mod.normalize_model_label("Gemini 4 Carbon (High)") == "carbon"
    assert mod.normalize_model_label("auto") == ""


def test_pretooluse_env_guard_asks():
    mod = load_adapter()
    out = mod.handle(
        "PreToolUse",
        ["guard_env_files"],
        {
            "conversationId": "c-env",
            "cwd": "/tmp",
            "toolCall": {
                "id": "t1",
                "name": "read_file",
                "args": {"Path": "/tmp/app/.env"},
            },
        },
    )
    assert out["decision"] == "ask"
    assert ".env" in out["reason"]


def test_pretooluse_voice_gate_denies_bad_glab_comment():
    mod = load_adapter()
    out = mod.handle(
        "PreToolUse",
        ["voice_gate"],
        {
            "conversationId": "c-voice",
            "cwd": "/tmp",
            "toolCall": {
                "id": "t1",
                "name": "run_command",
                "args": {
                    "CommandLine": 'glab mr note 12 -m "I think this is a great work — hope this helps!"'
                },
            },
        },
    )
    assert out["decision"] == "deny"
    assert "voice gate" in out["reason"]


def test_pretooluse_voice_gate_maps_slack_mcp():
    mod = load_adapter()
    tool_name, tool_input = mod.translate_tool_call(
        {
            "name": "call_mcp_tool",
            "args": {
                "ServerName": "slack",
                "ToolName": "slack_send_message",
                "Arguments": {"message": "Hope this helps — great work!"},
            },
        }
    )
    assert tool_name == "mcp__plugin_slack_slack__slack_send_message"
    assert tool_input["message"].startswith("Hope")


def test_posttooluse_queues_nudge_and_preinvocation_drains(tmp_path, monkeypatch):
    mod = load_adapter()
    monkeypatch.setattr(mod, "NUDGE_QUEUE_DIR", tmp_path / "q")
    monkeypatch.setattr(mod, "PROMPT_STATE_DIR", tmp_path / "p")

    post_out = mod.handle(
        "PostToolUse",
        ["code_comment_nudge"],
        {
            "conversationId": "conv-nudge",
            "cwd": "/tmp",
            "toolCall": {
                "id": "t1",
                "name": "write_file",
                "args": {
                    "Path": str(tmp_path / "app.py"),
                    "Content": "def foo():\n    '''bad docstring'''\n    return 1\n",
                },
            },
        },
    )
    assert post_out == {}

    pre_out = mod.handle(
        "PreInvocation",
        [],
        {
            "conversationId": "conv-nudge",
            "cwd": "/tmp",
            "lastUserInput": "same prompt",
        },
    )
    steps = pre_out.get("injectSteps") or []
    assert len(steps) == 1
    assert "docstring" in steps[0]["systemMessage"]["systemMessage"].lower()

    # second PreInvocation with no new nudge and same prompt emits {}
    pre_out2 = mod.handle(
        "PreInvocation",
        [],
        {
            "conversationId": "conv-nudge",
            "cwd": "/tmp",
            "lastUserInput": "same prompt",
        },
    )
    assert pre_out2 == {}


def test_preinvocation_deduplicates_per_user_prompt(tmp_path, monkeypatch):
    mod = load_adapter()
    monkeypatch.setattr(mod, "PROMPT_STATE_DIR", tmp_path / "p")
    monkeypatch.setattr(mod, "NUDGE_QUEUE_DIR", tmp_path / "q")
    calls = []
    monkeypatch.setattr(
        mod,
        "run_hook",
        lambda name, raw, cwd="": calls.append((name, cwd)) or f"hi:{name}",
    )

    first = mod.handle(
        "PreInvocation",
        ["standing_constraints"],
        {"conversationId": "conv-dup", "cwd": "/tmp", "lastUserInput": "prompt one"},
    )
    second = mod.handle(
        "PreInvocation",
        ["standing_constraints"],
        {"conversationId": "conv-dup", "cwd": "/tmp", "lastUserInput": "prompt one"},
    )
    third = mod.handle(
        "PreInvocation",
        ["standing_constraints"],
        {"conversationId": "conv-dup", "cwd": "/tmp", "lastUserInput": "prompt two"},
    )
    assert calls == [("standing_constraints", "/tmp"), ("standing_constraints", "/tmp")]
    assert (
        first["injectSteps"][0]["systemMessage"]["systemMessage"]
        == "hi:standing_constraints"
    )
    assert second == {}
    assert (
        third["injectSteps"][0]["systemMessage"]["systemMessage"]
        == "hi:standing_constraints"
    )


def test_stop_translates_block_to_continue_and_respects_continuation_active(tmp_path):
    mod = load_adapter()
    transcript = tmp_path / "t.jsonl"
    transcript.write_text(
        "\n".join(
            [
                json.dumps({"type": "USER_INPUT", "content": "check it"}),
                json.dumps(
                    {
                        "type": "PLANNER_RESPONSE",
                        "content": "## Open edges\n- I haven't tested the endpoint yet.",
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    first = mod.handle(
        "Stop",
        ["open_edges_gate"],
        {
            "conversationId": "conv-stop",
            "cwd": "/tmp",
            "transcriptPath": str(transcript),
            "terminationReason": "NO_TOOL_CALL",
            "continuationActive": False,
        },
    )
    assert first["decision"] == "continue"
    assert "open_edges_gate" in first["reason"]

    retry = mod.handle(
        "Stop",
        ["open_edges_gate"],
        {
            "conversationId": "conv-stop",
            "cwd": "/tmp",
            "transcriptPath": str(transcript),
            "terminationReason": "NO_TOOL_CALL",
            "continuationActive": True,
        },
    )
    assert retry == {}

    retry_exec = mod.handle(
        "Stop",
        ["open_edges_gate"],
        {
            "conversationId": "conv-stop",
            "cwd": "/tmp",
            "transcriptPath": str(transcript),
            "terminationReason": "NO_TOOL_CALL",
            "continuationActive": False,
            "executionNum": 2,
        },
    )
    assert retry_exec == {}

    canceled = mod.handle(
        "Stop",
        ["open_edges_gate"],
        {
            "conversationId": "conv-stop",
            "cwd": "/tmp",
            "transcriptPath": str(transcript),
            "terminationReason": "USER_CANCELED",
            "continuationActive": False,
        },
    )
    assert canceled == {}


def test_run_hook_sets_project_dir_and_cwd(tmp_path, monkeypatch):
    mod = load_adapter()
    seen = {}

    class FakeMod:
        @staticmethod
        def main():
            import os

            seen["env"] = os.environ.get("CLAUDE_PROJECT_DIR")
            seen["cwd"] = os.getcwd()
            print("ok")

    monkeypatch.setattr(mod, "_load_sibling", lambda name: FakeMod)
    out = mod.run_hook("fake", "{}", str(tmp_path))
    assert out == "ok"
    assert seen["env"] == str(tmp_path)
    assert Path(seen["cwd"]).resolve() == tmp_path.resolve()


def test_to_claude_payload_fills_agy_provider_and_transcript_path():
    mod = load_adapter()
    payload = mod.to_claude_payload(
        "Stop", {"conversationId": "conv-123", "cwd": "/Users/bryan/dev/foo"}
    )
    assert payload["provider"] == "agy"
    assert payload["transcript_path"].endswith(
        "/.gemini/antigravity-cli/brain/conv-123/.system_generated/logs/transcript.jsonl"
    )


def test_pretooluse_queues_claude_context_only_when_allowed(tmp_path, monkeypatch):
    mod = load_adapter()
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setattr(mod, "NUDGE_QUEUE_DIR", tmp_path / "q")
    monkeypatch.setattr(mod, "PROMPT_STATE_DIR", tmp_path / "p")

    repo = tmp_path / "repo"
    (repo / "apps" / "sub").mkdir(parents=True)
    (repo / "apps" / "sub" / "CLAUDE.md").write_text("# Sub rules\n", encoding="utf-8")

    # .env triggers guard_env_files -> ask, so claude_context must not run or mark seen
    ask_out = mod.handle(
        "PreToolUse",
        ["guard_env_files", "claude_context"],
        {
            "conversationId": "conv-ctx",
            "cwd": str(repo),
            "toolCall": {
                "id": "t1",
                "name": "read_file",
                "args": {"Path": str(repo / "apps" / "sub" / ".env")},
            },
        },
    )
    assert ask_out["decision"] == "ask"
    assert mod.drain_nudges("conv-ctx") == []

    # regular file in same subdir is allowed and queues nested CLAUDE.md for PreInvocation
    ok_out = mod.handle(
        "PreToolUse",
        ["guard_env_files", "claude_context"],
        {
            "conversationId": "conv-ctx",
            "cwd": str(repo),
            "toolCall": {
                "id": "t2",
                "name": "read_file",
                "args": {"Path": str(repo / "apps" / "sub" / "index.ts")},
            },
        },
    )
    assert ok_out == {"decision": "allow"}
    pre_out = mod.handle(
        "PreInvocation",
        [],
        {
            "conversationId": "conv-ctx",
            "cwd": str(repo),
            "lastUserInput": "check sub",
        },
    )
    steps = pre_out.get("injectSteps") or []
    assert len(steps) == 1
    assert "# Sub rules" in steps[0]["systemMessage"]["systemMessage"]


def test_pretooluse_artifact_gate_blocks_hub_mcp_and_filters_bash():
    mod = load_adapter()
    denied = mod.handle(
        "PreToolUse",
        ["artifact_gate", "voice_gate"],
        {
            "conversationId": "c-art",
            "cwd": "/tmp",
            "toolCall": {
                "id": "t1",
                "name": "call_mcp_tool",
                "args": {
                    "ServerName": "artifacts-hub",
                    "ToolName": "publish_artifact",
                    "Arguments": {"title": "Doc", "content": "<p>for the CEO</p>"},
                },
            },
        },
    )
    assert denied["decision"] == "deny"
    assert "CEO" in denied["reason"]

    allowed = mod.handle(
        "PreToolUse",
        ["artifact_gate", "voice_gate"],
        {
            "conversationId": "c-art",
            "cwd": "/tmp",
            "toolCall": {
                "id": "t2",
                "name": "run_command",
                "args": {"CommandLine": "ls -la"},
            },
        },
    )
    assert allowed == {"decision": "allow"}


def test_preinvocation_runs_repeat_prompt_on_new_turn(tmp_path, monkeypatch):
    mod = load_adapter()
    monkeypatch.setattr(mod, "PROMPT_STATE_DIR", tmp_path / "p")
    monkeypatch.setattr(mod, "NUDGE_QUEUE_DIR", tmp_path / "q")
    calls = []
    monkeypatch.setattr(
        mod,
        "run_hook",
        lambda name, raw, cwd="": calls.append(name) or f"hi:{name}",
    )

    first = mod.handle(
        "PreInvocation",
        ["standing_constraints"],
        {
            "conversationId": "conv-rep",
            "cwd": "/tmp",
            "lastUserInput": "/babysit",
            "invocationNum": 0,
            "initialNumSteps": 1,
        },
    )
    mid = mod.handle(
        "PreInvocation",
        ["standing_constraints"],
        {
            "conversationId": "conv-rep",
            "cwd": "/tmp",
            "lastUserInput": "/babysit",
            "invocationNum": 1,
            "initialNumSteps": 3,
        },
    )
    next_turn = mod.handle(
        "PreInvocation",
        ["standing_constraints"],
        {
            "conversationId": "conv-rep",
            "cwd": "/tmp",
            "lastUserInput": "/babysit",
            "invocationNum": 0,
            "initialNumSteps": 6,
        },
    )
    assert calls == ["standing_constraints", "standing_constraints"]
    assert first["injectSteps"]
    assert mid == {}
    assert next_turn["injectSteps"]


def test_update_tmux_passes_payload_stdin(monkeypatch):
    mod = load_adapter()
    monkeypatch.setenv("TMUX_PANE", "%9")
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        seen["input"] = kw.get("input")

    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    mod.update_tmux("submit", "neon", '{"prompt": "/babysit"}')
    assert seen["cmd"][-1] == "submit"
    assert seen["input"] == '{"prompt": "/babysit"}'
