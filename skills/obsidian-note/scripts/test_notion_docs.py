import contextlib
import io
import os
import tempfile
from pathlib import Path

import note
import notion_docs

PAGE = "https://app.notion.com/p/" + "a" * 32
calls = []
state = {"edited": "2020-01-01T00:00:00.000Z", "markdown": "from notion", "fail": ""}


def fake_call(method, path, body=None):
    if state["fail"]:
        raise notion_docs.NotionError(state["fail"])
    calls.append((method, path, body))
    if method == "GET" and path.endswith("/markdown"):
        return {"markdown": state["markdown"], "truncated": state.get("cut", False)}
    if method == "GET":
        return {"last_edited_time": state["edited"]}
    return {"url": PAGE}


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
        sent = calls[-1][2]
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
        assert calls[-1][2]["replace_content"]["new_str"] == "See that and plain."
        assert "Kind" not in calls[-2][2]["properties"]

        state["edited"] = "2999-01-01T00:00:00.000Z"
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
        assert "from notion" in text and "See that" not in text and "- rev 1" in text
        assert text.count(f"notion: {PAGE}") == 1 and "\n# Old title\n" in text

        leak = Path(d, "leak.md")
        leak.write_text("glpat-" + "a" * 24)
        n = len(calls)
        out, err, code = run(*new, str(leak), "--title", "Leak", "--kind", "Runbook")
        assert "GitLab token" in err and code is None and len(calls) == n
        assert Path(out[0]).exists()

        state["fail"] = "HTTP 401"
        out, err, _ = run(*new, str(body), "--title", "Down", "--kind", "Design")
        assert "HTTP 401" in err and "note.py push" in err and Path(out[0]).exists()
        assert note.parse_fm(Path(out[0]))["title"] == ["Old title"]
    print("ok")


if __name__ == "__main__":
    main()
