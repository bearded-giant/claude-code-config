from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def load_sync():
    spec = importlib.util.spec_from_file_location(
        "sync_antigravity", REPO / "scripts" / "sync-antigravity.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_real_claude_md_splits_under_24kb():
    mod = load_sync()
    claude_text = (REPO / "CLAUDE.md").read_text(encoding="utf-8")
    repos_csv = (REPO / "config" / "repos.csv").read_text(encoding="utf-8")
    rules = mod.split_claude_md(claude_text, repos_csv)
    assert "00-tidelock-guard.md" in rules
    assert "10-core-guidelines.md" in rules
    assert "20-workspace-and-style.md" in rules
    assert "30-git-and-tools.md" in rules
    assert "40-repo-map.md" in rules
    for fname, content in rules.items():
        assert len(content.encode("utf-8")) < 24000, f"{fname} exceeds 24000 B"
        assert re.match(r"^---\ntrigger: always_on\ndescription: ", content), fname
    assert "@config/repos.csv" not in rules["40-repo-map.md"]
    assert "claude-code-config" in rules["40-repo-map.md"]
    assert "## Agent Tool Use" not in rules["30-git-and-tools.md"]
    assert "## Subagent & Context Hygiene" in rules["30-git-and-tools.md"]


def test_full_sync_is_idempotent_and_preserves_home_keys(tmp_path):
    mod = load_sync()
    gemini_dir = tmp_path / ".gemini"
    cli_dir = gemini_dir / "antigravity-cli"
    cfg_dir = gemini_dir / "config"
    cli_dir.mkdir(parents=True)
    cfg_dir.mkdir(parents=True)

    (cli_dir / "settings.json").write_text(
        json.dumps({"colorScheme": "tokyo night", "trustedWorkspaces": ["/tmp/ws"]}),
        encoding="utf-8",
    )
    (cfg_dir / "mcp_config.json").write_text(
        json.dumps({"mcpServers": {"custom-agy": {"url": "https://example.com/mcp"}}}),
        encoding="utf-8",
    )
    claude_json = tmp_path / ".claude.json"
    claude_json.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "notes": {
                        "type": "stdio",
                        "command": "node",
                        "args": ["notes.js"],
                        "env": {"K": "V"},
                    },
                    "recharge-snowflake-mcp": {
                        "type": "http",
                        "url": "https://forge-mcp.infra.rechargeapps.com/mcp",
                    },
                    "old-sse": {"type": "sse", "url": "https://legacy.example.com/sse"},
                }
            }
        ),
        encoding="utf-8",
    )

    stow_pkg = tmp_path / "antigravity"
    first = mod.sync(REPO, gemini_dir, claude_json, stow_pkg_dir=stow_pkg, quiet=True)
    assert first

    second = mod.sync(
        REPO, gemini_dir, claude_json, stow_pkg_dir=stow_pkg, check=True, quiet=True
    )
    assert second == []

    for rel in ("rules", "skills.json", "skills-from-commands", "agents", "hooks.json"):
        assert (cfg_dir / rel).is_symlink(), f"{rel} should be stowed symlink"
        assert (cfg_dir / rel).resolve() == (stow_pkg / rel).resolve()

    skills_json = json.loads((cfg_dir / "skills.json").read_text(encoding="utf-8"))
    excludes = set(skills_json["entries"][0]["exclude"])
    assert {
        "tidelock",
        "gemini-delegate",
        "greploop",
        "browser-capture",
        ".trash",
        "synced",
    } <= excludes

    cmd_skills_dir = cfg_dir / "skills-from-commands"
    assert (cmd_skills_dir / "ws-init" / "SKILL.md").exists()
    assert not (cmd_skills_dir / "swarm").exists()
    assert not (cmd_skills_dir / "gemini").exists()
    ws_txt = (cmd_skills_dir / "ws-init" / "SKILL.md").read_text(encoding="utf-8")
    assert ws_txt.startswith("---\nname: ws-init\ndescription: ")
    assert "$ARGUMENTS" not in (cmd_skills_dir / "new-feature" / "SKILL.md").read_text(
        encoding="utf-8"
    )

    agents_dir = cfg_dir / "agents"
    assert (agents_dir / "auth0-expert.md").exists()
    assert not (agents_dir / "gemini-neon.md").exists()
    auth0_txt = (agents_dir / "auth0-expert.md").read_text(encoding="utf-8")
    assert "model: pro\n" in auth0_txt
    assert "subagent: true\n" in auth0_txt
    assert "mainAgent: true\n" in auth0_txt
    assert "color:" not in auth0_txt

    hooks_json = json.loads((cfg_dir / "hooks.json").read_text(encoding="utf-8"))
    spec = hooks_json["claude-code-config"]
    assert (
        isinstance(spec["SessionStart"], list) and "command" in spec["SessionStart"][0]
    )
    assert isinstance(spec["PreToolUse"], list) and "matcher" in spec["PreToolUse"][0]
    assert isinstance(spec["PostToolUse"], list) and "matcher" in spec["PostToolUse"][0]
    assert isinstance(spec["Stop"], list) and "command" in spec["Stop"][0]
    assert "session_label" not in json.dumps(hooks_json)
    assert "claude_context" in json.dumps(spec["SessionStart"])
    assert "worktree_gc" in json.dumps(spec["SessionStart"])
    assert "repo_autopull" in json.dumps(spec["SessionStart"])
    assert "worktree_deps" in json.dumps(spec["SessionStart"])
    assert "claude_context" in json.dumps(spec["PreToolUse"])
    assert "artifact_gate" in json.dumps(spec["PreToolUse"])
    assert "tasks_md_gate" in json.dumps(spec["Stop"])
    assert "decision_log" in json.dumps(spec["Stop"])

    mcp_json = json.loads((cfg_dir / "mcp_config.json").read_text(encoding="utf-8"))
    servers = mcp_json["mcpServers"]
    assert "custom-agy" in servers
    assert servers["notes"] == {
        "command": "node",
        "args": ["notes.js"],
        "env": {"K": "V"},
    }
    assert servers["recharge-snowflake-mcp"]["args"] == [
        "-y",
        "mcp-remote",
        "https://forge-mcp.infra.rechargeapps.com/mcp",
    ]
    assert servers["watchtower"]["args"] == [
        "-y",
        "mcp-remote",
        "https://recharge-watchtower.infra.rechargeapps.net/mcp",
    ]
    assert servers["atlassian"] == {"url": "https://mcp.atlassian.com/v2/mcp"}
    assert "snowflake" not in servers  # deduplicated against recharge-snowflake-mcp URL
    assert "old-sse" not in servers

    cli_json = json.loads((cli_dir / "settings.json").read_text(encoding="utf-8"))
    assert cli_json["colorScheme"] == "tokyo night"
    assert cli_json["trustedWorkspaces"] == ["/tmp/ws"]
    assert cli_json["toolPermission"] == "always-proceed"
    assert cli_json["agentMode"] == "accept-edits"
    assert cli_json["enableTerminalSandbox"] is False
    assert cli_json["allowNonWorkspaceAccess"] is True
    assert cli_json["showTips"] is False
    assert cli_json["showFeedbackSurvey"] is False
    assert cli_json["statusLine"] == {
        "type": "command",
        "command": f"node {(REPO / 'hooks' / 'statusline.js').resolve()}",
    }

    # preserves user overrides on statusLine while keeping command synced
    (cli_dir / "settings.json").write_text(
        json.dumps({"statusLine": {"enabled": False, "padding": 1}}),
        encoding="utf-8",
    )
    mod.sync(REPO, gemini_dir, claude_json, stow_pkg_dir=stow_pkg, quiet=True)
    updated_cli = json.loads((cli_dir / "settings.json").read_text(encoding="utf-8"))
    assert updated_cli["statusLine"]["enabled"] is False
    assert updated_cli["statusLine"]["padding"] == 1
    assert (
        updated_cli["statusLine"]["command"]
        == f"node {(REPO / 'hooks' / 'statusline.js').resolve()}"
    )


