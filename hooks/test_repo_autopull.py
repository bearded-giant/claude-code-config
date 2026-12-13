import importlib.util
import io
import json
import subprocess
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "repo_autopull", Path(__file__).with_name("repo_autopull.py")
)
assert spec and spec.loader
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def sh(cwd, *args):
    subprocess.run(args, cwd=cwd, check=True, capture_output=True)


def commit(repo, name):
    (Path(repo) / name).write_text(name)
    sh(repo, "git", "add", name)
    sh(repo, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", name)


def setup(tmp):
    tmp = Path(tmp)
    sh(tmp, "git", "init", "-q", "--bare", "-b", "main", "origin.git")
    sh(tmp, "git", "clone", "-q", "origin.git", "other")
    commit(tmp / "other", "a")
    sh(tmp / "other", "git", "push", "-q", "origin", "main")
    sh(tmp, "git", "clone", "-q", "origin.git", "local")
    commit(tmp / "other", "b")
    sh(tmp / "other", "git", "push", "-q", "origin", "main")
    return tmp / "local"


def test_clean_behind_fast_forwards():
    with tempfile.TemporaryDirectory() as tmp:
        local = setup(tmp)
        r = mod.pull(local)
        assert r["action"] == "pulled", r
        assert (local / "b").exists()


def test_dirty_tracked_change_is_left_alone():
    with tempfile.TemporaryDirectory() as tmp:
        local = setup(tmp)
        (local / "a").write_text("edit")
        r = mod.pull(local)
        assert r["action"] == "skip" and "dirty" in r["detail"], r
        assert not (local / "b").exists()


def test_untracked_file_does_not_block():
    with tempfile.TemporaryDirectory() as tmp:
        local = setup(tmp)
        (local / "scratch").write_text("x")
        assert mod.pull(local)["action"] == "pulled"


def test_local_commit_is_diverged_not_merged():
    with tempfile.TemporaryDirectory() as tmp:
        local = setup(tmp)
        commit(local, "c")
        r = mod.pull(local)
        assert r["action"] == "skip" and "diverged" in r["detail"], r
        assert not (local / "b").exists()


def test_feature_branch_is_left_alone():
    with tempfile.TemporaryDirectory() as tmp:
        local = setup(tmp)
        sh(local, "git", "switch", "-q", "-c", "feat", "--track", "origin/main")
        r = mod.pull(local)
        assert r["action"] == "skip" and "on feat" in r["detail"], r


def test_current_repo_reports_nothing():
    with tempfile.TemporaryDirectory() as tmp:
        local = setup(tmp)
        mod.pull(local)
        assert mod.pull(local)["action"] == "current"


def test_report_prints_once_and_hides_current():
    with tempfile.TemporaryDirectory() as tmp:
        mod.RESULTS = Path(tmp) / "r.json"
        mod.RESULTS.write_text(json.dumps({"results": [
            {"repo": "x", "action": "pulled", "detail": "a..b (1 commits)"},
            {"repo": "y", "action": "current", "detail": ""},
        ]}))
        buf = io.StringIO()
        with redirect_stdout(buf):
            mod.report()
            mod.report()
        text = buf.getvalue()
        assert "x: pulled a..b" in text and "y:" not in text
        assert text.count("repo autopull") == 1
