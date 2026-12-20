from __future__ import annotations

import json

import codex_adapter as adapter


def test_multiple_files_and_renames(tmp_path):
    command = """*** Begin Patch
*** Add File: filename
+value
*** Update File: old
*** Move to: node_modules/pkg/x
+other
*** End Patch"""
    data = {
        "hook_event_name": "PreToolUse",
        "cwd": str(tmp_path),
        "tool_name": "apply_patch",
        "tool_input": {"command": command},
    }
    result = adapter.handle(data)["hookSpecificOutput"]
    assert result["permissionDecision"] == "deny"
    assert "node_modules" in result["permissionDecisionReason"]
    data["tool_input"]["command"] = "*** Delete File: .env"
    assert adapter.handle(data)["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert not adapter.handle({**data, "cwd": "/tmp/.claude/worktrees/test"})


def test_context_and_pane_state(monkeypatch):
    calls = []
    monkeypatch.setattr(
        adapter.shared,
        "update_tmux",
        lambda *args, **kwargs: calls.append((args, kwargs)),
    )
    monkeypatch.setattr(adapter.shared, "run_hook", lambda name, *_: name)
    result = adapter.handle(
        {
            "hook_event_name": "UserPromptSubmit",
            "model": "GPT-6",
            "prompt": "$auto work",
        }
    )
    assert "standing_constraints" in result["hookSpecificOutput"]["additionalContext"]
    args, kwargs = calls[0]
    assert args[:2] == ("submit", "gpt-6") and kwargs == {"provider": "codex"}
    assert json.loads(args[2])["prompt"] == "/auto work"
    for event, state in (
        ("PermissionRequest", "ask"),
        ("Interrupt", "ready"),
        ("SessionEnd", "off"),
    ):
        assert not adapter.handle({"hook_event_name": event})
        assert calls[-1][0][0] == state


def test_stop_normalizes_transcript_and_blocks_once(tmp_path, monkeypatch):
    transcript = tmp_path / "codex.jsonl"
    items = [
        {"type": "message", "role": "user", "content": [{"text": "ship"}]},
        {
            "type": "function_call",
            "call_id": "id",
            "name": "exec_command",
            "arguments": json.dumps({"cmd": "git push"}),
        },
        {"type": "function_call_output", "call_id": "id", "output": "done"},
    ]
    transcript.write_text(
        "\n".join(
            json.dumps({"type": "response_item", "payload": item}) for item in items
        )
    )
    records = list(adapter.transcript_records(transcript))
    assert records[1]["message"]["content"][0]["input"]["command"] == "git push"
    assert records[2]["message"]["content"][0]["tool_use_id"] == "id"
    monkeypatch.setattr(
        adapter.shared, "run_hook", lambda *_: '{"decision":"block","reason":"test"}'
    )
    monkeypatch.setattr(adapter.shared, "update_tmux", lambda *args, **kwargs: None)
    monkeypatch.setattr(adapter.session_bundle, "BUNDLES", tmp_path / "bundles")
    sid = "00000000-0000-0000-0000-000000000123"
    data = {
        "hook_event_name": "Stop",
        "transcript_path": str(transcript),
        "session_id": sid,
        "cwd": str(tmp_path),
        "last_assistant_message": "success",
    }
    assert adapter.handle(data)["decision"] == "block"
    assert not adapter.handle({**data, "stop_hook_active": True})
    bundle = tmp_path / "bundles" / adapter.session_bundle.slug_from_cwd(tmp_path) / sid
    assert (
        json.loads((bundle / adapter.session_bundle.MANIFEST).read_text())["resume"]
        == f"codex resume {sid}"
    )
    assert "success" in (bundle / "codex/transcript.jsonl").read_text()
