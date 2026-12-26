#!/usr/bin/env python3
import html
import json
import re
import shlex
import sys
from pathlib import Path

STAMP_RE = re.compile(r"\bRev\s+(\d+)\s*·\s*\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}")
CHANGELOG_RE = re.compile(
    r"change\s*log|revision history|version history|release notes|what'?s new"
    r"|what changed|recent changes|changes (in|since)|update log|^history$",
    re.IGNORECASE,
)
HEADING_RE = re.compile(
    r"<h[1-6][^>]*>(.*?)</h[1-6]>|<th\b[^>]*>(.*?)</th>|^#{1,6}[ \t]+([^\n]+)$",
    re.IGNORECASE | re.MULTILINE | re.DOTALL,
)
NOTE_RE = re.compile(
    r"""<meta\s+name=["']artifact-kind["']\s+content=["']note["']""", re.IGNORECASE
)
NOTE_FLAG = "Private note · not for sharing"
# whole heading only: "Who decides what" is a design section, "Who decides" is an owner column
OWNER_RE = re.compile(
    r"(?:[0-9]+|[A-Z])?\.?\s*(?:review with|who decides|decided by|decision owners?"
    r"|deciders?|approvers?|sign[- ]?off|stakeholders?|talking points|asks? of \w+)",
    re.IGNORECASE,
)
STEER_RE = re.compile(
    r"\b(?:CEO|CTO|CFO|COO|CPO|CRO|CMO|CIO|CISO)s?\b(?![-\w])|(?i:\bchief \w+ officer\b)"
    r"|(?i:\bbefore (?:you|we|i) (?:talk|speak|meet|present|pitch|send|share|show"
    r"|demo|walk|bring|raise|take)\b)"
    r"|(?i:\btalking points\b|\bfor (?:your|the) (?:meeting|1:1|one-on-one|pitch)\b)"
    r"|(?i:\bwhen you (?:present|pitch|meet|talk|walk)\b)"
    r"|(?i:\b(?:run (?:this|it) by|pitch (?:this |it )?to|bring (?:this|it) to)\b)"
)
SLUG_FLAG_RE = re.compile(r"--slug[=\s]+[\"']?([\w-]+)")
HUB_TOOLS = (
    "mcp__artifacts-hub__publish_artifact",
    "mcp__artifacts-hub__import_artifact",
)
VALUE_FLAGS = {
    "--title",
    "--description",
    "--label",
    "--slug",
    "--icon",
    "--id",
    "--collection",
}
PAGE_EXT = (".html", ".htm", ".md")


def visible_text(src):
    src = re.sub(
        r"<(script|style)\b.*?</\1>", " ", src, flags=re.IGNORECASE | re.DOTALL
    )
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", src)))


def snippet(text, m):
    return text[max(0, m.start() - 40) : m.end() + 40].strip()


def problems(src, stamp=True, hub=True):
    text = visible_text(src)
    out = []
    if stamp and not STAMP_RE.search(text):
        out.append("no visible `Rev N · YYYY-MM-DD HH:MM TZ` stamp under the title")
    if NOTE_RE.search(src):
        if not hub:
            out.append("note page on claude.ai: notes go to the hub only")
        elif NOTE_FLAG not in text:
            out.append(f"note page without the visible `{NOTE_FLAG}` line")
        return out
    for m in HEADING_RE.finditer(src):
        heading = visible_text(m.group(1) or m.group(2) or m.group(3) or "").strip()
        if CHANGELOG_RE.search(heading):
            out.append(f"changelog heading `{heading}`")
        if OWNER_RE.fullmatch(heading):
            out.append(f"decision-owner heading or column `{heading}`")
    prose = re.sub(r"\S{80,}", " ", text)
    steer = [
        f'audience steering "…{snippet(prose, m)}…"' for m in STEER_RE.finditer(prose)
    ]
    if len(steer) > 5:
        steer = steer[:5] + [f"{len(steer) - 5} more audience-steering lines"]
    return out + steer


def slug_problem(src, slug):
    shown = rf"{STAMP_RE.pattern}.{{0,200}}?(?<![\w-]){re.escape(slug)}(?![\w-])"
    if re.search(shown, visible_text(src)):
        return []
    return [f"slug `{slug}` not shown under the stamp: add it as its own line there"]


def shell_pages(command, cwd):
    try:
        lex = shlex.shlex(command, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        tokens = list(lex)
    except ValueError:
        tokens = command.split()
    pages, live, skip = [], False, False
    for i, tok in enumerate(tokens):
        if tok and set(tok) <= set("&|;()"):
            live = False
        elif tok == "art" and tokens[i + 1 : i + 2] in (["publish"], ["import"]):
            live = True
        elif tok.endswith("import.ts"):
            live = True
        elif live and skip:
            skip = False
        elif live and (tok in VALUE_FLAGS or (tok and set(tok) <= set("<>&") and set(tok) & set("<>"))):
            skip = True
        elif live and "$" in tok and not tok.startswith("-"):
            # a path held in a shell variable cannot be read here: refused, never passed unread
            pages.append(Path(tok))
        elif live and tok.lower().endswith(PAGE_EXT):
            path = Path(tok).expanduser()
            pages.append(path if path.is_absolute() else Path(cwd or ".", path))
    return pages


def collect(data):
    tool = data.get("tool_name") or ""
    ti = data.get("tool_input") or {}
    if tool in HUB_TOOLS:
        content = ti.get("content") or ""
        return problems(content, stamp=False) if content else []
    if tool == "Bash":
        out = []
        command = ti.get("command") or ""
        pages = shell_pages(command, data.get("cwd"))
        slugs = SLUG_FLAG_RE.findall(command)
        if len(slugs) != len(pages):
            slugs = [""] * len(pages)
        for path, slug in zip(pages, slugs):
            try:
                src = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                out.append(f"cannot read `{path}`: pass the page as an absolute path")
                continue
            found = problems(src) + (slug_problem(src, slug) if slug else [])
            out += [f"{path.name}: {p}" for p in found]
        return out
    if ti.get("action", "publish") != "publish" or ti.get("asset"):
        return []
    path = ti.get("file_path") or ""
    if not path.endswith(PAGE_EXT):
        return []
    try:
        src = Path(path).expanduser().read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return problems(src, hub=False)


def main():
    try:
        data = json.load(sys.stdin)
    except Exception:  # pylint: disable=broad-exception-caught
        return
    found = collect(data)
    if not found:
        return
    print(
        json.dumps(
            {
                "decision": "block",
                "reason": "Artifact blocked by claude-artifact rules: "
                + "; ".join(found)
                + ". A shared document states the design: no stamp gaps, no history,"
                " no who-to-bring-it-to, no prep for a person or role, no decision"
                " owners. Rewrite it, then republish. The note kind is only for a page"
                " the user asked to keep as their own note.",
            }
        )
    )


if __name__ == "__main__":
    main()
