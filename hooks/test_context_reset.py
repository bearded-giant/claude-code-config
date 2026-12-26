import importlib.util
import io
import json
import os
import sys
import tempfile
import time
import types
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any

TMP = tempfile.mkdtemp()
os.environ["CONTEXT_RESET_STATE"] = os.path.join(TMP, "state")


def load(name) -> Any:
    spec = importlib.util.spec_from_file_location(
        name, Path(__file__).with_name(f"{name}.py")
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mod = load("context_reset")
cfg_file = Path(TMP) / "context_reset.json"
cfg_file.write_text(
    json.dumps({"tmux_sessions": ["slayer"], "below": 20, "idle_seconds": 60})
)
mod.CONFIG = cfg_file

IDLE_SCREEN = "done\n" + "─" * 40 + " lane ─\n❯ \n" + "─" * 40 + "\n  [E] │ opus │ x\n"
TYPED_SCREEN = "done\n" + "─" * 40 + " lane ─\n❯ /clear\n" + "─" * 40 + "\n"

panes: dict = {}
sent: list = []
spawned: list = []
notes: list = []


def fake_tmux(*args, data=None):  # pylint: disable=unused-argument
    del data
    if args[0] == "display":
        return {
            "#S": panes.get("session", "slayer"),
            "#{pane_current_command}": panes.get("cmd", "bash"),
            "#{pane_current_path}": panes.get("path", "/w/lane dir"),
        }.get(args[-1], "")
    if args[0] == "show-option":
        return panes.get(args[-1], "")
    if args[0] == "set-option":
        panes[args[-2]] = args[-1]
        return ""
    if args[0] == "capture-pane":
        if "/exit" in sent and "after_exit" in panes:
            return panes["after_exit"]
        return panes.get("screen", IDLE_SCREEN)
    if args[0] == "send-keys":
        sent.append(args[-1])
        return ""
    if args[0] == "list-panes":
        return panes.get("list", "")
    return ""


mod.tmux = fake_tmux
mod.spawn_fresh = lambda *a: spawned.append(a)
mod.notify = notes.append
mod.time = types.SimpleNamespace(
    time=time.time, sleep=lambda _s: None, strftime=time.strftime
)
mod.USAGE = Path(TMP) / "usage.json"
roots: list = [4242]
exited: list = [True]
mod.claude_under_shell = lambda _pane: roots[0]
mod.alive = lambda _pid: not exited[0]


def usage(age=0, **team):
    org = {"id": "t", "label": "rc-team"}
    org.update(team)
    mod.USAGE.write_text(
        json.dumps({"orgs": [{"id": "e", "label": "rc-inc"}, org]}), encoding="utf-8"
    )
    os.utime(mod.USAGE, (time.time() - age, time.time() - age))


def reset(**opts):
    panes.clear()
    panes.update(opts)
    sent.clear()
    spawned.clear()
    notes.clear()
    for f in Path(mod.STATE).glob("*.json"):
        f.unlink()


def run_hook(payload):
    os.environ["TMUX_PANE"] = "%1"
    sys.stdin = io.StringIO(json.dumps(payload))
    buf = io.StringIO()
    with redirect_stdout(buf):
        mod.main()
    out = buf.getvalue().strip()
    return json.loads(out) if out else None


def handoff(status="ready", prompt="Resume lane X.\nStep 1."):
    path = Path(TMP) / "handoffs" / "features" / "lane.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"---\nstatus: {status}\n---\n# H\n\n## Paste prompt\n\n```\n{prompt}\n```\n"
    )
    return str(path)


def test_other_tmux_session_is_left_alone():
    reset(session="work", **{"@claude_ctx": "5"})
    assert run_hook({"session_id": "s1"}) is None


def test_a_wrap_verdict_flags_the_pane_in_any_tmux_session():
    for text, flagged in (
        ("Handoff\n- x\nsafe to exit: yes\n\nrepo!1 https://x", True),
        ("safe to exit: no: push recharge-auth", True),
        ("**safe to exit: yes**", True),
        ("Wrap ends with `safe to exit: yes`, then /clear.", False),
        ("done", False),
    ):
        reset(session="work")
        run_hook({"session_id": "s1", "last_assistant_message": text})
        assert ("@claude_wrapped" in panes) is flagged, text


