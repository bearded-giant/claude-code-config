import json
import os
import re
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
    assert not mod.is_live()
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
    assert props["Branch"]["rich_text"] == []
    main = pages["proj/handoffs/main.md"]["sent"]["properties"]
    assert main["Branch"]["rich_text"][0]["text"]["content"] == "main"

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

    text = feat.read_text()
    feat.unlink()
    assert mod.run() == (0, {})
    lost = pages["proj/handoffs/features/login.md"]
    assert lost["sent"]["properties"]["Status"] == {"select": {"name": "stale"}}
    calls.clear()
    assert mod.run() == (0, {}) and [c[0] for c in calls] == ["POST"]
    feat.write_text(text)
    assert mod.run() == (1, {})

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
