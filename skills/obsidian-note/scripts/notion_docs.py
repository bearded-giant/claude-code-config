import datetime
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
# the api stamps last_edited_time to the minute
SLACK = datetime.timedelta(seconds=90)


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


def outgoing(body):
    body = re.sub(r"\A\s*# [^\n]+\n+", "", body)
    body = re.split(r"^## Artifact revisions\s*$", body, flags=re.MULTILINE)[0]
    return re.sub(
        r"(?<!!)\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", lambda m: m[2] or m[1], body
    ).strip()


def text(value):
    return [{"type": "text", "text": {"content": value[:2000]}}] if value else []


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
    if doc.get("hub"):
        props["Hub"] = {"url": doc["hub"]}
    return props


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


def edited_since(url, synced):
    page = call("GET", f"/pages/{page_id(url)}")
    last = datetime.datetime.fromisoformat(page["last_edited_time"])
    return last > datetime.datetime.fromisoformat(synced) + SLACK


def replace(url, doc, body):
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
