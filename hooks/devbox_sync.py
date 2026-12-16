#!/usr/bin/env python3
import base64
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

HOME = Path.home()
BOX = os.environ.get("VPS_HOST", "devbox")
STATE = HOME / ".claude/state"
STAMP = STATE / "devbox_sync.hash"
LOG = STATE / "devbox_sync.log"

# runs on the box; the claude cli owns writes to ~/.claude.json, which running sessions also rewrite
REMOTE = r"""
import base64, json, os, shutil, subprocess, sys
from pathlib import Path
home = Path.home()
os.environ["PATH"] = f"{home}/.local/bin:{home}/.bun/bin:{os.environ.get('PATH', '')}"
want = json.loads(base64.b64decode(sys.argv[1]))
state_file = home / ".claude/state/devbox_sync.json"
try:
    prev = json.loads(state_file.read_text())
except (OSError, ValueError):
    prev = {"user": [], "projects": {}}
cj = json.loads((home / ".claude.json").read_text())
out = []

def fix(name, entry, mine):
    e = dict(entry)
    missing = [a for a in e.get("args") or [] if isinstance(a, str) and a.startswith("/") and not os.path.exists(a)]
    if missing:
        out.append(f"{name}: {missing[0]} is not on the box" + ("; kept the box's own entry" if mine else ""))
        if mine:
            return None
    cmd = e.get("command")
    if cmd and not (os.path.isabs(cmd) and os.path.exists(cmd)):
        found = shutil.which(os.path.basename(cmd))
        if found:
            e["command"] = found
        else:
            out.append(f"{name}: no {os.path.basename(cmd)} on the box")
    return e

def claude(cwd, *args):
    return subprocess.run(["claude", "mcp", *args], cwd=cwd, capture_output=True, text=True)

def apply(scope, cwd, have, wanted, before):
    for name, entry in wanted.items():
        e = fix(name, entry, have.get(name))
        if e is None or have.get(name) == e:
            continue
        if name in have:
            claude(cwd, "remove", "-s", scope, name)
        r = claude(cwd, "add-json", "-s", scope, name, json.dumps(e))
        verb = "updated" if name in have else "added"
        out.append(f"{verb} {name}" + ("" if r.returncode == 0 else f" FAILED {r.stderr.strip()[:160]}"))
    for name in set(before) - set(wanted):
        if name in have:
            claude(cwd, "remove", "-s", scope, name)
            out.append(f"removed {name}")

apply("user", str(home), cj.get("mcpServers") or {}, want["user"], prev.get("user", []))
projects = cj.get("projects") or {}
for path in sorted(set(want["projects"]) | set(prev.get("projects", {}))):
    if not os.path.isdir(path):
        continue
    have = (projects.get(path) or {}).get("mcpServers") or {}
    apply("local", path, have, want["projects"].get(path, {}), prev.get("projects", {}).get(path, []))

settings_path = home / ".claude/settings.json"
settings = json.loads(settings_path.read_text())
if settings.get("enabledPlugins") != want["plugins"]:
    settings["enabledPlugins"] = want["plugins"]
    tmp = settings_path.with_suffix(".sync.tmp")
    tmp.write_text(json.dumps(settings, indent=2) + "\n")
    tmp.replace(settings_path)
    out.append("enabledPlugins now match the laptop")

state_file.parent.mkdir(parents=True, exist_ok=True)
state_file.write_text(json.dumps({"user": sorted(want["user"]), "projects": {p: sorted(s) for p, s in want["projects"].items()}}))
print("\n".join(out) or "in sync")
"""


def desired():
    cj = json.loads((HOME / ".claude.json").read_text(encoding="utf-8"))
    settings = json.loads((HOME / ".claude/settings.json").read_text(encoding="utf-8"))
    projects = {p: d["mcpServers"] for p, d in (cj.get("projects") or {}).items() if d.get("mcpServers")}
    return {"user": cj.get("mcpServers") or {}, "projects": projects, "plugins": settings.get("enabledPlugins") or {}}


def digest(payload):
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def push(payload):
    data = base64.b64encode(json.dumps(payload).encode()).decode()
    r = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", BOX, "python3", "-", data],
        input=REMOTE,
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    return r.returncode, (r.stdout + r.stderr).strip()


def now():
    payload = desired()
    code, text = push(payload)
    STATE.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as log:
        for line in (text or "no output").splitlines():
            log.write(f"{time.strftime('%F %T')} {line}\n")
    if code == 0:
        STAMP.write_text(digest(payload))
    print(text)
    return code


# laptop session start: push in the background, only when the laptop's servers or plugins changed
def main():
    if platform.system() != "Darwin":
        return
    try:
        if STAMP.read_text() == digest(desired()):
            return
    except OSError:
        pass
    except ValueError:
        return
    STATE.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as log:
        subprocess.Popen(  # pylint: disable=consider-using-with
            [sys.executable, str(Path(__file__).resolve()), "--now"],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=log,
        )


if __name__ == "__main__":
    if sys.argv[1:] == ["--now"]:
        sys.exit(now())
    main()
