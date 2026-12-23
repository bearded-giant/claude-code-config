#!/usr/bin/env python3
import datetime as dt
import fcntl
import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SCRIPTS = (
    Path(__file__).resolve().parent.parent / "skills" / "obsidian-note" / "scripts"
)
sys.path.insert(0, str(SCRIPTS))
import note  # pylint: disable=wrong-import-position
import notion_docs  # pylint: disable=wrong-import-position

STATE = Path(os.environ.get("VAULT_SYNC_STATE", "~/.cache/vault-sync")).expanduser()
QUIET_SECONDS = 600
MASS_CHANGE = 25
RECENT_PROJECTS = 9


def is_live():
    # a test's temp vault must never reach the real Notion workspace
    live = Path(notion_docs.gate().config()["vault"]).expanduser()
    return note.vault().resolve() == live.resolve()


def spawn():
    if not is_live():
        return
    subprocess.Popen(  # pylint: disable=consider-using-with
        [sys.executable, str(Path(__file__).resolve()), "--run"],
        cwd=str(Path.home()),
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def epoch(value):
    try:
        return dt.datetime.fromisoformat(value).timestamp()
    except ValueError:
        return None


def stamp_notes(now):
    due = []
    for path in note.notes():
        info = path.stat()
        if now - info.st_mtime < QUIET_SECONDS or not note.parse_fm(path):
            continue
        updated = epoch(note.fm_value(path, "updated"))
        if updated is None or info.st_mtime - updated > 2:
            due.append((path, info))
    # a clone or bulk rewrite resets every mtime; those times are not edits
    if len(due) > MASS_CHANGE:
        return {"notes": f"{len(due)} notes changed at once, `updated` not stamped"}
    for path, info in due:
        when = dt.datetime.fromtimestamp(info.st_mtime).astimezone()
        note.set_fm(path, updated=when.isoformat(timespec="seconds"))
        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
    return {}


def handoffs():
    areas = note.vault() / "areas"
    for path in sorted(areas.rglob("*.md")):
        parts = path.relative_to(areas).parts
        if "handoffs" not in parts or "clear" in parts or ".giantmem" in parts:
            continue
        if note.fm_value(path, "type") == "handoff":
            yield "/".join(parts), path


def activity():
    seen = {}
    files = [(note.project_of(p), p) for p in note.notes()]
    files += [(rel.split("/")[0], p) for rel, p in handoffs()]
    for project, path in files:
        created = note.fm_value(path, "created")
        updated = note.fm_value(path, "updated") or created
        if not project or epoch(created) is None or epoch(updated) is None:
            continue
        first, last = seen.get(project, (created, updated))
        seen[project] = (min(first, created, key=epoch), max(last, updated, key=epoch))
    return seen


def minute(value):
    found = epoch(value or "")
    return None if found is None else int(found // 60)


def sync_projects(source):
    seen = activity()
    recent = sorted(seen, key=lambda p: epoch(seen[p][1]), reverse=True)
    recent = set(recent[:RECENT_PROJECTS])
    ids, have = {}, {}
    for page in listed(source, "Name", "Created", "Updated", "Recent"):
        props = page["properties"]
        name = "".join(t["plain_text"] for t in props["Name"]["title"])
        ids[name] = page["id"]
        dates = [(props.get(k) or {}).get("date") or {} for k in ("Created", "Updated")]
        have[name] = (
            *(minute(d.get("start")) for d in dates),
            bool((props.get("Recent") or {}).get("checkbox")),
        )
    for name, (created, updated) in seen.items():
        if have.get(name) == (minute(created), minute(updated), name in recent):
            continue
        props = {
            "Created": notion_docs.date(created),
            "Updated": notion_docs.date(updated),
            "Recent": {"checkbox": name in recent},
        }
        if name in ids:
            notion_docs.call("PATCH", f"/pages/{ids[name]}", {"properties": props})
            continue
        props["Name"] = {"title": notion_docs.text(name)}
        props["Status"] = {"select": {"name": "Active"}}
        parent = {"type": "data_source_id", "data_source_id": source}
        page = notion_docs.call(
            "POST", "/pages", {"parent": parent, "properties": props}
        )
        ids[name] = page["id"]
    return ids


def row(rel, path, projects):
    text = path.read_text(encoding="utf-8")
    title = note.parse_fm(path)["title"][0]
    in_feature = "/features/" in rel
    status = note.fm_value(path, "status")

    def rich(value):
        return {"rich_text": notion_docs.text(value)}

    return {
        "body": text[note.fm_span(text)[1] + len("\n---") :],
        "title": re.sub(r"^handoff:\s*", "", title, flags=re.IGNORECASE),
        "rev": notion_docs.digest(text),
        "properties": {
            "Project": {"relation": [{"id": projects[rel.split("/")[0]]}]},
            "Feature": rich(
                note.fm_value(path, "feature") or (path.stem if in_feature else "")
            ),
            "Branch": rich("" if in_feature else path.stem),
            "Status": {"select": {"name": status} if status else None},
            "Created": notion_docs.date(note.fm_value(path, "created")),
            "Updated": notion_docs.date(note.fm_value(path, "updated")),
            "Path": rich(rel),
        },
    }


def plain(page, key):
    return "".join(
        t["plain_text"] for t in page["properties"].get(key, {}).get("rich_text", [])
    )


def listed(source, *names):
    query = "&".join(f"filter_properties={n}" for n in names)
    cursor = None
    while True:
        body = {"page_size": 100, **({"start_cursor": cursor} if cursor else {})}
        got = notion_docs.call("POST", f"/data_sources/{source}/query?{query}", body)
        yield from got["results"]
        cursor = got.get("next_cursor")
        if not got.get("has_more"):
            return


def push(source, page_id, doc):
    body = notion_docs.outgoing(doc["body"])
    notion_docs.check(doc["title"], body)
    props = {
        "Title": {"title": notion_docs.text(doc["title"])},
        **doc["properties"],
        "Rev": {"rich_text": notion_docs.text(doc["rev"])},
    }
    if not page_id:
        parent = {"type": "data_source_id", "data_source_id": source}
        notion_docs.call(
            "POST", "/pages", {"parent": parent, "properties": props, "markdown": body}
        )
        return
    # Rev goes last: a copy that failed halfway stays due
    notion_docs.call(
        "PATCH",
        f"/pages/{page_id}/markdown",
        {"type": "replace_content", "replace_content": {"new_str": body}},
    )
    notion_docs.call("PATCH", f"/pages/{page_id}", {"properties": props})


def sync_handoffs():
    config = notion_docs.gate().config()
    source = config["handoffs"]
    try:
        projects = sync_projects(config["projects_source"])
        known = {
            plain(p, "Path"): (p["id"], plain(p, "Rev"))
            for p in listed(source, "Path", "Rev")
        }
    except notion_docs.NotionError as exc:
        return 0, {"notion": str(exc)}
    due, gone = [], {r: v for r, v in known.items() if r and v[1] != "gone"}
    for rel, path in handoffs():
        gone.pop(rel, None)
        doc = row(rel, path, projects)
        page_id, rev = known.get(rel, (None, ""))
        if rev != doc["rev"]:
            due.append((rel, page_id, doc))

    def one(item):
        rel, page_id, doc = item
        try:
            push(source, page_id, doc)
        except notion_docs.NotionError as exc:
            return rel, str(exc)
        return None

    with ThreadPoolExecutor(4) as pool:
        failed = dict(filter(None, pool.map(one, due)))
    if len(gone) > MASS_CHANGE:
        failed["missing"] = f"{len(gone)} handoffs missing on disk, left as they were"
        return sum(rel not in failed for rel, _, _ in due), failed
    for rel, (page_id, _) in gone.items():
        props = {
            "Status": {"select": {"name": "stale"}},
            "Rev": {"rich_text": notion_docs.text("gone")},
        }
        try:
            notion_docs.call("PATCH", f"/pages/{page_id}", {"properties": props})
        except notion_docs.NotionError as exc:
            failed[rel] = str(exc)
    return sum(rel not in failed for rel, _, _ in due), failed


def run():
    STATE.mkdir(parents=True, exist_ok=True)
    with open(STATE / "lock", "w", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        failed = stamp_notes(time.time())
        copied, errors = sync_handoffs()
        failed.update(errors)
        (STATE / "status.json").write_text(
            json.dumps({"at": note.now_iso(), "copied": copied, "failed": failed}),
            encoding="utf-8",
        )
    return copied, failed


def main():
    if "--run" in sys.argv:
        if not is_live():
            sys.exit(f"{note.vault()} is not the vault in config/notion-docs.json")
        copied, failed = run()
        print(f"copied {copied}, failed {len(failed)}")
        for name, why in failed.items():
            print(f"  {name}: {why}")
        return
    try:
        failed = json.loads((STATE / "status.json").read_text(encoding="utf-8"))[
            "failed"
        ]
    except (OSError, ValueError, KeyError):
        failed = {}
    if failed:
        name, why = next(iter(failed.items()))
        print(
            f"vault sync: {len(failed)} failed, first {name}: {why[:200]}."
            " Retry: python3 ~/.claude/hooks/vault_sync.py --run"
        )
    spawn()


if __name__ == "__main__":
    main()
