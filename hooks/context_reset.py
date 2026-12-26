#!/usr/bin/env python3
import glob
import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

HOOKS = Path(__file__).resolve().parent
CONFIG = HOOKS.parent / "config" / "context_reset.json"
STATE = Path(
    os.environ.get("CONTEXT_RESET_STATE")
    or Path.home() / ".local" / "state" / "claude-context-reset"
)
USAGE = Path.home() / ".cache" / "claude-usage" / "cache.json"
SAFE = re.compile(r"safe to exit:\s*(yes|no)\b", re.IGNORECASE)
# line start only: prose that mentions the verdict is not a wrap
WRAPPED = re.compile(
    r"^[^\w\n]*safe to exit:[^\w\n]*(yes|no)\b", re.IGNORECASE | re.MULTILINE
)
BACKGROUND_WAIT = 600
EXIT_WAIT = 90
SHELLS = {"bash", "zsh", "sh", "fish"}
VERSION = re.compile(r"^\d+\.\d+\.\d+$")
ALIASES = {"o": "clco", "f": "clcf", "s": "clcs"}
MODEL_NAMES = {"o": "Opus", "f": "Fable", "s": "Sonnet"}
HANDOFF = re.compile(r"(~?/[^\s`'\"<>()]+/handoffs/[^\s`'\"<>()]+\.md)")
EXIT_CHOICE = re.compile(r"^\s*❯ 1\. Exit and stop tasks", re.MULTILINE)
RULE = re.compile(r"^─{3,}")
EMPTY_BOX = re.compile(r"^❯[\s ]*$")
BACKGROUND = re.compile(r"background task|\b\d+ shells?\b|\b\d+ monitors?\b")
REASON = (
    "Context is {ctx} points from auto-compact. Run the wrap skill now (Skill tool, "
    "skill `wrap`): write this work's handoff with `status: ready` and a `## Paste prompt`, "
    "and end with its `safe to exit:` line. After you stop, this session exits and "
    "a new one starts in this pane from the handoff's paste prompt."
)


def config():
    try:
        cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cfg = {}
    return {
        "tmux_sessions": cfg.get("tmux_sessions") or [],
        "below": int(cfg.get("below", 20)),
        "idle_seconds": int(cfg.get("idle_seconds", 60)),
        "team_label": cfg.get("team_label", "rc-team"),
        "team_max_5h": int(cfg.get("team_max_5h", 70)),
        "team_max_7d": int(cfg.get("team_max_7d", 85)),
        "usage_max_age": int(cfg.get("usage_max_age", 900)),
    }


