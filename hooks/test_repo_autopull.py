import importlib.util
import io
import json
import subprocess
import tempfile
from types import SimpleNamespace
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


def sh_out(cwd, *args):
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout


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


def test_machine_local_edit_does_not_block_and_survives():
    with tempfile.TemporaryDirectory() as tmp:
        local = setup(tmp)
        (local / ".carry-skip").write_text("# machine-local\na\n")
        (local / "a").write_text("this machine's copy")
        r = mod.pull(local)
        assert r["action"] == "pulled", r
        assert (local / "b").exists()
        assert (local / "a").read_text() == "this machine's copy"


def test_machine_local_file_changed_upstream_keeps_this_machines_copy():
    with tempfile.TemporaryDirectory() as tmp:
        local = setup(tmp)
        other = Path(tmp) / "other"
        (other / "a").write_text("upstream edit")
        sh(other, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "a2")
        sh(other, "git", "push", "-q", "origin", "main")
        (local / ".carry-skip").write_text("a\n")
        (local / "a").write_text("this machine's copy")
        r = mod.pull(local)
        assert r["action"] == "pulled", r
        assert (local / "a").read_text() == "this machine's copy"
        assert sh_out(local, "git", "show", "HEAD:a") == "upstream edit"


def test_machine_local_list_does_not_hide_other_edits():
    with tempfile.TemporaryDirectory() as tmp:
        local = setup(tmp)
        (local / ".carry-skip").write_text("b\n")
        (local / "a").write_text("edit")
        assert mod.pull(local)["action"] == "skip"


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


def isolate(tmp):
    tmp = Path(tmp)
    vars(mod).update(
        STATE=tmp / "state",
        STAMP=tmp / "state/s",
        RESULTS=tmp / "state/r.json",
        LOG=tmp / "state/log",
        LOCK=tmp / "state/lock",
        ensure_timer=lambda: None,
    )


def test_worker_keeps_unreported_results_across_runs():
    with tempfile.TemporaryDirectory() as tmp:
        isolate(tmp)
        local = setup(tmp)
        (local / "a").write_text("edit")
        mod.REPOS = [local]
        mod.worker()
        mod.worker()
        rows = json.loads(mod.RESULTS.read_text())["results"]
        assert len(rows) == 2 and all("dirty" in r["detail"] for r in rows)


def test_worker_exits_when_another_run_holds_the_lock():
    import fcntl

    with tempfile.TemporaryDirectory() as tmp:
        isolate(tmp)
        local = setup(tmp)
        mod.REPOS = [local]
        mod.STATE.mkdir()
        with open(mod.LOCK, "w", encoding="utf-8") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            mod.worker()
        assert not (local / "b").exists()
        mod.worker()
        assert (local / "b").exists()


def fresh_module():
    sp = importlib.util.spec_from_file_location("ra_fresh", Path(__file__).with_name("repo_autopull.py"))
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


def test_systemd_timer_written_once():
    with tempfile.TemporaryDirectory() as tmp:
        m = fresh_module()
        calls = []
        vars(m).update(
            SYSTEMD_DIR=Path(tmp) / "units",
            platform=SimpleNamespace(system=lambda: "Linux"),
            shutil=SimpleNamespace(which=lambda n: "/bin/" + n),
            subprocess=SimpleNamespace(run=lambda a, **k: calls.append(a)),
        )
        m.ensure_timer()
        m.ensure_timer()
        timer = (m.SYSTEMD_DIR / "repo-autopull.timer").read_text()
        service = (m.SYSTEMD_DIR / "repo-autopull.service").read_text()
        assert "OnUnitActiveSec=10min" in timer
        assert "repo_autopull.py --run" in service
        assert sum(1 for c in calls if "enable" in c) == 1


