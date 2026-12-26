#!/usr/bin/env python3
import datetime as dt
import fcntl
import importlib.util
import json
import os
import re
import sys
from pathlib import Path

VAULT = Path(os.environ.get("OBSIDIAN_VAULT", "~/Recharge-Notes")).expanduser()
BUNDLES = (
    Path(os.environ.get("GIANTMEM_ARCHIVE_BASE", "~/giantmem_archive")).expanduser()
    / "bundles"
)
DAILY_DIR = "daily"
TEMPLATE = "templates/dailytemplate.md"
SESSIONS = "## CLAUDE SESSIONS"
LINKS = "## CLAUDE LINKS"
SKIP_DIRS = {DAILY_DIR, "templates", ".obsidian", ".trash"}
ARTIFACT_URL = re.compile(r"https://claude\.ai/[\w./-]*artifact/[\w-]+")
NOTION_URL = re.compile(r"https://(?:app|www)\.notion\.(?:com|so)/[\w/-]*[0-9a-f]{32}")
TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
SUBST = re.compile(r"\{\{?\s*(yesterday|tomorrow|date|time|title)\s*\}?\}")


def local_now():
    return dt.datetime.now().astimezone()


def prime():
    spec = importlib.util.spec_from_file_location(
        "tasks_prime", Path(__file__).with_name("tasks_prime.py")
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def note_path(day):
    return VAULT / DAILY_DIR / f"{day.isoformat()}.md"


def render_template(day):
    try:
        text = (VAULT / TEMPLATE).read_text(encoding="utf-8")
    except OSError:
        return None
    values = {
        "yesterday": f"[[{(day - dt.timedelta(days=1)).isoformat()}]]",
        "tomorrow": f"[[{(day + dt.timedelta(days=1)).isoformat()}]]",
        "date": day.isoformat(),
        "title": day.isoformat(),
        "time": local_now().strftime("%H:%M"),
    }
    text = SUBST.sub(lambda m: values[m.group(1)], text)
    # obsidian.nvim copies the template's own id into the note; the date is the real id
    return re.sub(
        r"^id: .*$", f"id: {day.isoformat()}", text, count=1, flags=re.MULTILINE
    )


def section(text, heading):
    lines = text.split("\n")
    if heading not in lines:
        return ""
    out = []
    for ln in lines[lines.index(heading) + 1 :]:
        if ln.strip() == "---" or ln.startswith("## "):
            break
        out.append(ln)
    return "\n".join(out)


def insert_under(text, heading, line):
    lines = text.split("\n")
    if heading not in lines:
        lines += ["", heading, "", "", "---"]
    i = lines.index(heading)
    j = i + 1
    while (
        j < len(lines) and lines[j].strip() != "---" and not lines[j].startswith("## ")
    ):
        j += 1
    while j > i + 1 and not lines[j - 1].strip():
        j -= 1
    lines[j:j] = ["", line] if j == i + 1 else [line]
    return "\n".join(lines)


def append(entries, day=None):
    day = day or local_now().date()
    path = note_path(day)
    fresh = render_template(day)
    # no template means this vault copy is not synced yet; a stub note would keep the template out all day
    if fresh is None and not path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    # 4-6 sessions append at once; the lock keeps read-modify-write whole
    with open(path, "a+", encoding="utf-8") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        fh.seek(0)
        text = fh.read() or fresh or ""
        changed = False
        for heading, key, line in entries:
            # scoped to the section so a link the user wrote in NOTES still gets logged
            if key in section(text, heading):
                continue
            text = insert_under(text, heading, line)
            changed = True
        if changed:
            fh.seek(0)
            fh.truncate()
            fh.write(text if text.endswith("\n") else text + "\n")


def context(data):
    cwd = data.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    mod = prime()
    root = mod.git_root(cwd)
    tpath = data.get("transcript_path") or ""
    provider = (
        "agy"
        if (
            data.get("provider") == "agy"
            or "/antigravity-cli/brain/" in tpath.replace("\\", "/")
        )
        else "claude"
    )
    if data.get("provider") in ("codex", "opencode"):
        provider = data["provider"]
    if provider in ("codex", "opencode") and not tpath:
        slug = ""
    elif provider in ("agy", "codex"):
        slug = re.sub(r"[^A-Za-z0-9_-]", "-", str(cwd)) if cwd else provider
    else:
        slug = Path(tpath).parent.name if tpath else ""
    return {
        "sid": data.get("session_id") or "",
        "provider": provider,
        "root": root,
        "list": mod.repo_label(root),
        "tmux": mod.tmux_window(),
        "slug": slug,
    }


def session_entry(ctx):
    now = local_now().strftime("%H:%M")
    cli_bin = ctx.get("provider", "claude")
    resume = prime().resume_command(cli_bin, ctx["sid"])
    tmux = f" · tmux {ctx['tmux']}" if ctx["tmux"] else ""
    tag = f" [{cli_bin}]" if cli_bin != "claude" else ""
    line = f"- {now}{tag} {ctx['list']}{tmux} · `cd {ctx['root']} && {resume}`"
    if ctx["sid"] and ctx["slug"]:
        line += f" · [bundle](file://{BUNDLES / ctx['slug'] / ctx['sid']})"
    if ctx["sid"]:
        line += f" · [giantmem](giantmem://session/{ctx['sid']})"
    return (SESSIONS, ctx["sid"] or line, line)


def link_entry(ctx, kind, label, target):
    now = local_now().strftime("%H:%M")
    sid = f" · s:{ctx['sid'][:8]}" if ctx["sid"] else ""
    return (LINKS, target, f"- {now} {kind} {label} · {ctx['list']}{sid}")


def in_vault(path):
    try:
        rel = Path(path).expanduser().resolve().relative_to(VAULT.resolve())
    except (OSError, ValueError):
        return None
    if rel.suffix not in (".md", ".html") or rel.parts[0] in SKIP_DIRS:
        return None
    return rel


def artifact_link(data):
    ti = data.get("tool_input") or {}
    if ti.get("action", "publish") != "publish" or ti.get("asset"):
        return None
    m = ARTIFACT_URL.search(json.dumps(data.get("tool_response")))
    if not m:
        return None
    url = m.group(0)
    title = Path(ti.get("file_path") or url).stem
    try:
        found = TITLE.search(
            Path(ti["file_path"]).read_text(encoding="utf-8", errors="replace")
        )
        if found and found.group(1).strip():
            title = " ".join(found.group(1).split())
    except (KeyError, OSError):
        pass
    return ("artifact", f"[{title}]({url})", url)


def notion_links(data):
    ti = data.get("tool_input") or {}
    if ti.get("parent") == "memory":
        return []
    urls = list(
        dict.fromkeys(NOTION_URL.findall(json.dumps(data.get("tool_response"))))
    )
    titles = [
        (p.get("properties") or {}).get("Title")
        or (p.get("properties") or {}).get("title")
        for p in ti.get("pages") or []
    ]
    if len(urls) != len(titles):
        titles = [None] * len(urls)
    return [("notion", f"[{t or 'page'}]({u})", u) for t, u in zip(titles, urls)]


def bash_vault_paths(data):
    cmd = (data.get("tool_input") or {}).get("command") or ""
    if "note.py" not in cmd or " new" not in cmd:
        return []
    resp = data.get("tool_response")
    out = resp.get("stdout", "") if isinstance(resp, dict) else str(resp or "")
    return [
        ln.strip() for ln in out.splitlines() if ln.strip().endswith((".md", ".html"))
    ]


def links_for(data):
    tool = data.get("tool_name")
    if tool == "Artifact":
        found = artifact_link(data)
        return [found] if found else []
    if (tool or "").endswith("notion-create-pages"):
        return notion_links(data)
    if tool == "Bash":
        paths = bash_vault_paths(data)
    elif tool in ("Write", "Edit", "MultiEdit"):
        paths = [(data.get("tool_input") or {}).get("file_path") or ""]
    else:
        return []
    out = []
    for p in paths:
        rel = in_vault(p)
        if rel and "handoffs" in rel.parts:
            out.append(("handoff", f"[handoff]({p})", p))
        elif rel:
            # obsidian resolves an extensionless wikilink to .md only
            stem = rel.name if rel.suffix == ".html" else rel.stem
            out.append(("vault", f"[[{stem}]]", f"[[{stem}]]"))
    return out


def interactive():
    return os.environ.get("CLAUDE_CODE_ENTRYPOINT", "cli") == "cli"


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return
    if not isinstance(data, dict):
        return
    event = data.get("hook_event_name")
    if event == "SessionStart":
        if data.get("source") in ("startup", "resume", "clear") and interactive():
            append([session_entry(context(data))])
        return
    if event != "PostToolUse":
        return
    links = links_for(data)
    if not links:
        return
    ctx = context(data)
    append([session_entry(ctx)] + [link_entry(ctx, *found) for found in links])


if __name__ == "__main__":
    main()
