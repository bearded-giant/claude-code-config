import hashlib
import importlib.util
import json
import os
import subprocess
import tempfile
from pathlib import Path

spec = importlib.util.spec_from_file_location("devbox_sync", Path(__file__).with_name("devbox_sync.py"))
assert spec and spec.loader
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

HTTP = {"type": "http", "url": "https://example.test/mcp"}


def box(tmp, servers, prev=None, projects=None):
    home = Path(tmp)
    (home / ".local/bin").mkdir(parents=True)
    (home / ".claude/state").mkdir(parents=True)
    calls = home / "calls.log"
    shim = home / ".local/bin/claude"
    shim.write_text(f'#!/bin/sh\necho "$PWD|$*" >> {calls}\n')
    shim.chmod(0o755)
    (home / ".claude.json").write_text(json.dumps({"mcpServers": servers, "projects": projects or {}}))
    (home / ".claude/settings.json").write_text(json.dumps({"enabledPlugins": {"old@x": True}, "model": "keep"}))
    if prev:
        (home / ".claude/state/devbox_sync.json").write_text(json.dumps(prev))
    return home, calls


def run_remote(home, want):
    env = {**os.environ, "HOME": str(home)}
    r = subprocess.run(["python3", "-"], input=mod.remote_script(want), env=env, capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stderr
    return r.stdout


def lines(calls):
    return calls.read_text().splitlines() if calls.exists() else []


def test_adds_updates_removes_and_keeps_box_only_entries():
    with tempfile.TemporaryDirectory() as tmp:
        have = {"discord": {"command": "bun"}, "same": HTTP, "changed": {**HTTP, "url": "https://old.test"}, "dropped": HTTP}
        home, calls = box(tmp, have, prev={"user": ["same", "changed", "dropped"], "projects": {}})
        want = {"user": {"same": HTTP, "changed": HTTP, "new": HTTP}, "projects": {}, "plugins": {"neon@neon": True}}
        out = run_remote(home, want)
        got = [c.split("|", 1)[1] for c in lines(calls)]
        assert "mcp add-json -s user new " + json.dumps(HTTP) in got
        assert "mcp remove -s user changed" in got and "mcp add-json -s user changed " + json.dumps(HTTP) in got
        assert "mcp remove -s user dropped" in got
        assert not any(" same" in c or "discord" in c for c in got)
        assert "added new" in out and "updated changed" in out and "removed dropped" in out
        settings = json.loads((home / ".claude/settings.json").read_text())
        assert settings == {"enabledPlugins": {"neon@neon": True}, "model": "keep"}
        state = json.loads((home / ".claude/state/devbox_sync.json").read_text())
        assert state["user"] == ["changed", "new", "same"]


def test_commands_resolve_on_the_box_and_missing_ones_are_reported():
    with tempfile.TemporaryDirectory() as tmp:
        home, calls = box(tmp, {})
        want = {
            "user": {
                "doit": {"command": "/Users/nobody/.nvm/bin/sh", "args": ["x.js"]},
                "splunk": {"command": "definitely-not-a-binary-xyz", "args": ["run"]},
            },
            "projects": {},
            "plugins": {"old@x": True},
        }
        out = run_remote(home, want)
        added = {c.split()[4]: json.loads(c.split(" ", 5)[5]) for c in (x.split("|", 1)[1] for x in lines(calls))}
        assert added["doit"]["command"].endswith("/sh") and not added["doit"]["command"].startswith("/Users/nobody")
        assert "splunk: no definitely-not-a-binary-xyz on the box" in out
        assert "enabledPlugins" not in out


def test_project_servers_go_in_from_that_directory_and_absent_dirs_are_skipped():
    with tempfile.TemporaryDirectory() as tmp:
        home, calls = box(tmp, {})
        repo = home / "dev/repo"
        repo.mkdir(parents=True)
        want = {"user": {}, "projects": {str(repo): {"vercel": HTTP}, "/nope/missing": {"x": HTTP}}, "plugins": {"old@x": True}}
        run_remote(home, want)
        got = lines(calls)
        assert got == [f"{os.path.realpath(repo)}|mcp add-json -s local vercel {json.dumps(HTTP)}"]


def test_unchanged_payload_skips_the_push():
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        (home / ".claude/state").mkdir(parents=True)
        (home / ".claude.json").write_text(json.dumps({"mcpServers": {"a": HTTP}}))
        (home / ".claude/settings.json").write_text(json.dumps({"enabledPlugins": {}}))
        spawned = []
        vars(mod).update(
            HOME=home,
            STATE=home / ".claude/state",
            STAMP=home / ".claude/state/devbox_sync.hash",
            LOG=home / ".claude/state/devbox_sync.log",
            platform=type("P", (), {"system": staticmethod(lambda: "Darwin")}),
            slot_clients=lambda: {},
        )
        mod.subprocess.Popen, real = (lambda *a, **k: spawned.append(a)), mod.subprocess.Popen
        try:
            mod.main()
            assert len(spawned) == 1
            mod.STAMP.write_text(mod.digest(mod.desired()))
            mod.main()
            assert len(spawned) == 1
        finally:
            mod.subprocess.Popen = real


def test_missing_script_path_keeps_the_boxs_own_entry():
    with tempfile.TemporaryDirectory() as tmp:
        mine = {"command": "sh", "args": ["/box/own/doit.js"]}
        home, calls = box(tmp, {"doit": mine})
        want = {"user": {"doit": {"command": "sh", "args": ["/Users/nobody/doit.js"]}}, "projects": {}, "plugins": {"old@x": True}}
        out = run_remote(home, want)
        assert lines(calls) == []
        assert "doit: /Users/nobody/doit.js is not on the box; kept the box's own entry" in out


def test_shell_digest_follows_content_and_skips_junk():
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        shell = home / "dotfiles/shell/scripts"
        shell.mkdir(parents=True)
        (shell / "wt-x.sh").write_text("X_INSTALL_CMD=\"make setup\"\n")
        mod.HOME = home
        first = mod.shell_digest()
        (shell / "old.bak").write_text("ignored")
        (shell / ".DS_Store").write_text("ignored")
        assert mod.shell_digest() == first
        (shell / "wt-x.sh").write_text("X_INSTALL_CMD=\"pnpm i\"\n")
        assert mod.shell_digest() != first
        mod.HOME = home / "nowhere"
        assert mod.shell_digest() == hashlib.sha256().hexdigest()


def test_client_secrets_merge_into_the_matching_slot_without_echoing_them():
    with tempfile.TemporaryDirectory() as tmp:
        home, _ = box(tmp, {})
        slot = home / ".claude-ent"
        slot.mkdir()
        cred = slot / ".credentials.json"
        cred.write_text(json.dumps({"claudeAiOauth": {"x": 1}, "mcpOAuth": {"s|1": {}}, "mcpOAuthClientConfig": {"box-only|9": {"clientSecret": "keep"}}}))
        want = {"user": {}, "projects": {}, "plugins": {"old@x": True}, "clients": {"ent": {"slayer-staff|abc": {"clientSecret": "s3cr3t-value"}}, "team": {"x|1": {"clientSecret": "no-slot"}}}}
        out = run_remote(home, want)
        merged = json.loads(cred.read_text())
        assert merged["mcpOAuthClientConfig"] == {"box-only|9": {"clientSecret": "keep"}, "slayer-staff|abc": {"clientSecret": "s3cr3t-value"}}
        assert merged["claudeAiOauth"] == {"x": 1} and merged["mcpOAuth"] == {"s|1": {}}
        assert oct(cred.stat().st_mode & 0o777) == "0o600"
        assert "ent slot: OAuth client secrets for slayer-staff" in out
        assert "s3cr3t-value" not in out and "team slot" not in out
        assert "enabledPlugins" not in run_remote(home, want) and "client secrets" not in run_remote(home, want)


def test_the_payload_stays_out_of_argv():
    script = mod.remote_script({"clients": {"ent": {"a|1": {"clientSecret": "zzz"}}}})
    assert script.startswith("DATA = ") and "zzz" not in script
