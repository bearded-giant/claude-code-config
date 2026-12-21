#!/usr/bin/env python3
from __future__ import annotations

import argparse
import fcntl
import hashlib
import importlib.util
import json
import os
import re
import shlex
import shutil
import sys
import tempfile
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "sync_antigravity", Path(__file__).with_name("sync-antigravity.py")
)
assert SPEC and SPEC.loader
agy = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(agy)

COMMAND_NAMES = """
    agents app apps approve archive btw cd clear compact config copy cwd daemon
    daybreak debug-config delete diff exit experimental export fast feedback fork
    goal help hooks ide import init keymap login logout mcp memories mention model
    new permissions pet pets plan plugins presets ps pwd quit raw recap rename
    resume review setup-default-sandbox side skills status statusline stop subagents
    theme title tui usage vim voice warnings worktree
    create-statusline imagegen openai-docs review-agent skill-creator skill-installer
"""
BUILTINS = set(COMMAND_NAMES.split())
STATUS_SERVER = "claude-code-statusline"
MARK = "sync-codex.py"
GUIDE = """## Codex conventions

- This is the Codex projection of the personal Claude rules. Respect Codex permissions, instruction priority, repository AGENTS.md and native commands. Claude grants and model names do not change your configuration.
- Read/Grep/Glob use shell tools. Write/Edit/MultiEdit use apply_patch. AskUserQuestion uses the available user-input tool or a direct question. Record decisions yourself when automatic logging is unavailable.
- Invoke portable /name workflows as $name, including $wrap, $ship-it and $babysit. A plugin prefix such as kai:open-mr means $open-mr. Use the matching available MCP tool by server and operation.
- Agent/Task means Codex subagents when available. Inherit the selected model. Use explorer for wide searches, debugger for traces and direct tools for named files and small changes.
- Use the session's tasks and injected Claude memory. Resume with codex resume <session-id>.
- Codex has no scheduler. `/loop 5m /babysit <x>`, or the `loop` skill with `5m /babysit <x>`, means: run `$babysit <x>` now, then start `python3 ~/.claude/scripts/codex_babysit_loop.py <x>` with escalated permissions (it needs network). It polls every 5 minutes and queues `$babysit` into this thread when the MR changes; `--stop <x>` ends it.
- In a tidelock worker contract, .claude/worktrees/ or tidelock/ branch, follow the worker contract. Skip personal task, shipping and .giantmem writes. Only commit, push or open reviews if explicitly requested.
"""


def read_json(path):
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TypeError(f"Expected an object in {path}")
    return data


def guidance(claude, repos):
    sections = re.split(r"(?m)(?=^## )", claude)
    body = "".join(
        section
        for section in sections
        if section.split("\n", 1)[0].removeprefix("## ") not in agy.SKIP_CLAUDE_SECTIONS
    )
    return (
        GUIDE
        + "\n"
        + body.replace("@config/repos.csv", "```csv\n" + repos.strip() + "\n```")
    )


def plugin_roots(repo, settings, installed):
    for key, enabled in sorted(settings.get("enabledPlugins", {}).items()):
        if not enabled:
            continue
        root = repo / "kai-local/plugins/kai" if key == "kai@kai-local" else None
        if not root or not root.is_dir():
            entries = installed.get("plugins", {}).get(key, [])
            root = next(
                (
                    Path(entry["installPath"])
                    for entry in reversed(entries)
                    if entry.get("scope") == "user" and entry.get("installPath")
                ),
                None,
            )
        if root and root.is_absolute() and root.is_dir():
            yield key.split("@")[0], root


def foreign_names(home, skills_dir, package, config):
    names = set(BUILTINS)
    roots = [
        skills_dir,
        home / "skills",
        home / "skills/.system",
        Path("/etc/codex/skills"),
    ]
    for key, plugin in config.get("plugins", {}).items():
        if plugin.get("enabled"):
            name, _, market = key.partition("@")
            roots.extend((home / "plugins/cache" / market / name).glob("*/skills"))
    for root in roots:
        for path in root.glob("*/SKILL.md"):
            if owned(path.parent, package / "skills"):
                continue
            meta, _ = agy.parse_frontmatter(path.read_text(encoding="utf-8"))
            names.update((path.parent.name, meta.get("name")))
    return names


