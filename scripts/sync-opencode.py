#!/usr/bin/env python3
from __future__ import annotations

import argparse
import fcntl
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "sync_codex", Path(__file__).with_name("sync-codex.py")
)
assert SPEC and SPEC.loader
codex = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(codex)
agy = codex.agy

MODELS = {
    "opus": "anthropic/claude-opus-5-6",
    "sonnet": "anthropic/claude-sonnet-5-6",
    "haiku": "anthropic/claude-haiku-5-5",
}
COMMAND_NAMES = """
    agents automation clear commands compact connect continue details editor exit
    export goal help init mcp models new quit redo resume review sessions share
    skills status summarize theme themes thinking undo unshare
"""
BUILTINS = set(COMMAND_NAMES.split())
SKIPPED = {
    "skills": agy.SKIP_SKILLS,
    "commands": agy.SKIP_SKILLS | agy.SKIP_COMMANDS | {"lift"},
    "agents": agy.SKIP_AGENTS,
}
MANIFEST = ".generated.json"
IGNORE = "^/\\.stow-local-ignore$\n^/\\.generated\\.json$\n"
GUIDE = """## OpenCode conventions

- This is the OpenCode projection of the personal Claude rules. Respect OpenCode permissions, instruction priority, repository AGENTS.md and native commands. Claude grants and model names do not change your configuration.
- Tool names: Read, Grep and Glob are `read`, `grep` and `glob`. Write is `write`. Edit and MultiEdit are `edit`. Bash is `shell`. AskUserQuestion is `question`. Agent and Task are `subagent`. Skill is `skill`. WebFetch and WebSearch are `webfetch` and `websearch`. An MCP tool written `mcp__<server>__<tool>` is `tools.<server>.<tool>` inside `execute`; find its exact path with `search`, which also stands in for ToolSearch.
- Subagents: Explore is `explore` and general-purpose is `general`. The personal agents keep their names. The Gemini bridge agents are absent: run that work as a `subagent` call and say so.
- Slash workflows keep their names: `/wrap`, `/ship-it`, `/babysit`, `/grill`. A skill named in these rules loads through the `skill` tool. A plugin prefix such as kai:open-mr means the skill `open-mr`.
- There is no scheduler. `/loop 5m /babysit <x>`, CronCreate and ScheduleWakeup mean: run `/babysit <x>` once now, and report that no loop is running.
- Claude hooks run through the `claude-hooks` plugin. Session context, the tasks block and recall arrive as `<context key="claude-...">` instruction blocks. A tool call a guard blocks fails with the guard's reason. A stop check that blocks arrives as a follow-up message. Treat each as the Claude hook it stands for.
- Use the session's tasks file and injected Claude memory. Resume with `opencode --session <session-id>`.
- In a tidelock worker contract, .claude/worktrees/ or tidelock/ branch, follow the worker contract. Skip personal task, shipping and .giantmem writes. Only commit, push or open reviews if explicitly requested.
"""


def guidance(claude, repos):
    return GUIDE + codex.guidance(claude, repos).removeprefix(codex.GUIDE)


def front(**fields):
    lines = [f"{key}: {json.dumps(value)}" for key, value in fields.items() if value]
    return "---\n" + "\n".join(lines) + "\n---\n\n"


def as_skill(name, body):
    body = body.replace("$ARGUMENTS", f"<arguments given with {name}>")
    return re.sub(r"!\x60([^\x60\n]+)\x60", r"run `\1` once", body)


