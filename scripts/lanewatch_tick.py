#!/usr/bin/env python3
# usage: lanewatch_tick.py --loop [seconds] | --once [name] | --run <name> [text] | --event <name> <kind> <text> | --hold <name> <when> <note> | --holds <name> | --drop-hold <name> <id> | --status <name> | --knows <pane|session|worktree|agent> <term>...
import fcntl
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "hooks")]
import context_reset  # pylint: disable=wrong-import-position,import-error  # pyright: ignore[reportMissingImports]
import lane_tasks  # pylint: disable=wrong-import-position

PROMPT = ROOT / "config" / "lanewatch_tick.md"
BASE = lane_tasks.STATE / "tick"
SERVERS = Path.home() / ".claude.json"
PROJECTS = Path.home() / ".claude" / "projects"
MODELS = {"o": "opus", "f": "fable", "s": "sonnet", "h": "haiku"}
STATE_CAP = 4096
KEEP_RUNS = 50
WATCH_SECONDS = 20
DEFAULTS = {
    "brief": "",
    "model": "o",
    "heartbeat_minutes": 60,
    "poll_seconds": 300,
    "min_gap_seconds": 120,
    "max_per_hour": 6,
    "timeout_seconds": 900,
    "mcp": [],
    "servers": {},
    "allow": [],
    "prompt": "",
    "vars": {},
    "watch": [],
}


def instances():
    return {
        k: v
        for k, v in lane_tasks.config().items()
        if isinstance(v, dict) and "tick" in v
    }


def settings(entry):
    return {**DEFAULTS, **(entry.get("tick") or {})}


def home(name):
    d = BASE / name
    d.mkdir(parents=True, exist_ok=True)
    return d


def stamp(ts):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))


def log(name, msg):
    with open(home(name) / "tick.log", "a", encoding="utf-8") as fh:
        fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")


def notify(msg):
    try:
        subprocess.run(
            [
                "osascript",
                "-e",
                f'display notification {json.dumps(msg)} with title "lanewatch"',
            ],
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass


@contextmanager
def locked(path, block=True):
    with open(path, "a+", encoding="utf-8") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | (0 if block else fcntl.LOCK_NB))
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def read_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_json(path, data):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(path)


