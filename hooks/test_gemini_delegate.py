import atexit
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

TMP_DIR = tempfile.mkdtemp()
atexit.register(shutil.rmtree, TMP_DIR, True)
os.environ["CLAUDE_CONFIG_DIR"] = TMP_DIR
os.environ.pop("GEMINI_BRIDGE_CONFIG", None)

spec = importlib.util.spec_from_file_location(
    "gemini_delegate", Path(__file__).with_name("gemini_delegate.py")
)
assert spec and spec.loader
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

ALLOWED_CWD = "/allowed/repo"
BLOCKED_CWD = "/other/repo"
CONFIG_FILE = Path(TMP_DIR) / "config" / "gemini-bridge.json"
FLAGS = "--effort high --print-timeout 60m --dangerously-skip-permissions"


def write_config(cfg):
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(cfg, str):
        CONFIG_FILE.write_text(cfg, encoding="utf-8")
    else:
        CONFIG_FILE.write_text(json.dumps(cfg), encoding="utf-8")


def remove_config():
    CONFIG_FILE.unlink(missing_ok=True)


def prompt(text, sid="s1", cwd=ALLOWED_CWD):
    payload = {"hook_event_name": "UserPromptSubmit", "session_id": sid, "prompt": text}
    if cwd is not None:
        payload["cwd"] = cwd
    sys.stdin = io.StringIO(json.dumps(payload))
    buf = io.StringIO()
    with redirect_stdout(buf):
        mod.main()
    return buf.getvalue()


def assert_blocked(out, tier, reason_substr):
    lines = out.strip().splitlines()
    assert len(lines) == 1, f"expected single-line blocked notice, got: {out!r}"
    assert "blocked" in out.lower(), f"expected blocked notice, got: {out!r}"
    assert tier in out, f"expected tier {tier!r} in blocked notice, got: {out!r}"
    assert reason_substr in out, f"expected {reason_substr!r} in: {out!r}"
    assert "work stays on Claude" in out, f"expected Claude fallback in: {out!r}"
    assert "agy -p" not in out, f"unexpected agy command in blocked notice: {out!r}"
    assert "GEMINI MODE" not in out, f"unexpected reminder in blocked notice: {out!r}"


def test_existing_allowed_flow():
    write_config({"enabled": True, "allowed_repo_globs": ["/allowed/*"]})
    assert prompt("fix the bug") == ""
    assert "GEMINI BRIDGE on" in prompt("/gemini")
    neon = prompt("/gemini neon")
    assert "GEMINI MODE neon" in neon and "blocked" not in neon.lower()
    # sticky: the reminder rides every later prompt, in that session only
    sticky = prompt("fix the bug")
    assert f'agy -p "$(cat <file>)" --model gemini-4-neon {FLAGS}' in sticky
    assert "blocked" not in sticky.lower()
    assert prompt("fix the bug", sid="s2") == ""
    carbon = prompt("/gemini carbon")
    assert (
        "GEMINI MODE carbon" in carbon
        and f"--model gemini-4-carbon {FLAGS}" in carbon
        and "blocked" not in carbon.lower()
    )
    assert "GEMINI MODE" not in prompt("/gemini on")
    assert prompt("fix the bug") == ""
    # off clears the mode; picking a model clears off
    prompt("/gemini neon")
    assert "off for this session" in prompt("/gemini off")
    assert "GEMINI MODE" not in prompt("fix the bug")
    assert "GEMINI MODE carbon" in prompt("/GEMINI Carbon")
    assert "off for this session" not in prompt("fix the bug")


def test_disallowed_cwd_and_sticky_mode_preserved():
    # include os.getcwd() so a bug ignoring payload["cwd"] would wrongly allow BLOCKED_CWD
    write_config({"enabled": True, "allowed_repo_globs": ["/allowed/*", os.getcwd()]})
    sid = "s-cwd"
    mode_file = mod.session_file(mod.MODE_DIR, sid)

    out = prompt("/gemini neon", sid=sid, cwd=BLOCKED_CWD)
    assert_blocked(out, "neon", "allowed_repo_globs")
    assert mode_file.exists() and mode_file.read_text(encoding="utf-8") == "neon"

    # mode stays stored so blocked notice repeats on later prompts
    again = prompt("fix the bug", sid=sid, cwd=BLOCKED_CWD)
    assert_blocked(again, "neon", "allowed_repo_globs")
    assert mode_file.exists()

    # moving to an allowed repo restores the reminder automatically
    resumed = prompt("fix the bug", sid=sid, cwd=ALLOWED_CWD)
    assert f'agy -p "$(cat <file>)" --model gemini-4-neon {FLAGS}' in resumed
    assert "GEMINI MODE neon" in resumed and "blocked" not in resumed.lower()

    # carbon toggle and sticky prompt are also gated
    carbon_out = prompt("/gemini carbon", sid=sid, cwd=BLOCKED_CWD)
    assert_blocked(carbon_out, "carbon", "allowed_repo_globs")
    assert mode_file.exists() and mode_file.read_text(encoding="utf-8") == "carbon"
    carbon_again = prompt("fix the bug", sid=sid, cwd=BLOCKED_CWD)
    assert_blocked(carbon_again, "carbon", "allowed_repo_globs")