def test_launchd_plist_is_valid_and_written_once():
    import plistlib

    with tempfile.TemporaryDirectory() as tmp:
        m = fresh_module()
        calls = []
        vars(m).update(
            LAUNCHD_DIR=Path(tmp) / "agents",
            platform=SimpleNamespace(system=lambda: "Darwin"),
            subprocess=SimpleNamespace(run=lambda a, **k: calls.append(a)),
        )
        m.ensure_timer()
        m.ensure_timer()
        plist = plistlib.loads((m.LAUNCHD_DIR / f"{m.LAUNCHD_ID}.plist").read_bytes())
        assert plist["StartInterval"] == 600
        assert plist["ProgramArguments"][-1] == "--run"
        assert len(calls) == 1 and calls[0][:2] == ["launchctl", "bootstrap"]


def stow_sandbox(tmp):
    m = fresh_module()
    root = Path(tmp)
    pkg = root / "dev/claude-code-config"
    (pkg / "skills").mkdir(parents=True)
    (pkg / "new-top-level.md").write_text("x")
    (root / ".claude").mkdir()
    vars(m).update(HOME=root, CONFIG_REPO=pkg)
    return m, root, pkg


def test_restow_links_new_top_level_entries():
    with tempfile.TemporaryDirectory() as tmp:
        m, root, pkg = stow_sandbox(tmp)
        assert m.restow(pkg) == ""
        link = root / ".claude/new-top-level.md"
        assert link.is_symlink() and link.resolve() == (pkg / "new-top-level.md").resolve()


def test_restow_only_touches_the_config_repo():
    with tempfile.TemporaryDirectory() as tmp:
        m, root, _ = stow_sandbox(tmp)
        assert m.restow(root / "dev/other") == ""
        assert not any((root / ".claude").iterdir())


def test_restow_reports_a_conflict():
    with tempfile.TemporaryDirectory() as tmp:
        m, root, pkg = stow_sandbox(tmp)
        (root / ".claude/new-top-level.md").write_text("real file in the way")
        assert "restow failed" in m.restow(pkg)


def box_sandbox(tmp, system="Darwin"):
    m = fresh_module()
    calls = []
    vars(m).update(
        STATE=Path(tmp) / "state",
        LOG=Path(tmp) / "state/log",
        platform=SimpleNamespace(system=lambda: system),
        subprocess=SimpleNamespace(
            run=subprocess.run, DEVNULL=subprocess.DEVNULL, Popen=lambda a, **k: calls.append(a)
        ),
    )
    return m, calls


def push_event(cwd, command="git push -q origin HEAD:main"):
    return {"tool_input": {"command": command}, "cwd": str(cwd)}


def test_push_in_an_autopull_repo_pulls_on_the_box():
    with tempfile.TemporaryDirectory() as tmp:
        m, calls = box_sandbox(tmp)
        local = setup(tmp)
        m.REPOS = [local]
        assert m.box_pull(push_event(local))
        assert calls and calls[0][0] == "ssh" and calls[0][-1].endswith("repo_autopull.py --run")
        assert "push, pulling on" in m.LOG.read_text()


def test_push_resolves_cd_and_dash_c():
    with tempfile.TemporaryDirectory() as tmp:
        m, calls = box_sandbox(tmp)
        local = setup(tmp)
        m.REPOS = [local]
        assert m.box_pull(push_event(tmp, f"git -C {local} push"))
        assert m.box_pull(push_event(tmp, "cd local && git push"))
        assert len(calls) == 2


def test_push_elsewhere_or_on_the_box_does_nothing():
    with tempfile.TemporaryDirectory() as tmp:
        m, calls = box_sandbox(tmp)
        local = setup(tmp)
        m.REPOS = [Path(tmp) / "not-this-one"]
        assert not m.box_pull(push_event(local))
        assert not m.box_pull(push_event(local, "git status"))
        linux, linux_calls = box_sandbox(tmp, system="Linux")
        linux.REPOS = [local]
        assert not linux.box_pull(push_event(local))
        assert not calls and not linux_calls


def test_pull_of_the_config_repo_restows():
    with tempfile.TemporaryDirectory() as tmp:
        m = fresh_module()
        local = setup(tmp)
        (Path(tmp) / ".claude").mkdir()
        vars(m).update(HOME=Path(tmp), CONFIG_REPO=local)
        r = m.pull(local)
        assert r["action"] == "pulled" and "restow failed" not in r["detail"], r
        assert (Path(tmp) / ".claude/b").is_symlink()