def queued(name):
    try:
        lines = (home(name) / "queue.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    events = []
    for ln in lines:
        try:
            events.append(json.loads(ln))
        except ValueError:
            pass
    return events


def enqueue(name, kind, text, key=None, now=None):
    d = home(name)
    with locked(d / "queue.lock"):
        if key and any(e.get("key") == key for e in queued(name)):
            return None
        ev = {
            "id": uuid.uuid4().hex[:8],
            "at": now or time.time(),
            "kind": kind,
            "text": text,
            "key": key,
        }
        with open(d / "queue.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(ev) + "\n")
    log(name, f"event {kind}: {text}")
    return ev["id"]


def drain(name, ids):
    d = home(name)
    with locked(d / "queue.lock"):
        keep = [e for e in queued(name) if e.get("id") not in ids]
        (d / "queue.jsonl").write_text(
            "".join(json.dumps(e) + "\n" for e in keep), encoding="utf-8"
        )


def parse_when(text, now=None):
    now = now or time.time()
    t = text.strip()
    if t[:1] == "+" and t[-1:] in ("m", "h", "d") and t[1:-1].isdigit():
        return now + int(t[1:-1]) * {"m": 60, "h": 3600, "d": 86400}[t[-1]]
    return datetime.fromisoformat(t).timestamp()


def add_hold(name, when, note, now=None):
    due = parse_when(when, now)
    d = home(name)
    hid = uuid.uuid4().hex[:6]
    with locked(d / "queue.lock"):
        holds = read_json(d / "holds.json", [])
        holds.append({"id": hid, "due": due, "note": note})
        write_json(d / "holds.json", sorted(holds, key=lambda h: h["due"]))
    log(name, f"hold {hid} at {stamp(due)}: {note}")
    return hid


def drop_hold(name, hid):
    d = home(name)
    with locked(d / "queue.lock"):
        holds = read_json(d / "holds.json", [])
        keep = [h for h in holds if h["id"] != hid]
        write_json(d / "holds.json", keep)
    if len(keep) < len(holds):
        log(name, f"hold {hid} dropped")
    return len(keep) < len(holds)


def release_holds(name, now):
    d = home(name)
    due = [h for h in read_json(d / "holds.json", []) if h["due"] <= now]
    for h in due:
        enqueue(
            name,
            "hold",
            f"{h['note']} (hold {h['id']}, due {stamp(h['due'])})",
            key=f"hold:{h['id']}",
            now=now,
        )
    if due:
        gone = {h["id"] for h in due}
        with locked(d / "queue.lock"):
            holds = read_json(d / "holds.json", [])
            write_json(d / "holds.json", [h for h in holds if h["id"] not in gone])


def watch_reset(name, entry, seen):
    path = context_reset.STATE / "events.log"
    try:
        size = path.stat().st_size
    except OSError:
        return
    off = seen.get("reset_offset")
    if off is None:
        seen["reset_offset"] = size
        return
    if off > size:
        off = 0
    with open(path, "rb") as fh:
        fh.seek(off)
        data = fh.read()
    data = data[: data.rfind(b"\n") + 1]
    seen["reset_offset"] = off + len(data)
    _, out = lane_tasks.run(
        "tmux",
        "list-panes",
        "-s",
        "-t",
        entry.get("tmux_session", ""),
        "-F",
        "#{pane_id}",
    )
    panes = set(out.split()) if out.startswith("%") else set()
    for ln in data.decode("utf-8", "replace").splitlines():
        if " notify " not in ln:
            continue
        msg = ln.split(" notify ", 1)[1]
        pane = msg.split(":", 1)[0]
        if panes and pane.startswith("%") and pane not in panes:
            continue
        enqueue(name, "reset", msg)


def watch_github(name, entry, cfg, seen, now):
    if now - seen.get("polled", 0) < cfg["poll_seconds"]:
        return
    seen["polled"] = now
    fx = lane_tasks.facts(entry, lane_tasks.panes(entry.get("tmux_session", "")), now)
    refs = [pr["ref"] for pr in fx["merged"]]
    if "merged" in seen:
        known = set(seen["merged"])
        for pr in fx["merged"]:
            if pr["ref"] in known:
                continue
            rel = f", release {pr['release']}" if pr.get("release") else ""
            enqueue(
                name,
                "pr_merged",
                f"{pr['ref']} {pr['title']} merged {pr['merged']}{rel}",
                key=f"merged:{pr['ref']}",
            )
    seen["merged"] = (refs + [r for r in seen.get("merged", []) if r not in refs])[:100]
    prod = {n: v for n, v in fx["prod"] if v != "unreachable"}
    old = seen.get("prod")
    if old is not None:
        for n, v in prod.items():
            if old.get(n) not in (None, v):
                enqueue(
                    name,
                    "release",
                    f"{n} production now {v} (was {old[n]})",
                    key=f"release:{n}:{v}",
                )
    seen["prod"] = {**(old or {}), **prod}


def watch_command(name, argv):
    try:
        r = subprocess.run(
            argv, capture_output=True, text=True, timeout=WATCH_SECONDS, check=True
        )
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        log(name, f"watch error {exc!r}")
        return
    line = r.stdout.partition("\n")[0].strip()
    if line:
        enqueue(name, "watch", line, key="watch")


def heartbeat(name, cfg, seen, now):
    since = seen.get("last_tick") or seen["born"]
    if now - since >= cfg["heartbeat_minutes"] * 60 and not queued(name):
        enqueue(name, "heartbeat", "scheduled sweep", key="heartbeat", now=now)


def due(cfg, seen, events, now):
    if not events:
        return False
    gap = cfg["min_gap_seconds"] * 2 ** min(seen.get("fails", 0), 5)
    if now - seen.get("last_start", 0) < gap:
        return False
    recent = [t for t in seen.get("starts", []) if now - t < 3600]
    return len(recent) < cfg["max_per_hour"]


def account(cfg):
    team, why = context_reset.team_room(cfg["model"], context_reset.config())
    return (".claude-team" if team else ".claude-ent"), why


def mcp_servers(names):
    servers = read_json(SERVERS, {}).get("mcpServers", {})
    return {n: servers[n] for n in names if n in servers}


def prompt_for(name, cfg, events, now):
    d = home(name)
    try:
        state = (d / "state.md").read_text(encoding="utf-8")
    except OSError:
        state = "(empty: this is the first tick)"
    size = len(state.encode())
    if size > STATE_CAP:
        state += f"\n\n(state.md is {size} bytes, over {STATE_CAP}: trim it this tick.)"
    lines = [f"- [{e['kind']}] {stamp(e['at'])} {e['text']}" for e in events]
    fills = {
        **{
            k: v if isinstance(v, str) else json.dumps(v)
            for k, v in cfg["vars"].items()
        },
        "name": name,
        "brief": cfg["brief"] or "(none)",
        "now": time.strftime("%Y-%m-%d %H:%M %Z", time.localtime(now)),
        "tick": str(Path(__file__).resolve()),
        "state_path": str(d / "state.md"),
        "state": state,
        "events": "\n".join(lines),
    }
    text = Path(cfg["prompt"] or PROMPT).expanduser().read_text(encoding="utf-8")
    for k, v in fills.items():
        text = text.replace("{{" + k + "}}", v)
    return text


def call(cmd, text, cwd, env, timeout):
    try:
        r = subprocess.run(
            cmd,
            input=text,
            capture_output=True,
            text=True,
            cwd=cwd,
            env=env,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout
        return -9, out.decode() if isinstance(out, bytes) else out or "", "timeout"
    except OSError as exc:
        return -1, "", str(exc)
    return r.returncode, r.stdout, r.stderr


def result_of(out):
    try:
        data = json.loads(out)
    except ValueError:
        return {}
    if isinstance(data, list):
        data = next(
            (
                e
                for e in reversed(data)
                if isinstance(e, dict) and e.get("type") == "result"
            ),
            {},
        )
    return data if isinstance(data, dict) else {}


def run_tick(name, cfg, events, now):
    d = home(name)
    with locked(d / "tick.lock", block=False) as got:
        if not got:
            log(name, "tick skipped: another tick holds the lock")
            return None
        profile, why = account(cfg)
        mcp = d / "mcp.json"
        mcp.touch(mode=0o600)
        os.chmod(mcp, 0o600)
        mcp.write_text(
            json.dumps({"mcpServers": {**mcp_servers(cfg["mcp"]), **cfg["servers"]}}),
            encoding="utf-8",
        )
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("TMUX", "TMUX_PANE", "ANTHROPIC_API_KEY")
        }
        env["CLAUDE_SECURESTORAGE_CONFIG_DIR"] = str(Path.home() / profile)
        cmd = [
            shutil.which("claude") or "claude",
            "-p",
            "--model",
            MODELS.get(cfg["model"], "opus"),
            "--permission-mode",
            "dontAsk" if cfg["allow"] else "bypassPermissions",
            "--no-session-persistence",
            "--settings",
            json.dumps({"disableAllHooks": True}),
            "--strict-mcp-config",
            "--mcp-config",
            str(mcp),
            "--output-format",
            "json",
        ]
        if cfg["allow"]:
            # user settings hold their own allow rules, which add to the flag's
            cmd += ["--setting-sources", "local"]
            cmd += ["--allowedTools", ",".join(cfg["allow"])]
        start = time.time()
        rc, out, err = call(
            cmd, prompt_for(name, cfg, events, now), d, env, cfg["timeout_seconds"]
        )
        res = result_of(out)
        ok = rc == 0 and bool(res) and not res.get("is_error")
        runs = d / "runs"
        runs.mkdir(exist_ok=True)
        (
            runs / f"{time.strftime('%Y%m%d_%H%M%S', time.localtime(start))}.json"
        ).write_text(out or err, encoding="utf-8")
        for old in sorted(runs.glob("*.json"))[:-KEEP_RUNS]:
            old.unlink()
        rec = {
            "start": start,
            "secs": round(time.time() - start),
            "events": [e["kind"] for e in events],
            "ok": ok,
            "rc": rc,
            "cost": res.get("total_cost_usd"),
            "turns": res.get("num_turns"),
            "account": profile.strip("."),
            "why": why,
            "result": str(res.get("result") or err or "")[:400],
        }
        with open(d / "ticks.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")
        log(
            name,
            f"tick {'ok' if ok else f'failed rc={rc}'} {rec['secs']}s cost={rec['cost']} "
            f"{rec['account']} [{', '.join(rec['events'])}] {rec['result'][:160]!r}",
        )
        return ok


def lane_of(target):
    _, out = lane_tasks.run(
        "tmux",
        "list-panes",
        "-a",
        "-F",
        "#{pane_id}\t#{window_name}\t#{pane_current_path}\t#{@claude_session_id}",
    )
    lanes = []
    for ln in out.splitlines():
        parts = ln.split("\t")
        if len(parts) == 4 and parts[3]:
            lanes.append(dict(zip(("pane", "window", "path", "sid"), parts)))
    base = target.rsplit("-", 1)[0]
    for test in (
        lambda x: target in (x["pane"], x["sid"]),
        lambda x: target == Path(x["path"]).name,
        lambda x: base == Path(x["path"]).name,
        lambda x: target in x["window"],
    ):
        hit = next((x for x in lanes if test(x)), None)
        if hit:
            return hit
    return None


def said(e):
    c = (e.get("message") or {}).get("content")
    if isinstance(c, str):
        return ("message" if "<cross-session-message" in c else "user"), c
    parts, role = [], "assistant" if e.get("type") == "assistant" else "user"
    for x in c or []:
        if not isinstance(x, dict):
            continue
        if x.get("type") == "text":
            parts.append(x.get("text", ""))
        elif x.get("type") == "tool_use":
            parts.append(json.dumps(x.get("input")))
        elif x.get("type") == "tool_result":
            v = x.get("content")
            parts.append(v if isinstance(v, str) else json.dumps(v))
            role = "tool result"
    return role, "\n".join(parts)


def knows(target, terms):
    lane = lane_of(target)
    if not lane:
        return None, None
    path = next(PROJECTS.glob(f"*/{lane['sid']}.jsonl"), None)
    if not path:
        return lane, None
    low = [t.lower() for t in terms]
    hits = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for ln in fh:
            if not all(t in ln.lower() for t in low):
                continue
            try:
                e = json.loads(ln)
            except ValueError:
                continue
            if e.get("type") not in ("user", "assistant"):
                continue
            role, text = said(e)
            flat = " ".join(text.split())
            at = flat.lower().find(low[0])
            if at < 0 or not all(t in flat.lower() for t in low):
                continue
            ts = e.get("timestamp", "")
            when = (
                datetime.fromisoformat(ts).astimezone().strftime("%Y-%m-%d %H:%M:%S")
                if ts
                else "?"
            )
            hits.append((when, role, flat[max(0, at - 120) : at + 160]))
    return lane, hits


def once(now=None, force=None, only=None):
    for name, entry in instances().items():
        if only and name != only:
            continue
        t = now or time.time()
        cfg = settings(entry)
        d = home(name)
        seen = read_json(d / "seen.json", {})
        seen.setdefault("born", t)
        try:
            release_holds(name, t)
            if entry.get("tmux_session"):
                watch_reset(name, entry, seen)
                watch_github(name, entry, cfg, seen, t)
            if cfg["watch"]:
                watch_command(name, cfg["watch"])
            heartbeat(name, cfg, seen, t)
        # pylint: disable-next=broad-exception-caught
        except Exception as exc:  # noqa: BLE001
            log(name, f"watch error {exc!r}")
        events = queued(name)
        if events and (name == force or due(cfg, seen, events, t)):
            seen["last_start"] = t
            seen["starts"] = [s for s in seen.get("starts", []) if t - s < 3600] + [t]
            write_json(d / "seen.json", seen)
            ok = run_tick(name, cfg, events, t)
            if ok:
                drain(name, {e["id"] for e in events})
                seen["last_tick"] = time.time()
                seen["fails"] = 0
            elif ok is False:
                seen["fails"] = seen.get("fails", 0) + 1
                if seen["fails"] in (1, 3) or seen["fails"] % 10 == 0:
                    notify(
                        f"{name} tick failed {seen['fails']} times in a row; "
                        f"log {d / 'tick.log'}"
                    )
        write_json(d / "seen.json", seen)


def status(name):
    d = home(name)
    cfg = settings(instances().get(name, {}))
    seen = read_json(d / "seen.json", {})
    events = queued(name)
    print(f"queue: {len(events)}")
    for e in events:
        print(f"  [{e['kind']}] {stamp(e['at'])} {e['text']}")
    holds = read_json(d / "holds.json", [])
    print(f"holds: {len(holds)}")
    for h in holds:
        print(f"  {h['id']} {stamp(h['due'])} {h['note']}")
    last = seen.get("last_tick")
    beat = (last or seen.get("born", time.time())) + cfg["heartbeat_minutes"] * 60
    print(
        f"last tick: {stamp(last) if last else 'never'}; fails: {seen.get('fails', 0)}; "
        f"next heartbeat: {stamp(beat)}"
    )
    try:
        tail = (d / "ticks.jsonl").read_text(encoding="utf-8").splitlines()[-3:]
    except OSError:
        tail = []
    for ln in tail:
        r = json.loads(ln)
        print(
            f"  {stamp(r['start'])} {'ok' if r['ok'] else 'failed'} {r['secs']}s "
            f"cost={r['cost']} [{', '.join(r['events'])}] {r['result'][:120]}"
        )


def loop(seconds):
    BASE.mkdir(parents=True, exist_ok=True)
    pidfile = BASE / "loop.pid"
    try:
        os.kill(int(pidfile.read_text()), 0)
        print("lanewatch_tick loop already running")
        return
    except (OSError, ValueError):
        pidfile.write_text(str(os.getpid()))
    for name in instances():
        log(name, f"loop started, every {seconds}s")
    while True:
        try:
            once()
        # pylint: disable-next=broad-exception-caught
        except Exception as exc:  # noqa: BLE001
            for name in instances():
                log(name, f"once error {exc!r}")
        time.sleep(seconds)


def main():
    a = sys.argv[1:]
    if a[:1] == ["--loop"]:
        loop(int(a[1]) if len(a) > 1 else 60)
    elif a[:1] == ["--once"]:
        once(only=a[1] if len(a) > 1 else None)
    elif a[:1] == ["--run"] and len(a) > 1:
        enqueue(a[1], "manual", " ".join(a[2:]) or "run requested", key="manual")
        once(force=a[1], only=a[1])
        status(a[1])
    elif a[:1] == ["--event"] and len(a) > 3:
        print(enqueue(a[1], a[2], " ".join(a[3:])) or "already queued")
    elif a[:1] == ["--hold"] and len(a) > 3:
        print(add_hold(a[1], a[2], " ".join(a[3:])))
    elif a[:1] == ["--holds"] and len(a) > 1:
        for h in read_json(home(a[1]) / "holds.json", []):
            print(f"{h['id']}\t{stamp(h['due'])}\t{h['note']}")
    elif a[:1] == ["--drop-hold"] and len(a) > 2:
        print("dropped" if drop_hold(a[1], a[2]) else "no such hold")
    elif a[:1] == ["--knows"] and len(a) > 2:
        lane, hits = knows(a[1], a[2:])
        if lane is None or hits is None:
            print(
                f"no transcript for lane {a[1]!r}"
                + (f" (session {lane['sid']})" if lane else "")
            )
            sys.exit(2)
        print(
            f"lane {lane['pane']} {lane['window']}, session {lane['sid']}: {len(hits)} mentions of {' + '.join(a[2:])}"
        )
        for when, role, text in hits[:1] + hits[1:][-4:]:
            print(f"  {when} {role}: {text}")
        sys.exit(0 if hits else 1)
    elif a[:1] == ["--status"] and len(a) > 1:
        status(a[1])
    else:
        print(Path(__file__).read_text(encoding="utf-8").splitlines()[1])


if __name__ == "__main__":
    main()