def test_retired_mcp_is_dropped_from_existing_config(tmp_path):
    mod = load_sync()
    claude_json = tmp_path / ".claude.json"
    claude_json.write_text(
        json.dumps({"mcpServers": {"doit": {"command": "node", "args": ["x.js"]}}}),
        encoding="utf-8",
    )
    existing = {
        "mcpServers": {
            "doit": {"command": "node", "args": ["old.js"]},
            "recharge-mcp": {"serverUrl": "https://example.com/mcp"},
        }
    }
    out = mod.build_mcp_config({}, claude_json, existing)["mcpServers"]
    assert "doit" not in out
    assert "recharge-mcp" in out


def test_find_missed_enabled_user_plugins_picks_user_entry_after_project(tmp_path):
    mod = load_sync()
    bq_v1 = tmp_path / "cache" / "skio" / "bigquery" / "1.0.0"
    bq_v2 = tmp_path / "cache" / "skio" / "bigquery" / "1.1.0"
    (bq_v2 / ".claude-plugin").mkdir(parents=True)
    (bq_v2 / ".claude-plugin" / "plugin.json").write_text(
        json.dumps({"name": "bigquery", "version": "1.1.0"}), encoding="utf-8"
    )
    (bq_v2 / "skills" / "bigquery").mkdir(parents=True)

    lsp = tmp_path / "cache" / "official" / "pyright-lsp" / "1.0.0"
    (lsp / ".claude-plugin").mkdir(parents=True)
    (lsp / ".claude-plugin" / "plugin.json").write_text(
        json.dumps({"name": "pyright-lsp"}), encoding="utf-8"
    )

    installed = tmp_path / "installed_plugins.json"
    installed.write_text(
        json.dumps(
            {
                "plugins": {
                    "bigquery@skio": [
                        {"scope": "project", "installPath": str(bq_v1)},
                        {"scope": "user", "installPath": str(bq_v2)},
                    ],
                    "pyright-lsp@official": [
                        {"scope": "user", "installPath": str(lsp)},
                    ],
                }
            }
        ),
        encoding="utf-8",
    )
    settings = {
        "enabledPlugins": {
            "bigquery@skio": True,
            "pyright-lsp@official": True,
        }
    }
    found = mod._find_missed_enabled_user_plugins(
        settings, installed, tmp_path / "imported"
    )
    assert found == [bq_v2]


def test_command_skills_translate_claude_only_tools():
    mod = load_sync()
    skills = mod.build_command_skills(REPO)
    babysit = skills["babysit"]
    assert "Antigravity host" in babysit
    for agy_tool in ("invoke_subagent", "manage_task", "schedule", "DurationSeconds"):
        assert agy_tool in babysit
    assert babysit.index("Antigravity host") < babysit.index("Poll:")
    assert "Antigravity host" not in skills["ws-init"]
    rules = mod.split_claude_md(
        (REPO / "CLAUDE.md").read_text(encoding="utf-8"),
        (REPO / "config" / "repos.csv").read_text(encoding="utf-8"),
    )
    tools_rule = rules["30-git-and-tools.md"]
    assert 'CronExpression: "*/5 * * * *"' in tools_rule
    assert "`manage_task`" in tools_rule
