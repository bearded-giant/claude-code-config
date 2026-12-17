#!/usr/bin/env python3
import argparse
import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUN = subprocess.run
TYPES = ("gate", "sec", "setup", "setting", "ping", "unblock")


def prime():
    spec = importlib.util.spec_from_file_location(
        "tasks_prime", ROOT / "hooks" / "tasks_prime.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def call(tool, args, list_name):
    doit = shutil.which("doit") or os.path.expanduser("~/.local/bin/doit")
    try:
        r = RUN(
            [doit, "call", tool, "-", "-l", list_name],
            input=json.dumps(args),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        sys.exit(f"owe: doit call {tool} failed: {exc}")
    if r.returncode:
        sys.stderr.write(r.stderr)
        sys.exit(1)
    return r.stdout


def piped_body():
    # only a pipe or file: reading a terminal blocks
    mode = os.fstat(0).st_mode
    return sys.stdin.read() if stat.S_ISFIFO(mode) or stat.S_ISREG(mode) else ""


def add(args, p):
    root = p.git_root(args.cwd or os.getcwd())
    feature, path = p.tasks_file(root)
    text = f"{p.repo_label(root)}: {args.text}"
    for t in p.load_todos(os.path.join(p.LISTS_DIR, f"{args.list}.json")) or []:
        if (
            isinstance(t, dict)
            and not t.get("done")
            and str(t.get("text", "")).endswith(text)
        ):
            print(f"{args.list} {t.get('id')} ({text})")
            print("exists", file=sys.stderr)
            return
    body = (
        Path(args.desc_file).read_text(encoding="utf-8")
        if args.desc_file
        else piped_body()
    )
    ref = f"ref: {path}{' ' + args.task if args.task else ''}\n\n" if path else ""
    payload = {
        "list": args.list,
        "text": text,
        "type": args.type,
        "description": ref + body,
    }
    wt = p.worktree_name(root)
    for key, val in (
        ("priority", args.priority),
        ("worktree", wt),
        ("feature", feature),
    ):
        if val:
            payload[key] = val
    if args.dry_run:
        print(json.dumps(payload, indent=2))
        return
    out = call("add_todo", payload, args.list)
    m = re.search(r"\[id:([^\]]+)\]", out)
    if not m:
        sys.stdout.write(out)
        sys.exit(1)
    print(f"{args.list} {m.group(1)} ({text})")


def done(args):
    call("complete_todo", {"list": args.list, "id": args.id}, args.list)
    stamp = time.strftime("%Y-%m-%d %H:%M %Z")
    note = (
        f"WONTFIX {stamp} {args.wontfix}"
        if args.wontfix
        else f"DONE {stamp} {args.note or ''}".rstrip()
    )
    call("add_note", {"list": args.list, "id": args.id, "note": note}, args.list)
    print(f"{args.list} {args.id} closed: {note}")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="owe.py")
    sub = parser.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add")
    a.add_argument("--text", required=True)
    a.add_argument("--type", required=True, choices=TYPES)
    a.add_argument("--priority", choices=("critical", "urgent", "important"))
    a.add_argument("--task")
    a.add_argument("--desc-file")
    a.add_argument("--cwd")
    a.add_argument("--list", default="daily")
    a.add_argument("--dry-run", action="store_true")
    d = sub.add_parser("done")
    d.add_argument("id")
    g = d.add_mutually_exclusive_group()
    g.add_argument("--note")
    g.add_argument("--wontfix")
    d.add_argument("--list", default="daily")
    args = parser.parse_args(argv)
    if args.cmd == "add":
        add(args, prime())
    else:
        done(args)


if __name__ == "__main__":
    main()
