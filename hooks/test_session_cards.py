import datetime as dt
import json
import os
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

A = "aaaaaaaa-1111-4111-8111-111111111111"
B = "bbbbbbbb-2222-4222-8222-222222222222"
GHP = "ghp_" + "a1" * 20

with tempfile.TemporaryDirectory() as root:
    os.environ["OBSIDIAN_VAULT"] = root
    os.environ["SESSION_CARDS_STATE"] = f"{root}/state"
    os.environ["GIANTMEM_BIN"] = f"{root}/giantmem"
    import session_cards as mod

    now = time.time()
    today = dt.datetime.fromtimestamp(now).astimezone().date()
    yesterday = today - dt.timedelta(days=1)
    areas = Path(root, "areas", "proj")

    def write(rel, fm=""):
        path = areas / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"---\nid: x\n{fm}---\n\n# X\n", encoding="utf-8")
        return str(path)

    def daily(day, sessions, links=()):
        path = mod.vault_sync.daily_note.note_path(day)
        path.parent.mkdir(exist_ok=True)
        parts = [mod.vault_sync.daily_note.SESSIONS, "", *sessions, "", "---"]
        parts += [mod.vault_sync.daily_note.LINKS, "", *links, ""]
        path.write_text("\n".join(parts), encoding="utf-8")

    def line(sid):
        return f"- 08:00 proj · `claude --resume {sid}` · [giantmem](giantmem://session/{sid})"

    def row(sid, **over):
        return {
            "session_id": sid,
            "provider": "claude",
            "project": "proj",
            "worktree": "",
            "branch": "main",
            "topic": "cards",
            "summary": "Built it.\n- one",
            "links": [],
            "resume": f"claude --resume {sid}",
            "first_ts": "2026-01-31T10:00:00Z",
            "last_ts": "2026-01-31T11:00:00Z",
            **over,
        }

    def archive(*found):
        Path(root, "rows.json").write_text(json.dumps(found), encoding="utf-8")

    binary = Path(root, "giantmem")
    binary.write_text(f'#!/bin/sh\necho "$@" > {root}/asked\ncat {root}/rows.json\n')
    binary.chmod(0o755)

    def asked():
        return Path(root, "asked").read_text(encoding="utf-8").split()

    got, answers = [], []

    class App(BaseHTTPRequestHandler):
        def do_POST(self):  # pylint: disable=invalid-name
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert self.path == "/api/cards"
            assert self.headers["Authorization"] == "Bearer tok"
            code, answer = answers.pop(0) if answers else (200, None)
            if code == 200:
                got.append(body["cards"])
            self.send_response(code)
            self.end_headers()
            answer = answer or {"saved": len(body["cards"])}
            self.wfile.write(json.dumps(answer).encode())

        def log_message(self, format, *args):  # pylint: disable=redefined-builtin
            pass

    app = HTTPServer(("127.0.0.1", 0), App)
    threading.Thread(target=app.serve_forever, daemon=True).start()

    config = {"handoffs": "H"}
    queries = []

    class Gate:
        config = staticmethod(lambda: config)
        secrets = staticmethod(mod.notion_docs.gate().secrets)

    def listed(source, *names):
        queries.append((source, names))
        text = [{"plain_text": "proj/handoffs/main.md"}]
        return [{"id": "aa-bb", "properties": {"Path": {"rich_text": text}}}]

    mod.notion_docs.gate = lambda: Gate
    mod.vault_sync.listed = listed
    mod.token = lambda: "tok"

    def state(name):
        return json.loads(Path(root, "state", name).read_text(encoding="utf-8"))

    # key absent
    daily(today, [line(A)])
    archive(row(A))
    assert mod.run(now).startswith("off") and not got
    assert not Path(root, "state").exists()

    # a dry run needs no key, sends nothing and saves nothing
    shown = json.loads(mod.run(now, dry=True))
    assert [c["session_id"] for c in shown["cards"]] == [A] and not got
    assert not Path(root, "state").exists()

    # first push, then nothing to send; an extra field never leaves
    config["cards"] = f"http://127.0.0.1:{app.server_port}/"
    archive(row(A, first_prompt="private words"))
    assert mod.run(now) == "sent 1", mod.run(now)
    assert got == [[{**row(A), "days": [today.isoformat()]}]]
    assert mod.run(now) == "sent 0" and len(got) == 1
    assert state("status.json") == {"ok_at": now, "error": None}

    # only sessions with a line are asked for
    daily(yesterday, [line(B)], [f"- 09:00 vault [[doc]] · proj · s:{A[:8]}"])
    archive(row(A), row(B))
    got.clear()
    assert mod.run(now) == "sent 2" and asked() == ["session", "card", A, B]
    assert {c["session_id"]: c["days"] for c in got[0]} == {
        A: [yesterday.isoformat(), today.isoformat()],
        B: [yesterday.isoformat()],
    }

    # a changed card goes alone
    archive(row(A), row(B, summary=""))
    got.clear()
    assert mod.run(now) == "sent 1" and got[0][0]["session_id"] == B

    # links
    links = [
        ("mr", "https://x/8", "x#8"),
        ("artifact", "https://claude.ai/artifact/1", "Page"),
        ("mr", "http://x/9", "x#9"),
        ("doit", "17_8", "proj: fix it"),
        ("vault", write("doc.md", "notion: https://n/p/1\n"), "doc"),
        ("vault", write("hub.html", "artifact_hub: https://h/a\n"), "hub"),
        ("vault", write("plain.md"), "plain"),
        ("vault", write("sec.md", "area: security\nnotion: https://n/p/2\n"), "sec"),
        ("vault", str(areas / "gone.md"), "gone"),
        ("handoff", write("handoffs/main.md"), "handoff"),
        ("handoff", write("handoffs/clear/x.md"), "handoff"),
        ("artifact", "https://claude.ai/artifact/2", f"key {GHP}"),
    ]
    raw = [{"kind": k, "target": t, "label": n, "ts": ""} for k, t, n in links]
    archive(row(A, links=raw), row(B, summary=""))
    got.clear()
    assert not queries
    assert mod.run(now) == "sent 1" and queries == [("H", ("Path",))]
    assert [tuple(x.values()) for x in got[0][0]["links"]] == [
        ("mr", "x#8", "https://x/8"),
        ("artifact", "Page", "https://claude.ai/artifact/1"),
        ("mr", "x#9", None),
        ("doit", "proj: fix it", None),
        ("vault", "doc", "https://n/p/1"),
        ("vault", "hub", "https://h/a"),
        ("vault", "proj/plain.md", None),
        ("handoff", "proj/handoffs/main.md", "https://app.notion.com/p/aabb"),
        ("handoff", "proj/handoffs/clear/x.md", None),
    ], got[0][0]["links"]
    assert mod.run(now) == "sent 0" and len(queries) == 1

    # credentials
    archive(
        row(A, summary=f"Set {GHP}\n- done", topic=GHP, branch=GHP, project=GHP),
        row(B, summary=""),
    )
    got.clear()
    assert mod.run(now) == "sent 1"
    one = got[0][0]
    assert (one["summary"], one["topic"], one["branch"], one["project"]) == (
        mod.HELD,
        "",
        "",
        "unknown",
    )
    assert GHP not in json.dumps(got)

    # a failed pass records nothing and the next one sends the same
    archive(row(A), row(B))
    got.clear()
    before = state("pushed.json")
    answers[:] = [(400, {"error": "days must be a list", "index": 1})]
    assert mod.run(now + 60) == f"failed: HTTP 400 days must be a list ({B})"
    assert state("pushed.json") == before
    assert state("status.json")["ok_at"] == now
    answers[:] = [(200, {"saved": 1})]
    assert "did not confirm" in mod.run(now + 60)
    got.clear()
    assert mod.run(now + 120) == "sent 2" and len(got[0]) == 2
    assert state("status.json") == {"ok_at": now + 120, "error": None}

    # the first batch stays recorded when the second fails
    many = [f"{i:08d}-3333-4333-8333-333333333333" for i in range(mod.BATCH + 5)]
    daily(today, [line(s) for s in many])
    daily(yesterday, [])
    archive(*(row(s) for s in many))
    got.clear()
    answers[:] = [(200, None), (500, {})]
    assert mod.run(now).startswith("failed: HTTP 500")
    assert mod.run(now) == "sent 5" and [len(b) for b in got] == [mod.BATCH, 5]

    # local record deleted
    Path(root, "state", "pushed.json").unlink()
    got.clear()
    assert mod.run(now) == f"sent {len(many)}"

    # app down, giantmem broken
    app.shutdown()
    app.server_close()
    archive(row(many[0], topic="new"))
    assert mod.run(now).startswith("failed: ")
    binary.write_text("#!/bin/sh\necho no such table >&2\nexit 1\n")
    assert mod.run(now) == "failed: giantmem session card: no such table"

    late = mod.vault_sync.cards_late
    assert late(now + 60) == ""
    assert "no such table" in late(now + 3601)
    Path(root, "state", "status.json").write_text('{"ok_at": null, "error": "x"}')
    assert late(now)
    Path(root, "state", "status.json").write_text(f'{{"ok_at": {now}, "error": null}}')
    assert late(now + 90000) == ""
    Path(root, "state", "status.json").unlink()
    assert late(now) == ""

print("ok")