def quote(value):
    return json.dumps(value, ensure_ascii=False)


def components(roots, settings, names, agents):
    overrides = settings.get("skillOverrides", {})
    for plugin, root in roots:
        sources = [
            *sorted((root / "skills").glob("*/SKILL.md")),
            *sorted((root / "commands").glob("*.md")),
            *sorted((root / "agents").glob("*.md")),
        ]
        for source in sources:
            kind = source.relative_to(root).parts[0]
            stem = source.parent.name if kind == "skills" else source.stem
            meta, body = agy.parse_frontmatter(source.read_text(encoding="utf-8"))
            name = meta.get("name") or stem
            mode = overrides.get(f"{plugin}:{name}" if plugin else name)
            if not re.fullmatch(r"[a-zA-Z0-9][\w-]{0,63}", name) or mode == "off":
                continue
            body = body.replace("${CLAUDE_PLUGIN_ROOT}", str(root)).replace(
                "${CLAUDE_SKILL_DIR}", str(source.parent)
            )
            desc = meta.get("description") or f"Run the {name} workflow."
            if kind == "agents":
                if name in agents or name in agy.SKIP_AGENTS:
                    continue
                agents.add(name)
                yield (
                    Path("agents", name + ".toml"),
                    (
                        f"name = {quote(name)}\ndescription = {quote(desc)}\n"
                        f"developer_instructions = {quote(body.strip())}\n"
                    ),
                )
                continue
            if name in names or name in agy.SKIP_SKILLS | agy.SKIP_COMMANDS | {"lift"}:
                continue
            names.add(name)
            folder = Path("skills", name)
            explicit = (
                mode == "user-invocable-only"
                or meta.get("disable-model-invocation") == "true"
            )
            hint = meta.get("argument-hint", "")
            prefix = f"Arguments after ${name} — `{hint}`\n\n" if hint else ""
            body = body.replace("$ARGUMENTS", f"<arguments after ${name}>")
            body = re.sub(
                r"!\x60([^\x60\n]+)\x60",
                r"run `\1` once with the supplied arguments",
                body,
            )
            body = re.sub(r"\bAskUserQuestion\b", "the Codex user-input tool", body)
            body = body.replace("`model: sonnet`", "inherit the current model")
            body = body.replace(
                "Agent tool, `subagent_type: general-purpose`",
                '`spawn_agent` with `agent_type: "default"`',
            )
            if name == "babysit":
                loop = "python3 ~/.claude/scripts/codex_babysit_loop.py"
                body = re.sub(
                    r" The poll already ran:.*",
                    " A message that already carries a `Poll:` line was queued by "
                    f"`{loop}`: use that line and skip the poll.",
                    body,
                )
                body = body.partition("**Stop the loop**")[0] + (
                    f"**Stop the loop**: `{loop} --stop <arguments after $babysit>`, never "
                    "another target's loop.\n\n**Start the loop** when asked to loop "
                    f"(`/loop 5m /babysit`): `{loop} <arguments after $babysit>` with "
                    "escalated permissions; it queues `$babysit` here each time the poll changes."
                )
            yield (
                folder / "SKILL.md",
                (
                    f"---\nname: {name}\ndescription: {quote(' '.join(desc.split())[:1024])}\n---\n"
                    f"\n{prefix}{body.strip()}\n"
                ),
            )
            if explicit:
                yield (
                    folder / "agents/openai.yaml",
                    "policy:\n  allow_implicit_invocation: false\n",
                )
            if kind == "skills":
                for item in source.parent.iterdir():
                    if (
                        item != source
                        and not item.name.startswith(".")
                        and item.exists()
                    ):
                        if item.name == "agents" and item.is_dir():
                            for child in item.iterdir():
                                if not explicit or child.name != "openai.yaml":
                                    yield folder / item.name / child.name, child
                        else:
                            yield folder / item.name, item


