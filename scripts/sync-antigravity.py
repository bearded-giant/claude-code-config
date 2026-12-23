#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

MARKER = "<!-- generated-by: sync-antigravity.py -->"
MAX_RULE_BYTES = 23500

SKIP_SKILLS = {
    ".trash",
    "synced",
    "gemini-delegate",
    "tidelock",
    "claude-artifact",
    "artifact-comments",
}

SKIP_COMMANDS = {
    "gemini",
    "statusline",
    "usage-switch",
    "swarm",
    "swarm-exec",
}

SKIP_AGENTS = {
    "gemini-neon",
    "gemini-carbon",
}

SKIP_CLAUDE_SECTIONS = {
    "Agent Tool Use",
    "Workflow Authoring",
}

SECTION_BUCKETS = {
    "10-core-guidelines.md": (
        "Core personal guidelines, precedence, scope, truth rules, and session recovery.",
        [
            "Precedence",
            "General Guidelines",
            "Scope of Changes",
            "Artifact vs Execution",
            "Code is truth",
            "Session recovery",
        ],
    ),
    "20-workspace-and-style.md": (
        "Workspace/feature output, doc sync, stow, communication style, code comments, and code conventions.",
        [
            "Feature & Workspace Output",
            "Doc sync",
            "Stow",
            "Communication Style",
            "Code Comment Rules",
            "Code Conventions",
            "Concise Output Rules",
        ],
    ),
    "30-git-and-tools.md": (
        "Tool routing, git rules, branch/worktree policy, and Antigravity tool equivalents.",
        [
            "Tool Routing",
            "Git Rules",
            "Branches and Worktrees",
        ],
    ),
}

TIDELOCK_GUARD_RULE = f"""---
trigger: always_on
description: "Scope guard so tidelock worker runs stay restricted while interactive Antigravity sessions use full personal rules."
---
{MARKER}

# Tidelock Worker Scope Guard

When running as a `tidelock` delegate (your prompt is a tidelock contract, your working directory is under `.claude/worktrees/`, or your git branch starts with `tidelock/`), follow the tidelock worker restrictions instead of the git, commit, push, MR/PR, tasks.md, and `.giantmem/` rules in the other global rule files:

- Never commit, push, or open an MR/PR unless the prompt explicitly asks for it.
- Never write under `.giantmem/` or any other gitignored path; put notes, findings, decisions, and open questions in your final report instead.
- Follow the repository's `CLAUDE.md` / `AGENTS.md` for code style, architecture, build, and test rules.

In normal interactive Antigravity sessions (not a tidelock run), ignore this guard and follow all global rules in `~/.gemini/config/rules/`.
"""

AGY_EQUIVALENCE_SECTION = """## Antigravity Tool Equivalence

Where global rules or skills name Claude Code tools or slash commands, use the Antigravity equivalent:

| Claude Code | Antigravity |
| --- | --- |
| `Read` | `read_file` |
| `Write` | `write_file` |
| `Edit` / `MultiEdit` | `edit_file` |
| `Bash` | `run_command` |
| `AskUserQuestion` | `ask_question` |
| `Task` / `Agent` subagents | `invoke_subagent` |
| `/loop 5m <cmd>`, `loop` skill, `CronCreate` | `schedule` with `CronExpression: "*/5 * * * *"`, `Prompt: "<cmd>"`; leave `MaxIterations` and `IsDaemon` unset |
| `CronList` / `CronDelete` | `manage_task` `Action: "list"`, then `Action: "kill"` with the matching `TaskId` |
| `ScheduleWakeup` N seconds | `schedule` with `DurationSeconds: N`, same prompt; `stop: true` = schedule nothing |
| `ToolSearch` (deferred tools) | not needed; Antigravity tools load up front |
| Saved JS workflows (`/swarm`, `/swarm-exec`) | Native `/swarm` and `run_workflow` (Python) |

A rule or skill that has the session start `/loop 5m /babysit <x>` means: call `schedule` yourself that turn. Never send the user to a Claude Code session to run `/loop`.

## Subagent & Context Hygiene

- Check `=== CLAUDE AUTO-MEMORY ===` (`MEMORY.md`) injected at `SessionStart` and `read_file` relevant topic files in that memory directory before probing live infra, Splunk indexes, ports, beta flags, or DB connection paths by trial and error.
- Delegate parallel cross-repo searches or wide traces that would flood main context to `invoke_subagent`: `research` (`Model: "flash"` for mechanical search, `"inherit"` for deep synthesis) for read-only discovery, `debugger` for wide multi-file traces, `incident-investigator` for Watchtower/Splunk/Sentry triage. Never spawn a subagent for a single-file edit, a one-shot command, or a direct read of a named file.
- Keep main context lean: search first, then `read_file` targeted `StartLine`/`EndLine` ranges on files over ~500 lines instead of whole-file reads; for index-only `CLAUDE.md` TOCs, read only the section line range your task needs.
"""

