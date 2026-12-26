import fcntl
import importlib.util
import json
import os
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any

TMP = Path(tempfile.mkdtemp())
os.environ["LANEWATCH_STATE"] = str(TMP / "state")
os.environ["CONTEXT_RESET_STATE"] = str(TMP / "reset")


def load(name) -> Any:
    spec = importlib.util.spec_from_file_location(
        name, Path(__file__).with_name(f"{name}.py")
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mod = load("lanewatch_tick")
CFG = TMP / "lanewatch.json"
CFG.write_text(
    json.dumps(
        {
            "lab": {
                "tmux_session": "lab",
                "repos": [],
                "tick": {"brief": "/notes/brief.md", "mcp": ["doit"]},
            },
            "plain": {"tmux_session": "plain"},
        }
    )
)
mod.lane_tasks.CONFIG = CFG
mod.context_reset.USAGE = TMP / "no-usage.json"
mod.SERVERS = TMP / "claude.json"
mod.SERVERS.write_text(
    json.dumps(
        {
            "mcpServers": {
                "doit": {"type": "stdio", "command": "node"},
                "splunk": {"type": "http", "url": "x"},
            }
        }
    )
)
notes: list = []
mod.notify = notes.append
calls: list = []


def fresh_state():
    for p in sorted((TMP / "state").rglob("*"), reverse=True):
        if p.is_file():
            p.unlink()
    notes.clear()
    calls.clear()


def fake_call(rc=0, result="nothing to do", is_error=False):
    def call(cmd, text, cwd, env, timeout):
        calls.append(
            {"cmd": cmd, "text": text, "cwd": cwd, "env": env, "timeout": timeout}
        )
        out = json.dumps(
            [
                {"type": "system", "subtype": "init"},
                {
                    "type": "result",
                    "result": result,
                    "is_error": is_error,
                    "total_cost_usd": 0.42,
                    "num_turns": 3,
                },
            ]
        )
        return rc, out, ""

    return call


def test_only_entries_with_a_tick_block_are_instances():
    assert list(mod.instances()) == ["lab"]
    assert mod.settings(mod.instances()["lab"])["heartbeat_minutes"] == 60


def test_parse_when_reads_offsets_and_local_times():
    now = 1_000_000.0
    assert mod.parse_when("+30m", now) == now + 1800
    assert mod.parse_when("+2h", now) == now + 7200
    assert mod.parse_when("+1d", now) == now + 86400
    assert (
        mod.parse_when("2026-12-16 05:47") == datetime(2026, 12, 16, 5, 47).timestamp()
    )


def test_enqueue_dedupes_by_key():
    fresh_state()
    assert mod.enqueue("lab", "hold", "a", key="k")
    assert mod.enqueue("lab", "hold", "again", key="k") is None
    assert mod.enqueue("lab", "reset", "b")
    assert [e["kind"] for e in mod.queued("lab")] == ["hold", "reset"]


def test_a_hold_comes_due_once_as_an_event():
    fresh_state()
    now = time.time()
    hid = mod.add_hold("lab", "+1m", "check retry errors", now=now)
    mod.release_holds("lab", now)
    assert not mod.queued("lab")
    mod.release_holds("lab", now + 61)
    mod.release_holds("lab", now + 62)
    events = mod.queued("lab")
    assert len(events) == 1 and events[0]["kind"] == "hold"
    assert f"hold {hid}" in events[0]["text"]
    assert mod.read_json(mod.home("lab") / "holds.json", None) == []


def test_drop_hold_removes_only_that_hold():
    fresh_state()
    a = mod.add_hold("lab", "+1h", "a")
    b = mod.add_hold("lab", "+2h", "b")
    assert mod.drop_hold("lab", a) and not mod.drop_hold("lab", "nope")
    assert [h["id"] for h in mod.read_json(mod.home("lab") / "holds.json", [])] == [b]


def test_due_respects_gap_backoff_and_hourly_cap():
    cfg = mod.settings({"tick": {"min_gap_seconds": 100, "max_per_hour": 2}})
    ev = [{"id": "1"}]
    now = 10_000.0
    assert not mod.due(cfg, {}, [], now)
    assert mod.due(cfg, {}, ev, now)
    assert not mod.due(cfg, {"last_start": now - 50}, ev, now)
    assert not mod.due(cfg, {"last_start": now - 150, "fails": 1}, ev, now)
    assert mod.due(cfg, {"last_start": now - 250, "fails": 1}, ev, now)
    assert not mod.due(cfg, {"starts": [now - 10, now - 20]}, ev, now)


def test_heartbeat_waits_for_a_quiet_interval():
    fresh_state()
    cfg = mod.settings({})
    now = 50_000.0
    mod.heartbeat("lab", cfg, {"born": now - 60}, now)
    assert not mod.queued("lab")
    mod.heartbeat("lab", cfg, {"born": now - 3601}, now)
    assert [e["kind"] for e in mod.queued("lab")] == ["heartbeat"]


def test_once_runs_a_tick_and_drains_on_success():
    fresh_state()
    mod.call = fake_call()
    mod.lane_tasks.facts = lambda *a: {"prod": [], "open": [], "merged": []}
    mod.lane_tasks.panes = lambda s: []
    mod.enqueue("lab", "manual", "run requested")
    mod.once(now=time.time())
    assert len(calls) == 1 and not mod.queued("lab")
    seen = mod.read_json(mod.home("lab") / "seen.json", {})
    assert seen["fails"] == 0 and seen["last_tick"]
    rec = json.loads((mod.home("lab") / "ticks.jsonl").read_text().splitlines()[-1])
    assert rec["ok"] and rec["cost"] == 0.42 and rec["events"] == ["manual"]


def test_a_failed_tick_keeps_its_events_and_notifies():
    fresh_state()
    mod.call = fake_call(rc=1, is_error=True)
    mod.enqueue("lab", "reset", "%1: wrap named no ready handoff")
    mod.once(now=time.time())
    assert len(mod.queued("lab")) == 1
    assert mod.read_json(mod.home("lab") / "seen.json", {})["fails"] == 1
    assert notes and "failed 1 times" in notes[0]


def test_run_tick_builds_a_headless_command():
    fresh_state()
    mod.call = fake_call()
    (mod.home("lab") / "state.md").write_text("watching ai-reports#299")
    ev = [
        {
            "id": "e1",
            "at": time.time(),
            "kind": "pr_merged",
            "text": "ai-reports#299 merged",
        }
    ]
    os.environ["TMUX"] = "/tmp/tmux-x"
    try:
        assert mod.run_tick(
            "lab", mod.settings(mod.instances()["lab"]), ev, time.time()
        )
    finally:
        del os.environ["TMUX"]
    c = calls[0]
    cmd = c["cmd"]
    assert cmd[1] == "-p" and cmd[cmd.index("--model") + 1] == "opus"
    assert cmd[cmd.index("--permission-mode") + 1] == "bypassPermissions"
    assert json.loads(cmd[cmd.index("--settings") + 1]) == {"disableAllHooks": True}
    assert "--strict-mcp-config" in cmd and "--no-session-persistence" in cmd
    assert "--max-budget-usd" not in cmd
    assert c["env"]["CLAUDE_SECURESTORAGE_CONFIG_DIR"].endswith(".claude-ent")
    assert "TMUX" not in c["env"]
    assert (
        "ai-reports#299 merged" in c["text"] and "watching ai-reports#299" in c["text"]
    )
    assert "/notes/brief.md" in c["text"] and "{{" not in c["text"]
    mcp = Path(cmd[cmd.index("--mcp-config") + 1])
    assert json.loads(mcp.read_text()) == {
        "mcpServers": {"doit": {"type": "stdio", "command": "node"}}
    }
    assert oct(mcp.stat().st_mode & 0o777) == "0o600"


def test_an_allow_list_runs_without_bypass_on_its_own_prompt_and_servers():
    fresh_state()
    mod.call = fake_call()
    prompt = TMP / "watch.md"
    prompt.write_text("watch {{name}} at {{now}}\n{{state}}\n{{events}}")
    slack = {"type": "http", "url": "https://mcp.slack.test/mcp"}
    cfg = mod.settings(
        {
            "tick": {
                "prompt": str(prompt),
                "mcp": ["doit"],
                "servers": {"plugin:slack:slack": slack},
                "allow": ["Read", "mcp__plugin_slack_slack__slack_read_channel"],
            }
        }
    )
    assert mod.run_tick("lab", cfg, [], time.time())
    c = calls[0]
    cmd = c["cmd"]
    assert cmd[cmd.index("--permission-mode") + 1] == "dontAsk"
    assert (
        cmd[cmd.index("--allowedTools") + 1]
        == "Read,mcp__plugin_slack_slack__slack_read_channel"
    )
    assert c["text"].startswith("watch lab at ") and "{{" not in c["text"]
    mcp = Path(cmd[cmd.index("--mcp-config") + 1])
    assert json.loads(mcp.read_text())["mcpServers"] == {
        "doit": {"type": "stdio", "command": "node"},
        "plugin:slack:slack": slack,
    }


def test_user_settings_are_left_out_exactly_when_an_allow_list_is_set():
    fresh_state()
    mod.call = fake_call()
    for tick in ({}, {"allow": ["Read"]}):
        assert mod.run_tick("lab", mod.settings({"tick": tick}), [], time.time())
    bypass, allowed = (c["cmd"] for c in calls)
    assert "--setting-sources" not in bypass
    assert allowed[allowed.index("--setting-sources") + 1] == "local"


def test_vars_fill_the_prompt_and_built_in_keys_win():
    fresh_state()
    prompt = TMP / "vars.md"
    prompt.write_text("{{name}}|{{home}}|{{conversations}}|{{dry}}|{{events}}")
    cfg = mod.settings(
        {
            "tick": {
                "prompt": str(prompt),
                "vars": {
                    "name": "not me",
                    "home": "C1",
                    "conversations": [{"id": "C2"}, "D3"],
                    "dry": True,
                },
            }
        }
    )
    ev = [{"at": 0, "kind": "manual", "text": "says {{home}}"}]
    text = mod.prompt_for("lab", cfg, ev, time.time())
    assert text.startswith('lab|C1|[{"id": "C2"}, "D3"]|true|- [manual] ')
    assert text.endswith("says {{home}}")


def watch_pass(argv, born=None):
    fresh_state()
    mod.call = fake_call()
    conf = TMP / "watch.json"
    conf.write_text(json.dumps({"eye": {"tick": {"watch": argv}}}))
    kept = mod.lane_tasks.CONFIG
    mod.lane_tasks.CONFIG = conf
    try:
        now = time.time()
        mod.write_json(mod.home("eye") / "seen.json", {"born": born or now})
        mod.once(now=now)
    finally:
        mod.lane_tasks.CONFIG = kept
    log = mod.home("eye") / "tick.log"
    return log.read_text() if log.exists() else ""


def test_a_watch_command_queues_its_first_line_as_one_event():
    log = watch_pass([sys.executable, "-c", "print('2 replies'); print('more')"])
    assert "event watch: 2 replies\n" in log and "more" not in log
    assert len(calls) == 1 and "[watch]" in calls[0]["text"]
    mod.enqueue("eye", "watch", "a", key="watch")
    mod.watch_command("eye", [sys.executable, "-c", "print('b')"])
    assert [(e["kind"], e["text"], e["key"]) for e in mod.queued("eye")] == [
        ("watch", "a", "watch")
    ]


def test_a_quiet_watch_command_queues_nothing():
    for code in ("", "print()", "print(); print('second line')"):
        watch_pass([sys.executable, "-c", code])
        assert not calls and not mod.queued("eye"), code


def test_a_broken_watch_command_is_logged_and_the_pass_goes_on():
    kept = mod.WATCH_SECONDS
    mod.WATCH_SECONDS = 0.5
    try:
        for argv, fault in (
            (
                [sys.executable, "-c", "print('x'); raise SystemExit(3)"],
                "CalledProcess",
            ),
            ([sys.executable, "-c", "import time; time.sleep(30)"], "TimeoutExpired"),
            ([str(TMP / "no-such-command")], "FileNotFoundError"),
        ):
            log = watch_pass(argv, born=1.0)
            assert f"watch error {fault}" in log, log
            assert "event watch" not in log
            assert len(calls) == 1 and "[heartbeat]" in calls[0]["text"]
    finally:
        mod.WATCH_SECONDS = kept


def test_a_tick_only_entry_watches_holds_and_heartbeat_alone():
    fresh_state()
    mod.call = fake_call()
    solo = TMP / "solo.json"
    solo.write_text(json.dumps({"solo": {"tick": {"heartbeat_minutes": 60}}}))
    watched = []
    kept = (mod.lane_tasks.CONFIG, mod.watch_reset, mod.watch_github)
    mod.lane_tasks.CONFIG = solo
    mod.watch_reset = lambda *a: watched.append("reset")
    mod.watch_github = lambda *a: watched.append("github")
    try:
        now = time.time()
        mod.write_json(mod.home("solo") / "seen.json", {"born": now - 3601})
        mod.once(now=now)
    finally:
        mod.lane_tasks.CONFIG, mod.watch_reset, mod.watch_github = kept
    assert not watched
    rec = json.loads((mod.home("solo") / "ticks.jsonl").read_text().splitlines()[-1])
    assert rec["ok"] and rec["events"] == ["heartbeat"]


def test_once_for_one_name_leaves_the_other_instances_alone():
    fresh_state()
    mod.call = fake_call()
    two = TMP / "two.json"
    two.write_text(json.dumps({"one": {"tick": {}}, "other": {"tick": {}}}))
    kept = mod.lane_tasks.CONFIG
    mod.lane_tasks.CONFIG = two
    try:
        mod.enqueue("one", "manual", "run requested")
        mod.enqueue("other", "manual", "run requested")
        mod.once(now=time.time(), only="one")
    finally:
        mod.lane_tasks.CONFIG = kept
    assert len(calls) == 1 and not mod.queued("one")
    assert len(mod.queued("other")) == 1


def test_run_tick_skips_while_another_holds_the_lock():
    fresh_state()
    mod.call = fake_call()
    with open(mod.home("lab") / "tick.lock", "a+", encoding="utf-8") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        assert mod.run_tick("lab", mod.settings({}), [], time.time()) is None
    assert not calls


def test_state_over_the_cap_asks_to_be_trimmed():
    fresh_state()
    (mod.home("lab") / "state.md").write_text("x" * 5000)
    text = mod.prompt_for("lab", mod.settings({}), [], time.time())
    assert "over 4096: trim it" in text


def test_watch_reset_reads_new_notify_lines_only():
    fresh_state()
    log = TMP / "reset" / "events.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("2026-12-15 13:49:23 notify %9: old one\n")
    mod.lane_tasks.run = lambda *a, **k: (0, "%1\n%2")
    seen: dict = {}
    entry = {"tmux_session": "lab"}
    mod.watch_reset("lab", entry, seen)
    assert not mod.queued("lab")
    with open(log, "a", encoding="utf-8") as fh:
        fh.write("2026-12-15 20:49:16 %1 abc at 19: asked to wrap\n")
        fh.write(
            "2026-12-15 20:50:25 notify %1: wrap named no ready handoff; not cleared\n"
        )
        fh.write("2026-12-15 20:51:00 notify %7: pane in another session\n")
        fh.write("2026-12-15 20:52:00 notify %2: half a li")
    mod.watch_reset("lab", entry, seen)
    assert [e["text"] for e in mod.queued("lab")] == [
        "%1: wrap named no ready handoff; not cleared"
    ]
    with open(log, "a", encoding="utf-8") as fh:
        fh.write("ne\n")
    mod.watch_reset("lab", entry, seen)
    assert mod.queued("lab")[-1]["text"] == "%2: half a line"


def test_watch_github_seeds_then_reports_new_merges_and_releases():
    fresh_state()
    cfg = mod.settings({"tick": {"poll_seconds": 0}})
    merged = [
        {
            "ref": "ai-reports#297",
            "title": "old",
            "merged": "16:00",
            "release": "v0.1.227",
        }
    ]
    prod = [("ai-reports", "v0.1.227")]
    mod.lane_tasks.facts = lambda *a: {"prod": prod, "open": [], "merged": list(merged)}
    mod.lane_tasks.panes = lambda s: []
    seen: dict = {}
    mod.watch_github("lab", {"tmux_session": "lab"}, cfg, seen, 1.0)
    assert not mod.queued("lab")
    merged.insert(
        0,
        {
            "ref": "ai-reports#299",
            "title": "error rate by type",
            "merged": "17:30",
            "release": "",
        },
    )
    prod[0] = ("ai-reports", "v0.1.228")
    mod.watch_github("lab", {"tmux_session": "lab"}, cfg, seen, 2.0)
    texts = [e["text"] for e in mod.queued("lab")]
    assert texts == [
        "ai-reports#299 error rate by type merged 17:30",
        "ai-reports production now v0.1.228 (was v0.1.227)",
    ]
    prod[0] = ("ai-reports", "unreachable")
    mod.watch_github("lab", {"tmux_session": "lab"}, cfg, seen, 3.0)
    assert len(mod.queued("lab")) == 2 and seen["prod"]["ai-reports"] == "v0.1.228"


def transcript(sid, entries):
    path = TMP / "projects" / "-w-lane" / f"{sid}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(e) + "\n" for e in entries))
    return path


def test_knows_finds_a_fact_the_lane_already_saw():
    mod.PROJECTS = TMP / "projects"
    mod.lane_tasks.run = lambda *a, **k: (
        0,
        (
            "%174\tmain ow\t/w/main\tow-sid\n"
            "%160\tmcp-parity-and-build wt\t/w/mcp-parity-and-build\tlane-sid"
        ),
    )
    transcript(
        "lane-sid",
        [
            {"type": "queue-operation", "content": "v0.1.234 queued"},
            {
                "type": "user",
                "timestamp": "2026-12-16T04:48:15Z",
                "message": {
                    "content": [
                        {
                            "type": "tool_result",
                            "content": "release v0.1.234 26d613a green",
                        }
                    ]
                },
            },
            {
                "type": "assistant",
                "timestamp": "2026-12-16T04:48:24Z",
                "message": {
                    "content": [
                        {"type": "text", "text": "#304 released as `v0.1.234`."}
                    ]
                },
            },
        ],
    )
    for target in (
        "%160",
        "lane-sid",
        "mcp-parity-and-build",
        "mcp-parity-and-build-80",
    ):
        lane, hits = mod.knows(target, ["v0.1.234"])
        assert lane and lane["pane"] == "%160", target
        assert [h[1] for h in hits] == ["tool result", "assistant"], target
    _, hits = mod.knows("%160", ["V0.1.234", "#304"])
    assert len(hits) == 1 and "released" in hits[0][2]
    _, hits = mod.knows("%160", ["v0.1.235"])
    assert hits == []
    assert mod.knows("nope", ["x"]) == (None, None)


def main():
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("ok")


if __name__ == "__main__":
    main()