def servers(roots, settings, claude):
    seen = set()
    sources = [claude.get("mcpServers", {})]
    for _, root in roots[1:]:
        manifest = read_json(root / ".claude-plugin/plugin.json")
        local = read_json(root / ".mcp.json")
        for collection in (manifest.get("mcpServers"), local.get("mcpServers", local)):
            if isinstance(collection, dict):
                sources.append(collection)
    sources.append(settings.get("mcpServers", {}))
    out = {}
    for source in sources:
        for name, spec in source.items():
            if name in out or name in agy.RETIRED_MCPS or not isinstance(spec, dict):
                continue
            if not re.fullmatch(r"[\w-]+", name) or spec.get("type") == "sse":
                continue
            url = spec.get("url") or spec.get("serverUrl")
            if url:
                if url in seen or url.rstrip("/").endswith("/sse"):
                    continue
                seen.add(url)
                entry = {"url": url}
                if spec.get("headers"):
                    entry["http_headers"] = spec["headers"]
                # claude's pinned oauth client never lists codex's 127.0.0.1/callback/<id> redirect, so codex self-registers
            elif spec.get("command"):
                entry = {
                    key: spec[key]
                    for key in ("command", "args", "env")
                    if spec.get(key)
                }
            else:
                continue
            out[name] = entry
    return out


def toml_value(value):
    if isinstance(value, dict):
        return (
            "{ "
            + ", ".join(
                f"{quote(key)} = {toml_value(item)}" for key, item in value.items()
            )
            + " }"
        )
    return quote(value)


def tagged(line):
    digest = hashlib.sha256(line.encode()).hexdigest()[:16]
    return f"{line} # {MARK} {digest}\n"


def local_toml(text):
    tomllib.loads(text)
    return "".join(
        line
        for line in text.splitlines(keepends=True)
        if line != tagged(line.partition(f" # {MARK} ")[0])
    )


def merge_toml(text, settings, mcps, repo, size):
    text = local_toml(text)
    local = tomllib.loads(text)
    tui = {}
    if settings.get("preferredNotifChannel") == "terminal_bell":
        tui.update(notifications=True, notification_method="bel")
    if "spinnerTipsEnabled" in settings:
        tui["show_tooltips"] = settings["spinnerTipsEnabled"]
    if settings.get("statusLine"):
        mcps[STATUS_SERVER] = {
            "command": shutil.which("node") or "node",
            "args": [str(repo / "hooks/codex_statusline.js")],
            "env_vars": [
                "TMUX",
                "TMUX_PANE",
                "COLUMNS",
                "XDG_CONFIG_HOME",
                "CLOUDSDK_CONFIG",
                "CLOUDSDK_PYTHON",
                "CLOUDSDK_ACTIVE_CONFIG_NAME",
                "GOOGLE_APPLICATION_CREDENTIALS",
                "GH_CONFIG_DIR",
                "GLAB_CONFIG_DIR",
                "VAULT_ADDR",
                "VAULT_NAMESPACE",
                "VAULT_CACERT",
                "VAULT_CAPATH",
            ],
        }
        tui["status_line"] = [
            "model-with-reasoning",
            "current-dir",
            "git-branch",
            "context-remaining",
            "five-hour-limit",
            "weekly-limit",
        ]
        if "status_line" not in local.get("tui", {}):
            tui["status_line_provider"] = {
                "server": STATUS_SERVER,
                "tool": "statusline",
            }
    defaults = {
        "model_context_window": 872000,
        "model_auto_compact_token_limit": 784800,
        "project_doc_max_bytes": max(65536, size + 32768),
    }
    text = (
        "".join(
            tagged(f"{key} = {value}")
            for key, value in defaults.items()
            if key not in local
        )
        + text
    )
    for section, entries in (("tui", tui), ("mcp_servers", mcps)):
        existing = local.get(section, {})
        urls = (
            {server.get("url") for server in existing.values()}
            if section == "mcp_servers"
            else set()
        )
        block = "".join(
            tagged(f"{key} = {toml_value(value)}")
            for key, value in sorted(entries.items())
            if key not in existing
            and not (
                section == "mcp_servers" and value.get("url") and value["url"] in urls
            )
        )
        if not block:
            continue
        header = re.search(rf"(?m)^\[\s*{section}\s*\][^\n]*(?:\n|$)", text)
        if header:
            text = (
                text[: header.end()].removesuffix("\n")
                + "\n"
                + block
                + text[header.end() :]
            )
        else:
            text = text.rstrip() + f"\n\n[{section}]\n" + block
    parsed = tomllib.loads(text)
    for key, value in local.items():
        if isinstance(value, dict):
            if any(parsed[key].get(field) != item for field, item in value.items()):
                raise ValueError(f"Refusing to change local Codex values in {key}")
        elif parsed.get(key) != value:
            raise ValueError(f"Refusing to change local Codex value {key}")
    return text


