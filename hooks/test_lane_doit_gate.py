import importlib.util
import io
import json
import os
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from typing import Any

TMP = Path(tempfile.mkdtemp())
os.environ["LANE_DOIT_STATE"] = str(TMP / "gate.json")


def load(name) -> Any:
    spec = importlib.util.spec_from_file_location(
        name, Path(__file__).with_name(f"{name}.py")
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mod = load("lane_doit_gate")
cfg = TMP / "context_reset.json"
cfg.write_text(json.dumps({"tmux_sessions": ["slayer"]}))
mod.CONFIG = cfg
mod.prime = lambda: SimpleNamespace(
    git_root=lambda cwd: "/repo",
    list_name=lambda root: "ai-reports",
    worktree_name=lambda root: "lane",
)
W = {
    "session": "slayer",
    "notes": "",
    "pr": {"state": "MERGED", "mergedAt": "2026-12-15T18:00:00Z"},
}
calls: list = []


def item(notes):
    body = "\n".join("    " + ln for ln in notes.splitlines())
    return (
        "List: ai-reports (1 items)\n\n"
        "[~] claude: [build] 9. ship the thing [wt:lane] [feat:f]  [id:abc_1]\n"
        f"    notes:\n{body}\n\n    ----------\n    last modified: 2026-12-15: 12:00\n"
    )


def fake_run(*args, timeout=8):  # pylint: disable=unused-argument
    del timeout
    calls.append(args)
    if args[:2] == ("tmux", "display"):
        return W["session"] + "\n"
    if args[:2] == ("tmux", "show-option"):
        return ""
    if args[:3] == ("doit", "call", "list_todos"):
        return (
            item(W["notes"])
            if W["notes"] is not None
            else "List: ai-reports (0 items)\n"
        )
    if args[:2] == ("git", "-C"):
        return "git@github.com:RechargePayments/ai-reports.git\n"
    if args[:3] == ("gh", "pr", "view"):
        return json.dumps(W["pr"])
    return ""


mod.run = fake_run


def run_hook(payload=None):
    os.environ["TMUX_PANE"] = "%1"
    os.environ["CLAUDE_CODE_ENTRYPOINT"] = "cli"
    os.environ.pop("LANE_DOIT_GATE", None)
    sys.stdin = io.StringIO(json.dumps(payload or {"cwd": "/repo"}))
    buf = io.StringIO()
    with redirect_stdout(buf):
        mod.main()
    out = buf.getvalue().strip()
    return json.loads(out) if out else None


def fresh(notes, pr=None, session="slayer"):
    W.update(
        notes=notes,
        session=session,
        pr=pr or {"state": "MERGED", "mergedAt": "2026-12-15T18:00:00Z"},
    )
    calls.clear()
    Path(os.environ["LANE_DOIT_STATE"]).unlink(missing_ok=True)


def test_merged_pr_not_in_the_notes_blocks_once():
    fresh(
        "do: build it\n\nPR https://github.com/RechargePayments/ai-reports/pull/300 opened, babysit on"
    )
    out = run_hook()
    assert out is not None and out["decision"] == "block"
    assert "ai-reports#300" in out["reason"] and "ship the thing" in out["reason"]
    assert run_hook() is None


def test_notes_that_already_say_merged_pass():
    fresh("2026-12-15: PR 1 ai-reports#284 merged (accd6a2). PR 2 next.")
    assert run_hook() is None
    assert not [c for c in calls if c[:2] == ("gh", "pr")]


def test_an_item_for_bryan_and_a_live_note_pass():
    fresh("P2 (ai-reports#279) is live in v0.1.215")
    assert run_hook() is None
    W["notes"] = "PR ai-reports#300 opened"
    real_item = item

    def bryans(notes):
        return real_item(notes).replace("claude: [build]", "[gate]")

    globals()["item"] = bryans
    try:
        Path(os.environ["LANE_DOIT_STATE"]).unlink(missing_ok=True)
        assert run_hook() is None
    finally:
        globals()["item"] = real_item


def test_open_pr_passes():
    fresh("PR ai-reports#301 up, checks running", pr={"state": "OPEN"})
    assert run_hook() is None


def test_other_repo_ref_and_no_item_pass():
    fresh("see dbt#12 for the model")
    assert run_hook() is None
    fresh(None)
    assert run_hook() is None


def test_out_of_scope_session_passes():
    fresh("PR ai-reports#300 opened", session="work")
    assert run_hook() is None


def test_newest_pr_takes_the_last_paragraph_with_a_ref():
    notes = "ai-reports#10 old\n\nmiddle text\n\nnow ai-reports#11 and ai-reports#12"
    found = mod.newest_pr(notes, "RechargePayments/ai-reports")
    assert found and found[1] == "12"


def main():
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("ok")


if __name__ == "__main__":
    main()
