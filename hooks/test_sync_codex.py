from __future__ import annotations

import importlib.util
import json
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "sync_codex", REPO / "scripts/sync-codex.py"
)
assert SPEC and SPEC.loader
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content if isinstance(content, str) else json.dumps(content))


def test_projection_and_resync(tmp_path):
    repo, home, skills = (
        tmp_path / "repo with spaces",
        tmp_path / ".codex",
        tmp_path / ".agents/skills",
    )
    claude = tmp_path / ".claude.json"
    write(
        repo / "CLAUDE.md",
        "rules\n## Agent Tool Use\nopus\n## Repo Map\n@config/repos.csv\n",
    )
    write(repo / "config/repos.csv", "test,project")
    settings = {
        "skillOverrides": {"never": "off", "manual": "user-invocable-only"},
        "statusLine": {"command": "node statusline.js"},
        "spinnerTipsEnabled": False,
        "preferredNotifChannel": "terminal_bell",
        "permissions": {"defaultMode": "bypassPermissions"},
        "enabledPlugins": {"kai@kai-local": True, "sample@test": True},
        "mcpServers": {"duplicate": {"url": "https://test/mcp"}},
    }
    write(repo / "settings.json", settings)
    for name in (
        "never",
        "manual",
        "review",
        "statusline",
        "imagegen",
        "local",
        "existing",
        "ship",
    ):
        write(
            repo / f"commands/{name}.md",
            "---\ndescription: >-\n  Plan\n  work\nargument-hint: [topic]\n---\n$ARGUMENTS",
        )
    write(repo / "skills/ship/SKILL.md", "real skill")
    write(repo / "skills/ship/scripts/ship.sh", "echo ship")
    write(repo / "agents/debugger.md", "---\nmodel: opus\n---\ntrace errors")
    write(repo / "agents/explorer.md", "skip me")
    write(
        repo / "kai-local/plugins/kai/skills/open-mr/SKILL.md",
        "read ${CLAUDE_SKILL_DIR}/rules",
    )
    write(tmp_path / "plugin/skills/test/SKILL.md", "plugin skill")
    write(
        tmp_path / ".claude/plugins/installed_plugins.json",
        {
            "plugins": {
                "sample@test": [
                    {"scope": "project", "installPath": "/other"},
                    {"scope": "user", "installPath": str(tmp_path / "plugin")},
                ]
            }
        },
    )
    write(
        home / "skills/.system/frontend/SKILL.md", "---\nname: existing\n---\nprovided"
    )
    write(skills / "local/SKILL.md", "local")
    write(
        home / "hooks.json",
        {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "mine"}]}]}},
    )
    original = 'model = "mine" # keep\n[tui]\nnotifications = false\n[mcp_servers.mine]\ncommand = "my-server"\n'
    write(home / "config.toml", original)
    write(
        claude,
        {
            "mcpServers": {
                "mine": {"command": "different"},
                "http": {
                    "url": "https://test/mcp",
                    "headers": {"X-Test": "local-only"},
                    "oauth": {"clientId": "test", "callbackPort": 1234},
                },
                "stdio": {"command": "service", "args": ["start"], "env": {"A": "B"}},
                "legacy": {"type": "sse", "url": "https://test/sse"},
            }
        },
    )
    args = repo, home, skills, claude
    assert mod.sync(*args, preview=True)
    assert not (repo / "codex").exists()
    assert (home / "config.toml").read_text() == original
    assert mod.sync(*args)
    assert not mod.sync(*args, preview=True)
    assert not mod.sync(*args)
    assert (home / "AGENTS.md").is_symlink()
    rules = (home / "AGENTS.md").read_text()
    assert "test,project" in rules and "opus" not in rules
    assert "Codex conventions" in rules
    assert (skills / "local/SKILL.md").read_text() == "local"
    for name in ("never", "review", "statusline", "imagegen", "existing"):
        assert not (skills / name).exists()
    manual = (skills / "manual/SKILL.md").read_text()
    assert "Plan work" in manual and "[topic]" in manual and "$ARGUMENTS" not in manual
    assert (
        "allow_implicit_invocation: false"
        in (skills / "manual/agents/openai.yaml").read_text()
    )
    assert "real skill" in (skills / "ship/SKILL.md").read_text()
    assert (skills / "ship/scripts/ship.sh").read_text() == "echo ship"
    assert "plugin skill" in (skills / "test/SKILL.md").read_text()
    assert (
        "kai-local/plugins/kai/skills/open-mr/rules"
        in (skills / "open-mr/SKILL.md").read_text()
    )
    debugger = tomllib.loads((home / "agents/debugger.toml").read_text())
    assert (
        debugger["developer_instructions"] == "trace errors" and "model" not in debugger
    )
    assert not (home / "agents/explorer.toml").exists()
    text = (home / "config.toml").read_text()
    config = tomllib.loads(text)
    assert "bypassPermissions" not in text and 'model = "mine" # keep' in text
    assert config["model_context_window"] == 872000
    assert config["model_auto_compact_token_limit"] == 784800
    assert config["tui"]["notification_method"] == "bel"
    assert config["tui"]["notifications"] is False
    assert config["tui"]["status_line_provider"]["server"] == mod.STATUS_SERVER
    footer = config["mcp_servers"][mod.STATUS_SERVER]
    assert {
        "CLOUDSDK_PYTHON",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "VAULT_ADDR",
        "XDG_CONFIG_HOME",
    } <= set(footer["env_vars"])
    assert "env" not in footer and "VAULT_TOKEN" not in footer["env_vars"]
    assert config["mcp_servers"]["mine"]["command"] == "my-server"
    assert config["mcp_servers"]["http"]["http_headers"]["X-Test"] == "local-only"
    assert "oauth" not in config["mcp_servers"]["http"]
    assert config["mcp_servers"]["stdio"]["env"] == {"A": "B"}
    assert set(config["mcp_servers"]) == {"mine", "http", "stdio", mod.STATUS_SERVER}
    assert (home / "config.toml.sync.bak").read_text() == original
    hooks = json.loads((home / "hooks.json").read_text())["hooks"]
    assert hooks["Stop"][0]["hooks"][0]["command"] == "mine"
    assert "--from-head" in hooks["SessionStart"][0]["hooks"][0]["command"]
    write(
        home / "config.toml",
        text.replace("show_tooltips = false", "show_tooltips = true"),
    )
    write(claude, {})
    write(skills / "manual/mine.txt", "mine")
    (repo / "commands/manual.md").unlink()
    write(repo / "CLAUDE.md", "updated")
    assert mod.sync(*args)
    assert not (skills / "manual").is_symlink()
    assert not (repo / "codex/skills/manual/SKILL.md").exists()
    assert (repo / "codex/skills/manual/mine.txt").read_text() == "mine"
    assert "updated" in (home / "AGENTS.md").read_text()
    updated = tomllib.loads((home / "config.toml").read_text())
    assert updated["tui"]["show_tooltips"] is True
    assert "http" not in updated["mcp_servers"]
    assert not mod.sync(*args)


