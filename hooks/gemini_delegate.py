#!/usr/bin/env python3
"""Claude Code PreToolUse hook: delegates matched Agent/Task calls to Gemini 4 Neon or Carbon.

Requires: google-genai >= 2.3.0
Config:   $CLAUDE_CONFIG_DIR/config/gemini-bridge.json (CLAUDE_CONFIG_DIR defaults to ~/.claude)
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
import time
from typing import Any, NoReturn

CLAUDE_DIR = pathlib.Path(os.environ.get("CLAUDE_CONFIG_DIR", "~/.claude")).expanduser()
CONFIG_PATH = pathlib.Path(
    os.environ.get("GEMINI_BRIDGE_CONFIG", CLAUDE_DIR / "config" / "gemini-bridge.json")
).expanduser()
POLL_SCRIPT = CLAUDE_DIR / "scripts" / "gemini_poll.py"
STATE_FILE = CLAUDE_DIR / "state" / "gemini-jobs.json"
OFF_DIR = CLAUDE_DIR / "state" / "gemini-off"
MODE_DIR = CLAUDE_DIR / "state" / "gemini-mode"
TOGGLE_RE = re.compile(r"^/gemini(?:\s+(on|off|neon|carbon))?\s*$", re.IGNORECASE)

TAG_RE = re.compile(
    r"\[gemini:(neon|carbon)(?::(low|medium|high|xhigh))?\]", re.IGNORECASE
)
CONTINUE_RE = re.compile(r"\[gemini:continue:([A-Za-z0-9_\-]+)\]")
NOCACHE_RE = re.compile(r"\[gemini:nocache\]", re.IGNORECASE)
FILE_REF_RE = re.compile(r"(?:^|\s)@([A-Za-z0-9_./\-]+)")


def emit_decision(decision: str, reason: str = "", extra_context: str = "") -> NoReturn:
    """Emit Claude Code PreToolUse hookSpecificOutput JSON and exit."""
    payload: dict[str, Any] = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": reason,
        }
    }
    if extra_context:
        payload["hookSpecificOutput"]["additionalContext"] = extra_context
    print(json.dumps(payload))
    sys.exit(0)


def load_config() -> dict[str, Any] | None:
    if not CONFIG_PATH.exists():
        return None
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return None


def repo_allowed(cwd: str, allowed_globs: list[str]) -> bool:
    norm_cwd = os.path.realpath(os.path.expanduser(cwd))
    for pattern in allowed_globs:
        expanded = os.path.expanduser(pattern)
        if fnmatch.fnmatch(norm_cwd, expanded) or fnmatch.fnmatch(cwd, expanded):
            return True
    return False


def is_blocked_path(rel_path: str, blocked_patterns: list[str]) -> bool:
    name = os.path.basename(rel_path)
    for pat in blocked_patterns:
        if fnmatch.fnmatch(name.lower(), pat.lower()) or fnmatch.fnmatch(
            rel_path.lower(), pat.lower()
        ):
            return True
    return False


def load_system_instructions(cwd: str, cfg: dict[str, Any]) -> str | None:
    """Load global ($CLAUDE_CONFIG_DIR/CLAUDE.md) and repo (AGENTS.md / CLAUDE.md) rules."""
    si_cfg = cfg.get("system_instructions", {})
    if not si_cfg.get("enabled", True):
        return None

    max_bytes = int(si_cfg.get("max_bytes", 65536))
    parts: list[str] = []
    seen_paths: set[pathlib.Path] = set()
    total_bytes = 0

    candidates: list[tuple[str, pathlib.Path]] = []
    for g in si_cfg.get("global_files", ["CLAUDE.md"]):
        # relative entries resolve against CLAUDE_DIR; absolute or ~ paths win via pathlib join
        candidates.append(
            (f"GLOBAL RULES ({g})", CLAUDE_DIR / pathlib.Path(g).expanduser())
        )
    cwd_path = pathlib.Path(cwd).resolve()
    for r in si_cfg.get("repo_files", ["AGENTS.md", "CLAUDE.md"]):
        candidates.append((f"REPO RULES ({r})", cwd_path / r))

    for label, path in candidates:
        try:
            resolved = path.resolve()
        except Exception:
            continue
        if resolved in seen_paths or not resolved.is_file():
            continue
        seen_paths.add(resolved)
        try:
            text = resolved.read_text(encoding="utf-8").strip()
        except Exception:
            continue
        if not text:
            continue
        encoded_len = len(text.encode("utf-8"))
        if total_bytes + encoded_len > max_bytes:
            remaining = max_bytes - total_bytes
            if remaining <= 256:
                break
            text = text[:remaining] + "\n...[truncated]"
            encoded_len = remaining
        total_bytes += encoded_len
        parts.append(f"## {label}\n\n{text}")

    if not parts:
        return None
    return "\n\n---\n\n".join(parts)


def pack_referenced_files(
    prompt: str, cwd: str, cfg: dict[str, Any]
) -> tuple[str, list[str], list[str]]:
    """Inline @relative/path file references at the TOP of the prompt for implicit cache hits."""
    packer_cfg = cfg.get("context_packer", {})
    if not packer_cfg.get("enabled", True):
        return prompt, [], []

    max_total = int(packer_cfg.get("max_total_bytes", 1_500_000))
    max_single = int(packer_cfg.get("max_single_file_bytes", 250_000))
    blocked = cfg.get("blocked_path_patterns", [])

    cwd_path = pathlib.Path(cwd).resolve()
    refs = list(dict.fromkeys(FILE_REF_RE.findall(prompt)))
    packed_blocks: list[str] = []
    included: list[str] = []
    skipped: list[str] = []
    total_bytes = 0

    for ref in refs:
        if is_blocked_path(ref, blocked):
            skipped.append(f"{ref} (blocked by security pattern)")
            continue
        candidate = (cwd_path / ref).resolve()
        try:
            candidate.relative_to(cwd_path)
        except ValueError:
            skipped.append(f"{ref} (outside repo root)")
            continue
        if not candidate.is_file():
            continue
        size = candidate.stat().st_size
        if size > max_single:
            skipped.append(f"{ref} ({size} bytes > single-file cap)")
            continue
        if total_bytes + size > max_total:
            skipped.append(f"{ref} (total context cap reached)")
            continue
        try:
            text = candidate.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            skipped.append(f"{ref} (binary/non-UTF8)")
            continue

        total_bytes += size
        included.append(ref)
        packed_blocks.append(f"### FILE: {ref}\n```\n{text}\n```")

    if not packed_blocks:
        return prompt, included, skipped

    # Place static file context FIRST so Gemini 4 implicit caching (>=4,096 tokens) triggers.
    header = (
        "## REPOSITORY CONTEXT (STATIC PREFIX)\n\n"
        + "\n\n".join(packed_blocks)
        + "\n\n---\n\n## TASK\n\n"
    )
    return header + prompt, included, skipped


def build_client(cfg: dict[str, Any]):
    from google import genai  # type: ignore

    backend = cfg.get("backend", "ai_studio")
    if backend == "vertex":
        vcfg = cfg.get("vertex", {})
        project = vcfg.get("project") or os.environ.get("GOOGLE_CLOUD_PROJECT")
        location = vcfg.get("location", "global")
        if not project:
            raise RuntimeError(
                "Vertex backend configured, but neither config.vertex.project nor "
                "GOOGLE_CLOUD_PROJECT is set."
            )
        return genai.Client(vertexai=True, project=project, location=location)

    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set in environment.")
    return genai.Client(api_key=api_key)


def extract_text(interaction: Any) -> str:
    """Extract final text from Interactions API response (single or multi-hop)."""
    chunks: list[str] = []
    for step in getattr(interaction, "steps", None) or []:
        if getattr(step, "type", "") != "model_output":
            continue
        content = getattr(step, "text", None) or getattr(step, "content", None) or []
        # sdk 3.x content is a list of TextContent; continuation hops split mid-text, so join with ""
        if isinstance(content, str):
            chunks.append(content)
        else:
            chunks.extend(getattr(part, "text", None) or "" for part in content)
    joined = "".join(chunks)
    if joined.strip():
        return joined
    out = getattr(interaction, "output_text", None)
    if out:
        return out
    outputs = getattr(interaction, "outputs", None) or []
    if outputs and getattr(outputs[-1], "text", None):
        return outputs[-1].text
    return ""


def record_active_job(job_info: dict[str, Any]) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    jobs: dict[str, Any] = {}
    if STATE_FILE.exists():
        try:
            jobs = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            jobs = {}
    jobs[job_info["interaction_id"]] = job_info
    STATE_FILE.write_text(json.dumps(jobs, indent=2), encoding="utf-8")


def detect_route(
    subagent_type: str, prompt: str, cfg: dict[str, Any]
) -> tuple[str | None, str | None]:
    """Return (tier, thinking_override) or (None, None) to pass through to Claude."""
    tag_match = TAG_RE.search(prompt)
    if tag_match:
        return tag_match.group(1).lower(), (
            tag_match.group(2).lower() if tag_match.group(2) else None
        )

    sub = subagent_type.strip().lower()
    if sub == "gemini-carbon":
        return "carbon", None
    if sub == "gemini-neon":
        return "neon", None

    auto_cfg = cfg.get("auto_delegate", {})
    if auto_cfg.get("enabled", False):
        est_tokens = len(prompt) // 4
        if est_tokens >= int(auto_cfg.get("min_estimated_tokens", 60000)):
            return auto_cfg.get("default_model", "neon"), None

    return None, None


def session_file(base: pathlib.Path, session_id: str) -> pathlib.Path:
    return base / (re.sub(r"[^A-Za-z0-9_-]", "", session_id or "") or "global")


def off_marker(session_id: str) -> pathlib.Path:
    return session_file(OFF_DIR, session_id)


def prompt_block_reason(cwd: str) -> str | None:
    cfg = load_config()
    if not isinstance(cfg, dict):
        return "config missing or unreadable"
    if not cfg.get("enabled", False):
        return "bridge disabled"
    globs = cfg.get("allowed_repo_globs")
    if not isinstance(globs, list) or not repo_allowed(
        cwd, [g for g in globs if isinstance(g, str)]
    ):
        return f"repo outside allowed_repo_globs ({cwd})"
    return None


def on_prompt(payload: dict[str, Any]) -> None:
    sid = payload.get("session_id") or ""
    marker, mode = off_marker(sid), session_file(MODE_DIR, sid)
    toggle = TOGGLE_RE.match((payload.get("prompt") or "").strip())
    arg = (toggle.group(1) or "").lower() if toggle else ""
    if arg:
        marker.unlink(missing_ok=True)
        mode.unlink(missing_ok=True)
    if arg == "off":
        OFF_DIR.mkdir(parents=True, exist_ok=True)
        marker.touch()
    elif arg in ("neon", "carbon"):
        MODE_DIR.mkdir(parents=True, exist_ok=True)
        mode.write_text(arg, encoding="utf-8")
    if marker.exists():
        print(
            "GEMINI BRIDGE off for this session: do not delegate to gemini-neon or "
            "gemini-carbon and do not use [gemini:*] tags. `/gemini on` re-enables."
        )
    elif mode.exists():
        tier = mode.read_text(encoding="utf-8").strip()
        raw_cwd = payload.get("cwd")
        cwd = raw_cwd if isinstance(raw_cwd, str) and raw_cwd else os.getcwd()
        reason = prompt_block_reason(cwd)
        if reason:
            print(
                f"GEMINI BRIDGE blocked ({tier} mode, {reason}): work stays on Claude."
            )
        else:
            print(
                f"GEMINI MODE {tier} for this session: Gemini {tier} does each task's work "
                "in place of you or a Claude subagent; you keep scoping, git, verification, "
                f"and the report. Review or analysis: `gemini-{tier}` Agent. Code change: "
                "`tidelock` skill: contract in the scratchpad, then "
                f"`tidelock start <name> --new-worktree --write --model gemini-4-{tier} "
                "--contract <file>` from the session worktree, `tidelock wait <name>` "
                "via background Bash, answer or defer its questions inside 100 s, review "
                "`tidelock result` and the run worktree's diff, land it by patch, rerun "
                "the tests, commit, `tidelock archive <name>`. `/gemini on` hands work "
                "back to Claude."
            )
    elif toggle:
        print(
            "GEMINI BRIDGE on for this session: work stays on Claude unless a prompt "
            "names Gemini."
        )


def main() -> None:
    try:
        payload = json.load(sys.stdin)
    except Exception:
        sys.exit(0)

    # dispatch.py runs this for UserPromptSubmit and logs SystemExit, so return here
    if payload.get("hook_event_name") == "UserPromptSubmit":
        on_prompt(payload)
        return

    cfg = load_config()
    if not cfg or not cfg.get("enabled", False):
        sys.exit(0)

    tool_input = payload.get("tool_input") or {}
    prompt = tool_input.get("prompt", "")
    subagent_type = tool_input.get("subagent_type") or ""
    cwd = payload.get("cwd") or os.getcwd()

    tier, thinking_override = detect_route(subagent_type, prompt, cfg)
    if not tier:
        sys.exit(0)  # Not a Gemini delegation; let Claude Code execute normally.

    if off_marker(payload.get("session_id") or "").exists():
        emit_decision(
            "deny",
            "[GEMINI BRIDGE OFF for this session] Run this as a Claude subagent: drop "
            "[gemini:*] tags and use a non-gemini subagent_type. `/gemini on` re-enables.",
        )

    # Enterprise governance gate
    if not repo_allowed(cwd, cfg.get("allowed_repo_globs", [])):
        emit_decision(
            "deny",
            f"[GEMINI BRIDGE BLOCKED] Current directory '{cwd}' is not in "
            f"allowed_repo_globs ({CONFIG_PATH}). Handle this task natively in Claude.",
        )

    model_cfg = cfg["models"][tier]
    model_id = model_cfg["id"]
    thinking_level = thinking_override or model_cfg["thinking_level"]
    if thinking_level not in model_cfg.get("allowed_thinking_levels", [thinking_level]):
        thinking_level = model_cfg["thinking_level"]

    continue_match = CONTINUE_RE.search(prompt)
    prev_interaction_id = continue_match.group(1) if continue_match else None
    no_cache = bool(NOCACHE_RE.search(prompt))

    # Strip control tags before sending to Gemini
    clean_prompt = TAG_RE.sub("", prompt)
    clean_prompt = CONTINUE_RE.sub("", clean_prompt)
    clean_prompt = NOCACHE_RE.sub("", clean_prompt).strip()

    system_instruction = load_system_instructions(cwd, cfg)
    packed_prompt, included_files, skipped_files = pack_referenced_files(
        clean_prompt, cwd, cfg
    )

    handoff_dir = pathlib.Path(cwd) / ".giantmem" / "gemini-handoffs"
    cache_dir = pathlib.Path(cwd) / ".giantmem" / "gemini-cache"
    handoff_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)

    # Local cache lookup (only for fresh turns without previous_interaction_id)
    cache_cfg = cfg.get("cache", {})
    cache_key = hashlib.sha256(
        f"{model_id}:{thinking_level}:{system_instruction or ''}:{packed_prompt}".encode()
    ).hexdigest()[:16]
    cache_file = cache_dir / f"{tier}-{cache_key}.md"

    if (
        cache_cfg.get("enabled", True)
        and not no_cache
        and not prev_interaction_id
        and cache_file.exists()
    ):
        age_hours = (time.time() - cache_file.stat().st_mtime) / 3600.0
        if age_hours <= float(cache_cfg.get("ttl_hours", 24)):
            cached = cache_file.read_text(encoding="utf-8")
            emit_decision(
                "deny",
                f"[GEMINI BRIDGE — CACHED {model_id} ({thinking_level}) | {cache_file}]\n\n{cached}",
            )

    try:
        client = build_client(cfg)
    except Exception as exc:
        emit_decision(
            "deny",
            f"[GEMINI BRIDGE ERROR] Could not initialize google-genai client: {exc}\n"
            "Verify google-genai>=2.3.0 is installed and GEMINI_API_KEY (or Vertex config) is set.",
        )

    gen_config: dict[str, Any] = {
        "thinking_level": thinking_level,
        "max_output_tokens": int(model_cfg["max_output_tokens"]),
    }

    create_kwargs: dict[str, Any] = {
        "model": model_id,
        "input": packed_prompt,
        "store": True,
        "generation_config": gen_config,
    }
    # previous_interaction_id carries history only; system_instruction must ride every turn
    if system_instruction:
        create_kwargs["system_instruction"] = system_instruction
    if prev_interaction_id:
        create_kwargs["previous_interaction_id"] = prev_interaction_id

    if model_cfg.get("mode") == "async_background":
        create_kwargs["background"] = True
        try:
            interaction = client.interactions.create(**create_kwargs)
        except Exception as exc:
            emit_decision(
                "deny",
                f"[GEMINI BRIDGE ERROR — {model_id}] Background submission failed: {exc}",
            )

        interaction_id = interaction.id
        out_md = handoff_dir / f"{interaction_id}.md"
        status_json = handoff_dir / f"{interaction_id}.status.json"
        job_info = {
            "interaction_id": interaction_id,
            "model": model_id,
            "thinking_level": thinking_level,
            "status": getattr(interaction, "status", "queued"),
            "cwd": cwd,
            "output_file": str(out_md),
            "started_at": time.time(),
            "included_files": included_files,
            "skipped_files": skipped_files,
        }
        status_json.write_text(json.dumps(job_info, indent=2), encoding="utf-8")
        record_active_job(job_info)

        if POLL_SCRIPT.exists():
            subprocess.Popen(
                [
                    sys.executable,
                    str(POLL_SCRIPT),
                    interaction_id,
                    str(out_md),
                    str(status_json),
                ],
                start_new_session=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

        skip_note = (
            f"\nSkipped files: {', '.join(skipped_files)}" if skipped_files else ""
        )
        emit_decision(
            "deny",
            f"[GEMINI-4-CARBON ASYNC DISPATCHED]\n"
            f"- Interaction ID: `{interaction_id}`\n"
            f"- Model: `{model_id}` (thinking_level=`{thinking_level}`, max_output_tokens=`{gen_config['max_output_tokens']}`)\n"
            f"- Packed files: {len(included_files)}{skip_note}\n"
            f"- Output artifact: `{out_md}`\n"
            f"- Status file: `{status_json}`\n\n"
            f"The background poller is running. Continue other work, or run "
            f"`python3 {POLL_SCRIPT.parent / 'gemini_status.py'}` to check completion. "
            f"For follow-up turns once complete, include `[gemini:continue:{interaction_id}]`.",
        )

    # Synchronous mode (default for Neon)
    try:
        # bounds all continuation hops; must stay under the settings.json hook timeout or the hook is killed silently
        interaction = client.interactions.create(
            **create_kwargs, timeout=float(model_cfg.get("timeout_sec", 1170))
        )
    except Exception as exc:
        emit_decision(
            "deny",
            f"[GEMINI BRIDGE ERROR — {model_id}] Synchronous call failed: {exc}",
        )

    result_text = extract_text(interaction)
    interaction_id = getattr(interaction, "id", cache_key)
    usage = getattr(interaction, "usage", None)
    usage_line = ""
    if usage:
        in_tok = getattr(usage, "total_input_tokens", None) or getattr(
            usage, "input_tokens", "?"
        )
        th_tok = getattr(usage, "total_thought_tokens", None) or getattr(
            usage, "thought_tokens", "?"
        )
        out_tok = getattr(usage, "total_output_tokens", None) or getattr(
            usage, "output_tokens", "?"
        )
        usage_line = f"tokens(in={in_tok}, thought={th_tok}, out={out_tok})"

    artifact = handoff_dir / f"{interaction_id}.md"
    artifact_body = (
        f"<!-- model: {model_id} | thinking: {thinking_level} | "
        f"interaction_id: {interaction_id} | {usage_line} -->\n\n"
        f"{result_text}\n"
    )
    artifact.write_text(artifact_body, encoding="utf-8")
    if cache_cfg.get("enabled", True) and not prev_interaction_id:
        cache_file.write_text(result_text, encoding="utf-8")

    skip_note = f" | skipped: {', '.join(skipped_files)}" if skipped_files else ""
    header = (
        f"[GEMINI-4-NEON RESULT | id={interaction_id} | thinking={thinking_level} | "
        f"{usage_line} | artifact={artifact}{skip_note}]\n"
        f"(To continue this thread with 95% implicit cache hit, tag `[gemini:continue:{interaction_id}]`)"
    )
    emit_decision("deny", f"{header}\n\n{result_text}")


if __name__ == "__main__":
    main()