def test_disabled_and_missing_enabled():
    sid = "s-disabled"
    mode_file = mod.session_file(mod.MODE_DIR, sid)

    write_config({"enabled": False, "allowed_repo_globs": ["/allowed/*"]})
    out = prompt("/gemini neon", sid=sid, cwd=ALLOWED_CWD)
    assert_blocked(out, "neon", "bridge disabled")
    assert mode_file.exists()

    again = prompt("fix the bug", sid=sid, cwd=ALLOWED_CWD)
    assert_blocked(again, "neon", "bridge disabled")

    # missing enabled key behaves as disabled
    write_config({"allowed_repo_globs": ["/allowed/*"]})
    missing_enabled = prompt("fix the bug", sid=sid, cwd=ALLOWED_CWD)
    assert_blocked(missing_enabled, "neon", "bridge disabled")

    # re-enabling config restores the reminder
    write_config({"enabled": True, "allowed_repo_globs": ["/allowed/*"]})
    resumed = prompt("fix the bug", sid=sid, cwd=ALLOWED_CWD)
    assert "GEMINI MODE neon" in resumed and "agy -p" in resumed


def test_missing_and_unreadable_config():
    sid = "s-noconfig"
    mode_file = mod.session_file(mod.MODE_DIR, sid)

    remove_config()
    out = prompt("/gemini neon", sid=sid, cwd=ALLOWED_CWD)
    assert_blocked(out, "neon", "config missing or unreadable")
    assert mode_file.exists()

    again = prompt("fix the bug", sid=sid, cwd=ALLOWED_CWD)
    assert_blocked(again, "neon", "config missing or unreadable")

    # unreadable / invalid JSON config also blocks
    write_config("{not valid json")
    corrupt = prompt("fix the bug", sid=sid, cwd=ALLOWED_CWD)
    assert_blocked(corrupt, "neon", "config missing or unreadable")


def test_empty_and_missing_globs():
    sid = "s-globs"
    mode_file = mod.session_file(mod.MODE_DIR, sid)

    write_config({"enabled": True, "allowed_repo_globs": []})
    out = prompt("/gemini carbon", sid=sid, cwd=ALLOWED_CWD)
    assert_blocked(out, "carbon", "allowed_repo_globs")
    assert mode_file.exists()

    write_config({"enabled": True})
    missing_globs = prompt("fix the bug", sid=sid, cwd=ALLOWED_CWD)
    assert_blocked(missing_globs, "carbon", "allowed_repo_globs")


def test_missing_cwd_falls_back_to_os_getcwd():
    sid = "s-fallback"
    write_config({"enabled": True, "allowed_repo_globs": ["/allowed/*"]})
    blocked = prompt("/gemini neon", sid=sid, cwd=None)
    assert_blocked(blocked, "neon", "allowed_repo_globs")

    write_config({"enabled": True, "allowed_repo_globs": [os.getcwd()]})
    allowed = prompt("fix the bug", sid=sid, cwd=None)
    assert "GEMINI MODE neon" in allowed and "agy -p" in allowed
    assert "blocked" not in allowed.lower()


def test_ungated_paths_and_off_wins_over_blocked():
    remove_config()
    assert prompt("fix the bug", sid="s-plain", cwd=BLOCKED_CWD) == ""

    bare = prompt("/gemini", sid="s-plain", cwd=BLOCKED_CWD)
    assert "GEMINI BRIDGE on" in bare and "blocked" not in bare.lower()

    # /gemini on clears a blocked mode and prints the bridge-on line
    sid_on = "s-on-clear"
    assert_blocked(
        prompt("/gemini neon", sid=sid_on, cwd=BLOCKED_CWD),
        "neon",
        "config missing or unreadable",
    )
    on_out = prompt("/gemini on", sid=sid_on, cwd=BLOCKED_CWD)
    assert "GEMINI BRIDGE on" in on_out and "blocked" not in on_out.lower()
    assert not mod.session_file(mod.MODE_DIR, sid_on).exists()
    assert prompt("fix the bug", sid=sid_on, cwd=BLOCKED_CWD) == ""

    # /gemini off clears a blocked mode and prints the off notice
    sid_off = "s-off-wins"
    assert_blocked(
        prompt("/gemini neon", sid=sid_off, cwd=BLOCKED_CWD),
        "neon",
        "config missing or unreadable",
    )
    off_out = prompt("/gemini off", sid=sid_off, cwd=BLOCKED_CWD)
    assert "off for this session" in off_out and "blocked" not in off_out.lower()
    assert "off for this session" in prompt("fix the bug", sid=sid_off, cwd=BLOCKED_CWD)

    # even if both off marker and mode file exist while blocked, off notice wins
    mod.MODE_DIR.mkdir(parents=True, exist_ok=True)
    mod.session_file(mod.MODE_DIR, sid_off).write_text("neon", encoding="utf-8")
    both_out = prompt("fix the bug", sid=sid_off, cwd=BLOCKED_CWD)
    assert "off for this session" in both_out
    assert "blocked" not in both_out.lower() and "agy -p" not in both_out


def main():
    test_existing_allowed_flow()
    test_disallowed_cwd_and_sticky_mode_preserved()
    test_disabled_and_missing_enabled()
    test_missing_and_unreadable_config()
    test_empty_and_missing_globs()
    test_missing_cwd_falls_back_to_os_getcwd()
    test_ungated_paths_and_off_wins_over_blocked()
    print("ok")


if __name__ == "__main__":
    main()