def test_invalid_local_config_fails_without_writing(tmp_path):
    with pytest.raises(tomllib.TOMLDecodeError):
        mod.merge_toml("[broken", {}, {}, tmp_path, 0)


def test_local_footer_wins(tmp_path):
    original = '[tui]\nstatus_line = ["model"]\n'
    result = mod.merge_toml(original, {"statusLine": True}, {}, tmp_path, 0)
    assert tomllib.loads(result)["tui"] == {"status_line": ["model"]}


def test_local_context_settings_win(tmp_path):
    original = "model_context_window = 128000\nmodel_auto_compact_token_limit = 96000\n"
    result = mod.merge_toml(original, {}, {}, tmp_path, 0)
    assert original in result
    assert mod.merge_toml(result, {}, {}, tmp_path, 0) == result


def test_hooks_survive_python_switch_without_duplicates(tmp_path, monkeypatch):
    repo = tmp_path / "repo with spaces"
    other = tmp_path / "other python" / "python3"
    other.parent.mkdir()
    other.symlink_to(mod.sys.executable)
    custom = {"type": "command", "command": "custom-hook"}
    data = {"hooks": {"Stop": [{"hooks": [custom]}]}}
    first = mod.merge_hooks(data, repo)
    monkeypatch.setattr(mod.sys, "executable", str(other))
    second = mod.merge_hooks({}, repo)
    assert first == mod.merge_hooks(json.loads(first), repo)
    duplicate = json.loads(first)
    for event, groups in json.loads(second)["hooks"].items():
        duplicate["hooks"][event].extend(groups)
    assert first == mod.merge_hooks(duplicate, repo)


def test_hooks_replace_missing_python(tmp_path, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(mod.sys, "executable", str(tmp_path / "missing/python3.11"))
        stale = mod.merge_hooks({}, tmp_path)
    assert mod.merge_hooks(json.loads(stale), tmp_path) == mod.merge_hooks({}, tmp_path)


def test_babysit_spawns_a_codex_subagent():
    out = dict(mod.components([("", REPO)], {}, set(), set()))
    babysit = out[Path("skills/babysit/SKILL.md")]
    assert "spawn_agent" in babysit
    assert "subagent_type" not in babysit
    assert "codex_babysit_loop.py --stop" in babysit
    assert "use that line and skip the poll" in babysit
    assert "Use an available scheduler" not in babysit
    guide = mod.guidance("rules\n", "a,b")
    assert "codex_babysit_loop.py" in guide and "Never claim a loop" not in guide
