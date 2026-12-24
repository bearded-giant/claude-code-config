import importlib.util
import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any

TMP = Path(tempfile.mkdtemp())
os.environ["LANEWATCH_STATE"] = str(TMP / "state")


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
    path.write_text(TASKS + "- [ ] 1.3 rotate key (me: daily 17_1)\n")
    got = mod.summarize(mod.prime(), path)
    assert got == {
        "done": 2,
        "open": ["1.2 second", "1.2.1 nested", "1.3 rotate key (me: daily 17_1)"],
        "waiting": ["1.3 rotate key (me: daily 17_1)"],
    }, got


def test_lanes_and_sessions_read_feature_and_worktree_files():
    feature_root = lane_repo()
    loose = TMP / "loose"
    subprocess.run(["git", "init", "-q", str(loose)], check=True)
    (loose / ".giantmem").mkdir()
    (loose / ".giantmem" / "tasks.md").write_text(
        "- [ ] 1.1 pick scope (decide: design.md)\n"
    )
    bare = TMP / "bare"
    subprocess.run(["git", "init", "-q", str(bare)], check=True)
    plain = TMP / "plain"
    plain.mkdir()
    pane = {"state": "ready", "ctx": "40", "sid": "s"}
    saved = mod.panes
    mod.panes = lambda session: [
        {**pane, "window": "a", "path": str(feature_root)},
        {**pane, "window": "b", "path": str(feature_root / ".giantmem")},
        {**pane, "window": "c", "path": str(loose)},
        {**pane, "window": "d", "path": str(bare)},
        {**pane, "window": "e", "path": str(plain)},
    ]
    try:
        rows = mod.lanes("s")
        view = mod.sessions_view("s")
    finally:
        mod.panes = saved
    assert [(r["window"], r["feature"], r["worktree"]) for r in rows] == [
        ("a", "lane", "lane"),
        ("c", "-", "loose"),
    ], rows
    assert rows[1]["waiting"] == ["1.1 pick scope (decide: design.md)"]
    got = [(r["window"], r["wt"], r["next"], r["count"]) for r in view["sessions"]]
    assert got == [
        ("a", "lane", "1.2 second", 2),
        ("b", "lane", "1.2 second", 2),
        ("c", "loose", "1.1 pick scope (decide: design.md)", 1),
        ("d", "bare", "", 0),
    ], got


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
            "waiting": [],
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
            "waiting": [],
        }
    ]
    mod.config = lambda: {"s": {"note": str(note), "min_publish_gap": 300}}
    mod.lanes = lambda session: rows
    mod.publish = lambda name, cfg: published.append(name) or True
    mod.sessions_view = lambda session: {"sessions": []}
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


def test_once_skips_an_entry_that_has_no_note():
    note = TMP / "skip.md"
    note.write_text("# T\n\n## 1. A\n")
    published = []
    mod.config = lambda: {
        "watch": {"tick": {"heartbeat_minutes": 60}},
        "s2": {"note": str(note)},
    }
    mod.publish = lambda name, cfg: published.append(name) or True
    mod.once(force=True)
    assert published == ["s2"]


def test_render_shows_sessions_prs_and_waiting():
    view = {
        "sessions": [
            {
                "window": "dbt wt",
                "wt": "dbt-parity",
                "state": "ready",
                "ctx": "49",
                "next": "2.1 build P5 records",
                "count": 1,
            },
            {
                "window": "src wt",
                "wt": "sources",
                "state": "busy",
                "ctx": "12",
                "next": "",
                "count": 0,
            },
        ]
    }
    rows = [
        {
            "window": "src wt",
            "worktree": "sources",
            "feature": "-",
            "tasks": TMP / "t.md",
            "mtime": 0,
            "done": 0,
            "open": ["1.1 reconnect Gorgias (me: daily 17_1)"],
            "waiting": ["1.1 reconnect Gorgias (me: daily 17_1)"],
        }
    ]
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
    text = mod.render(rows, view, fx)
    assert "Production: `ai-reports` runs `v0.1.224`." in text
    assert "| Next (tasks.md) | Open items |" in text and "doit" not in text
    assert "| `dbt wt` | `dbt-parity` | ready | 49 | 2.1 build P5 records | 1 |" in text
    assert "| `src wt` | `sources` | busy | 12 |  | 0 |" in text
    assert (
        "| [ai-reports#292](u) T7 PR 2 | `mcp wt` | draft, dirty | 12-15 14:10 |"
        in text
    )
    assert "| [ai-reports#293](u) lanes | 12-15 14:15 | not released yet |" in text
    assert "### Tasks" in text and "| `src wt` | `-` | 0 | 1 |" in text
    assert "**sources**, open:" in text
    assert (
        "### Waiting on you\n\n- `sources`: 1.1 reconnect Gorgias (me: daily 17_1)"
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
