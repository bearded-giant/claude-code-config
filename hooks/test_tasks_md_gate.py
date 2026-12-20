import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import time
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any


def load(name) -> Any:
    spec = importlib.util.spec_from_file_location(
        name, Path(__file__).with_name(f"{name}.py")
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mod = load("tasks_md_gate")
TMP = Path(tempfile.mkdtemp())
cfg = TMP / "context_reset.json"
cfg.write_text(json.dumps({"tmux_sessions": ["slayer"]}))
mod.CONFIG = cfg
SESSION = {"name": "slayer", "option": ""}
GH: dict = {}
gh_calls: list = []
real_run = subprocess.run


def fake_run(args, **kw):
    if args[:2] == ["tmux", "display"]:
        return subprocess.CompletedProcess(args, 0, SESSION["name"] + "\n", "")
    if args[:2] == ["tmux", "show-option"]:
        return subprocess.CompletedProcess(args, 0, SESSION["option"] + "\n", "")
    if args[:3] == ["gh", "pr", "view"]:
        gh_calls.append(args)
        assert kw.get("timeout") == 4, kw
        pr = GH.get(args[3], {"state": "OPEN", "mergedAt": None})
        return subprocess.CompletedProcess(args, 0, json.dumps(pr), "")
    return real_run(args, **kw)


mod.subprocess.run = fake_run


def repo(branch="lane"):
    root = Path(tempfile.mkdtemp(dir=TMP))
    real_run(["git", "init", "-q", "-b", branch, str(root)], check=True)
    feats = root / ".giantmem" / "features"
    (feats / "lane").mkdir(parents=True)
    (feats / "features.json").write_text(
        json.dumps(
            {
                "lane": {"status": "in_progress", "branch": branch},
                "old": {"status": "complete"},
            }
        )
    )
    tasks = feats / "lane" / "tasks.md"
    tasks.write_text("- [ ] 1.1 build\n")
    old = time.time() - 3600
    os.utime(tasks, (old, old))
    return root, tasks


def transcript(commands, prompt_at):
    path = TMP / f"t{time.time_ns()}.jsonl"
    rows = [
        {
            "type": "user",
            "timestamp": "2026-12-15T10:00:00Z",
            "message": {"content": "earlier"},
        },
        {
            "type": "assistant",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "name": "Bash",
                        "input": {"command": "git commit -m old"},
                    }
                ]
            },
        },
        {"type": "user", "timestamp": prompt_at, "message": {"content": "ship it"}},
    ]
    for cmd in commands:
        rows.append(
            {
                "type": "assistant",
                "message": {
                    "content": [
                        {"type": "tool_use", "name": "Bash", "input": {"command": cmd}}
                    ]
                },
            }
        )
        rows.append(
            {
                "type": "user",
                "message": {"content": [{"type": "tool_result", "content": "ok"}]},
            }
        )
    path.write_text("\n".join(json.dumps(r) for r in rows))
    return str(path)


def now_iso(offset=0):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + offset))


def run_hook(payload):
    os.environ["TMUX_PANE"] = "%1"
    os.environ["CLAUDE_CODE_ENTRYPOINT"] = "cli"
    os.environ.pop("TASKS_MD_GATE", None)
    sys.stdin = io.StringIO(json.dumps(payload))
    buf = io.StringIO()
    with redirect_stdout(buf):
        mod.main()
    out = buf.getvalue().strip()
    return json.loads(out) if out else None


def test_shipping_without_a_tasks_update_blocks():
    root, tasks = repo()
    out = run_hook(
        {
            "cwd": str(root),
            "transcript_path": transcript(
                ["git commit -m x", "git push"], now_iso(-60)
            ),
        }
    )
    assert out is not None and out["decision"] == "block"
    assert str(tasks) in out["reason"] and "git commit" in out["reason"]


def test_tasks_touched_this_turn_passes():
    root, tasks = repo()
    tasks.touch()
    assert (
        run_hook(
            {
                "cwd": str(root),
                "transcript_path": transcript(["gh pr create --fill"], now_iso(-60)),
            }
        )
        is None
    )


