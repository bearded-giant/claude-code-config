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
    mod.once()
    assert published == ["s"]
    rows[0]["mtime"] = 2.0
    rows[0]["open"] = ["x"]
    mod.once()
    assert published == ["s"]
    assert mod.load_state("s")["pending"] is True


def main():
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("ok")


if __name__ == "__main__":
    main()