def hook_python(handler, targets):
    if handler.get("type") != "command":
        return None
    try:
        args = shlex.split(handler.get("command") or "")
    except ValueError:
        return None
    if args[1:] not in targets:
        return None
    path = Path(args[0])
    if args[0] == sys.executable or (
        path.is_absolute() and re.fullmatch(r"python[0-9.]*", path.name)
    ):
        return args[0]
    return None


def merge_hooks(data, repo):
    hooks = data.setdefault("hooks", {})
    adapter_args = [str(repo / "hooks/codex_adapter.py")]
    refresh_args = [str(repo / "scripts/sync-codex.py"), "--from-head", "--quiet"]
    python = None
    for event, groups in hooks.items():
        for group in groups:
            keep = []
            for handler in group["hooks"]:
                interpreter = hook_python(handler, (adapter_args, refresh_args))
                if not interpreter:
                    keep.append(handler)
                elif not python and os.access(interpreter, os.X_OK):
                    # changing the command invalidates codex hook trust
                    python = interpreter
            group["hooks"] = keep
        hooks[event] = [group for group in groups if group["hooks"]]
    adapter = shlex.join([python or sys.executable, *adapter_args])
    refresh = shlex.join([python or sys.executable, *refresh_args])
    for event in (
        "SessionStart",
        "UserPromptSubmit",
        "PreToolUse",
        "PostToolUse",
        "Stop",
        "PermissionRequest",
        "SubagentStart",
        "SubagentStop",
        "Interrupt",
        "SessionEnd",
    ):
        handler = {
            "type": "command",
            "command": adapter,
            "timeout": 3 if event == "SessionEnd" else 30,
        }
        if event == "SessionStart":
            handler["additionalContextLimit"] = 16000
            hooks.setdefault(event, []).append(
                {
                    "matcher": "startup|resume|clear|fork",
                    "hooks": [{"type": "command", "command": refresh, "timeout": 15}],
                }
            )
        hooks.setdefault(event, []).append({"hooks": [handler]})
    return json.dumps(data, indent=2) + "\n"


def owned(path, root):
    return path.is_symlink() and path.readlink() == root / path.name


def atomic_write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        handle.write(content.encode())
    os.replace(handle.name, path)