def test_a_session_turned_on_by_its_tmux_option_is_in_scope():
    reset(session="work", **{"@claude_ctx": "12", "@lanewatch": "on"})
    out = run_hook({"session_id": "s9"})
    assert out is not None and out["decision"] == "block"


def test_a_pane_turned_on_by_its_own_option_is_in_scope():
    reset(session="work", **{"@claude_ctx": "12", "@claude_rollover": "on"})
    out = run_hook({"session_id": "s10"})
    assert out is not None and out["decision"] == "block"


def test_low_context_blocks_with_a_wrap_order():
    reset(**{"@claude_ctx": "12"})
    out = run_hook({"session_id": "s1"})
    assert out is not None
    assert out["decision"] == "block"
    assert "12 points" in out["reason"] and "wrap" in out["reason"]
    assert mod.load_state("s1")["phase"] == "wrapping"


def test_enough_context_does_nothing():
    reset(**{"@claude_ctx": "45"})
    assert run_hook({"session_id": "s1"}) is None
    assert mod.load_state("s1") == {}


def test_retry_stop_does_not_block_twice():
    reset(**{"@claude_ctx": "12"})
    assert run_hook({"session_id": "s1", "stop_hook_active": True}) is None


def test_wrap_with_ready_handoff_spawns_the_reset():
    reset(**{"@claude_ctx": "12"})
    run_hook({"session_id": "s1"})
    path = handoff()
    text = f"Handoff\n- {path}\nsafe to exit: yes"
    assert (
        run_hook(
            {
                "session_id": "s1",
                "stop_hook_active": True,
                "last_assistant_message": text,
            }
        )
        is None
    )
    assert spawned and spawned[0][1] == path
    assert mod.load_state("s1")["phase"] == "fresh"


def test_wrap_not_safe_is_held():
    reset(**{"@claude_ctx": "12"})
    run_hook({"session_id": "s1"})
    run_hook(
        {
            "session_id": "s1",
            "stop_hook_active": True,
            "last_assistant_message": "safe to exit: no",
        }
    )
    assert not spawned and notes
    assert mod.load_state("s1")["phase"] == "held"


def test_stale_handoff_is_not_used():
    reset(**{"@claude_ctx": "12"})
    path = handoff()
    os.utime(path, (time.time() - 3600, time.time() - 3600))
    run_hook({"session_id": "s1"})
    run_hook(
        {
            "session_id": "s1",
            "stop_hook_active": True,
            "last_assistant_message": f"{path}\nsafe to exit: yes",
        }
    )
    assert not spawned and mod.load_state("s1")["phase"] == "held"


def test_the_last_verdict_counts_and_nothing_is_not_no():
    reset(**{"@claude_ctx": "12"})
    run_hook({"session_id": "s1"})
    path = handoff()
    text = f"Safe to exit: nothing is open\n{path}\nsafe to exit: yes"
    run_hook(
        {"session_id": "s1", "stop_hook_active": True, "last_assistant_message": text}
    )
    assert spawned and mod.load_state("s1")["phase"] == "fresh"


def test_a_stalled_reset_asks_to_wrap_again():
    reset(**{"@claude_ctx": "3"})
    mod.save_state(
        "s1", {"phase": "stalled", "since": time.time() - 3000, "by": "hook"}
    )
    out = run_hook({"session_id": "s1"})
    assert out is not None and out["decision"] == "block"
    assert mod.load_state("s1")["phase"] == "wrapping"
    mod.save_state("s1", {"phase": "held", "since": time.time(), "by": "hook"})
    assert run_hook({"session_id": "s1"}) is None


def test_paste_prompt_and_fallback():
    assert (
        mod.paste_prompt(handoff(prompt="Line one\nLine two")) == "Line one\nLine two"
    )
    missing = str(Path(TMP) / "nope.md")
    assert missing in mod.paste_prompt(missing)