CLAUDE_ONLY_TOOLS = re.compile(
    r"\b(ScheduleWakeup|CronCreate|CronList|CronDelete|ToolSearch|subagent_type)\b"
)

AGY_COMMAND_NOTE = """> Antigravity host: this skill names Claude Code tools. Use these instead:
> - `Agent` with `subagent_type` → `invoke_subagent`; `model: sonnet` → `Model: "inherit"`, opus → `"pro"`, haiku → `"flash"`.
> - `ToolSearch` → skip; tools are already loaded.
> - Start a loop (`/loop 5m <cmd>`) → `schedule` with `CronExpression: "*/5 * * * *"`, `Prompt: "<cmd>"`; leave `MaxIterations` and `IsDaemon` unset.
> - `CronList` then `CronDelete` → `manage_task` `Action: "list"`, then `Action: "kill"` with the `TaskId` of the cron whose prompt is this invocation, never another one.
> - `ScheduleWakeup` N seconds → `schedule` with `DurationSeconds: N` and this invocation as `Prompt`; `stop: true` → schedule nothing.

"""

MODEL_MAP = {
    "opus": "pro",
    "sonnet": "inherit",
    "haiku": "flash",
    "inherit": "inherit",
    "pro": "pro",
    "flash": "flash",
}

# loopback oauth bridge for internal mcps whose dcr/prm rejects antigravity's https callback
MCP_REMOTE_SERVERS = {
    "recharge-auth-prod",
    "recharge-auth-stage",
    "recharge-snowflake-mcp",
    "watchtower",
}

PROMOTED_KAI_MCPS = {"watchtower", "atlassian"}
RETIRED_MCPS = {"doit"}


