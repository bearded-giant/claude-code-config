#!/usr/bin/env python3
import json
import re
import sys
from pathlib import Path

CONFIG = Path(__file__).resolve().parent.parent / "config" / "notion-docs.json"
SECRETS = {
    "Vault token": r"\bhvs\.[A-Za-z0-9_-]{20,}",
    "AWS key": r"\bAKIA[0-9A-Z]{16}\b",
    "GitHub token": r"\bgh[pousr]_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{30,}",
    "GitLab token": r"\bglpat-[A-Za-z0-9_-]{20,}",
    "Anthropic key": r"\bsk-ant-[A-Za-z0-9_-]{20,}",
    "API key": r"\bsk-(?!ant)[A-Za-z0-9_-]{32,}",
    "Slack token": r"\bxox[abeprs]-[A-Za-z0-9-]{20,}",
    "Notion token": r"\b(?:ntn_|secret_)[A-Za-z0-9]{40,}",
    "Atlassian token": r"\bATATT[A-Za-z0-9_=-]{30,}",
    "credential assignment": (
        r"(?i)\b\w*(?:token|secret|password|api_key)\s*[:=]\s*[\"']?"
        r"(?=[^\s\"']*\d)[\w+/-]{24,}"
    ),
    "private key": r"-----BEGIN [A-Z ]*PRIVATE KEY",
    "JWT": r"\beyJ[A-Za-z0-9_-]{20,}\.eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}",
    "URL with a password": r"\b[a-z][a-z0-9+]*://[^\s:/@]+:[^\s@<>{}$*]{6,}@(?!localhost|127\.)",
}


def config():
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def secrets(text):
    return [name for name, pattern in SECRETS.items() if re.search(pattern, text)]


def bare(value):
    return str(value or "").replace("collection://", "").replace("-", "").lower()


def filing(ti):
    if ti.get("parent") == "memory":
        return []
    cfg = config()
    parent = ti.get("parent") if isinstance(ti.get("parent"), dict) else {}
    ids = [v for k, v in parent.items() if k != "type"]
    if not ids:
        return [
            "a page with no parent lands loose in Private. Put it in Docs: parent"
            f' {{"type": "data_source_id", "data_source_id": "{cfg["docs"]}"}}, with Title,'
            " Project, Kind, Status and Summary. Project page ids:"
            f" {json.dumps(cfg['projects'])}. A page the user placed somewhere by name"
            " takes that page as parent"
        ]
    if bare(ids[0]) == bare(cfg["handoffs"]):
        return ["Handoffs holds copies: write the file on disk, the sync copies it"]
    if cfg.get("daily") and bare(ids[0]) == bare(cfg["daily"]):
        if all(p.get("as_template") for p in ti.get("pages") or [{}]):
            return []
        return [
            "Daily gets its pages from the sync: write to today's, outside its toggles"
        ]
    if bare(ids[0]) != bare(cfg["docs"]):
        return []
    out = []
    for page in ti.get("pages") or []:
        props = page.get("properties") or {}
        missing = [k for k in ("Project", "Kind") if not props.get(k)]
        if missing and not page.get("as_template"):
            title = props.get("Title") or "untitled"
            out.append(f"`{title}` has no {' or '.join(missing)}")
    return out


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return
    tool = data.get("tool_name") or ""
    ti = data.get("tool_input") or {}
    if "notion-" not in tool:
        return
    found = filing(ti) if tool.endswith("notion-create-pages") else []
    # both sides of an edit count except old_str: removing a leaked key must stay possible
    ti = json.loads(json.dumps(ti))
    for edit in ti.get("content_updates") or []:
        edit.pop("old_str", None)
    found += [f"the text holds a {name}" for name in secrets(json.dumps(ti))]
    if found:
        print(
            json.dumps(
                {
                    "decision": "block",
                    "reason": "Notion write blocked: " + "; ".join(found) + ".",
                }
            )
        )


if __name__ == "__main__":
    main()