def test_box_empty_reads_the_prompt_box():
    assert mod.box_empty(IDLE_SCREEN)
    assert not mod.box_empty(TYPED_SCREEN)
    assert not mod.box_empty("no claude here\n$ ")


def test_sweep_leaves_a_pane_with_a_background_task():
    now = time.time()
    reset(
        list=f"slayer\t%2\ts2\t11\tready\t{now - 120}",
        screen=IDLE_SCREEN + "  ⏵⏵ bypass permissions on · 1 shell, 1 monitor\n",
        **{"@claude_state": "ready"},
    )
    mod.sweep(mod.config(), now=now)
    assert not sent


def test_sweep_types_wrap_into_a_low_idle_pane():
    now = time.time()
    reset(list=f"slayer\t%2\ts2\t11\tready\t{now - 120}", **{"@claude_state": "ready"})
    mod.sweep(mod.config(), now=now)
    assert sent == ["/wrap", "Enter"]
    assert mod.load_state("s2")["by"] == "sweep"


def test_sweep_waits_out_a_fresh_idle_and_skips_handled_sessions():
    now = time.time()
    reset(list=f"slayer\t%2\ts2\t11\tready\t{now - 10}", **{"@claude_state": "ready"})
    mod.sweep(mod.config(), now=now)
    assert not sent
    mod.save_state("s2", {"phase": "wrapping", "since": now, "by": "hook"})
    panes["list"] = f"slayer\t%2\ts2\t11\tready\t{now - 120}"
    mod.sweep(mod.config(), now=now)
    assert not sent


def test_launcher_takes_team_while_it_has_room():
    cfg = mod.config()
    usage(five_hour={"used_pct": 10}, seven_day={"used_pct": 40})
    assert mod.launcher("o", cfg)[0] == "clco"
    assert mod.launcher("f", cfg)[0] == "clcf"
    assert mod.launcher("", cfg)[0] == "clco"


def test_launcher_moves_to_enterprise_when_team_runs_low():
    cfg = mod.config()
    usage(five_hour={"used_pct": 0}, seven_day={"used_pct": 97})
    assert mod.launcher("o", cfg) == ("clcoe", "team 7d at 97%")
    usage(five_hour={"used_pct": 85}, seven_day={"used_pct": 10})
    assert mod.launcher("f", cfg)[0] == "clcfe"
    usage(
        five_hour={"used_pct": 5},
        seven_day={"used_pct": 50},
        models={"Fable": {"used_pct": 95}},
    )
    assert mod.launcher("f", cfg)[0] == "clcfe"
    assert mod.launcher("o", cfg)[0] == "clco"


def test_launcher_without_fresh_usage_takes_enterprise():
    cfg = mod.config()
    usage(age=3600, five_hour={"used_pct": 0}, seven_day={"used_pct": 0})
    assert mod.launcher("o", cfg)[0] == "clcoe"
    mod.USAGE.unlink()
    assert mod.launcher("o", cfg) == ("clcoe", "no usage cache")


def test_launcher_flag_prints_alias_and_reason():
    usage(five_hour={"used_pct": 0}, seven_day={"used_pct": 97})
    argv, sys.argv = sys.argv, ["context_reset.py", "--launcher", "f"]
    buf = io.StringIO()
    try:
        with redirect_stdout(buf):
            mod.main()
    finally:
        sys.argv = argv
    assert buf.getvalue() == "clcfe\tteam 7d at 97%\n"


def test_reset_exits_and_relaunches_with_bypass():
    reset(**{"@claude_state": "ready", "@claude_model": "o"})
    usage(five_hour={"used_pct": 0}, seven_day={"used_pct": 97})
    h = handoff(prompt="Resume lane X.")
    mod.save_state("s1", {"phase": "fresh", "since": time.time()})
    mod.fresh("%1", h, str(time.time()), "s1")
    assert sent[:2] == ["/exit", "Enter"]
    assert sent[2].startswith(
        "cd '/w/lane dir' && clcoe --permission-mode bypassPermissions"
    )
    assert sent[3] == "Enter"
    prompt_file = Path(mod.STATE) / "s1.prompt"
    assert prompt_file.read_text(encoding="utf-8") == "Resume lane X."
    assert mod.load_state("s1")["launched"] == "clcoe"


