from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path
from typing import Any

HOOKS = Path(__file__).resolve().parent


def load(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, HOOKS / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def write_jsonl(path: Path, records: list[dict]) -> Path:
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    return path


def test_last_assistant_text_claude(tmp_path):
    mod = load("_transcript")
    p = write_jsonl(
        tmp_path / "claude.jsonl",
        [
            {"type": "user", "message": {"content": "turn 1"}},
            {"type": "assistant", "message": {"content": "old reply"}},
            {"type": "user", "message": {"content": "turn 2"}},
            {
                "type": "assistant",
                "message": {
                    "content": [
                        {"type": "text", "text": "part one"},
                        {"type": "tool_use", "id": "1", "name": "Read", "input": {}},
                        {"type": "text", "text": "part two"},
                    ]
                },
            },
        ],
    )
    assert mod.last_assistant_text(str(p)) == "part one\npart two"


def test_last_assistant_text_antigravity(tmp_path):
    mod = load("_transcript")
    p = write_jsonl(
        tmp_path / "agy.jsonl",
        [
            {"type": "USER_INPUT", "content": "first"},
            {"type": "PLANNER_RESPONSE", "content": "stale"},
            {"type": "USER_INPUT", "content": "second"},
            {"type": "PLANNER_RESPONSE", "content": "working on it"},
            {"type": "GENERIC", "content": "tool output"},
            {"type": "PLANNER_RESPONSE", "content": "retry answer"},
            {"type": "PLANNER_RESPONSE", "content": "final answer"},
        ],
    )
    assert mod.last_assistant_text(str(p)) == "final answer"


def test_created_links_gate_reads_antigravity_transcript(tmp_path):
    gate = load("created_links_gate")
    mr = "https://gitlab.example.com/group/my-repo/-/merge_requests/42"
    p = write_jsonl(
        tmp_path / "agy.jsonl",
        [
            {
                "type": "USER_INPUT",
                "content": "ship it",
                "created_at": "2026-12-05T19:00:00Z",
            },
            {
                "type": "PLANNER_RESPONSE",
                "content": "opening mr",
                "tool_calls": [
                    {
                        "name": "run_command",
                        "args": {"CommandLine": json.dumps("glab mr create --fill")},
                    }
                ],
            },
            {
                "type": "GENERIC",
                "status": "DONE",
                "content": f"Creating merge request for feat into main\n{mr}\n",
            },
            {
                "type": "PLANNER_RESPONSE",
                "content": f"all done\n\nmy-repo!42 {mr}",
            },
        ],
    )
    created, final, babysat = gate.scan(str(p))
    assert created == [("my-repo!42", mr)]
    assert gate.in_tail(mr, final)
    assert not babysat


def test_created_links_gate_skips_existing_pr_in_antigravity(tmp_path):
    gate = load("created_links_gate")
    old = "https://github.com/RechargePayments/demo/pull/8"
    p = write_jsonl(
        tmp_path / "agy.jsonl",
        [
            {"type": "USER_INPUT", "content": "ship it"},
            {
                "type": "PLANNER_RESPONSE",
                "content": "",
                "tool_calls": [
                    {
                        "name": "run_command",
                        "args": {"CommandLine": json.dumps("gh pr create --fill")},
                    }
                ],
            },
            {
                "type": "GENERIC",
                "status": "DONE",
                "content": f'a pull request for branch "feat" into branch "main" already exists:\n{old}\n',
            },
            {"type": "PLANNER_RESPONSE", "content": "it was already open"},
        ],
    )
    assert gate.scan(str(p))[0] == []


def test_created_links_gate_never_reopens_across_antigravity_conversations(
    tmp_path, monkeypatch
):
    gate = load("created_links_gate")
    old = "https://github.com/RechargePayments/demo/pull/8"
    new = "https://github.com/RechargePayments/demo/pull/9"
    gate.STATE_DIR = tmp_path / "state"
    gate.save_state(gate.state_path("conv-a"), {"opened": {old}, "delivered": {old}})
    opened = []
    monkeypatch.setattr(gate, "open_url", opened.append)
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "cli")
    monkeypatch.delenv("CREATED_LINKS_GATE", raising=False)
    p = write_jsonl(
        tmp_path / "agy.jsonl",
        [
            {"type": "USER_INPUT", "content": "next piece"},
            {
                "type": "PLANNER_RESPONSE",
                "content": "",
                "tool_calls": [
                    {
                        "name": "run_command",
                        "args": {"CommandLine": json.dumps("gh pr create; gh pr list")},
                    }
                ],
            },
            {"type": "GENERIC", "status": "DONE", "content": f"{new}\n{old}\n"},
            {"type": "PLANNER_RESPONSE", "content": "opened"},
        ],
    )
    payload = {"transcript_path": str(p), "session_id": "conv-b"}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    gate.main()
    assert opened == [new]


def test_created_links_gate_detects_schedule_babysit_in_antigravity(tmp_path):
    gate = load("created_links_gate")
    mr = "https://github.com/RechargePayments/demo/pull/9"
    p = write_jsonl(
        tmp_path / "agy.jsonl",
        [
            {"type": "USER_INPUT", "content": "ship it"},
            {
                "type": "PLANNER_RESPONSE",
                "content": "",
                "tool_calls": [
                    {
                        "name": "run_command",
                        "args": {"CommandLine": json.dumps("gh pr create")},
                    },
                    {
                        "name": "schedule",
                        "args": {
                            "CronExpression": json.dumps("*/5 * * * *"),
                            "Prompt": json.dumps(f"/babysit {mr}"),
                        },
                    },
                ],
            },
            {
                "type": "GENERIC",
                "status": "DONE",
                "content": f"Creating pull request\n{mr}",
            },
            {"type": "GENERIC", "status": "DONE", "content": "scheduled"},
            {"type": "PLANNER_RESPONSE", "content": f"demo#9 {mr}"},
        ],
    )
    created, final, babysat = gate.scan(str(p))
    assert created == [("demo#9", mr)]
    assert gate.in_tail(mr, final)
    assert babysat
