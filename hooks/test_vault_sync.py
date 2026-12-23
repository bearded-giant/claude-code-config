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
print("ok")