def test_a_turn_that_ships_nothing_passes():
    root, _ = repo()
    assert (
        run_hook(
            {
                "cwd": str(root),
                "transcript_path": transcript(["git status"], now_iso(-60)),
            }
        )
        is None
    )


def test_an_earlier_turns_commit_does_not_count():
    root, _ = repo()
    assert (
        run_hook({"cwd": str(root), "transcript_path": transcript([], now_iso(-60))})
        is None
    )


def test_any_session_is_gated_and_retry_and_bypass_pass():
    root, _ = repo()
    t = transcript(["git commit -m x"], now_iso(-60))
    SESSION["name"] = "work"
    try:
        out = run_hook({"cwd": str(root), "transcript_path": t})
    finally:
        SESSION["name"] = "slayer"
    assert out is not None and "say so in one line" in out["reason"], out
    os.environ.pop("TMUX_PANE", None)
    sys.stdin = io.StringIO(json.dumps({"cwd": str(root), "transcript_path": t}))
    buf = io.StringIO()
    with redirect_stdout(buf):
        mod.main()
    assert '"decision": "block"' in buf.getvalue()
    assert (
        run_hook({"cwd": str(root), "transcript_path": t, "stop_hook_active": True})
        is None
    )
    os.environ["TASKS_MD_GATE"] = "off"
    sys.stdin = io.StringIO(json.dumps({"cwd": str(root), "transcript_path": t}))
    buf = io.StringIO()
    with redirect_stdout(buf):
        mod.main()
    assert buf.getvalue() == ""


def worktree_repo(text=None):
    root = Path(tempfile.mkdtemp(dir=TMP))
    real_run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    wt = root / ".giantmem" / "tasks.md"
    if text is not None:
        wt.parent.mkdir(parents=True)
        wt.write_text(text)
        old = time.time() - 3600
        os.utime(wt, (old, old))
    return root, wt


def test_worktree_file_with_open_lines_blocks_a_commit():
    root, wt = worktree_repo("- [ ] 1.1 build\n")
    t = transcript(["git commit -m x"], now_iso(-60))
    out = run_hook({"cwd": str(root), "transcript_path": t})
    assert out is not None and str(wt) in out["reason"] and "worktree" in out["reason"]
    # a push alone is no commit
    assert (
        run_hook(
            {
                "cwd": str(root),
                "transcript_path": transcript(["git push"], now_iso(-60)),
            }
        )
        is None
    )
    wt.touch()
    assert run_hook({"cwd": str(root), "transcript_path": t}) is None


def test_two_commits_with_no_open_line_block():
    t = transcript(["git commit -m a", "git commit -m b"], now_iso(-60))
    root, wt = worktree_repo()
    out = run_hook({"cwd": str(root), "transcript_path": t})
    assert out is not None and "does not exist" in out["reason"], out
    assert f"tasks_prime.py --init --cwd {root.resolve()}" in out["reason"], out
    root, wt = worktree_repo("- [x] 1.1 done (sha abc1234)\n")
    out = run_hook({"cwd": str(root), "transcript_path": t})
    assert out is not None and "has no open line" in out["reason"], out
    assert "--init" not in out["reason"]
    one = transcript(["git commit -m a"], now_iso(-60))
    assert run_hook({"cwd": str(root), "transcript_path": one}) is None


def test_touching_the_worktree_file_satisfies_the_feature_rule():
    root, _ = repo()
    wt = root / ".giantmem" / "tasks.md"
    wt.write_text("- [ ] 1.1 unrelated fix\n")
    t = transcript(["git commit -m x"], now_iso(-60))
    assert run_hook({"cwd": str(root), "transcript_path": t}) is None


def test_not_a_repo_passes():
    plain = Path(tempfile.mkdtemp(dir=TMP))
    t = transcript(["git commit -m a", "git commit -m b"], now_iso(-60))
    assert run_hook({"cwd": str(plain), "transcript_path": t}) is None


def test_a_session_turned_on_by_its_tmux_option_is_gated():
    root, _ = repo()
    SESSION["name"], SESSION["option"] = "work", "on"
    try:
        out = run_hook(
            {
                "cwd": str(root),
                "transcript_path": transcript(["git push"], now_iso(-60)),
            }
        )
    finally:
        SESSION["name"], SESSION["option"] = "slayer", ""
    assert out is not None and out["decision"] == "block"