def sync(repo, home, skills_dir, claude_json, *, from_head=False, preview=False):
    package = repo / "codex"

    def source(name):
        return agy.read_repo_text(repo, name, from_head)

    settings = json.loads(source("settings.json"))
    config_path = home / "config.toml"
    hooks_path = home / "hooks.json"
    config_text = config_path.read_text() if config_path.exists() else ""
    config = tomllib.loads(config_text)
    installed = read_json(claude_json.parent / ".claude/plugins/installed_plugins.json")
    roots = [("", repo), *plugin_roots(repo, settings, installed)]
    rules = guidance(source("CLAUDE.md"), source("config/repos.csv"))
    files = {Path("AGENTS.md"): rules}
    names = foreign_names(home, skills_dir, package, config)
    agents = {"default", "explorer", "worker", *config.get("agents", {})}
    for path in (home / "agents").glob("*.toml"):
        if not owned(path, package / "agents"):
            agents.add(tomllib.loads(path.read_text()).get("name", path.stem))
    files.update(components(roots, settings, names, agents))
    for relative in files:
        if not (package / relative).parent.resolve().is_relative_to(package):
            raise ValueError(
                f"Unexpected link in generated directory {relative.parent}"
            )
    manifest = package / ".generated.json"
    old_files = read_json(manifest).get("paths", [])
    inventory = json.dumps({"paths": sorted(map(str, files))}, indent=2) + "\n"
    runtime = {
        config_path: merge_toml(
            config_text,
            settings,
            servers(roots, settings, read_json(claude_json)),
            repo,
            len(rules.encode()),
        ),
        hooks_path: merge_hooks(read_json(hooks_path), repo),
    }
    changes = []
    for path in runtime:
        if path.is_symlink():
            raise ValueError(f"Refusing to replace symlink {path}")
    for path, content in runtime.items():
        if path.exists() and path.read_text() == content:
            continue
        changes.append(f"merge {path}")
        if not preview:
            if path.exists():
                atomic_write(path.with_name(path.name + ".sync.bak"), path.read_text())
            atomic_write(path, content)

    links = {home / "AGENTS.md": package / "AGENTS.md"}
    for relative, content in files.items():
        path = package / relative
        if relative.parts[0] == "skills":
            links[skills_dir / relative.parts[1]] = (
                package / "skills" / relative.parts[1]
            )
        elif relative.parts[0] == "agents":
            links[home / relative] = path
        if isinstance(content, Path):
            if path.is_symlink() and path.readlink() == content:
                continue
            changes.append(f"link {path}")
            if not preview:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.unlink(missing_ok=True)
                path.symlink_to(content)
        elif path.is_symlink() or not path.is_file() or path.read_text() != content:
            changes.append(f"write {path}")
            if not preview:
                atomic_write(path, content)
    for path, target in links.items():
        if not path.is_symlink() and not path.exists():
            changes.append(f"link {path}")
            if not preview:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.symlink_to(target)
    for folder, root in (
        (skills_dir, package / "skills"),
        (home / "agents", package / "agents"),
    ):
        for path in folder.glob("*"):
            if path not in links and owned(path, root):
                changes.append(f"unlink {path}")
                if not preview:
                    path.unlink()
    for relative in map(Path, old_files):
        path = package / relative
        if relative in files or not path.parent.resolve().is_relative_to(package):
            continue
        if path.is_symlink() or path.is_file():
            changes.append(f"prune {path}")
            if not preview:
                path.unlink()
    if not manifest.exists() or manifest.read_text() != inventory:
        changes.append(f"write {manifest}")
        if not preview:
            atomic_write(manifest, inventory)
    return changes


def main():
    parser = argparse.ArgumentParser(
        description="Project the portable Claude configuration into Codex."
    )
    parser.add_argument("--repo-dir", type=Path, default=REPO)
    parser.add_argument(
        "--codex-dir",
        type=Path,
        default=os.environ.get("CODEX_HOME", Path.home() / ".codex"),
    )
    parser.add_argument("--skills-dir", type=Path)
    parser.add_argument(
        "--claude-json", type=Path, default=Path.home() / ".claude.json"
    )
    parser.add_argument("--from-head", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()
    home = args.codex_dir.expanduser().resolve()
    skills_dir = args.skills_dir or (
        Path.home() / ".agents/skills"
        if home == Path.home() / ".codex"
        else home / "skills"
    )
    repo = args.repo_dir.resolve()
    lock = os.open(repo, os.O_RDONLY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        changes = sync(
            repo,
            home,
            skills_dir,
            args.claude_json,
            from_head=args.from_head,
            preview=args.dry_run or args.check,
        )
    finally:
        os.close(lock)
    if not args.quiet:
        for change in changes:
            print(change)
    return int(args.check and bool(changes))


if __name__ == "__main__":
    sys.exit(main())
