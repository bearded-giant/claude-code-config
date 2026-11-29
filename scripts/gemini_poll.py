#!/usr/bin/env python3
"""Detached background poller for Gemini 4 Carbon / long-decode Interactions API jobs."""

from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys
import time
from typing import Any

CLAUDE_DIR = pathlib.Path(os.environ.get("CLAUDE_CONFIG_DIR", "~/.claude")).expanduser()
CONFIG_PATH = pathlib.Path(
    os.environ.get("GEMINI_BRIDGE_CONFIG", CLAUDE_DIR / "config" / "gemini-bridge.json")
).expanduser()
STATE_FILE = CLAUDE_DIR / "state" / "gemini-jobs.json"


def load_config() -> dict[str, Any]:
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def build_client(cfg: dict[str, Any]):
    from google import genai  # type: ignore

    if cfg.get("backend") == "vertex":
        vcfg = cfg.get("vertex", {})
        project = vcfg.get("project") or os.environ.get("GOOGLE_CLOUD_PROJECT")
        return genai.Client(
            vertexai=True, project=project, location=vcfg.get("location", "global")
        )
    return genai.Client(api_key=os.environ["GEMINI_API_KEY"])


def extract_text(interaction: Any) -> str:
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


def update_state(interaction_id: str, updates: dict[str, Any]) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    jobs: dict[str, Any] = {}
    if STATE_FILE.exists():
        try:
            jobs = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            jobs = {}
    job = jobs.get(interaction_id, {"interaction_id": interaction_id})
    job.update(updates)
    jobs[interaction_id] = job
    STATE_FILE.write_text(json.dumps(jobs, indent=2), encoding="utf-8")


def notify_tmux(msg: str) -> None:
    if shutil.which("tmux") and os.environ.get("TMUX"):
        subprocess.run(
            ["tmux", "display-message", msg],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )


def main() -> None:
    if len(sys.argv) < 4:
        sys.exit(1)

    interaction_id = sys.argv[1]
    out_md = pathlib.Path(sys.argv[2])
    status_json = pathlib.Path(sys.argv[3])

    cfg = load_config()
    carbon_cfg = cfg["models"]["carbon"]
    poll_interval = int(carbon_cfg.get("poll_interval_sec", 10))
    timeout_sec = int(carbon_cfg.get("timeout_sec", 1200))
    tmux_notify = bool(cfg.get("tmux_notify", True))

    client = build_client(cfg)
    deadline = time.time() + timeout_sec
    status = "queued"
    interaction = None

    while time.time() < deadline:
        try:
            interaction = client.interactions.get(interaction_id)
            status = getattr(interaction, "status", "unknown")
        except Exception as exc:
            status = f"poll_error: {exc}"
            time.sleep(poll_interval)
            continue

        if status not in ("queued", "in_progress", "running"):
            break
        time.sleep(poll_interval)

    finished_at = time.time()
    meta: dict[str, Any] = {}
    if status_json.exists():
        try:
            meta = json.loads(status_json.read_text(encoding="utf-8"))
        except Exception:
            meta = {}

    if interaction and status == "completed":
        text = extract_text(interaction)
        usage = getattr(interaction, "usage", None)
        usage_dict = {}
        if usage:
            usage_dict = {
                "input_tokens": getattr(usage, "total_input_tokens", None),
                "thought_tokens": getattr(usage, "total_thought_tokens", None),
                "output_tokens": getattr(usage, "total_output_tokens", None),
            }
        out_md.parent.mkdir(parents=True, exist_ok=True)
        out_md.write_text(
            f"<!-- model: {meta.get('model', 'gemini-4-carbon')} | "
            f"interaction_id: {interaction_id} | status: completed | "
            f"usage: {json.dumps(usage_dict)} -->\n\n{text}\n",
            encoding="utf-8",
        )
        meta.update(
            {"status": "completed", "finished_at": finished_at, "usage": usage_dict}
        )
        status_json.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        update_state(interaction_id, meta)
        if tmux_notify:
            notify_tmux(f"Gemini Carbon complete: {out_md.name}")
    else:
        final_status = "timeout" if time.time() >= deadline else status
        meta.update({"status": final_status, "finished_at": finished_at})
        status_json.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        update_state(interaction_id, meta)
        if tmux_notify:
            notify_tmux(f"Gemini Carbon {final_status}: {interaction_id}")


if __name__ == "__main__":
    main()
