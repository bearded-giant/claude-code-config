import importlib.util
import io
import json
import sys
from contextlib import redirect_stdout
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "notion_gate", Path(__file__).with_name("notion_gate.py")
)
assert spec and spec.loader
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

CREATE = "mcp__plugin_Notion_notion__notion-create-pages"
UPDATE = "mcp__plugin_Notion_notion__notion-update-page"
DOCS = {"type": "data_source_id", "data_source_id": mod.config()["docs"]}
ROW = {"Title": "T", "Project": ["p"], "Kind": "Design"}


def call(tool, **tool_input):
    sys.stdin = io.StringIO(json.dumps({"tool_name": tool, "tool_input": tool_input}))
    buf = io.StringIO()
    with redirect_stdout(buf):
        mod.main()
    out = buf.getvalue().strip()
    return json.loads(out)["reason"] if out else ""


def main():
    page = {"properties": ROW, "content": "plain"}
    assert call(CREATE, parent=DOCS, pages=[page]) == ""
    assert "no parent" in call(CREATE, creation_mode="draft", pages=[page])
    assert "no parent" in call(CREATE, pages=[page])
    assert "no parent" in call("mcp__Notion_notion__notion-create-pages", pages=[page])
    assert call(CREATE, parent="memory", pages=[page]) == ""
    assert call(CREATE, parent={"type": "page_id", "page_id": "x"}, pages=[page]) == ""

    copies = {"data_source_id": mod.config()["handoffs"]}
    assert "on disk" in call(CREATE, parent=copies, pages=[page])

    real = mod.config
    mod.config = lambda: {**real(), "daily": "da-1"}
    day = {"data_source_id": "collection://da1"}
    assert "from the sync" in call(CREATE, parent=day, pages=[page])
    assert call(CREATE, parent=day, pages=[{**page, "as_template": True}]) == ""
    mod.config = lambda: {k: v for k, v in real().items() if k != "daily"}
    assert call(CREATE, parent=day, pages=[page]) == ""
    mod.config = real

    undashed = {"data_source_id": "collection://" + DOCS["data_source_id"]}
    bad = {"properties": {"Title": "T", "Project": ["p"]}}
    assert "`T` has no Kind" in call(CREATE, parent=undashed, pages=[page, bad])
    assert call(CREATE, parent=DOCS, pages=[{**bad, "as_template": True}]) == ""

    # the same file as packages/server/secret-samples.json in do-it.nvim, whose Node port of SECRETS runs it too
    samples = Path(__file__).with_name("secret-samples.json").read_text()
    for sample in json.loads(samples):
        text = "".join(sample["parts"])
        found = mod.secrets(text)
        assert sample["kind"] in found if sample["kind"] else not found, text
    twin = Path.home() / "dev/lua/do-it.nvim/packages/server/secret-samples.json"
    assert not twin.exists() or twin.read_text() == samples, "samples drifted"

    fake = "glpat-" + "a" * 24
    assert "GitLab token" in call(
        CREATE, parent=DOCS, pages=[{**page, "content": fake}]
    )
    assert "GitLab token" in call(UPDATE, command="insert_content", content=fake)
    swap = [{"old_str": fake, "new_str": "gone"}]
    assert call(UPDATE, command="update_content", content_updates=swap) == ""
    remote, local = (
        "mysql://u:hunter22@db.example.net/x",
        "mysql://u:hunter22@localhost/x",
    )
    assert "URL with a password" in call(UPDATE, content=remote)
    assert call(UPDATE, content=local) == ""
    assert call(UPDATE, content="redis://user:<password>@host/0") == ""
    assert call("mcp__plugin_Notion_notion__notion-fetch", id="x") == ""
    print("ok")


if __name__ == "__main__":
    main()