def read_repo_text(repo_dir: Path, rel_path: str, from_head: bool) -> str:
    if from_head:
        try:
            res = subprocess.run(
                ["git", "-C", str(repo_dir), "show", f"HEAD:{rel_path}"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if res.returncode == 0 and res.stdout:
                return res.stdout
        except (OSError, subprocess.SubprocessError):
            pass
    return (repo_dir / rel_path).read_text(encoding="utf-8")


def parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    m = re.match(r"^---\n(.*?)\n---\n?", text, re.DOTALL)
    if not m:
        return {}, text
    raw_fm = m.group(1)
    body = text[m.end() :]
    meta: dict[str, str] = {}
    lines = raw_fm.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        km = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", line)
        if not km:
            i += 1
            continue
        key, val = km.group(1), km.group(2).strip()
        if val in (">-", ">", "|-", "|"):
            fold = val.startswith(">")
            block: list[str] = []
            i += 1
            while i < len(lines) and (
                lines[i].startswith("  ") or not lines[i].strip()
            ):
                block.append(lines[i].strip())
                i += 1
            meta[key] = (
                " ".join(b for b in block if b) if fold else "\n".join(block)
            ).strip()
            continue
        if (val.startswith('"') and val.endswith('"')) or (
            val.startswith("'") and val.endswith("'")
        ):
            val = val[1:-1].replace("''", "'")
        meta[key] = val
        i += 1
    return meta, body


def yaml_quote(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def split_claude_md(claude_text: str, repos_csv: str) -> dict[str, str]:
    parts = re.split(r"(?m)^## ", claude_text)
    intro = parts[0].strip()
    sections: list[tuple[str, str]] = []
    for part in parts[1:]:
        title, _, rest = part.partition("\n")
        sections.append((title.strip(), f"## {title.strip()}\n{rest.rstrip()}"))

    bucket_contents: dict[str, list[str]] = {k: [] for k in SECTION_BUCKETS}
    if intro:
        bucket_contents["10-core-guidelines.md"].append(intro)

    repo_map_text = ""
    extras: list[str] = []

    for title, full in sections:
        if title in SKIP_CLAUDE_SECTIONS:
            continue
        if title == "Repo Map":
            repo_map_text = full.replace(
                "@config/repos.csv", f"```csv\n{repos_csv.strip()}\n```"
            )
            continue
        placed = False
        for fname, (_, prefixes) in SECTION_BUCKETS.items():
            if any(title == p or title.startswith(p) for p in prefixes):
                bucket_contents[fname].append(full)
                placed = True
                break
        if not placed:
            extras.append(full)

    bucket_contents["30-git-and-tools.md"].append(AGY_EQUIVALENCE_SECTION.strip())

    out: dict[str, str] = {"00-tidelock-guard.md": TIDELOCK_GUARD_RULE}

    def render_rule(description: str, chunks: list[str]) -> str:
        body = "\n\n".join(c.strip() for c in chunks if c.strip())
        return (
            f"---\ntrigger: always_on\ndescription: {yaml_quote(description)}\n---\n"
            f"{MARKER}\n\n{body}\n"
        )

    for fname, (desc, _) in SECTION_BUCKETS.items():
        rendered = render_rule(desc, bucket_contents[fname])
        out[fname] = rendered

    if extras:
        extra_rendered = render_rule(
            "Additional personal rules from CLAUDE.md.", extras
        )
        out["35-extra-rules.md"] = extra_rendered

    if repo_map_text:
        out["40-repo-map.md"] = render_rule(
            "Personal repository alias map (repos.csv) and remote merge/babysit conventions.",
            [repo_map_text],
        )

    for fname, content in out.items():
        size = len(content.encode("utf-8"))
        if size > MAX_RULE_BYTES:
            raise ValueError(
                f"projected rule {fname} is {size} bytes (cap {MAX_RULE_BYTES}, limit 24000)"
            )
    return out


def build_skills_manifest(repo_dir: Path, settings: dict, cmd_skills_dir: Path) -> dict:
    skills_dir = repo_dir / "skills"
    excludes = set(SKIP_SKILLS)
    for name, mode in (settings.get("skillOverrides") or {}).items():
        if mode == "off" and ":" not in name:
            excludes.add(name)
    if skills_dir.is_dir():
        for entry in skills_dir.iterdir():
            if entry.is_dir() and not (entry / "SKILL.md").exists():
                excludes.add(entry.name)
    return {
        "entries": [
            {
                "path": str(skills_dir.resolve()),
                "exclude": sorted(excludes),
            },
            {
                "path": str(cmd_skills_dir),
            },
        ]
    }


def build_command_skills(repo_dir: Path) -> dict[str, str]:
    cmds_dir = repo_dir / "commands"
    out: dict[str, str] = {}
    if not cmds_dir.is_dir():
        return out
    for md in sorted(cmds_dir.glob("*.md")):
        name = md.stem
        if name in SKIP_COMMANDS:
            continue
        meta, body = parse_frontmatter(md.read_text(encoding="utf-8"))
        desc = meta.get("description") or f"Run /{name} workflow."
        hint = meta.get("argument-hint") or ""
        adapted = body.replace(
            "$ARGUMENTS", "the arguments passed after the slash command"
        )
        adapted = re.sub(r"\bAskUserQuestion\b", "ask_question", adapted)
        prefix = f"Arguments: `{hint}`\n\n" if hint else ""
        if CLAUDE_ONLY_TOOLS.search(adapted):
            prefix += AGY_COMMAND_NOTE
        content = (
            f"---\nname: {name}\ndescription: {yaml_quote(desc)}\n---\n"
            f"{MARKER}\n\n{prefix}{adapted.lstrip()}"
        )
        if not content.endswith("\n"):
            content += "\n"
        out[name] = content
    return out


def build_agents(repo_dir: Path) -> dict[str, str]:
    agents_dir = repo_dir / "agents"
    out: dict[str, str] = {}
    if not agents_dir.is_dir():
        return out
    for md in sorted(agents_dir.glob("*.md")):
        stem = md.stem
        if stem in SKIP_AGENTS:
            continue
        meta, body = parse_frontmatter(md.read_text(encoding="utf-8"))
        name = meta.get("name") or stem
        desc = meta.get("description") or f"Custom {name} subagent."
        model = MODEL_MAP.get(
            (meta.get("model") or "inherit").strip().lower(), "inherit"
        )
        content = (
            f"---\nname: {name}\ndescription: {yaml_quote(desc)}\n"
            f"model: {model}\nsubagent: true\nmainAgent: true\n---\n"
            f"{MARKER}\n\n{body.lstrip()}"
        )
        if not content.endswith("\n"):
            content += "\n"
        out[f"{stem}.md"] = content
    return out


def build_hooks_config(repo_dir: Path) -> dict:
    adapter = str((repo_dir / "hooks" / "agy_adapter.py").resolve())
    sync_script = str((repo_dir / "scripts" / "sync-antigravity.py").resolve())
    tmux_script = str((repo_dir / "hooks" / "claude_tmux_state.sh").resolve())
    return {
        "claude-code-config": {
            "SessionStart": [
                {
                    "type": "command",
                    "command": "~/.local/bin/giantmem daemon start >/dev/null 2>&1 || true",
                    "timeout": 10,
                },
                {
                    "type": "command",
                    "command": f"python3 {sync_script} --quiet --from-head",
                    "timeout": 15,
                },
                {
                    "type": "command",
                    "command": (
                        f"python3 {adapter} --event SessionStart --tmux ready "
                        "workspace_session_hook ensure_personal_claude claude_context "
                        "session_prime tasks_prime daily_note memory_ingest "
                        "worktree_gc repo_autopull worktree_deps"
                    ),
                    "timeout": 20,
                },
            ],
            "PreInvocation": [
                {
                    "type": "command",
                    "command": (
                        f"python3 {adapter} --event PreInvocation --tmux submit "
                        "standing_constraints giantmem_recall auto_mode"
                    ),
                    "timeout": 15,
                }
            ],
            "PreToolUse": [
                {
                    "matcher": "ask_question",
                    "hooks": [
                        {
                            "type": "command",
                            "command": f"python3 {adapter} --event PreToolUse --tmux ask",
                            "timeout": 5,
                        }
                    ],
                },
                {
                    "matcher": "write_file|edit_file",
                    "hooks": [
                        {
                            "type": "command",
                            "command": f"python3 {adapter} --event PreToolUse guard_protected_paths",
                            "timeout": 15,
                        }
                    ],
                },
                {
                    "matcher": "read_file|write_file|edit_file",
                    "hooks": [
                        {
                            "type": "command",
                            "command": f"python3 {adapter} --event PreToolUse guard_env_files claude_context",
                            "timeout": 15,
                        }
                    ],
                },
                {
                    "matcher": (
                        "run_command|call_mcp_tool|.*slack_send_message.*|"
                        ".*slack_schedule_message.*|.*addCommentToJiraIssue.*|"
                        ".*publish_artifact.*|.*import_artifact.*|"
                        ".*notion-create-pages.*|.*notion-update-page.*"
                    ),
                    "hooks": [
                        {
                            "type": "command",
                            "command": f"python3 {adapter} --event PreToolUse artifact_gate notion_gate voice_gate",
                            "timeout": 20,
                        }
                    ],
                },
            ],
            "PostToolUse": [
                {
                    "matcher": "write_file|edit_file",
                    "hooks": [
                        {
                            "type": "command",
                            "command": (
                                f"python3 {adapter} --event PostToolUse "
                                "live_index caveman_artifact_nudge code_comment_nudge "
                                "handoff_stamp daily_note"
                            ),
                            "timeout": 15,
                        }
                    ],
                },
                {
                    "matcher": "run_command",
                    "hooks": [
                        {
                            "type": "command",
                            "command": (
                                f"python3 {adapter} --event PostToolUse "
                                "greptile_rereview daily_note handoff_stamp"
                            ),
                            "timeout": 40,
                        }
                    ],
                },
                {
                    "matcher": "*",
                    "hooks": [
                        {
                            "type": "command",
                            "command": f"CLAUDE_HARNESS_LABEL=agy bash {tmux_script} busy",
                            "timeout": 5,
                        }
                    ],
                },
            ],
            "Stop": [
                {
                    "type": "command",
                    "command": (
                        f"python3 {adapter} --event Stop --tmux ready "
                        "debug_stop_check open_edges_gate "
                        "doit_ref_gate created_links_gate auto_mode tasks_md_gate "
                        "decision_log session_bundle"
                    ),
                    "timeout": 20,
                }
            ],
        }
    }


def _normalize_mcp_server(name: str, cfg: dict) -> dict | None:
    if not isinstance(cfg, dict):
        return None
    if cfg.get("type") == "sse":
        print(
            f"sync-antigravity: skipping legacy sse mcp server '{name}'",
            file=sys.stderr,
        )
        return None
    url = cfg.get("url") or cfg.get("serverUrl")
    if isinstance(url, str) and url:
        if url.rstrip("/").endswith("/sse"):
            print(
                f"sync-antigravity: skipping legacy /sse mcp server '{name}'",
                file=sys.stderr,
            )
            return None
        if name in MCP_REMOTE_SERVERS:
            return {
                "command": shutil.which("npx") or "npx",
                "args": ["-y", "mcp-remote", url],
            }
        out: dict = {"url": url}
        if isinstance(cfg.get("headers"), dict) and cfg["headers"]:
            out["headers"] = cfg["headers"]
        return out
    cmd = cfg.get("command")
    if isinstance(cmd, str) and cmd:
        out = {"command": cmd}
        if isinstance(cfg.get("args"), list):
            out["args"] = cfg["args"]
        if isinstance(cfg.get("env"), dict) and cfg["env"]:
            out["env"] = cfg["env"]
        return out
    return None


def build_mcp_config(
    settings: dict,
    claude_json_path: Path,
    existing_mcp: dict,
    repo_dir: Path | None = None,
) -> dict:
    merged: dict = dict(existing_mcp.get("mcpServers") or {})
    sources: dict[str, dict] = {}
    try:
        cj = json.loads(claude_json_path.read_text(encoding="utf-8"))
        if isinstance(cj, dict) and isinstance(cj.get("mcpServers"), dict):
            sources.update(cj["mcpServers"])
    except (OSError, ValueError):
        pass

    if repo_dir is not None:
        kai_manifest = (
            repo_dir
            / "kai-local"
            / "plugins"
            / "kai"
            / ".claude-plugin"
            / "plugin.json"
        )
        kai_mcps = _load_json(kai_manifest).get("mcpServers")
        if isinstance(kai_mcps, dict):
            for name in PROMOTED_KAI_MCPS:
                if name in kai_mcps and name not in sources:
                    sources[name] = kai_mcps[name]

    seen_urls = {
        v.get("url")
        for v in sources.values()
        if isinstance(v, dict) and isinstance(v.get("url"), str)
    }
    for name, cfg in (settings.get("mcpServers") or {}).items():
        if name in sources:
            continue
        if isinstance(cfg, dict) and cfg.get("url") in seen_urls:
            continue
        sources[name] = cfg

    for name, cfg in sources.items():
        norm = _normalize_mcp_server(name, cfg)
        if norm:
            merged[name] = norm
    # existing entries persist by design, so a retired server is dropped by name
    for name in RETIRED_MCPS:
        merged.pop(name, None)
    return {"mcpServers": dict(sorted(merged.items()))}


def build_cli_settings(
    settings: dict, existing_cli: dict, repo_dir: Path | None = None
) -> dict:
    merged = (
        json.loads(json.dumps(existing_cli)) if isinstance(existing_cli, dict) else {}
    )
    perms = settings.get("permissions") or {}
    if perms.get("additionalDirectories"):
        merged["allowNonWorkspaceAccess"] = True
    if perms.get("defaultMode") == "bypassPermissions":
        merged["toolPermission"] = "always-proceed"
        merged["agentMode"] = "accept-edits"
        merged["enableTerminalSandbox"] = False
    if settings.get("preferredNotifChannel"):
        merged["notifications"] = True
    if settings.get("spinnerTipsEnabled") is False:
        merged["showTips"] = False
    if settings.get("feedbackDrafts") == "off":
        merged["showFeedbackSurvey"] = False
    if repo_dir is not None and settings.get("statusLine"):
        status_script = (repo_dir / "hooks" / "statusline.js").resolve()
        if status_script.exists():
            existing_sl = merged.get("statusLine")
            sl = dict(existing_sl) if isinstance(existing_sl, dict) else {}
            sl["type"] = "command"
            sl["command"] = f"node {status_script}"
            merged["statusLine"] = sl
    return merged


def _load_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_if_changed(
    path: Path, content: str, dry_run: bool, check: bool, backup: bool = False
) -> bool:
    existing = None
    if path.exists():
        try:
            existing = path.read_text(encoding="utf-8")
        except OSError:
            existing = None
    if existing == content:
        return False
    if dry_run or check:
        return True
    path.parent.mkdir(parents=True, exist_ok=True)
    if backup and existing is not None:
        path.with_name(path.name + ".sync.bak").write_text(existing, encoding="utf-8")
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, path)
    return True


def _prune_generated_files(
    directory: Path, expected: set[str], dry_run: bool, check: bool
) -> list[Path]:
    removed: list[Path] = []
    if not directory.is_dir():
        return removed
    for entry in sorted(directory.iterdir()):
        if entry.name in expected:
            continue
        if entry.is_file():
            try:
                if MARKER in entry.read_text(encoding="utf-8"):
                    removed.append(entry)
                    if not dry_run and not check:
                        entry.unlink()
            except OSError:
                continue
        elif entry.is_dir():
            sm = entry / "SKILL.md"
            try:
                if sm.exists() and MARKER in sm.read_text(encoding="utf-8"):
                    removed.append(entry)
                    if not dry_run and not check:
                        shutil.rmtree(entry)
            except OSError:
                continue
    return removed


def _find_missed_enabled_user_plugins(
    settings: dict,
    installed_plugins_path: Path,
    imported_plugins_dir: Path,
    skip_keys: set[str] | None = None,
) -> list[Path]:
    installed = _load_json(installed_plugins_path).get("plugins")
    if not isinstance(installed, dict):
        return []
    skipped = skip_keys or set()
    out: list[Path] = []
    for key, enabled in sorted((settings.get("enabledPlugins") or {}).items()):
        if not enabled or key in skipped:
            continue
        entries = installed.get(key)
        if not isinstance(entries, list) or not entries:
            continue
        user_entries = [
            e for e in entries if isinstance(e, dict) and e.get("scope") == "user"
        ]
        if not user_entries:
            continue
        install_path = Path(str(user_entries[-1].get("installPath") or ""))
        if not install_path.is_dir():
            continue
        manifest = _load_json(install_path / ".claude-plugin" / "plugin.json")
        has_components = (
            (install_path / "skills").is_dir()
            or (install_path / "agents").is_dir()
            or (install_path / "commands").is_dir()
            or (install_path / ".mcp.json").is_file()
            or bool(manifest.get("mcpServers"))
        )
        if not has_components:
            continue
        plugin_name = manifest.get("name") or key.split("@", 1)[0]
        first_is_user = (
            isinstance(entries[0], dict) and entries[0].get("scope") == "user"
        )
        if not first_is_user or not (imported_plugins_dir / plugin_name).is_dir():
            out.append(install_path)
    return out


def _import_local_plugin(plugin_dir: Path) -> None:
    manifest_path = plugin_dir / ".claude-plugin" / "plugin.json"
    inline_mcps = _load_json(manifest_path).get("mcpServers")
    plugin_mcps = (
        {k: v for k, v in inline_mcps.items() if k not in PROMOTED_KAI_MCPS}
        if isinstance(inline_mcps, dict)
        else {}
    )
    needs_mcp_file = bool(plugin_mcps) and not (plugin_dir / ".mcp.json").exists()
    has_dangling = any(p.is_symlink() and not p.exists() for p in plugin_dir.rglob("*"))
    if not has_dangling and not needs_mcp_file:
        subprocess.run(
            ["agy", "plugin", "import", str(plugin_dir), "--force"], check=False
        )
        return
    with tempfile.TemporaryDirectory(prefix="agy-plugin-stage-") as td:
        staged = Path(td) / plugin_dir.name
        shutil.copytree(
            plugin_dir,
            staged,
            symlinks=True,
            ignore=lambda d, names: [
                n
                for n in names
                if (Path(d) / n).is_symlink() and not (Path(d) / n).exists()
            ],
        )
        if needs_mcp_file:
            (staged / ".mcp.json").write_text(
                json.dumps({"mcpServers": plugin_mcps}, indent=2) + "\n",
                encoding="utf-8",
            )
        subprocess.run(["agy", "plugin", "import", str(staged), "--force"], check=False)


STOW_TARGETS = ("rules", "skills.json", "skills-from-commands", "agents", "hooks.json")


def _points_into(path: Path, root: Path) -> bool:
    if not path.exists():
        return False
    try:
        resolved = path.resolve()
        root_resolved = root.resolve()
        return resolved == root_resolved or root_resolved in resolved.parents
    except OSError:
        return False


def _is_stowed(stow_pkg_dir: Path, cfg_dir: Path) -> bool:
    for rel in STOW_TARGETS:
        src = stow_pkg_dir / rel
        if not src.exists():
            continue
        dst = cfg_dir / rel
        if dst.is_symlink():
            if not _points_into(dst, stow_pkg_dir):
                return False
            continue
        if src.is_file():
            return False
        if not dst.is_dir():
            return False
        for child in src.rglob("*"):
            if child.is_dir():
                continue
            target = dst / child.relative_to(src)
            if not target.is_symlink() or not _points_into(target, stow_pkg_dir):
                return False
    return True


def _clear_unstowed_generated(stow_pkg_dir: Path, cfg_dir: Path) -> None:
    for rel in STOW_TARGETS:
        dst = cfg_dir / rel
        if not dst.exists() or dst.is_symlink():
            continue
        if dst.is_file():
            src = stow_pkg_dir / rel
            try:
                raw = dst.read_text(encoding="utf-8")
                src_raw = src.read_text(encoding="utf-8") if src.is_file() else ""
            except OSError:
                continue
            if MARKER in raw or raw == src_raw or rel in ("hooks.json", "skills.json"):
                dst.unlink()
        elif dst.is_dir():
            files = [p for p in dst.rglob("*") if p.is_file() or p.is_symlink()]
            if all(
                p.is_symlink()
                or MARKER in p.read_text(encoding="utf-8", errors="ignore")
                for p in files
            ):
                shutil.rmtree(dst)


def _stow_package(
    stow_pkg_dir: Path, cfg_dir: Path, dry_run: bool, check: bool
) -> bool:
    if _is_stowed(stow_pkg_dir, cfg_dir):
        return False
    if dry_run or check:
        return True
    stow_bin = shutil.which("stow")
    if not stow_bin:
        raise RuntimeError("GNU stow not found on PATH")
    cfg_dir.mkdir(parents=True, exist_ok=True)
    _clear_unstowed_generated(stow_pkg_dir, cfg_dir)
    res = subprocess.run(
        [
            stow_bin,
            "--restow",
            "-d",
            str(stow_pkg_dir.parent),
            "-t",
            str(cfg_dir),
            stow_pkg_dir.name,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(f"stow failed: {(res.stderr or res.stdout).strip()}")
    return True


def sync(
    repo_dir: Path,
    gemini_dir: Path,
    claude_json_path: Path,
    stow_pkg_dir: Path | None = None,
    from_head: bool = False,
    dry_run: bool = False,
    check: bool = False,
    include_plugins: bool = False,
    quiet: bool = False,
) -> list[str]:
    claude_text = read_repo_text(repo_dir, "CLAUDE.md", from_head)
    repos_csv = read_repo_text(repo_dir, "config/repos.csv", from_head)
    settings = json.loads(read_repo_text(repo_dir, "settings.json", from_head))

    cfg_dir = gemini_dir / "config"
    cli_dir = gemini_dir / "antigravity-cli"
    pkg_dir = stow_pkg_dir if stow_pkg_dir is not None else repo_dir / "antigravity"
    rules_dir = pkg_dir / "rules"
    cmd_skills_dir = pkg_dir / "skills-from-commands"
    agents_dir = pkg_dir / "agents"

    changes: list[str] = []

    rules = split_claude_md(claude_text, repos_csv)
    for fname, content in sorted(rules.items()):
        p = rules_dir / fname
        if _write_if_changed(p, content, dry_run, check):
            changes.append(f"write {p}")
    for stale in _prune_generated_files(rules_dir, set(rules), dry_run, check):
        changes.append(f"prune {stale}")

    skills_manifest = build_skills_manifest(
        repo_dir, settings, cfg_dir / "skills-from-commands"
    )
    p = pkg_dir / "skills.json"
    if _write_if_changed(
        p, json.dumps(skills_manifest, indent=2) + "\n", dry_run, check
    ):
        changes.append(f"write {p}")

    cmd_skills = build_command_skills(repo_dir)
    for name, content in sorted(cmd_skills.items()):
        p = cmd_skills_dir / name / "SKILL.md"
        if _write_if_changed(p, content, dry_run, check):
            changes.append(f"write {p}")
    for stale in _prune_generated_files(
        cmd_skills_dir, set(cmd_skills), dry_run, check
    ):
        changes.append(f"prune {stale}")

    agents = build_agents(repo_dir)
    for fname, content in sorted(agents.items()):
        p = agents_dir / fname
        if _write_if_changed(p, content, dry_run, check):
            changes.append(f"write {p}")
    for stale in _prune_generated_files(agents_dir, set(agents), dry_run, check):
        changes.append(f"prune {stale}")

    hooks_cfg = build_hooks_config(repo_dir)
    p = pkg_dir / "hooks.json"
    if _write_if_changed(p, json.dumps(hooks_cfg, indent=2) + "\n", dry_run, check):
        changes.append(f"write {p}")

    if _stow_package(pkg_dir, cfg_dir, dry_run, check):
        changes.append(f"stow {pkg_dir} -> {cfg_dir}")

    mcp_path = cfg_dir / "mcp_config.json"
    mcp_cfg = build_mcp_config(
        settings, claude_json_path, _load_json(mcp_path), repo_dir=repo_dir
    )
    if _write_if_changed(
        mcp_path, json.dumps(mcp_cfg, indent=2) + "\n", dry_run, check, backup=True
    ):
        changes.append(f"write {mcp_path}")

    cli_path = cli_dir / "settings.json"
    cli_cfg = build_cli_settings(settings, _load_json(cli_path), repo_dir=repo_dir)
    if _write_if_changed(
        cli_path, json.dumps(cli_cfg, indent=2) + "\n", dry_run, check, backup=True
    ):
        changes.append(f"write {cli_path}")

    if include_plugins and not dry_run and not check:
        if shutil.which("agy"):
            subprocess.run(
                ["agy", "plugin", "import", "claude", "--force"], check=False
            )
            kai_dir = repo_dir / "kai-local" / "plugins" / "kai"
            if kai_dir.is_dir():
                _import_local_plugin(kai_dir)
            installed_path = repo_dir / "plugins" / "installed_plugins.json"
            if not installed_path.is_file():
                installed_path = (
                    Path.home() / ".claude" / "plugins" / "installed_plugins.json"
                )
            for plugin_dir in _find_missed_enabled_user_plugins(
                settings,
                installed_path,
                cfg_dir / "plugins",
                skip_keys={"kai@kai-local"},
            ):
                _import_local_plugin(plugin_dir)
            changes.append("import plugins via agy")
        elif not quiet:
            print(
                "sync-antigravity: agy not on PATH, skipped plugin import",
                file=sys.stderr,
            )

    if not quiet and changes:
        prefix = "[dry-run] " if dry_run else ("[drift] " if check else "")
        for c in changes:
            print(f"{prefix}{c}")
    return changes


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Project claude-code-config into antigravity/ and stow into ~/.gemini/config."
    )
    parser.add_argument(
        "--repo-dir", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument("--gemini-dir", type=Path, default=Path.home() / ".gemini")
    parser.add_argument(
        "--claude-json", type=Path, default=Path.home() / ".claude.json"
    )
    parser.add_argument("--stow-pkg-dir", type=Path, default=None)
    parser.add_argument("--from-head", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--include-plugins", action="store_true")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    changes = sync(
        repo_dir=args.repo_dir,
        gemini_dir=args.gemini_dir,
        claude_json_path=args.claude_json,
        stow_pkg_dir=args.stow_pkg_dir,
        from_head=args.from_head,
        dry_run=args.dry_run,
        check=args.check,
        include_plugins=args.include_plugins,
        quiet=args.quiet,
    )
    if args.check and changes:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
