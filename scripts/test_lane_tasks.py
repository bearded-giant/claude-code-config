import importlib.util
import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any

TMP = Path(tempfile.mkdtemp())
os.environ["OVERWATCH_STATE"] = str(TMP / "state")


def load(name) -> Any:
    spec = importlib.util.spec_from_file_location(
        name, Path(__file__).with_name(f"{name}.py")
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mod = load("lane_tasks")

TASKS = """# Tasks

## 1. Build
- [x] 1.1 first
- [ ] 1.2 second
  - [ ] 1.2.1 nested
  - [X] 1.2.2 nested done
"""


def lane_repo():
    root = TMP / "lane"
    subprocess.run(["git", "init", "-q", "-b", "lane", str(root)], check=True)
    feats = root / ".giantmem" / "features"
    (feats / "lane").mkdir(parents=True)
    (feats / "features.json").write_text(
        json.dumps({"lane": {"status": "in_progress", "branch": "lane"}})
    )
    (feats / "lane" / "tasks.md").write_text(TASKS)
    return root


def test_summarize_counts_nested_boxes():
    path = TMP / "t.md"
    path.write_text(TASKS)
    done, open_ = mod.summarize(path)
    assert done == 2 and open_ == ["1.2 second", "1.2.1 nested"]


def test_feature_of_finds_the_branch_feature():
    root = lane_repo()
    found = mod.feature_of(str(root))
    assert found and found[1] == "lane" and found[2].name == "tasks.md"


def test_section_is_inserted_then_replaced():
    note = TMP / "note.md"
    note.write_text(
        "---\nartifact_hub_note_rev: 4\n---\n\n# T\n\nintro\n\n## 1. At a glance\n\nrow\n"
    )
    rows = [
        {
            "window": "w",
            "worktree": "lane",
            "feature": "lane",
            "tasks": TMP / "t.md",
            "mtime": 0,
            "done": 2,
            "open": ["1.2 second"],
        }
    ]
    assert mod.write_section(str(note), mod.render(rows))
    text = note.read_text()
    assert text.index(mod.START) < text.index("## 1. At a glance")
    assert "| `w` | `lane` | 2 | 1 |" in text and "- 1.2 second" in text
    rows[0]["open"] = []
    mod.write_section(str(note), mod.render(rows))
    text = note.read_text()
    assert text.count(mod.START) == 1 and "- 1.2 second" not in text
    assert mod.rev_of(str(note)) == 4


def test_once_publishes_on_change_and_respects_the_gap():
    note = TMP / "once.md"
    note.write_text("# T\n\n## 1. A\n")
    published = []
    rows = [
        {
            "window": "w",
            "worktree": "lane",
            "feature": "lane",
            "tasks": TMP / "t.md",
            "mtime": 1.0,
            "done": 1,
            "open": [],
        }
    ]
    mod.config = lambda: {"s": {"note": str(note), "min_publish_gap": 300}}
    mod.lanes = lambda session: rows
    mod.publish = lambda name, cfg: published.append(name) or True
    mod.lists_view = lambda session: {"sessions": [], "yours": [], "sig": ""}
    mod.facts = lambda cfg, panes: {"prod": [], "open": [], "merged": [], "sig": ""}
    mod.panes = lambda session: []
    mod.once()
    assert published == ["s"]
    rows[0]["mtime"] = 2.0
    rows[0]["open"] = ["x"]
    mod.once()
    assert published == ["s"]
    assert mod.load_state("s")["pending"] is True
    mod.once(force=True)
    assert published == ["s", "s"]
    mod.once(force=True)
    assert published == ["s", "s", "s"]


DOIT = """List: ai-reports (3 items)

[~] claude: [build] 258. build P5 records [wt:dbt-parity] [feat:dbt-parity]  [id:a_1]
    notes:
    something
[ ] [gate] 205. Sources page: Gorgias reconnect [wt:sources] [feat:s]  [id:b_2]
[ ] claude: [measure] 62. size the reread [wt:sources]  [id:c_3]
"""


def test_parse_items_reads_status_tags_and_owner():
    items = mod.parse_items(DOIT)
    assert [i["label"] for i in items] == [
        "claude: [build] 258. build P5 records",
        "[gate] 205. Sources page: Gorgias reconnect",
        "claude: [measure] 62. size the reread",
    ]
    assert items[0]["active"] and items[0]["wt"] == "dbt-parity" and items[0]["claude"]
    assert not items[1]["claude"] and items[1]["wt"] == "sources"


def test_render_shows_sessions_prs_and_yours():
    items = mod.parse_items(DOIT)
    view = {
        "sessions": [
            {
                "window": "dbt wt",
                "wt": "dbt-parity",
                "state": "ready",
                "ctx": "49",
                "active": items[0]["label"],
                "count": 1,
            },
            {
                "window": "src wt",
                "wt": "sources",
                "state": "busy",
                "ctx": "12",
                "active": "",
                "count": 2,
            },
        ],
        "yours": [("ai-reports", items[1])],
        "sig": "x",
    }
    fx = {
        "prod": [("ai-reports", "v0.1.224")],
        "open": [
            {
                "ref": "ai-reports#292",
                "url": "u",
                "title": "T7 PR 2",
                "lane": "mcp wt",
                "state": "draft, dirty",
                "updated": "12-15 14:10",
            }
        ],
        "merged": [
            {
                "ref": "ai-reports#293",
                "url": "u",
                "title": "lanes",
                "merged": "12-15 14:15",
                "release": "",
            }
        ],
        "sig": "y",
    }
    text = mod.render([], view, fx)
    assert "Production: `ai-reports` runs `v0.1.224`." in text
    assert (
        "| `dbt wt` | `dbt-parity` | ready | 49 | claude: [build] 258. build P5 records | 1 |"
        in text
    )
    assert "| `src wt` | `sources` | busy | 12 | none | 2 |" in text
    assert (
        "| [ai-reports#292](u) T7 PR 2 | `mcp wt` | draft, dirty | 12-15 14:10 |"
        in text
    )
    assert "| [ai-reports#293](u) lanes | 12-15 14:15 | not released yet |" in text
    assert (
        "- `ai-reports`: [gate] 205. Sources page: Gorgias reconnect (`sources`)"
        in text
    )


def test_branch_windows_maps_a_branch_to_its_pane():
    out = "worktree /w/main\nHEAD 1\nbranch refs/heads/main\n\nworktree /w/lane\nHEAD 2\nbranch refs/heads/lane\n"
    saved = mod.run
    mod.run = lambda *a, **k: (0, out)
    try:
        got = mod.branch_windows(
            "/w/main", [{"window": "lane wt", "path": "/w/lane/sub"}]
        )
    finally:
        mod.run = saved
    assert got == {"main": "main", "lane": "lane wt"}


def main():
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("ok")


if __name__ == "__main__":
    main()
