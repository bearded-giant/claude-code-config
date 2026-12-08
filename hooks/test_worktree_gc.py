import importlib.util
import os
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

spec = importlib.util.spec_from_file_location(
    "worktree_gc", Path(__file__).with_name("worktree_gc.py")
)
assert spec and spec.loader
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def setup(tmp):
    configs = Path(tmp) / "configs"
    configs.mkdir()
    state = Path(tmp) / "state"
    calls = []
    vars(mod).update(
        CONFIGS=configs,
        STATE=state,
        STAMP=state / "worktree_gc.stamp",
        LOG=state / "worktree_gc.log",
        subprocess=SimpleNamespace(
            Popen=lambda *a, **k: calls.append((a, k)), DEVNULL=-3
        ),
    )
    return calls


def test_first_run_spawns_detached_from_home_without_tmux():
    with tempfile.TemporaryDirectory() as tmp:
        calls = setup(tmp)
        os.environ["TMUX"] = "/tmp/tmux-1/default,1,0"
        try:
            mod.main()
        finally:
            del os.environ["TMUX"]
        assert len(calls) == 1
        kw = calls[0][1]
        assert kw["start_new_session"] is True
        assert kw["cwd"] == str(Path.home())
        assert "TMUX" not in kw["env"]
        assert kw["env"]["WT_CONFIGS"] == str(mod.CONFIGS)
        assert mod.STAMP.exists()


def test_throttled_inside_interval():
    with tempfile.TemporaryDirectory() as tmp:
        calls = setup(tmp)
        mod.STATE.mkdir()
        mod.STAMP.touch()
        mod.main()
        assert not calls


def test_runs_again_after_interval():
    with tempfile.TemporaryDirectory() as tmp:
        calls = setup(tmp)
        mod.STATE.mkdir()
        mod.STAMP.touch()
        old = time.time() - mod.INTERVAL_S - 5
        os.utime(mod.STAMP, (old, old))
        mod.main()
        assert len(calls) == 1


def test_no_worktree_configs_is_a_noop():
    with tempfile.TemporaryDirectory() as tmp:
        calls = setup(tmp)
        vars(mod)["CONFIGS"] = Path(tmp) / "missing"
        mod.main()
        assert not calls
        assert not mod.STATE.exists()


def main():
    test_first_run_spawns_detached_from_home_without_tmux()
    test_throttled_inside_interval()
    test_runs_again_after_interval()
    test_no_worktree_configs_is_a_noop()
    print("ok")


if __name__ == "__main__":
    main()