def tmux(*args, data=None):
    try:
        r = subprocess.run(
            ["tmux", *args],
            input=data,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def log(msg):
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        with open(STATE / "events.log", "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except OSError:
        pass


def notify(msg):
    log(f"notify {msg}")
    try:
        subprocess.run(
            [
                "osascript",
                "-e",
                f'display notification {json.dumps(msg)} with title "context reset"',
            ],
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def load_state(sid):
    try:
        return json.loads((STATE / f"{sid}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(sid, st):
    STATE.mkdir(parents=True, exist_ok=True)
    tmp = STATE / f"{sid}.json.tmp"
    tmp.write_text(json.dumps(st), encoding="utf-8")
    tmp.replace(STATE / f"{sid}.json")


def in_scope(session, cfg, pane=None):
    if pane and tmux("show-option", "-pqv", "-t", pane, "@claude_rollover") == "on":
        return True
    if not session:
        return False
    if session in cfg["tmux_sessions"]:
        return True
    return tmux("show-option", "-qv", "-t", session, "@lanewatch") == "on"


def gauge(pane):
    v = tmux("show-option", "-pqv", "-t", pane, "@claude_ctx")
    return int(v) if v.isdigit() else None


def box_empty(screen):
    lines = [ln for ln in screen.splitlines() if ln.strip()][-14:]
    for i, ln in enumerate(lines):
        if RULE.match(ln):
            return i + 1 < len(lines) and bool(EMPTY_BOX.match(lines[i + 1]))
    return False


def idle(pane):
    if tmux("show-option", "-pqv", "-t", pane, "@claude_state") != "ready":
        return False
    screen = tmux("capture-pane", "-p", "-t", pane)
    return "esc to interrupt" not in screen and box_empty(screen)


def background(pane):
    tail = "\n".join(tmux("capture-pane", "-p", "-t", pane).splitlines()[-6:])
    return bool(BACKGROUND.search(tail))


def ready_after(path, since):
    try:
        st = os.stat(path)
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return False
    return (
        st.st_mtime >= since - 5
        and re.search(r"^status: ready$", text, re.MULTILINE) is not None
    )


def paste_prompt(handoff):
    lines, inside, found = [], False, False
    try:
        text = Path(handoff).read_text(encoding="utf-8")
    except OSError:
        text = ""
    for ln in text.splitlines():
        if ln.startswith("## Paste prompt"):
            found = True
            continue
        if found and ln.startswith("```"):
            if inside:
                break
            inside = True
            continue
        if found and inside:
            lines.append(ln)
    prompt = "\n".join(lines).strip()
    return prompt or f"Read this handoff first and act on its Start here: {handoff}"


def last_text(data):
    text = data.get("last_assistant_message")
    if isinstance(text, str) and text:
        return text
    path = data.get("transcript_path") or ""
    if not path:
        return ""
    sys.path.insert(0, str(HOOKS))
    try:
        from _transcript import (
            last_assistant_text,
        )  # pylint: disable=import-outside-toplevel
    except ImportError:
        return ""
    return last_assistant_text(path)


def spawn_fresh(pane, handoff, since, sid):
    subprocess.Popen(  # pylint: disable=consider-using-with
        [
            sys.executable,
            str(HOOKS / "context_reset.py"),
            "--fresh",
            pane,
            handoff,
            str(since),
            sid,
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def finish(pane, sid, st, text):
    verdicts = SAFE.findall(text or "")
    if not verdicts:
        return
    if verdicts[-1].lower() == "no":
        st["phase"] = "held"
        save_state(sid, st)
        notify(f"{pane}: wrap ended 'safe to exit: no'; not cleared")
        return
    handoff = next(
        (
            p
            for p in map(os.path.expanduser, reversed(HANDOFF.findall(text)))
            if ready_after(p, st["since"])
        ),
        None,
    )
    if not handoff:
        st["phase"] = "held"
        save_state(sid, st)
        notify(f"{pane}: wrap named no ready handoff; not cleared")
        return
    st.update(phase="fresh", handoff=handoff)
    save_state(sid, st)
    log(f"{pane} {sid} wrapped, handoff {handoff}")
    spawn_fresh(pane, handoff, st["since"], sid)


def wait_idle(pane, seconds):
    end = time.time() + seconds
    while time.time() < end:
        if idle(pane):
            return True
        time.sleep(2)
    return False


def stall(sid, st, msg):
    st["phase"] = "stalled"
    save_state(sid, st)
    notify(msg)


def team_room(model, cfg, now=None):
    now = now or time.time()
    try:
        data = json.loads(USAGE.read_text(encoding="utf-8"))
        age = now - USAGE.stat().st_mtime
    except (OSError, ValueError):
        return False, "no usage cache"
    if age > cfg["usage_max_age"]:
        return False, f"usage cache {int(age)}s old"
    org = next(
        (o for o in data.get("orgs", []) if o.get("label") == cfg["team_label"]),
        None,
    )
    if not org:
        return False, "no team usage in cache"
    checks = [
        ("5h", org.get("five_hour"), cfg["team_max_5h"]),
        ("7d", org.get("seven_day"), cfg["team_max_7d"]),
    ]
    name = MODEL_NAMES.get(model)
    if name:
        checks.append(
            (f"{name} 7d", (org.get("models") or {}).get(name), cfg["team_max_7d"])
        )
    for label, window, cap in checks:
        used = (window or {}).get("used_pct")
        if used is not None and used >= cap:
            return False, f"team {label} at {used}%"
    return True, "team has room"


def launcher(model, cfg):
    team, why = team_room(model, cfg)
    return ALIASES.get(model, "clco") + ("" if team else "e"), why


def run(*cmd):
    try:
        return subprocess.run(
            cmd, capture_output=True, text=True, timeout=5, check=False
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def comm(pid):
    return Path(run("ps", "-o", "comm=", "-p", str(pid)).lstrip("-")).name


def claude_under_shell(pane):
    root = tmux("display", "-p", "-t", pane, "#{pane_pid}")
    if not root.isdigit() or comm(root) not in SHELLS:
        return None
    # pgrep skips its own ancestors, so a reset run from inside a session misses it
    for line in run("ps", "-A", "-o", "pid=,ppid=,comm=").splitlines():
        pid, ppid, name = (line.split(None, 2) + ["", ""])[:3]
        name = Path(name.lstrip("-")).name
        if ppid == root and (name == "claude" or VERSION.match(name)):
            return int(pid)
    return None


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def wait_gone(pid, seconds):
    end = time.time() + seconds
    while time.time() < end:
        if not alive(pid):
            return True
        time.sleep(2)
    return False


def relaunch(pane, handoff, sid, st, pid):
    path = tmux("display", "-p", "-t", pane, "#{pane_current_path}")
    alias, why = launcher(
        tmux("show-option", "-pqv", "-t", pane, "@claude_model"), config()
    )
    prompt_file = STATE / f"{sid}.prompt"
    prompt_file.write_text(paste_prompt(handoff), encoding="utf-8")
    tmux("send-keys", "-t", pane, "-l", "/exit")
    time.sleep(0.6)
    tmux("send-keys", "-t", pane, "Enter")
    time.sleep(3)
    screen = tmux("capture-pane", "-p", "-t", pane)
    # live crons or background shells make /exit ask before it stops them
    if alive(pid) and "Background work is running" in screen:
        if not EXIT_CHOICE.search(screen):
            notify(
                f"{pane}: /exit asked about background work with another choice selected; not relaunched"
            )
            return
        tmux("send-keys", "-t", pane, "Enter")
    if not wait_gone(pid, EXIT_WAIT):
        notify(f"{pane}: still in Claude {EXIT_WAIT}s after /exit; not relaunched")
        return
    time.sleep(1)
    cmd = f'{alias} --permission-mode bypassPermissions "$(cat {shlex.quote(str(prompt_file))})"'
    if path:
        cmd = f"cd {shlex.quote(path)} && {cmd}"
    tmux("send-keys", "-t", pane, "-l", cmd)
    time.sleep(0.3)
    tmux("send-keys", "-t", pane, "Enter")
    st.update(phase="done", launched=alias)
    save_state(sid, st)
    log(f"{pane} {sid} exited, relaunched with {alias} ({why}) from {handoff}")


def clear_in_place(pane, handoff, sid, st):
    tmux("send-keys", "-t", pane, "-l", "/clear")
    time.sleep(0.6)
    tmux("send-keys", "-t", pane, "Enter")
    time.sleep(4)
    if not wait_idle(pane, 30):
        notify(f"{pane}: not idle after /clear; prompt not pasted")
        return
    tmux("load-buffer", "-b", "context_reset", "-", data=paste_prompt(handoff))
    tmux("paste-buffer", "-p", "-d", "-b", "context_reset", "-t", pane)
    time.sleep(1.5)
    tmux("send-keys", "-t", pane, "Enter")
    st["phase"] = "done"
    save_state(sid, st)
    log(f"{pane} {sid} cleared and prompted from {handoff}")


def fresh(pane, handoff, since, sid):
    st = load_state(sid)
    end = time.time() + BACKGROUND_WAIT
    while True:
        if not wait_idle(pane, max(30, end - time.time())):
            stall(
                sid,
                st,
                f"{pane}: never idle after its wrap; it is asked to wrap again at its next stop",
            )
            return
        if not background(pane):
            break
        if time.time() >= end:
            stall(
                sid,
                st,
                f"{pane}: a background task still ran {BACKGROUND_WAIT // 60} min after its wrap; it is asked to wrap again at its next stop",
            )
            return
        time.sleep(10)
    if not ready_after(handoff, float(since)):
        notify(f"{pane}: {handoff} is no longer ready; not cleared")
        return
    # exiting a pane whose root process is claude would close the pane
    pid = claude_under_shell(pane)
    if pid:
        relaunch(pane, handoff, sid, st, pid)
    else:
        clear_in_place(pane, handoff, sid, st)


def transcript_of(sid):
    hits = glob.glob(str(Path.home() / ".claude" / "projects" / "*" / f"{sid}.jsonl"))
    return hits[0] if hits else ""


def sweep(cfg, now=None):
    now = now or time.time()
    fmt = "#{session_name}\t#{pane_id}\t#{@claude_session_id}\t#{@claude_ctx}\t#{@claude_state}\t#{@claude_state_at}"
    for line in tmux("list-panes", "-a", "-F", fmt).splitlines():
        sess, pane, sid, ctx, state, at = (line.split("\t") + [""] * 6)[:6]
        if not sid or not ctx.isdigit() or not in_scope(sess, cfg, pane):
            continue
        st = load_state(sid)
        at = float(at) if at.replace(".", "", 1).isdigit() else 0.0
        if st.get("phase") == "wrapping" and st.get("by") == "sweep":
            if state == "ready" and at > st["since"] + 5:
                finish(
                    pane, sid, st, last_text({"transcript_path": transcript_of(sid)})
                )
            continue
        if (
            (st and st.get("phase") != "stalled")
            or int(ctx) >= cfg["below"]
            or state != "ready"
        ):
            continue
        if now - at < cfg["idle_seconds"] or not idle(pane) or background(pane):
            continue
        save_state(
            sid,
            {
                "phase": "wrapping",
                "since": now,
                "pane": pane,
                "by": "sweep",
                "ctx": int(ctx),
            },
        )
        log(f"{pane} {sid} at {ctx}, idle: typed /wrap")
        tmux("send-keys", "-t", pane, "-l", "/wrap")
        time.sleep(0.6)
        tmux("send-keys", "-t", pane, "Enter")


def loop(seconds):
    STATE.mkdir(parents=True, exist_ok=True)
    pidfile = STATE / "loop.pid"
    try:
        os.kill(int(pidfile.read_text()), 0)
        print("context_reset loop already running")
        return
    except (OSError, ValueError):
        pidfile.write_text(str(os.getpid()))
    log(f"loop started, every {seconds}s")
    while True:
        try:
            sweep(config())
        # pylint: disable-next=broad-exception-caught
        except Exception as exc:  # noqa: BLE001
            log(f"sweep error {exc!r}")
        time.sleep(seconds)


def main():
    if sys.argv[1:2] == ["--fresh"]:
        fresh(*sys.argv[2:6])
        return
    if sys.argv[1:2] == ["--loop"]:
        loop(int(sys.argv[2]) if len(sys.argv) > 2 else 15)
        return
    if sys.argv[1:2] == ["--sweep"]:
        sweep(config())
        return
    if sys.argv[1:2] == ["--launcher"]:
        print("\t".join(launcher(sys.argv[2] if len(sys.argv) > 2 else "o", config())))
        return
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        return
    pane = os.environ.get("TMUX_PANE")
    if not pane or os.environ.get("CLAUDE_CODE_ENTRYPOINT", "cli").startswith("sdk"):
        return
    if WRAPPED.search(last_text(data)):
        tmux("set-option", "-p", "-t", pane, "@claude_wrapped", "1")
    cfg = config()
    if not in_scope(tmux("display", "-p", "-t", pane, "#S"), cfg, pane):
        return
    sid = data.get("session_id") or ""
    if not sid:
        return
    st = load_state(sid)
    if st.get("phase") == "wrapping":
        finish(pane, sid, st, last_text(data))
        return
    if (st and st.get("phase") != "stalled") or data.get("stop_hook_active"):
        return
    ctx = gauge(pane)
    if ctx is None or ctx >= cfg["below"]:
        return
    save_state(
        sid,
        {
            "phase": "wrapping",
            "since": time.time(),
            "pane": pane,
            "by": "hook",
            "ctx": ctx,
        },
    )
    log(f"{pane} {sid} at {ctx}: asked to wrap")
    print(json.dumps({"decision": "block", "reason": REASON.format(ctx=ctx)}))


if __name__ == "__main__":
    main()
