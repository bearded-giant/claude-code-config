from __future__ import annotations

import importlib.util
import json
import shutil
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "sync_opencode", REPO / "scripts/sync-opencode.py"
)
assert SPEC and SPEC.loader
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)

pytestmark = pytest.mark.skipif(not shutil.which("stow"), reason="needs GNU stow")


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content if isinstance(content, str) else json.dumps(content))


def test_projection_and_resync(tmp_path):
    tmp_path = tmp_path.resolve()
    repo, target = tmp_path / "repo with spaces", tmp_path / "config/opencode"
    claude = tmp_path / ".claude.json"
    write(
        repo / "CLAUDE.md",
        "rules\n## Agent Tool Use\nbridge-only\n## Repo Map\n@config/repos.csv\n",
    )
    write(repo / "config/repos.csv", "test,project")
    write(
        repo / "settings.json",
        {
            "skillOverrides": {"never": "off", "manual": "user-invocable-only"},
            "mcpServers": {
                "local": {"command": "tool", "args": ["serve"], "env": {"A": "1"}}
            },
        },
    )
    write(
        claude,
        {"mcpServers": {"remote": {"url": "https://test/mcp", "headers": {"X": "y"}}}},
    )
    write(repo / "hooks/opencode_plugin.js", "export default {}")
    for name in ("never", "manual", "audit", "statusline", "existing", "init"):
        write(
            repo / f"commands/{name}.md",
            "---\ndescription: >-\n  Plan\n  work\nargument-hint: [topic]\n---\n"
            "$ARGUMENTS then !`git status`",
        )
    write(
        repo / "skills/ship/SKILL.md", "---\nname: ship\ndescription: Ship\n---\nreal"
    )
    write(repo / "skills/ship/scripts/run.py", "print(1)")
    write(repo / "skills/tidelock/SKILL.md", "---\nname: tidelock\n---\nclaude only")
    write(repo / "skills/synced/pack/docx/SKILL.md", "---\nname: docx\n---\nharness")
    write(
        repo / "agents/debugger.md",
        "---\nname: debugger\ndescription: Trace\nmodel: opus\n---\ntrace it",
    )
    write(repo / "agents/gemini-neon.md", "---\nname: gemini-neon\n---\nbridge")
    write(target / "commands/existing.md", "mine")

    assert mod.sync(repo, target, claude)
    rules = target / "AGENTS.md"
    assert rules.is_symlink()
    text = rules.read_text()
    assert text.startswith("## OpenCode conventions")
    assert "test,project" in text and "bridge-only" not in text

    config = json.loads((target / "opencode.jsonc").read_text())
    assert config["mcp"]["servers"] == {
        "local": {
            "type": "local",
            "command": ["tool", "serve"],
            "environment": {"A": "1"},
        },
        "remote": {"type": "remote", "url": "https://test/mcp", "headers": {"X": "y"}},
    }
    denied = {rule["resource"] for rule in config["permissions"]}
    assert {"never", "docx", "tidelock", "manual"} <= denied
    assert not {"audit", "ship"} & denied

    audit = (target / "commands/audit.md").read_text()
    assert 'description: "Plan work Args: [topic]"' in audit
    assert "/audit $ARGUMENTS\n\n$ARGUMENTS then !`git status`" in audit
    skill = (target / "skills/audit/SKILL.md").read_text()
    assert "run `git status` once" in skill and "$ARGUMENTS" not in skill
    assert (target / "commands/manual.md").is_symlink()
    assert not (target / "skills/manual").exists()
    assert not (target / "commands/never.md").exists()
    assert not (target / "commands/statusline.md").exists()
    assert not (target / "commands/init.md").exists()
    existing = target / "commands/existing.md"
    assert existing.read_text() == "mine" and not existing.is_symlink()

    assert "real" in (target / "skills/ship/SKILL.md").read_text()
    assert (target / "skills/ship/scripts/run.py").read_text() == "print(1)"
    assert "Load the `ship` skill" in (target / "commands/ship.md").read_text()
    assert not (target / "skills/tidelock").exists()

    agent = (target / "agents/debugger.md").read_text()
    assert 'mode: "subagent"' in agent
    assert 'model: "anthropic/claude-opus-5-6"' in agent and "trace it" in agent
    assert not (target / "agents/gemini-neon.md").exists()
    assert (target / "plugins/claude-hooks.js").resolve() == (
        repo / "hooks/opencode_plugin.js"
    )
    assert not (target / ".generated.json").exists()

    assert mod.sync(repo, target, claude) == []
    (repo / "commands/audit.md").unlink()
    assert mod.sync(repo, target, claude, preview=True)
    assert (target / "commands/audit.md").exists()
    assert mod.sync(repo, target, claude)
    assert not (target / "commands/audit.md").exists()
    assert not (target / "skills/audit").exists()
    assert mod.sync(repo, target, claude) == []
