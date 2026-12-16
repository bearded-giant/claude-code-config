import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
SID = "0f4022d5-f8a1-42e2-9977-c4836ba554a4"


def sandbox():
    root = Path(os.path.realpath(tempfile.mkdtemp()))
    home, tmp, cwd, bin_dir = (root / d for d in ("home", "tmp", "work", "bin"))
    for d in (home, tmp, cwd, bin_dir):
        d.mkdir()
    env = {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "HOME": str(home),
        "TMPDIR": str(tmp),
        "PWD": str(cwd),
        "LIFT_REMOTE": "lift-test.invalid",
    }
    return root, env


def run(script, args, env, cwd):
    return subprocess.run(
        ["bash", str(SCRIPTS / script), *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def log_text(env):
    return (Path(env["HOME"]) / ".claude/state/lift.log").read_text()


def fake_tmux(root, env):
    out = root / "run-shell.txt"
    shim = root / "bin/tmux"
    shim.write_text(
        "#!/bin/sh\n"
        'case "$1" in\n'
        f"  show-option) echo {SID} ;;\n"
        f"  display-message) echo {root / 'work'} ;;\n"
        f'  run-shell) printf "%s\\n" "$3" > {out} ;;\n'
        "esac\n"
    )
    shim.chmod(0o755)
    env.update(TMUX_PANE="%1", LIFT_SKIP_PREFLIGHT="1")
    return out


def test_from_session_refuses_free_text_before_exit():
    root, env = sandbox()
    out = fake_tmux(root, env)
    env["CLAUDE_SECURESTORAGE_CONFIG_DIR"] = f"{env['HOME']}/.claude-ent"
    r = run("lift-from-session.sh", ["sources phase 2 day check"], env, root / "work")
    assert r.returncode == 1
    assert "is not a flag" in r.stderr and "stays up" in r.stderr
    assert not out.exists()
    assert "refused:" in log_text(env)


def test_from_session_forwards_the_session_slot():
    root, env = sandbox()
    out = fake_tmux(root, env)
    env["CLAUDE_SECURESTORAGE_CONFIG_DIR"] = f"{env['HOME']}/.claude-ent/"
    r = run("lift-from-session.sh", ["-a"], env, root / "work")
    assert r.returncode == 0, r.stderr
    assert re.search(rf"--wait %1 {SID} \S+ -a --acct ent$", out.read_text().strip())
    assert "on ent" in r.stdout
    assert f"{SID} initiated from" in log_text(env)


def test_from_session_explicit_acct_wins():
    root, env = sandbox()
    out = fake_tmux(root, env)
    env["CLAUDE_SECURESTORAGE_CONFIG_DIR"] = f"{env['HOME']}/.claude-ent"
    r = run("lift-from-session.sh", ["--acct", "team"], env, root / "work")
    assert r.returncode == 0, r.stderr
    assert out.read_text().strip().endswith("--acct team")


def test_from_session_refuses_default_slot():
    root, env = sandbox()
    out = fake_tmux(root, env)
    r = run("lift-from-session.sh", [], env, root / "work")
    assert r.returncode == 1
    assert "--acct team|ent" in r.stderr
    assert not out.exists()


def transcript(env):
    slug = re.sub(r"[^A-Za-z0-9]", "-", env["PWD"])
    project = Path(env["HOME"]) / ".claude/projects" / slug
    project.mkdir(parents=True)
    (project / f"{SID}.jsonl").write_text("{}\n")


def slot_record(env, tier):
    state = Path(env["TMPDIR"]) / "claude-statusline"
    state.mkdir()
    (state / f"{SID}.json").write_text(json.dumps({"slotPin": {"tier": tier}}))


def test_lift_reads_the_statusline_slot_and_logs():
    root, env = sandbox()
    transcript(env)
    slot_record(env, "enterprise")
    r = run("lift-to-vps.sh", [SID, "--no-start"], env, root / "work")
    assert "acct:     ent" in r.stdout
    assert r.returncode != 0
    log = log_text(env)
    assert f"lift {SID} --no-start" in log and "acct:     ent" in log


def test_lift_refuses_without_a_slot_record():
    root, env = sandbox()
    transcript(env)
    r = run("lift-to-vps.sh", [SID], env, root / "work")
    assert r.returncode == 1
    assert "rerun with --acct team|ent" in r.stdout
    assert "rerun with --acct team|ent" in log_text(env)


def test_lift_refuses_a_second_positional():
    root, env = sandbox()
    r = run("lift-to-vps.sh", [SID, "some label"], env, root / "work")
    assert r.returncode == 2
    assert "unexpected argument 'some label'" in r.stdout
    assert "unexpected argument" in log_text(env)
