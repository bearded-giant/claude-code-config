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
sys.path[:0] = [str(SCRIPTS), str(Path(__file__).resolve().parent)]
import daily_note  # pylint: disable=wrong-import-position
import note  # pylint: disable=wrong-import-position
import notion_docs  # pylint: disable=wrong-import-position
import tasks_prime  # pylint: disable=wrong-import-position

STATE = Path(os.environ.get("VAULT_SYNC_STATE", "~/.cache/vault-sync")).expanduser()
CARDS_STATE = Path(
    os.environ.get("SESSION_CARDS_STATE", "~/.cache/session-cards")
).expanduser()
CARDS_LATE_SECONDS = 3600
QUIET_SECONDS = 600
MASS_CHANGE = 25
KEY_COLUMNS = ("Name", "Path", "Rev", "Date")
RECENT_PROJECTS = 9
NOW_WORKTREES = 12
WORKTREE_COLUMNS = ("Name", "Branch", "Handoffs", "Active", "Status")
SESSION_DAYS = 30
TRANSCRIPTS = Path("~/.claude/projects").expanduser()
DAYS = 7
YOUNG_SECONDS = 120
DAY_SECTIONS = {"SESSIONS": daily_note.SESSIONS, "LINKS": daily_note.LINKS}
SESSION_ID = re.compile(r"giantmem://session/([\w-]+)")
LOCAL_LINK = re.compile(r" · \[[^\]]*\]\((?:file|giantmem)://[^)]*\)")
DOIT = Path(os.environ.get("DOIT_DATA_DIR", "~/.local/share/nvim/doit")).expanduser()
TODO_TITLE = re.compile(
    r"(?:claude:\s*)?(?:\[[^\][]+\]\s*)?(?:\d+[a-z]*\.\s+)?(.*?)(?:\s*\(dep on [^)]*\))?\s*",
    re.IGNORECASE | re.DOTALL,
)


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


def add_worktree_view(page_id, source):
    columns = notion_docs.columns(source)
    order = sorted(columns, key=lambda n: (*WORKTREE_COLUMNS, n).index(n))
    notion_docs.call(
        "POST",
        "/views",
        {
            "create_database": {
                "parent": {"type": "page_id", "page_id": page_id},
                "show_data_source_title": False,
            },
            "data_source_id": source,
            "name": "Worktrees",
            "type": "table",
            "filter": {"property": "Project", "relation": {"contains": page_id}},
            "sorts": [{"property": "Active", "direction": "descending"}],
            "configuration": {
                "type": "table",
                "properties": [
                    {
                        "property_id": columns[name]["id"],
                        "visible": name in WORKTREE_COLUMNS,
                    }
                    for name in order
                ],
            },
        },
    )


def sync_projects(source, tree_source):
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
            save(source, ids[name], props)
            continue
        props["Name"] = {"title": notion_docs.text(name)}
        props["Status"] = {"select": {"name": "Active"}}
        parent = {"type": "data_source_id", "data_source_id": source}
        page = notion_docs.call(
            "POST",
            "/pages",
            {"parent": parent, "properties": notion_docs.fit(source, props)},
        )
        ids[name] = page["id"]
        add_worktree_view(page["id"], tree_source)
    return ids


def session_dirs(now):
    for folder in TRANSCRIPTS.iterdir():
        files = [
            f
            for f in folder.glob("*.jsonl")
            if f.exists() and not f.name.startswith("agent-")
        ]
        if not files:
            continue
        last = max(files, key=lambda f: f.stat().st_mtime)
        when = last.stat().st_mtime
        if now - when > SESSION_DAYS * 86400:
            continue
        with open(last, "rb") as fh:
            head = b"".join(line for _, line in zip(range(40), fh))
        cwd = re.search(rb'"cwd":"([^"]+)"', head)
        if cwd and Path(cwd[1].decode()).is_dir():
            yield cwd[1].decode(), when, last.stem


