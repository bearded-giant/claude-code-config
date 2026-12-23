import hashlib
import html
import importlib.util
import json
import os
import re
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

API = "https://api.notion.com/v1"
VERSION = "2026-12-01"
KINDS = (
    "Design",
    "Runbook",
    "Reference",
    "Decision",
    "Research",
    "Review",
    "Incident",
)
DOC_STATUSES = ("Draft", "Current", "Superseded")
KEYCHAIN = "notion-docs"


class NotionError(Exception):
    pass


def gate():
    hook = Path(__file__).resolve().parents[3] / "hooks" / "notion_gate.py"
    spec = importlib.util.spec_from_file_location("notion_gate", hook)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def token():
    if os.environ.get("NOTION_DOCS_TOKEN"):
        return os.environ["NOTION_DOCS_TOKEN"]
    try:
        return subprocess.run(
            ["security", "find-generic-password", "-s", KEYCHAIN, "-w"],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        raise NotionError(f"no `{KEYCHAIN}` token in the keychain") from exc


def call(method, path, body=None):
    req = urllib.request.Request(
        API + path,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={
            "Authorization": f"Bearer {token()}",
            "Notion-Version": VERSION,
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as exc:
        try:
            detail = json.load(exc).get("message", "")
        except ValueError:
            detail = ""
        raise NotionError(f"{method} {path}: HTTP {exc.code} {detail}") from exc
    except (OSError, ValueError) as exc:
        raise NotionError(f"{method} {path}: {exc}") from exc


def projects():
    return gate().config()["projects"]


FENCE = re.compile(r"(^(`{3,}|~{3,})[^\n]*\n.*?^\2[^\n]*$)", re.MULTILINE | re.DOTALL)


def prose(markdown, change):
    out, last = [], 0
    for m in FENCE.finditer(markdown):
        out += [change(markdown[last : m.start()]), m[0]]
        last = m.end()
    return "".join(out + [change(markdown[last:])])


def incoming(markdown):
    def change(part):
        part = re.sub(
            r"<code>([^`]*?)</code>", lambda m: f"`{html.unescape(m[1])}`", part
        )
        part = re.sub(r"<b>(.*?)</b>", r"**\1**", part)
        part = re.sub(r"<i>(.*?)</i>", r"*\1*", part)
        return re.sub(
            r"^\|(?: -+ \|)+$",
            lambda m: m[0].replace(" ", ""),
            part,
            flags=re.MULTILINE,
        )

    return prose(markdown, change)


def outgoing(body):
    body = re.sub(r"\A\s*# [^\n]+\n+", "", body)
    body = re.split(r"^## Artifact revisions\s*$", body, flags=re.MULTILINE)[0]

    def change(part):
        part = re.sub(r"<!--.*?-->", "", part, flags=re.DOTALL)
        return re.sub(
            r"(?<!!)\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", lambda m: m[2] or m[1], part
        )

    return prose(body, change).strip()


def text(value):
    return [{"type": "text", "text": {"content": value[:2000]}}] if value else []


def date(value):
    return {"date": {"start": value} if value else None}


def properties(doc):
    props = {
        "Title": {"title": text(doc["title"])},
        "Slug": {"rich_text": text(doc["slug"])},
        "Project": {"relation": [{"id": projects()[doc["project"]]}]},
    }
    if doc.get("kind"):
        props["Kind"] = {"select": {"name": doc["kind"]}}
    if doc.get("status"):
        props["Status"] = {"select": {"name": doc["status"]}}
    if doc.get("summary"):
        props["Summary"] = {"rich_text": text(doc["summary"])}
    for key in ("created", "updated"):
        if doc.get(key):
            props[key.title()] = date(doc[key])
    if doc.get("tags"):
        props["Tags"] = {"multi_select": [{"name": t} for t in doc["tags"]]}
    if doc.get("hub"):
        props["Hub"] = {"url": doc["hub"]}
    return props


def check_images(body):
    found = re.search(r"!\[[^\]]*\]\((?!https?:)([^)\s]+)|!\[\[([^\]]+)\]\]", body)
    if found:
        raise NotionError(
            f"local image {found[1] or found[2]} would be lost: use a mermaid block or a hosted url"
        )


def check(*parts):
    found = gate().secrets("\n".join(p for p in parts if p))
    if found:
        raise NotionError(f"the text holds a {', '.join(found)}")


def page_id(url):
    found = re.search(r"([0-9a-f]{32})(?:\?|$)", url.replace("-", ""))
    if not found:
        raise NotionError(f"no page id in {url}")
    return found[1]


def create(doc, body):
    check_images(body)
    body = outgoing(body)
    check(doc["title"], doc.get("summary"), body)
    page = call(
        "POST",
        "/pages",
        {
            "parent": {
                "type": "data_source_id",
                "data_source_id": gate().config()["docs"],
            },
            "properties": properties(doc),
            "markdown": body,
        },
    )
    return page["url"]


def digest(markdown):
    return hashlib.sha256(markdown.strip().encode()).hexdigest()[:12]


def replace(url, doc, body):
    check_images(body)
    body = outgoing(body)
    check(doc["title"], doc.get("summary"), body)
    call("PATCH", f"/pages/{page_id(url)}", {"properties": properties(doc)})
    call(
        "PATCH",
        f"/pages/{page_id(url)}/markdown",
        {"type": "replace_content", "replace_content": {"new_str": body}},
    )


def fetch(url):
    page = call("GET", f"/pages/{page_id(url)}/markdown")
    if page.get("truncated"):
        raise NotionError(f"{url} came back truncated; local copy left as it was")
    return page["markdown"]