def test_no_feature_on_the_branch_passes():
    root, _ = repo(branch="lane")
    real_run(["git", "-C", str(root), "checkout", "-q", "-b", "other"], check=True)
    feats = root / ".giantmem" / "features" / "features.json"
    feats.write_text(
        json.dumps(
            {
                "lane": {"status": "in_progress", "branch": "lane"},
                "b": {"status": "in_progress", "branch": "b"},
            }
        )
    )
    assert (
        run_hook(
            {
                "cwd": str(root),
                "transcript_path": transcript(["git push"], now_iso(-60)),
            }
        )
        is None
    )


def pr_repo(lines, origin="git@github.com:org/lane.git", features=None):
    mod.STATE = TMP / f"gate{time.time_ns()}.json"
    gh_calls.clear()
    GH.clear()
    GH["7"] = {"state": "MERGED", "mergedAt": "2026-12-15T18:00:00Z"}
    root, tasks = repo()
    if origin:
        real_run(
            ["git", "-C", str(root), "remote", "add", "origin", origin], check=True
        )
    if features is not None:
        feats = root / ".giantmem" / "features" / "features.json"
        feats.write_text(json.dumps(features))
        tasks = root / ".giantmem" / "tasks.md"
    tasks.write_text(lines)
    return {"cwd": str(root), "transcript_path": transcript([], now_iso(-60))}


def test_merged_pr_line_blocks_once_then_the_next_line_is_checked():
    payload = pr_repo(
        "- [x] 1.0 old (mr lane#5)\n"
        "- [ ] 1.1 build (mr other#7)\n"
        "- [ ] 1.2 gitlab (mr lane!7)\n"
        "- [ ] 1.3 ship (mr lane#7)\n"
        "- [ ] 1.4 next (mr lane#8)\n"
    )
    out = run_hook(payload)
    assert out is not None and out["decision"] == "block"
    assert "`1.3 ship (mr lane#7)`" in out["reason"], out["reason"]
    assert "lane#7, which merged at 2026-12-15T18:00:00Z" in out["reason"]
    assert [c[3:6] for c in gh_calls] == [["7", "-R", "org/lane"]]
    gh_calls.clear()
    assert run_hook(payload) is None
    assert [c[3] for c in gh_calls] == ["8"]


def test_worktree_file_merged_line_blocks():
    payload = pr_repo(
        "- [ ] 1.1 ship (mr lane#7)\n", features={"old": {"status": "complete"}}
    )
    out = run_hook(payload)
    assert out is not None and ".giantmem/tasks.md" in out["reason"], out


def test_merged_check_skips_other_sessions_and_non_github_origins():
    payload = pr_repo("- [ ] 1.1 ship (mr lane#7)\n")
    SESSION["name"] = "work"
    try:
        assert run_hook(payload) is None
    finally:
        SESSION["name"] = "slayer"
    payload = pr_repo("- [ ] 1.1 ship (mr lane#7)\n", origin="git@gitlab.x:g/lane.git")
    assert run_hook(payload) is None
    assert not gh_calls


def test_agy_transcript_commit_without_tasks_blocks():
    root, _ = repo()
    tpath = TMP / f"agy{time.time_ns()}.jsonl"
    rows = [
        {
            "type": "USER_INPUT",
            "created_at": now_iso(-60),
            "content": "<USER_REQUEST>commit the fix</USER_REQUEST>",
        },
        {
            "type": "PLANNER_RESPONSE",
            "created_at": now_iso(-30),
            "content": "committing",
            "tool_calls": [
                {
                    "name": "run_command",
                    "args": {"CommandLine": json.dumps("git commit -m fix")},
                }
            ],
        },
        {"type": "GENERIC", "status": "DONE", "content": "[lane abc1234] fix"},
    ]
    tpath.write_text("\n".join(json.dumps(r) for r in rows))
    out = run_hook({"cwd": str(root), "transcript_path": str(tpath)})
    assert out is not None and out["decision"] == "block", out
    assert "git commit" in out["reason"]


def main():
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("ok")


if __name__ == "__main__":
    main()