def components(roots, overrides, taken):
    names = {kind: set(found) for kind, found in taken.items()}
    names["commands"] |= BUILTINS
    for plugin, root in roots:
        for kind in ("commands", "skills", "agents"):
            pattern = "*/SKILL.md" if kind == "skills" else "*.md"
            for source in sorted((root / kind).glob(pattern)):
                stem = source.parent.name if kind == "skills" else source.stem
                meta, body = agy.parse_frontmatter(source.read_text(encoding="utf-8"))
                name = meta.get("name") or stem
                mode = overrides.get(f"{plugin}:{name}" if plugin else name)
                if not re.fullmatch(r"[a-zA-Z0-9][\w-]{0,63}", name) or mode == "off":
                    continue
                if name in names[kind] or name in SKIPPED[kind]:
                    continue
                names[kind].add(name)
                body = (
                    body.replace("${CLAUDE_PLUGIN_ROOT}", str(root))
                    .replace("${CLAUDE_SKILL_DIR}", str(source.parent))
                    .strip()
                )
                desc = " ".join(
                    (meta.get("description") or f"Run the {name} workflow.").split()
                )[:1024]
                if kind == "agents":
                    model = MODELS.get((meta.get("model") or "").strip().lower())
                    yield (
                        Path("agents", name + ".md"),
                        front(description=desc, mode="subagent", model=model)
                        + body
                        + "\n",
                    )
                    continue
                explicit = (
                    mode == "user-invocable-only"
                    or meta.get("disable-model-invocation") == "true"
                )
                hint = meta.get("argument-hint", "")
                slash = f"/{name} $ARGUMENTS\n\n"
                if kind == "commands":
                    yield (
                        Path("commands", name + ".md"),
                        front(description=f"{desc} Args: {hint}" if hint else desc)
                        + slash
                        + body
                        + "\n",
                    )
                    if explicit or name in names["skills"]:
                        continue
                    names["skills"].add(name)
                    yield (
                        Path("skills", name, "SKILL.md"),
                        front(name=name, description=desc)
                        + as_skill(name, body)
                        + "\n",
                    )
                    continue
                yield (
                    Path("skills", name, "SKILL.md"),
                    front(
                        name=name,
                        description=desc,
                        **{"disable-model-invocation": explicit},
                    )
                    + body
                    + "\n",
                )
                for item in sorted(source.parent.iterdir()):
                    if item != source and not item.name.startswith("."):
                        yield Path("skills", name, item.name), item
                if name in names["commands"]:
                    continue
                names["commands"].add(name)
                load = (
                    f"Skill directory: `{source.parent}`\n\n{body}"
                    if explicit
                    else f"Load the `{name}` skill with the skill tool and follow it."
                )
                yield (
                    Path("commands", name + ".md"),
                    front(description=f"{desc} Args: {hint}" if hint else desc)
                    + slash
                    + load
                    + "\n",
                )


def servers(entries):
    out = {}
    for name, entry in sorted(entries.items()):
        if "url" in entry:
            out[name] = {"type": "remote", "url": entry["url"]}
            if entry.get("http_headers"):
                out[name]["headers"] = entry["http_headers"]
        else:
            out[name] = {
                "type": "local",
                "command": [entry["command"], *entry.get("args", [])],
            }
            if entry.get("env"):
                out[name]["environment"] = entry["env"]
    return out


def leaves(root):
    for folder, dirs, files in os.walk(root):
        links = [name for name in dirs if os.path.islink(os.path.join(folder, name))]
        for name in (*files, *links):
            yield Path(folder, name)


def owned(path, package):
    if path.is_symlink():
        link = os.path.normpath(
            os.path.join(os.path.realpath(path.parent), os.readlink(path))
        )
        return link.startswith(os.path.realpath(package) + os.sep)
    if path.is_dir():
        found = list(leaves(path))
        return bool(found) and all(owned(leaf, package) for leaf in found)
    return False


def foreign(target, package):
    return {
        kind: {
            path.stem if path.suffix == ".md" else path.name
            for path in (target / kind).glob("*")
            if not path.name.startswith(".") and not owned(path, package)
        }
        for kind in ("skills", "commands", "agents")
    }


