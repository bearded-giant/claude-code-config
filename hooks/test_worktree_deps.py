import importlib.util
import io
import json
import subprocess
import tempfile
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace

spec = importlib.util.spec_from_file_location("worktree_deps", Path(__file__).with_name("worktree_deps.py"))
assert spec and spec.loader
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def run(tmp, system="Linux", check_rc=1):
    repo = Path(tmp) / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    calls, spawned = [], []

    def fake_run(args, **kw):
        if args[0] == "git":
            return subprocess.run(args, **kw)
        calls.append(args)
        return SimpleNamespace(returncode=check_rc, stdout="", stderr="")

    vars(mod).update(
        LOG=Path(tmp) / "state/worktree_deps.log",
        platform=SimpleNamespace(system=lambda: system),
        subprocess=SimpleNamespace(run=fake_run, Popen=lambda a, **k: spawned.append((a, k)), DEVNULL=subprocess.DEVNULL),
        sys=SimpleNamespace(stdin=io.StringIO(json.dumps({"cwd": str(repo)}))),
    )
    buf = io.StringIO()
    with redirect_stdout(buf):
        mod.main()
    return repo, calls, spawned, buf.getvalue()


def test_stale_deps_install_in_the_background_and_the_session_is_told():
    with tempfile.TemporaryDirectory() as tmp:
        repo, calls, spawned, out = run(tmp)
        top = str(repo.resolve())
        assert calls[0][:2] == ["bash", "-lc"] and calls[0][-1] == top and "wt_deps_current" in calls[0][2]
        assert spawned and "wt_ensure_deps" in spawned[0][0][2] and spawned[0][1]["cwd"] == top
        ctx = json.loads(out)["hookSpecificOutput"]["additionalContext"]
        assert top in ctx and "done rc=0" in ctx


def test_current_deps_or_missing_functions_stay_quiet():
    for rc in (0, 2):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, spawned, out = run(tmp, check_rc=rc)
            assert not spawned and not out


def test_the_laptop_is_left_alone():
    with tempfile.TemporaryDirectory() as tmp:
        _, calls, spawned, out = run(tmp, system="Darwin")
        assert not calls and not spawned and not out


def test_the_shell_snippets_run_under_bash():
    for snippet in (mod.CHECK, mod.ENSURE):
        r = subprocess.run(["bash", "-n", "-c", snippet], capture_output=True, text=True, check=False)
        assert r.returncode == 0, r.stderr