def test_reset_waits_for_claude_to_exit_before_relaunching():
    reset(**{"@claude_state": "ready", "@claude_model": "o"})
    exited[0] = False
    mod.EXIT_WAIT, wait = 0, mod.EXIT_WAIT
    try:
        mod.fresh("%1", handoff(), str(time.time()), "s1")
    finally:
        mod.EXIT_WAIT = wait
        exited[0] = True
    assert sent == ["/exit", "Enter"] and notes


EXIT_DIALOG_SCREEN = (
    "❯ /exit\n" + "─" * 40 + "\n  Background work is running\n"
    "  The following will stop when you exit:\n  scheduled task · every 5 minutes\n"
    "  {a}1. Exit and stop tasks\n  {b}2. Move to background and exit\n    3. Stay\n"
    "  enter to confirm · esc to cancel\n"
)


def test_reset_confirms_the_background_work_dialog():
    reset(
        **{
            "@claude_state": "ready",
            "@claude_model": "o",
            "after_exit": EXIT_DIALOG_SCREEN.format(a="❯ ", b="  "),
        }
    )
    usage(five_hour={"used_pct": 0}, seven_day={"used_pct": 97})
    mod.alive = lambda _pid: sent.count("Enter") < 2
    mod.EXIT_WAIT, wait = 1, mod.EXIT_WAIT
    try:
        mod.fresh("%1", handoff(), str(time.time()), "s1")
    finally:
        mod.alive = lambda _pid: not exited[0]
        mod.EXIT_WAIT = wait
    assert sent[:3] == ["/exit", "Enter", "Enter"]
    assert "clcoe --permission-mode bypassPermissions" in sent[3]
    assert mod.load_state("s1")["phase"] == "done"


def test_reset_leaves_an_exit_dialog_with_another_choice_selected():
    reset(
        **{
            "@claude_state": "ready",
            "@claude_model": "o",
            "after_exit": EXIT_DIALOG_SCREEN.format(a="  ", b="❯ "),
        }
    )
    exited[0] = False
    mod.EXIT_WAIT, wait = 0, mod.EXIT_WAIT
    try:
        mod.fresh("%1", handoff(), str(time.time()), "s1")
    finally:
        exited[0] = True
        mod.EXIT_WAIT = wait
    assert sent == ["/exit", "Enter"] and notes


def test_wrap_naming_a_home_relative_handoff_spawns_the_reset():
    reset(**{"@claude_ctx": "12"})
    run_hook({"session_id": "s1"})
    home = Path(TMP) / "home"
    path = home / "notes" / "handoffs" / "features" / "lane.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("---\nstatus: ready\n---\n# H\n")
    old = os.environ["HOME"]
    os.environ["HOME"] = str(home)
    try:
        run_hook(
            {
                "session_id": "s1",
                "stop_hook_active": True,
                "last_assistant_message": "Handoff\n- ~/notes/handoffs/features/lane.md\nsafe to exit: yes",
            }
        )
    finally:
        os.environ["HOME"] = old
    assert spawned and spawned[0][1] == str(path)


def test_reset_clears_in_place_when_claude_is_the_pane_root():
    reset(**{"@claude_state": "ready", "@claude_model": "o"})
    roots[0] = None
    mod.fresh("%1", handoff(), str(time.time()), "s1")
    roots[0] = 4242
    assert sent[:2] == ["/clear", "Enter"] and sent[-1] == "Enter"
    assert mod.load_state("s1")["phase"] == "done"


def main():
    os.environ["CLAUDE_CODE_ENTRYPOINT"] = "cli"
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("ok")


if __name__ == "__main__":
    main()
