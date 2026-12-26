import contextlib
import io
import os
import tempfile
from pathlib import Path

import note
import notion_docs

PAGE = "https://app.notion.com/p/" + "a" * 32
calls = []
state = {
    "columns": "Title Slug Project Kind Status Summary Created Updated Hub".split(),
    "marks": [1, 2],
    "markdown": "from notion",
    "fail": "",
}


def fake_call(method, path, body=None):
    if state["fail"]:
        raise notion_docs.NotionError(state["fail"])
    calls.append((method, path, body))
    if path.startswith("/blocks/") and method == "GET":
        marks = [
            {
                "id": f"b{i}",
                "paragraph": {"rich_text": [{"plain_text": f"vault-image-{i}"}]},
            }
            for i in state["marks"]
        ]
        return {"results": marks}
    if method == "GET" and path.endswith("/markdown"):
        return {"markdown": state["markdown"], "truncated": state.get("cut", False)}
    return {"url": PAGE, "id": "new"}


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    code = None
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            note.main(list(argv))
        except SystemExit as exc:
            code = str(exc)
    return out.getvalue().split(), err.getvalue(), code


def main():
    notion_docs.call = fake_call
    notion_docs.columns = lambda source: state["columns"]
    with tempfile.TemporaryDirectory() as d:
        os.environ["OBSIDIAN_VAULT"] = d
        body = Path(d, "b.md")
        body.write_text("# Old title\n\nSee [[other|that]] and [[plain]].\n")
        new = ("new", "--area", "ai-tooling", "--project", "ai-reports", "--body-file")

        _, _, code = run(*new, str(body), "--title", "No kind")
        assert "--kind" in code and not list(Path(d).rglob("no-kind.md"))

        out, _, code = run(
            *new, str(body), "--title", "Doc one", "--kind", "Design", "--summary", "S"
        )
        path = Path(out[0])
        assert code is None and out[1] == PAGE and note.notion_url(path) == PAGE
        sent = calls[-2][2]
        assert sent["markdown"] == "See that and plain."
        assert sent["properties"]["Kind"] == {"select": {"name": "Design"}}
        assert sent["properties"]["Status"] == {"select": {"name": "Current"}}

        n = len(calls)
        out, _, _ = run(*new, str(body), "--title", "Kept", "--local")
        assert len(out) == 1 and len(calls) == n
        sec = ("new", "--area", "security", "--project", "ai-reports", "--title", "Sec")
        assert run(*sec, "--body-file", str(body))[2] is None
        run(*new, str(body), "--title", "Tick", "--key", "PE-1")
        assert len(calls) == n

        assert run("push", str(path))[2] is None
        assert calls[-2][2]["replace_content"]["new_str"] == "See that and plain."
        assert "Kind" not in calls[-3][2]["properties"]

        state["markdown"] = "edited in notion"
        n = len(calls)
        assert "note.py pull" in run("push", str(path))[2]
        assert [c[0] for c in calls[n:]] == ["GET"]

        path.write_text(path.read_text() + "\n## Artifact revisions\n\n- rev 1\n")
        state["cut"] = True
        before = path.read_text()
        assert "truncated" in run("pull", str(path))[2] and path.read_text() == before
        state["cut"] = False
        assert run("pull", str(path))[2] is None
        text = path.read_text()
        assert (
            "edited in notion" in text and "See that" not in text and "- rev 1" in text
        )
        assert text.count(f"notion: {PAGE}") == 1 and "\n# Old title\n" in text

        assert run("push", str(path))[2] is None

        start, end = note.NOTE_ONLY
        head = path.read_text().split("\n# Old title\n")[0]
        mine = f"{start}\nStatus, mine\n\n- on since `x`\n{end}\n\nShown"
        path.write_text(f"{head}\n# Old title\n\n{mine}\n")
        state["markdown"] = "Status, mine\n\n- on since **`x`**\n\nShown, edited"
        assert run("pull", str(path))[2] is None
        assert (
            f"{start}\nStatus, mine\n\n- on since **`x`**\n{end}\n\nShown, edited"
            in path.read_text()
        )
        before, state["markdown"] = path.read_text(), "Shown alone"
        assert "merge the page by hand" in run("pull", str(path))[2]
        assert path.read_text() == before
        state["markdown"] = "from notion"

        leak = Path(d, "leak.md")
        leak.write_text("glpat-" + "a" * 24)
        n = len(calls)
        out, err, code = run(*new, str(leak), "--title", "Leak", "--kind", "Runbook")
        assert "GitLab token" in err and code is None and len(calls) == n
        assert Path(out[0]).exists()

        pic = ("--title", "Pic", "--kind", "Design")
        leak.write_text("![Path](diagrams/p.png)")
        n = len(calls)
        _, err, _ = run(*new, str(leak), *pic)
        assert "p.png not found" in err and len(calls) == n
        folder = path.parent / "diagrams"
        folder.mkdir()
        (folder / "p.png").write_bytes(b"x")
        leak.write_text("| ![P](diagrams/p.png) |")
        assert "own line" in run(*new, str(leak), *pic)[1] and len(calls) == n

        notion_docs.upload = lambda p: f"up-{p.name}"
        both = (
            "A `![x](y.png)`\n\n![Path a](diagrams/p.png)\n\n![Two](diagrams/p.png)\n"
        )
        leak.write_text(both)
        note_path = Path(run(*new, str(leak), *pic)[0][0])
        sent = calls[n:]
        assert "vault-image-1\n\nvault-image-2" in sent[0][2]["markdown"]
        first = sent[2][2]
        assert first["children"][0]["image"]["file_upload"] == {"id": "up-p.png"}
        assert first["position"]["after_block"] == {"id": "b1"}
        assert [c[0] for c in sent] == [
            "POST",
            "GET",
            "PATCH",
            "DELETE",
            "PATCH",
            "DELETE",
            "GET",
        ]

        def shown(name, sig, alt):
            url = f"https://files.example/ws/{name}?X-Amz-Signature={sig}"
            return f'<image source="{url}">\n{alt}\n</image>'

        two = [
            shown("p.png", s, "Path a") + "\n\n" + shown("p.png", s, "Two")
            for s in "ab"
        ]
        assert notion_docs.digest(two[0]) == notion_docs.digest(two[1])
        state["markdown"] = two[0] + "\n\n" + shown("new.png", "c", "Added\\_x")
        notion_docs.urllib.request.urlopen = lambda *_, **__: io.BytesIO(b"fresh")
        assert run("pull", str(note_path))[2] is None
        text = note_path.read_text()
        assert "![Path a](diagrams/p.png)\n\n![Two](diagrams/p.png)" in text
        added = f"diagrams/{note_path.stem}-new.png"
        assert f"![Added_x]({added})" in text and "X-Amz" not in text
        assert (note_path.parent / added).read_bytes() == b"fresh"

        state["marks"] = []
        n = len(calls)
        assert "lost the place" in run(*new, str(leak), *pic)[1]
        assert calls[-1][2] == {"in_trash": True}

        state["fail"] = "HTTP 401"
        out, err, _ = run(*new, str(body), "--title", "Down", "--kind", "Design")
        assert "HTTP 401" in err and "note.py push" in err and Path(out[0]).exists()
        assert note.parse_fm(Path(out[0]))["title"] == ["Old title"]
    sent, shown = [], {}

    def section_call(method, path, body=None):
        sent.append((method, path, body))
        return shown

    real_call, notion_docs.call = notion_docs.call, section_call
    pid = "ab" * 16
    a = '<toggle heading="h2" color="red">\nSESSIONS\n\n- x <code>y</code>\n</toggle>'
    b = '<toggle heading="h2">\nLINKS\n</toggle>'
    shown["markdown"] = f"## SESSIONS\n\n{a}\n\n{b}\n\nend"
    notion_docs.rewrite(pid, "SESSIONS", ["- n", "- x `y`"])
    assert sent[-1][2]["update_content"]["content_updates"] == [
        {
            "old_str": a,
            "new_str": '<toggle heading="h2" color="red">\nSESSIONS\n\n- n\n- x `y`\n</toggle>',
        }
    ]
    count = len(sent)
    notion_docs.rewrite(pid, "LINKS", [])
    assert len(sent) == count + 1 and sent[-1][0] == "GET"
    shown["markdown"] = "## SESSIONS\n\nplain"
    notion_docs.rewrite(pid, "SESSIONS", ["- n"])
    assert sent[-1][2]["insert_content"] == {
        "content": '<toggle heading="h2">\nSESSIONS\n\n- n\n</toggle>',
        "position": {"type": "end"},
    }
    shown["truncated"] = True
    count = len(sent)
    try:
        notion_docs.rewrite(pid, "SESSIONS", ["- n"])
        raise AssertionError("wrote to a truncated page")
    except notion_docs.NotionError:
        assert len(sent) == count + 1
    notion_docs.call = real_call

    fence = "```bash\n<code>x</code> <!-- keep --> [[y]]\n```"
    back = f"Use <code>a_b &lt;id&gt;</code> <b>now</b>.\n\n| --- | --- |\n\n{fence}"
    assert (
        notion_docs.incoming(back) == f"Use `a_b <id>` **now**.\n\n|---|---|\n\n{fence}"
    )
    assert (
        notion_docs.outgoing(f"a<!-- x\ny -->b [[c]]\n\n{fence}") == f"ab c\n\n{fence}"
    )
    print("ok")


if __name__ == "__main__":
    main()