def git(root, *args):
    out = subprocess.run(
        ["git", "-C", root, *args],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    return out.stdout.strip()


def worktrees(now):
    found = {}
    for cwd, when, session in session_dirs(now):
        root = git(cwd, "rev-parse", "--show-toplevel")
        if root and when > found.get(root, {"active": 0})["active"]:
            found[root] = {"active": when, "session": session}
    for root, tree in found.items():
        project = tasks_prime.vault_project(root)
        folder = tasks_prime.worktree_name(root)
        tree.update(
            root=root,
            project=project,
            folder=folder or Path(root).name,
            name=f"{project} > {folder}" if folder else project,
            branch=git(root, "branch", "--show-current") or "detached",
        )
    return sorted(found.values(), key=lambda t: t["active"], reverse=True)


def home_of(rel, path, trees):
    project = rel.split("/")[0]
    mine = [t for t in trees if t["project"] == project]
    if "/features/" in rel:
        names = {path.stem, note.fm_value(path, "feature")} - {""}
        tests = (
            lambda t: t["folder"] in names or t["branch"] in names,
            lambda t: any(
                Path(t["root"], ".giantmem", "features", n).is_dir() for n in names
            ),
        )
    else:
        tests = (lambda t: t["branch"].replace("/", "-") == path.stem,)
    for test in tests:
        for tree in mine:
            if test(tree):
                return tree
    return None


def tree_page(tree, current):
    lines = [f"```bash\ncd {tree['root']} && claude --resume {tree['session']}\n```"]
    if current:
        text = current.read_text(encoding="utf-8")
        body = text[note.fm_span(text)[1] + len("\n---") :]
        when = note.fm_value(current, "updated")[:16].replace("T", " ")
        lines += [f"## Handoff, {when}", notion_docs.outgoing(body)]
    else:
        lines.append("No ready handoff for this worktree.")
    return "\n\n".join(lines)


def flagged(page):
    return bool((page["properties"].get("Now") or {}).get("checkbox"))


def sync_worktrees(source, trees, projects, homes):
    ready = {}
    for path, tree in homes:
        if note.fm_value(path, "status") == "ready":
            best = ready.get(tree["root"])
            stamp = epoch(note.fm_value(path, "updated")) or 0
            if not best or stamp > best[0]:
                ready[tree["root"]] = (stamp, path)
    have = {plain(p, "Path"): p for p in listed(source, "Path", "Rev", "Active", "Now")}
    failed = {}
    for spot, tree in enumerate(trees):
        root, page = tree["root"], have.pop(tree["root"], None)
        body = tree_page(tree, ready.get(root, (0, None))[1])
        rev = notion_docs.digest(tree["name"] + tree["branch"] + body)
        active = dt.datetime.fromtimestamp(tree["active"]).astimezone().isoformat()
        props = {
            "Active": notion_docs.date(active),
            "Now": {"checkbox": spot < NOW_WORKTREES},
        }
        try:
            notion_docs.check(body)
            if page and plain(page, "Rev") == rev:
                was = page["properties"]
                seen = (was.get("Active") or {}).get("date") or {}
                same = minute(seen.get("start")) == minute(active)
                if not same or flagged(page) != (spot < NOW_WORKTREES):
                    save(source, page["id"], props)
                tree["id"] = page["id"]
                continue
            props.update(
                Name={"title": notion_docs.text(tree["name"])},
                Branch={"rich_text": notion_docs.text(tree["branch"])},
                Status={"select": {"name": "On disk"}},
                Path={"rich_text": notion_docs.text(root)},
                Rev={"rich_text": notion_docs.text(rev)},
            )
            if tree["project"] in projects:
                props["Project"] = {"relation": [{"id": projects[tree["project"]]}]}
            tree["id"] = write(source, page and page["id"], props, body)
        except notion_docs.NotionError as exc:
            failed[tree["name"]] = str(exc)
    for root, page in have.items():
        if plain(page, "Rev") != "gone" and not Path(root).is_dir():
            props = {
                "Status": {"select": {"name": "Removed"}},
                "Now": {"checkbox": False},
                "Rev": {"rich_text": notion_docs.text("gone")},
            }
            save(source, page["id"], props)
        elif flagged(page):
            save(source, page["id"], {"Now": {"checkbox": False}})
    return failed


def write(source, page_id, props, body):
    if not page_id:
        parent = {"type": "data_source_id", "data_source_id": source}
        new = {
            "parent": parent,
            "properties": notion_docs.fit(source, props),
            "markdown": body,
        }
        return notion_docs.call("POST", "/pages", new)["id"]
    notion_docs.call(
        "PATCH",
        f"/pages/{page_id}/markdown",
        {"type": "replace_content", "replace_content": {"new_str": body}},
    )
    save(source, page_id, props)
    return page_id


def row(rel, path, projects, tree):
    text = path.read_text(encoding="utf-8")
    title = note.parse_fm(path)["title"][0]
    in_feature = "/features/" in rel
    status = note.fm_value(path, "status")

    def rich(value):
        return {"rich_text": notion_docs.text(value)}

    return {
        "body": text[note.fm_span(text)[1] + len("\n---") :],
        "title": re.sub(r"^handoff:\s*", "", title, flags=re.IGNORECASE),
        "path": path,
        "rev": notion_docs.digest(text + tree["name"] if tree else text),
        "properties": {
            "Project": {"relation": [{"id": projects[rel.split("/")[0]]}]},
            "Feature": rich(
                note.fm_value(path, "feature") or (path.stem if in_feature else "")
            ),
            "Status": {"select": {"name": status} if status else None},
            "Created": notion_docs.date(note.fm_value(path, "created")),
            "Updated": notion_docs.date(note.fm_value(path, "updated")),
            "Path": rich(rel),
            "Worktree": {"relation": [{"id": tree["id"]}] if tree else []},
        },
    }


def plain(page, key):
    return "".join(
        t["plain_text"] for t in page["properties"].get(key, {}).get("rich_text", [])
    )


def save(source, page_id, props):
    props = notion_docs.fit(source, props)
    notion_docs.call("PATCH", f"/pages/{page_id}", {"properties": props})


def listed(source, *names):
    live = notion_docs.columns(source)
    # without its key every row would look new and be copied again
    lost = [n for n in names if n in KEY_COLUMNS and n not in live]
    if lost:
        raise notion_docs.NotionError(
            f"column {' and '.join(lost)} was deleted in Notion: restore it, then hide it"
        )
    query = "&".join(f"filter_properties={n}" for n in names if n in live)
    cursor = None
    while True:
        body = {"page_size": 100, **({"start_cursor": cursor} if cursor else {})}
        got = notion_docs.call("POST", f"/data_sources/{source}/query?{query}", body)
        yield from got["results"]
        cursor = got.get("next_cursor")
        if not got.get("has_more"):
            return


def push(source, page_id, doc):
    body, images = notion_docs.prepare(doc["body"], doc["path"])
    notion_docs.check(doc["title"], body)
    uploads = notion_docs.upload_all(images)
    props = {
        "Title": {"title": notion_docs.text(doc["title"])},
        **doc["properties"],
        "Rev": {"rich_text": notion_docs.text(doc["rev"])},
    }
    if not page_id:
        parent = {"type": "data_source_id", "data_source_id": source}
        new = {
            "parent": parent,
            "properties": notion_docs.fit(source, props),
            "markdown": body,
        }
        if uploads:
            new["properties"]["Rev"] = {"rich_text": []}
        page_id = notion_docs.call("POST", "/pages", new).get("id")
        if uploads:
            notion_docs.place(page_id, uploads)
            save(source, page_id, props)
        return
    # Rev goes last: a copy that failed halfway stays due
    notion_docs.call(
        "PATCH",
        f"/pages/{page_id}/markdown",
        {"type": "replace_content", "replace_content": {"new_str": body}},
    )
    notion_docs.place(page_id, uploads)
    save(source, page_id, props)


def sync_handoffs():
    config = notion_docs.gate().config()
    source = config["handoffs"]
    try:
        projects = sync_projects(config["projects_source"], config["worktrees"])
        trees = worktrees(time.time())
        files = list(handoffs())
        where = {rel: home_of(rel, path, trees) for rel, path in files}
        homes = [(path, where[rel]) for rel, path in files if where[rel]]
        tree_errors = sync_worktrees(config["worktrees"], trees, projects, homes)
        known = {
            plain(p, "Path"): (p["id"], plain(p, "Rev"))
            for p in listed(source, "Path", "Rev")
        }
    except notion_docs.NotionError as exc:
        return 0, {"notion": str(exc)}
    due, gone = [], {r: v for r, v in known.items() if r and v[1] != "gone"}
    for rel, path in files:
        gone.pop(rel, None)
        tree = where.get(rel)
        doc = row(rel, path, projects, tree if tree and tree.get("id") else None)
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
        failed = {**tree_errors, **dict(filter(None, pool.map(one, due)))}
    if len(gone) > MASS_CHANGE:
        failed["missing"] = f"{len(gone)} handoffs missing on disk, left as they were"
        return sum(rel not in failed for rel, _, _ in due), failed
    for rel, (page_id, _) in gone.items():
        props = {
            "Status": {"select": {"name": "stale"}},
            "Rev": {"rich_text": notion_docs.text("gone")},
        }
        try:
            save(source, page_id, props)
        except notion_docs.NotionError as exc:
            failed[rel] = str(exc)
    return sum(rel not in failed for rel, _, _ in due), failed


def escaped(text):
    return re.sub(r"([\\*_<~$\[\]])", r"\\\1", text)


def done_lines():
    try:
        doc = json.loads((DOIT / "lists" / "daily.json").read_text(encoding="utf-8"))
        done = [t for t in doc["todos"] if t.get("done") and t.get("completed_at")]
    except (OSError, ValueError, KeyError):
        # None leaves the sections as they are; {} would empty them
        return None
    days = {}
    for todo in sorted(done, key=lambda t: t["completed_at"], reverse=True):
        at = dt.datetime.fromtimestamp(todo["completed_at"]).astimezone()
        title = " ".join(TODO_TITLE.fullmatch(todo["text"])[1].split())
        if notion_docs.gate().secrets(title):
            title = "Hidden: the title holds a credential"
        line = f"- {at:%H:%M} {escaped(title)}"
        days.setdefault(at.date().isoformat(), []).append(line)
    return days


def session_line(line, base=""):
    session = SESSION_ID.search(line)
    head, tick, rest = LOCAL_LINK.sub("", line[2:]).partition("`")
    card = f" · [card]({base}/s/{session[1]})" if base and session else ""
    return "- " + escaped(head) + tick + rest + card


def link_line(line, copies, docs):
    handoff = re.search(r"\[handoff\]\(([^)]+)\)", line)
    if handoff:
        rel = handoff[1].rsplit("/areas/", 1)[-1]
        page = copies.get(rel, "").replace("-", "")
        url = f"https://app.notion.com/p/{page}" if page else ""
        shown = f'<mention url="{url}" />' if url else f"`{rel}`"
        return line.replace(handoff[0], shown)
    wiki = re.search(r"\[\[([^\]]+)\]\]", line)
    if not wiki:
        return line
    path = docs.get(wiki[1])
    if path and note.fm_value(path, "area") == "security":
        return ""
    page = path and note.fm_value(path, "notion")
    hub = path and note.fm_value(path, "artifact_hub")
    shown = f"[{wiki[1]}]({hub})" if hub else f"`{wiki[1]}`"
    return line.replace(wiki[0], f'<mention url="{page}" />' if page else shown)


def day_files(today, done=()):
    for back in range(DAYS):
        day = today - dt.timedelta(days=back)
        path = daily_note.note_path(day)
        if not path.is_file():
            if day.isoformat() in done:
                yield day.isoformat(), {}
            continue
        text = path.read_text(encoding="utf-8")
        found = {
            name: [
                line
                for line in daily_note.section(text, heading).split("\n")
                if line.startswith("- ")
            ]
            for name, heading in DAY_SECTIONS.items()
        }
        if any(found.values()) or day.isoformat() in done:
            yield day.isoformat(), found


def landed(page_id):
    # Notion fills a page from its template after the create call returns
    for _ in range(20):
        text = notion_docs.fetch(page_id)
        if all(notion_docs.toggle(text, name) for name in DAY_SECTIONS):
            return True
        time.sleep(0.5)
    return False


def fill_day(config, day, sections, page, now):
    source = config["daily"]
    body = "\n\n".join("\n".join(lines) for lines in sections.values())
    rev = notion_docs.digest(json.dumps(sections))
    if page and plain(page, "Rev") == rev:
        return
    notion_docs.check(body)
    props = {"Rev": {"rich_text": notion_docs.text(rev)}}
    named = {
        "Name": {"title": notion_docs.text(day)},
        "Date": notion_docs.date(day),
    }
    if not page:
        new = {
            "parent": {"type": "data_source_id", "data_source_id": source},
            "properties": named,
            "template": {
                "type": "template_id",
                "template_id": config["daily_template"],
            },
        }
        page = notion_docs.call("POST", "/pages", new)
    elif not page["properties"]["Date"].get("date"):
        save(source, page["id"], named)
    young = now - (epoch(page["created_time"]) or 0) < YOUNG_SECONDS
    if young and not landed(page["id"]):
        return
    for name, lines in sections.items():
        above = "SESSIONS" if name == "DONE" else ""
        notion_docs.rewrite(page["id"], name, lines, above)
    save(source, page["id"], props)


def sync_days(config, now):
    if not config.get("daily"):
        return {}
    today = dt.datetime.fromtimestamp(now).astimezone().date()
    done = done_lines()
    days = dict(day_files(today, done or {}))
    if not days:
        return {}
    copies = {plain(p, "Path"): p["id"] for p in listed(config["handoffs"], "Path")}
    docs = {p.name if p.suffix == ".html" else p.stem: p for p in note.notes()}
    rows, loose = {}, []
    pages = listed(config["daily"], "Name", "Date", "Rev")
    for page in sorted(pages, key=lambda p: (not plain(p, "Rev"), p["created_time"])):
        date = page["properties"]["Date"].get("date")
        made = dt.datetime.fromtimestamp(epoch(page["created_time"]) or 0)
        if date:
            rows.setdefault(date["start"][:10], page)
        elif made.date() == today:
            loose.append(page)
    if loose:
        rows.setdefault(today.isoformat(), loose[0])
    failed = {}
    base = config.get("cards", "").rstrip("/")
    for day, found in days.items():
        sections = {} if done is None else {"DONE": done.get(day, [])}
        if found:
            links = [link_line(x, copies, docs) for x in reversed(found["LINKS"])]
            lines = [session_line(x, base) for x in reversed(found["SESSIONS"])]
            if base and lines:
                lines.insert(0, f"[All sessions]({base}/d/{day})")
            sections.update({"SESSIONS": lines, "LINKS": [x for x in links if x]})
        try:
            fill_day(config, day, sections, rows.get(day), now)
        except notion_docs.NotionError as exc:
            failed[f"daily/{day}"] = str(exc)
    return failed


def run():
    STATE.mkdir(parents=True, exist_ok=True)
    with open(STATE / "lock", "w", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        failed = stamp_notes(time.time())
        copied, errors = sync_handoffs()
        failed.update(errors)
        try:
            failed.update(sync_days(notion_docs.gate().config(), time.time()))
        except notion_docs.NotionError as exc:
            failed["daily"] = str(exc)
        (STATE / "status.json").write_text(
            json.dumps({"at": note.now_iso(), "copied": copied, "failed": failed}),
            encoding="utf-8",
        )
    return copied, failed


def cards_late(now):
    try:
        status = json.loads((CARDS_STATE / "status.json").read_text(encoding="utf-8"))
        error, ok_at = status["error"], status["ok_at"] or 0
    except (OSError, ValueError, KeyError, TypeError):
        return ""
    if not error or now - ok_at < CARDS_LATE_SECONDS:
        return ""
    return (
        f"session cards: not pushed for over an hour, {error[:200]}."
        " Retry: python3 ~/.claude/hooks/session_cards.py --run"
    )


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
    late = cards_late(time.time())
    if late:
        print(late)
    spawn()


if __name__ == "__main__":
    main()
