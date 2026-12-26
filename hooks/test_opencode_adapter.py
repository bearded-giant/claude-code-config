from __future__ import annotations

import json

import opencode_adapter as adapter


def test_tool_names_and_keys(monkeypatch):
    monkeypatch.setattr(adapter, "servers", lambda: ["artifacts-hub", "hub"])
    assert adapter.translate("shell", {"command": "ls"}) == ("Bash", {"command": "ls"})
    assert adapter.translate(
        "edit", {"filePath": "a", "oldString": "x", "newString": "y"}
    ) == ("Edit", {"file_path": "a", "old_string": "x", "new_string": "y"})
    assert adapter.translate("patch", {"patchText": "*** Delete File: a"}) == (
        "apply_patch",
        {"command": "*** Delete File: a"},
    )
    assert adapter.translate("artifacts-hub_publish_artifact", {"a": 1}) == (
        "mcp__artifacts-hub__publish_artifact",
        {"a": 1},
    )
    assert adapter.translate("artifacts_hub_publish_artifact", {})[0] == (
        "mcp__artifacts-hub__publish_artifact"
    )
    assert adapter.translate("slack_slack_send_message", {})[0] == (
        "mcp__plugin_slack_slack__slack_send_message"
    )
    assert adapter.translate("unknown_tool", {})[0] == "unknown_tool"


def test_guards_deny_and_tidelock_skips(tmp_path):
    data = {
        "hook_event_name": "PreToolUse",
        "cwd": str(tmp_path),
        "tool_name": "write",
        "tool_input": {"filePath": "node_modules/pkg/x", "content": "value"},
    }
    result = adapter.handle(data)["hookSpecificOutput"]
    assert result["permissionDecision"] == "deny"
    assert "node_modules" in result["permissionDecisionReason"]
    data["tool_name"] = "patch"
    data["tool_input"] = {"patchText": "*** Delete File: .env"}
    assert adapter.handle(data)["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert not adapter.handle({**data, "cwd": "/tmp/.claude/worktrees/test"})


def test_session_start_merges_context(monkeypatch):
    seen = []
    monkeypatch.setattr(adapter.codex, "start_daemon", lambda: seen.append("daemon"))
    monkeypatch.setattr(adapter.shared, "run_hook", lambda name, *_: name)
    monkeypatch.setattr(adapter, "startup_context", lambda data: "memory")
    result = adapter.handle({"hook_event_name": "SessionStart", "session_id": "ses_1"})
    context = result["hookSpecificOutput"]["additionalContext"]
    assert seen == ["daemon"]
    assert context.startswith("memory\n\n") and "tasks_prime" in context
    assert "claude_context" not in context
    monkeypatch.setattr(adapter.shared, "run_hook", lambda *_: "")
    result = adapter.handle({"hook_event_name": "SessionStart"})
    assert result["hookSpecificOutput"]["additionalContext"] == "memory"


def test_startup_context_leaves_native_files_out(tmp_path):
    alone, paired = tmp_path / "alone", tmp_path / "paired"
    alone.mkdir()
    paired.mkdir()
    (alone / "CLAUDE.md").write_text("alpha-rule")
    (paired / "CLAUDE.md").write_text("beta-rule")
    (paired / "AGENTS.md").write_text("agents")
    assert "alpha-rule" not in adapter.startup_context({"cwd": str(alone)})
    assert "beta-rule" in adapter.startup_context({"cwd": str(paired)})


def test_stop_builds_a_claude_transcript(monkeypatch):
    captured = {}

    def run_hook(name, raw, cwd=""):
        if name == "tasks_md_gate":
            payload = json.loads(raw)
            with open(payload["transcript_path"], encoding="utf-8") as stream:
                captured["records"] = [json.loads(line) for line in stream]
            return json.dumps({"decision": "block", "reason": "touch tasks"})
        return ""

    monkeypatch.setattr(adapter.shared, "run_hook", run_hook)
    data = {
        "hook_event_name": "Stop",
        "session_id": "ses_1",
        "last_assistant_message": "done",
        "transcript": [
            {"prompt": "ship it", "at": "2026-01-01T00:00:00Z"},
            {
                "tool": "shell",
                "input": {"command": "git commit -m x"},
                "output": "ok",
                "id": 0,
            },
        ],
    }
    assert adapter.handle(data) == {"decision": "block", "reason": "touch tasks"}
    user, call, output, final = captured["records"]
    assert user == {
        "type": "user",
        "timestamp": "2026-01-01T00:00:00Z",
        "message": {"content": "ship it"},
    }
    assert call["message"]["content"][0]["name"] == "Bash"
    assert call["message"]["content"][0]["input"] == {"command": "git commit -m x"}
    assert output["message"]["content"][0]["content"] == "ok"
    assert final == {"type": "assistant", "message": {"content": "done"}}
    assert adapter.handle({**data, "stop_hook_active": True}) == {}