def stow(package, target):
    binary = shutil.which("stow")
    if not binary:
        raise RuntimeError("GNU stow not found on PATH")
    target.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        [
            binary,
            "--no-folding",
            "--restow",
            "-d",
            str(package.parent),
            "-t",
            str(target),
            package.name,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(f"stow failed: {(result.stderr or result.stdout).strip()}")


def sync(repo, target, claude_json, *, from_head=False, preview=False):
    package = repo / "opencode"

    def source(name):
        return agy.read_repo_text(repo, name, from_head)

    settings = json.loads(source("settings.json"))
    overrides = settings.get("skillOverrides", {})
    installed = codex.read_json(
        claude_json.parent / ".claude/plugins/installed_plugins.json"
    )
    roots = [("", repo), *codex.plugin_roots(repo, settings, installed)]
    generated = dict(components(roots, overrides, foreign(target, package)))
    made = {
        kind: {
            path.parts[1].removesuffix(".md")
            for path in generated
            if path.parts[0] == kind
        }
        for kind in ("skills", "commands")
    }
    # opencode also reads ~/.claude/skills and ~/.agents/skills, so a skill left out here needs a deny
    denied = (
        {path.parent.name for path in (repo / "skills/synced").rglob("SKILL.md")}
        | (agy.SKIP_SKILLS - {".trash", "synced"})
        | {
            name
            for name, mode in overrides.items()
            if mode == "off" and ":" not in name
        }
        | made["commands"]
    ) - made["skills"]
    config = {
        "$schema": "https://opencode.ai/config.json",
        "mcp": {
            "servers": servers(
                codex.servers(roots, settings, codex.read_json(claude_json))
            )
        },
        "permissions": [
            {"action": "skill", "resource": name, "effect": "deny"}
            for name in sorted(denied)
        ],
    }
    files = {
        Path("AGENTS.md"): guidance(source("CLAUDE.md"), source("config/repos.csv")),
        Path("opencode.jsonc"): json.dumps(config, indent=2) + "\n",
        Path("plugins/claude-hooks.js"): repo / "hooks/opencode_plugin.js",
        Path(".stow-local-ignore"): IGNORE,
        **generated,
    }
    for relative in files:
        if not (package / relative).parent.resolve().is_relative_to(package):
            raise ValueError(
                f"Unexpected link in generated directory {relative.parent}"
            )
    manifest = package / MANIFEST
    old_files = codex.read_json(manifest).get("paths", [])
    inventory = json.dumps({"paths": sorted(map(str, files))}, indent=2) + "\n"
    changes = []
    for relative, content in files.items():
        path = package / relative
        if isinstance(content, Path):
            # stow refuses a package that holds absolute symlinks
            link = Path(os.path.relpath(content, path.parent))
            if path.is_symlink() and path.readlink() == link:
                continue
            changes.append(f"link {path}")
            if not preview:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.unlink(missing_ok=True)
                path.symlink_to(link)
        elif path.is_symlink() or not path.is_file() or path.read_text() != content:
            changes.append(f"write {path}")
            if not preview:
                path.unlink(missing_ok=True)
                codex.atomic_write(path, content)
    for relative in map(Path, old_files):
        path = package / relative
        if relative in files or not path.parent.resolve().is_relative_to(package):
            continue
        link = target / relative
        if owned(link, package):
            changes.append(f"unlink {link}")
            if not preview:
                link.unlink()
                if link.parent != target and not any(link.parent.iterdir()):
                    link.parent.rmdir()
        if path.is_symlink() or path.is_file():
            changes.append(f"prune {path}")
            if not preview:
                path.unlink()
                if not any(path.parent.iterdir()):
                    path.parent.rmdir()
    if not manifest.exists() or manifest.read_text() != inventory:
        changes.append(f"write {manifest}")
        if not preview:
            codex.atomic_write(manifest, inventory)
    local = {MANIFEST, ".stow-local-ignore"}
    wanted = [relative for relative in files if relative.name not in local]
    if not all(owned(target / relative, package) for relative in wanted):
        changes.append(f"stow {package} -> {target}")
        if not preview:
            stow(package, target)
    return changes


def main():
    parser = argparse.ArgumentParser(
        description="Project the portable Claude configuration into OpenCode."
    )
    parser.add_argument("--repo-dir", type=Path, default=REPO)
    parser.add_argument(
        "--opencode-dir",
        type=Path,
        default=os.environ.get("OPENCODE_CONFIG_DIR", Path.home() / ".config/opencode"),
    )
    parser.add_argument(
        "--claude-json", type=Path, default=Path.home() / ".claude.json"
    )
    parser.add_argument("--from-head", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()
    repo = args.repo_dir.resolve()
    lock = os.open(repo, os.O_RDONLY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        changes = sync(
            repo,
            Path(args.opencode_dir).expanduser(),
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
