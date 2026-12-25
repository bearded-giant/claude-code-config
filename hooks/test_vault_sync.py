import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

with tempfile.TemporaryDirectory() as root:
    os.environ["OBSIDIAN_VAULT"] = root
    os.environ["VAULT_SYNC_STATE"] = f"{root}/state"
    os.environ["DOIT_DATA_DIR"] = f"{root}/doit"
    import vault_sync as mod

    calls, pages, projects = [], {}, {}

    def fake(method, path, body=None):
        if "Name" in (body or {}).get("properties", {}) or path[7:] in projects:
            key = path[7:] or f"id-{len(projects)}"
            props = projects.setdefault(key, {"id": key, "properties": {}})[
                "properties"
            ]
            for k, v in body["properties"].items():
                props[k] = v
            name = props["Name"]["title"][0]
            name["plain_text"] = name["text"]["content"]
            return {"id": key}
        if "filter_properties=Name" in path:
            return {"results": list(projects.values()), "has_more": False}
        if path[7:] in trees:
            keep(trees[path[7:]], body["properties"])
            return {}
        if "filter_properties=Active" in path:
            return {"results": list(trees.values()), "has_more": False}
        calls.append((method, path.split("?")[0]))
        if "filter_properties=Path" in path:
            return {"results": list(pages.values()), "has_more": False}
        if "BOOM" in json.dumps(body):
            raise mod.notion_docs.NotionError("HTTP 400")
        if method == "POST" or "properties" in body:
            props = {
                k: {
                    "rich_text": [
                        {"plain_text": t["text"]["content"]} for t in v["rich_text"]
                    ]
                }
                for k, v in body["properties"].items()
                if "rich_text" in v
            }
            key = path[7:] or props["Path"]["rich_text"][0]["plain_text"]
            page = pages.setdefault(key, {"id": key, "properties": {}})
            page["properties"].update(props)
            page["sent"] = body
        return {}

    mod.notion_docs.call = fake
    deleted = set()

    class Live:
        def __contains__(self, name):
            return name not in deleted

    mod.notion_docs.columns = lambda source: Live()
    assert not mod.is_live()
    mod.TRANSCRIPTS = Path(root, "transcripts")
    mod.TRANSCRIPTS.mkdir()
    views, trees = [], {}
    mod.add_worktree_view = lambda page_id, source: views.append(page_id)
    write_tree = mod.write

    def fake_write(source, page_id, props, body):
        key = page_id or f"tree-{len(trees)}"
        row = trees.setdefault(key, {"id": key, "properties": {}, "writes": 0})
        row["writes"] += 1
        row["body"] = body
        keep(row, props)
        return key

    def keep(row, props):
        for k, v in props.items():
            v = json.loads(json.dumps(v))
            for part in v.get("rich_text", v.get("title", [])):
                part["plain_text"] = part["text"]["content"]
            row["properties"][k] = v

    mod.write = fake_write
    areas = Path(root, "areas", "proj")

    def write(rel, text, age=3600):
        path = areas / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        os.utime(path, (time.time() - age,) * 2)
        return path

    HEAD = "---\ntype: handoff\nstatus: ready\ncreated: 2026-12-01T10:00:00-05:00\nupdated: 2026-12-02T10:00:00-05:00\n"
    feat = write(
        "handoffs/features/login.md",
        HEAD + "feature: login\n---\n\n# Handoff: Login\n\nBody\n",
    )
    write("handoffs/main.md", HEAD + "repo: proj\n---\n\n# Handoff: Main\n")
    write("handoffs/clear/x.md", HEAD + "---\n\n# c\n")
    write("handoffs/features/.giantmem/WORKSPACE.md", "# junk\n")
    assert mod.run() == (2, {})
    sent = pages["proj/handoffs/features/login.md"]["sent"]
    assert sent["markdown"] == "Body"
    props = sent["properties"]
    assert props["Title"]["title"][0]["text"]["content"] == "Login"
    assert props["Project"] == {"relation": [{"id": "id-0"}]}
    assert props["Status"] == {"select": {"name": "ready"}}
    assert props["Updated"] == {"date": {"start": "2026-12-02T10:00:00-05:00"}}
    assert "Branch" not in props
    assert "proj/handoffs/main.md" in pages

    assert mod.run() == (0, {})
    feat.write_text(feat.read_text().replace("ready", "done"))
    calls.clear()
    assert mod.run() == (1, {})
    assert [c[0] for c in calls] == ["POST", "PATCH", "PATCH"]
    feat.write_text(feat.read_text() + "BOOM\n")
    for _ in range(2):
        copied, failed = mod.run()
        assert copied == 0 and list(failed) == ["proj/handoffs/features/login.md"]
    feat.write_text(feat.read_text().replace("BOOM", "fine"))
    assert mod.run() == (1, {})

    deleted.add("Feature")
    feat.write_text(feat.read_text() + "More\n")
    assert mod.run() == (1, {})
    assert (
        "Feature" not in pages["proj/handoffs/features/login.md"]["sent"]["properties"]
    )
    deleted.add("Path")
    count = len(pages)
    copied, failed = mod.run()
    assert (
        copied == 0 and "Path was deleted" in failed["notion"] and len(pages) == count
    )
    deleted.clear()

    text = feat.read_text()
    feat.unlink()
    assert mod.run() == (0, {})
    lost = pages["proj/handoffs/features/login.md"]
    assert lost["sent"]["properties"]["Status"] == {"select": {"name": "stale"}}
    calls.clear()
    assert mod.run() == (0, {}) and [c[0] for c in calls] == ["POST"]
    feat.write_text(text)
    assert mod.run() == (1, {})

    def repo(name, branch, age):
        path = Path(root, name)
        subprocess.run(["git", "init", "-q", "-b", branch, path], check=True)
        folder = mod.TRANSCRIPTS / name
        folder.mkdir()
        log = folder / f"sid-{name}.jsonl"
        log.write_text(json.dumps({"type": "x"}) + "\n" + f'{{"cwd":"{path}"}}\n')
        os.utime(log, (time.time() - age,) * 2)
        return path

    for i in range(mod.NOW_WORKTREES + 1):
        repo(f"r{i}", "main", i * 3600)
    home = repo("proj", "login", 60)
    assert mod.run()[1] == {}
    byname = {
        t["properties"]["Path"]["rich_text"][0]["plain_text"]: t for t in trees.values()
    }
    mine = byname[str(home.resolve())]
    assert "claude --resume sid-proj" in mine["body"]
    assert mine["properties"]["Branch"]["rich_text"][0]["plain_text"] == "login"
    linked = pages["proj/handoffs/features/login.md"]["sent"]["properties"]["Worktree"]
    assert linked == {"relation": [{"id": mine["id"]}]}
    assert (
        sum(t["properties"]["Now"]["checkbox"] for t in trees.values())
        == mod.NOW_WORKTREES
    )
    writes = [t["writes"] for t in trees.values()]
    assert mod.run() == (0, {}) and writes == [t["writes"] for t in trees.values()]
    feat.write_text(feat.read_text().replace("status: done", "status: ready"))
    mod.run()
    assert "Body" in mine["body"] and "## Handoff, 2026-12-02 10:00" in mine["body"]
    subprocess.run(["rm", "-rf", str(home)], check=True)
    mod.run()
    assert mine["properties"]["Status"] == {"select": {"name": "Removed"}}
    assert not mine["properties"]["Now"]["checkbox"]
    assert len(views) == len(projects) and write_tree

    old = write("n.md", "---\nid: n\ncreated: 2026-12-01\n---\n\n# N\n")
    busy = write("busy.md", "---\nid: b\n---\n\n# B\n", age=5)
    before = old.stat().st_mtime
    mod.run()
    stamped = mod.note.fm_value(old, "updated")
    assert abs(mod.epoch(stamped) - before) < 1 and old.stat().st_mtime == before
    assert not mod.note.fm_value(busy, "updated")
    text = old.read_text()
    mod.run()
    assert old.read_text() == text and len(re.findall("updated:", text)) == 1

    for i in range(mod.RECENT_PROJECTS + 1):
        day = f"2026-11-{10 + i}T10:00:00-05:00"
        text = f"---\nid: p\ncreated: {day}\nupdated: {day}\n---\n\n# P\n"
        when = mod.epoch(day)
        path = write(f"../p{i}/n.md", text)
        os.utime(path, (when, when))
    mod.run()
    recent = {
        p["properties"]["Name"]["title"][0]["plain_text"]
        for p in projects.values()
        if p["properties"]["Recent"]["checkbox"]
    }
    assert recent == {"proj"} | {f"p{i}" for i in range(2, 10)}, recent

    for i in range(mod.MASS_CHANGE + 1):
        write(f"m{i}.md", "---\nid: m\n---\n\n# M\n")
    assert "notes" in mod.run()[1]
    assert not mod.note.fm_value(areas / "m1.md", "updated")

    days, posts, down = {}, [], set()
    TEMPLATE = (
        "## TODO\n\n## NOTES\n\n<p />\n\n"
        '<toggle heading="h2">\nSESSIONS\n</toggle>\n\n'
        '<toggle heading="h2" color="gray">\nLINKS\n</toggle>'
    )
    now = time.time()
    config = {"daily": "D", "daily_template": "T", "handoffs": "H"}

    def add_day(key, date, markdown, age=3600, rev=""):
        days[key] = {
            "id": key,
            "created_time": mod.dt.datetime.fromtimestamp(
                now - age, mod.dt.timezone.utc
            ).isoformat(),
            "properties": {
                "Date": {"date": {"start": date} if date else None},
                "Rev": {"rich_text": [{"plain_text": rev}] if rev else []},
            },
            "markdown": markdown,
        }
        return days[key]

    def day_call(method, path, body=None):
        key = (path.split("/") + [""])[2]
        if key in down:
            raise mod.notion_docs.NotionError("HTTP 503")
        if (method, path) == ("POST", "/pages"):
            posts.append(body)
            assert body["template"] == {"type": "template_id", "template_id": "T"}
            date = body["properties"]["Date"]["date"]["start"]
            return add_day(f"{len(posts):032x}", date, "", age=0)
        page = days[key]
        if method == "GET":
            text, page["markdown"] = page["markdown"], page["markdown"] or TEMPLATE
            return {"markdown": text}
        if path.endswith("/markdown"):
            page["writes"] = page.get("writes", 0) + 1
            edit = body[body["type"]]
            if body["type"] == "insert_content":
                assert edit["position"] == {"type": "end"}
                page["markdown"] += "\n\n" + edit["content"]
                return {}
            (change,) = edit["content_updates"]
            assert page["markdown"].count(change["old_str"]) == 1
            page["markdown"] = page["markdown"].replace(
                change["old_str"], change["new_str"]
            )
            return {}
        keep(page, body["properties"])
        return {}

    mod.notion_docs.call = day_call
    mod.notion_docs.page_id = lambda page: page
    mod.time.sleep = lambda seconds: None
    copy = {"id": "aa-bb", "properties": {"Path": {"rich_text": []}}}
    copy["properties"]["Path"]["rich_text"].append(
        {"plain_text": "proj/handoffs/main.md"}
    )
    mod.listed = lambda source, *names: (
        [copy] if source == "H" else list(days.values())
    )
    today = mod.dt.datetime.fromtimestamp(now).astimezone().date()

    def daily(back, sessions, links=()):
        path = mod.daily_note.note_path(today - mod.dt.timedelta(days=back))
        path.parent.mkdir(exist_ok=True)
        parts = ["## NOTES", "- mine", "---", mod.daily_note.SESSIONS, "", *sessions]
        parts += ["", "---", mod.daily_note.LINKS, "", *links, "", "---", ""]
        path.write_text("\n".join(parts))
        return path

    write("doc.md", "---\nid: doc\nnotion: https://n/p/1\n---\n\n# D\n")
    write("hub.md", "---\nid: hub\nartifact_hub: https://h/a\n---\n\n# H\n")
    write("sec.md", "---\nid: sec\narea: security\n---\n\n# S\n")
    first = (
        "- 07:49 proj · tmux a_b:*x* · `cd /w_t && claude --resume 1`"
        " · [bundle](file:///b/1) · [giantmem](giantmem://session/1)"
    )
    second = "- 08:00 proj · `cd /w && claude --resume 2`"
    daily(
        0,
        [first, second],
        [
            "- 07:55 handoff [handoff](/v/areas/proj/handoffs/main.md) · proj",
            "- 07:56 handoff [handoff](/v/areas/proj/handoffs/clear/x.md) · proj",
            "- 07:57 vault [[doc]] · proj",
            "- 07:58 vault [[hub]] · proj",
            "- 07:59 vault [[sec]] · proj",
            "- 08:01 vault [[lost]] · proj",
            "- 08:02 notion [page](https://n/p/2) · proj",
        ],
    )
    daily(1, [])
    assert mod.sync_days({"handoffs": "H"}, now) == {} and not posts
    assert mod.sync_days(config, now) == {}
    assert len(posts) == 1
    page = next(iter(days.values()))
    assert page["markdown"] == (
        "## TODO\n\n## NOTES\n\n<p />\n\n"
        '<toggle heading="h2">\nSESSIONS\n\n'
        "- 08:00 proj · `cd /w && claude --resume 2`\n"
        "- 07:49 proj · tmux a\\_b:\\*x\\* · `cd /w_t && claude --resume 1`\n"
        '</toggle>\n\n<toggle heading="h2" color="gray">\nLINKS\n\n'
        "- 08:02 notion [page](https://n/p/2) · proj\n"
        "- 08:01 vault `lost` · proj\n"
        "- 07:58 vault [hub](https://h/a) · proj\n"
        '- 07:57 vault <mention url="https://n/p/1" /> · proj\n'
        "- 07:56 handoff `proj/handoffs/clear/x.md` · proj\n"
        '- 07:55 handoff <mention url="https://app.notion.com/p/aabb" /> · proj\n'
        "</toggle>"
    ), page["markdown"]
    assert mod.sync_days(config, now) == {} and page["writes"] == 2

    plain_page, vault_file = page["markdown"], mod.daily_note.note_path(today)
    vault_text = vault_file.read_text()
    cards = {**config, "cards": "https://c.test/"}
    assert mod.sync_days(cards, now) == {} and vault_file.read_text() == vault_text
    assert page["markdown"] == plain_page.replace(
        "SESSIONS\n\n", f"SESSIONS\n\n[All sessions](https://c.test/d/{today})\n"
    ).replace("--resume 1`", "--resume 1` · [card](https://c.test/s/1)")
    assert mod.sync_days(config, now) == {} and page["markdown"] == plain_page
    page["writes"] = 2

    page["markdown"] = page["markdown"].replace("<p />", "typed") + "\n\nbottom"
    daily(0, [first, second, "- 09:00 proj · `z`"])
    assert mod.sync_days(config, now) == {} and len(posts) == 1
    assert "\n\ntyped\n\n" in page["markdown"]
    assert page["markdown"].endswith("LINKS\n</toggle>\n\nbottom")
    assert "SESSIONS\n\n- 09:00" in page["markdown"]

    days.clear()
    mine = add_day("mine", None, "my own page")
    assert mod.sync_days(config, now) == {} and len(posts) == 1
    assert mine["properties"]["Date"]["date"]["start"] == today.isoformat()
    assert mine["markdown"].startswith("my own page\n\n<toggle")
    assert mod.sync_days(config, now) == {} and mine["writes"] == 2

    days.clear()
    blank = add_day("blank", None, "still loading", age=30)
    assert mod.sync_days(config, now) == {} and "writes" not in blank

    days.clear()
    old = today - mod.dt.timedelta(days=2)
    daily(2, [second])
    late = add_day("late", old.isoformat(), TEMPLATE)
    down.add("late")
    failed = mod.sync_days(config, now)
    assert list(failed) == [f"daily/{old}"] and "HTTP 503" in failed[f"daily/{old}"]
    assert today.isoformat() in {
        d["properties"]["Date"]["date"]["start"] for d in days.values()
    }
    down.clear()
    assert mod.sync_days(config, now) == {} and "--resume 2" in late["markdown"]

    days.clear()
    doit = Path(root, "doit", "lists", "daily.json")
    doit.parent.mkdir(parents=True)

    def finish(*todos):
        doit.write_text(json.dumps({"todos": list(todos)}))

    def todo(text, back, hour, **more):
        at = mod.dt.datetime.combine(
            today - mod.dt.timedelta(days=back), mod.dt.time(hour)
        )
        return {"text": text, "done": True, "completed_at": at.timestamp(), **more}

    daily(0, [second])
    kept = "## TODO\n\n## NOTES\n\ntyped\n\n"
    done_page = add_day("done", today.isoformat(), TEMPLATE.replace("<p />", "typed"))
    bare_page = add_day("bare", old.isoformat(), TEMPLATE)
    finish(
        todo("[setup] 7. proj: set A_KEY (dep on #3)", 0, 0),
        todo("[ping] ask *DE*", 0, 1),
        todo("glpat-" + "a" * 24, 0, 2),
        todo("[ops] open again", 0, 3, done=False),
        {"text": "no time", "done": True, "completed_at": None},
    )
    assert mod.sync_days(config, now) == {}
    assert done_page["markdown"].startswith(
        kept + '<toggle heading="h2">\nDONE\n\n'
        "- 02:00 Hidden: the title holds a credential\n"
        "- 01:00 ask \\*DE\\*\n"
        "- 00:00 proj: set A\\_KEY\n"
        '</toggle>\n\n<toggle heading="h2">\nSESSIONS\n\n- 08:00'
    ), done_page["markdown"]
    assert "DONE" not in bare_page["markdown"]
    writes = done_page["writes"]
    assert mod.sync_days(config, now) == {} and done_page["writes"] == writes

    doit.write_text("{")
    assert mod.sync_days(config, now) == {} and "ask" in done_page["markdown"]
    finish()
    assert mod.sync_days(config, now) == {}
    assert "\nDONE\n</toggle>" in done_page["markdown"]

    mod.daily_note.note_path(today).unlink()
    finish(todo("late one", 0, 4))
    assert mod.sync_days(config, now) == {}
    assert "- 04:00 late one" in done_page["markdown"]
    assert "--resume 2" in done_page["markdown"]

    finish(todo("phone only", 4, 4))
    count = len(posts)
    assert mod.sync_days(config, now) == {} and len(posts) == count + 1
    assert "- 04:00 phone only" in days[f"{len(posts):032x}"]["markdown"]

    daily(0, ["- 09:00 glpat-" + "a" * 24])
    assert "GitLab token" in mod.sync_days(config, now)[f"daily/{today}"]

    mod.sync_handoffs = lambda: (0, {"notion": "HTTP 500"})
    mod.sync_days = lambda config, now: {"ran": "yes"}
    assert mod.run()[1]["ran"] == "yes"
print("ok")
