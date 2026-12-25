import functools
import hashlib
import html
import importlib.util
import json
import mimetypes
import os
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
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


def call(method, path, body=None, kind="application/json"):
    if body is not None and not isinstance(body, bytes):
        body = json.dumps(body).encode()
    req = urllib.request.Request(
        API + path,
        method=method,
        data=body,
        headers={
            "Authorization": f"Bearer {token()}",
            "Notion-Version": VERSION,
            "Content-Type": kind,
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


@functools.cache
def columns(source):
    return call("GET", f"/data_sources/{source}")["properties"]


def fit(source, props):
    # a column deleted in Notion is a choice, and writing to it fails the whole page
    return {k: v for k, v in props.items() if k in columns(source)}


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
    if doc.get("worktree"):
        rows = call(
            "POST",
            f"/data_sources/{gate().config()['worktrees']}/query",
            {"filter": {"property": "Name", "title": {"equals": doc["worktree"]}}},
        )["results"]
        if rows:
            props["Worktree"] = {"relation": [{"id": rows[0]["id"]}]}
    if doc.get("hub"):
        props["Hub"] = {"url": doc["hub"]}
    return props


LOCAL_IMAGE = r"!\[([^\]]*)\]\(<?(?!https?:)([^)>]+?)>?\)"
NOTION_IMAGE = re.compile(
    r"<image source=\"([^\"]*)\"[^>]*>\s*(.*?)\s*</image>", re.DOTALL
)
MAX_UPLOAD = 20 * 1024 * 1024


def prepare(body, source):
    images = []

    def change(part):
        def mark(m):
            path = source.parent / urllib.parse.unquote(m[2].strip())
            if not path.is_file():
                raise NotionError(f"image {m[2]} not found")
            if path.stat().st_size > MAX_UPLOAD:
                raise NotionError(f"image {m[2]} is over 20 MB")
            images.append((f"vault-image-{len(images) + 1}", path, m[1]))
            return images[-1][0]

        part = re.sub(rf"^{LOCAL_IMAGE}[ \t]*$", mark, part, flags=re.MULTILINE)
        # code spans may show image syntax as text
        shared = re.search(LOCAL_IMAGE, re.sub(r"`[^`\n]*`", "", part))
        if shared:
            raise NotionError(f"image {shared[2]} must sit on its own line")
        return part

    return prose(outgoing(body), change), images


def upload(path):
    kind = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    made = call("POST", "/file_uploads", {"filename": path.name, "content_type": kind})
    edge = uuid.uuid4().hex
    head = (
        f'--{edge}\r\nContent-Disposition: form-data; name="file";'
        f' filename="{path.name}"\r\nContent-Type: {kind}\r\n\r\n'
    )
    data = head.encode() + path.read_bytes() + f"\r\n--{edge}--\r\n".encode()
    call(
        "POST",
        f"/file_uploads/{made['id']}/send",
        data,
        f"multipart/form-data; boundary={edge}",
    )
    return made["id"]


def upload_all(images):
    with ThreadPoolExecutor(4) as pool:
        ids = list(pool.map(lambda image: upload(image[1]), images))
    return [(mark, uid, alt) for (mark, _, alt), uid in zip(images, ids)]


def place(page, uploads):
    if not uploads:
        return
    blocks, cursor = {}, ""
    while True:
        got = call("GET", f"/blocks/{page}/children?page_size=100{cursor}")
        for block in got["results"]:
            words = block.get("paragraph", {}).get("rich_text", [])
            blocks["".join(t["plain_text"] for t in words)] = block["id"]
        if not got.get("has_more"):
            break
        cursor = f"&start_cursor={got['next_cursor']}"
    for mark, uid, alt in uploads:
        if mark not in blocks:
            raise NotionError(f"lost the place of {mark}")
        image = {
            "type": "file_upload",
            "file_upload": {"id": uid},
            "caption": text(alt),
        }
        where = {"type": "after_block", "after_block": {"id": blocks[mark]}}
        call(
            "PATCH",
            f"/blocks/{page}/children",
            {"children": [{"type": "image", "image": image}], "position": where},
        )
        call("DELETE", f"/blocks/{blocks[mark]}")


def download(url, target):
    try:
        with urllib.request.urlopen(url, timeout=60) as resp:
            data = resp.read()
    except OSError as exc:
        raise NotionError(f"image {target.name}: {exc}") from exc
    spare = target
    n = 2
    while spare.exists() and spare.read_bytes() != data:
        spare = target.with_stem(f"{target.stem}-{n}")
        n += 1
    spare.parent.mkdir(parents=True, exist_ok=True)
    spare.write_bytes(data)
    return spare


def local_images(markdown, source, before):
    known = {}
    for _, ref in re.findall(LOCAL_IMAGE, before):
        name = urllib.parse.unquote(ref).rsplit("/", 1)[-1]
        known.setdefault(name, []).append(ref)

    def swap(m):
        alt = re.sub(r"\\([^A-Za-z0-9\s])", r"\1", m[2])
        parsed = urllib.parse.urlparse(html.unescape(m[1]))
        if "X-Amz-" not in parsed.query:
            return f"![{alt}]({m[1]})"
        name = urllib.parse.unquote(parsed.path).rsplit("/", 1)[-1]
        if known.get(name):
            return f"![{alt}]({known[name].pop(0)})"
        saved = download(
            parsed.geturl(), source.parent / "diagrams" / f"{source.stem}-{name}"
        )
        return f"![{alt}](diagrams/{urllib.parse.quote(saved.name)})"

    return NOTION_IMAGE.sub(swap, markdown)


def check(*parts):
    found = gate().secrets("\n".join(p for p in parts if p))
    if found:
        raise NotionError(f"the text holds a {', '.join(found)}")


def page_id(url):
    found = re.search(r"([0-9a-f]{32})(?:\?|$)", url.replace("-", ""))
    if not found:
        raise NotionError(f"no page id in {url}")
    return found[1]


def create(doc, body, source):
    body, images = prepare(body, source)
    check(doc["title"], doc.get("summary"), body)
    uploads = upload_all(images)
    page = call(
        "POST",
        "/pages",
        {
            "parent": {
                "type": "data_source_id",
                "data_source_id": gate().config()["docs"],
            },
            "properties": fit(gate().config()["docs"], properties(doc)),
            "markdown": body,
        },
    )
    try:
        place(page["id"], uploads)
    except NotionError:
        # a half-built page left behind would come back as a duplicate on retry
        call("PATCH", f"/pages/{page['id']}", {"in_trash": True})
        raise
    return page["url"]


def digest(markdown):
    # uploaded files get a freshly signed url on every read
    markdown = re.sub(r'(<image source="[^"?]*)\?[^"]*', r"\1", markdown)
    return hashlib.sha256(markdown.strip().encode()).hexdigest()[:12]


def replace(url, doc, body, source):
    body, images = prepare(body, source)
    check(doc["title"], doc.get("summary"), body)
    uploads = upload_all(images)
    props = fit(gate().config()["docs"], properties(doc))
    call("PATCH", f"/pages/{page_id(url)}", {"properties": props})
    call(
        "PATCH",
        f"/pages/{page_id(url)}/markdown",
        {"type": "replace_content", "replace_content": {"new_str": body}},
    )
    place(page_id(url), uploads)


def fetch(url):
    page = call("GET", f"/pages/{page_id(url)}/markdown")
    if page.get("truncated"):
        raise NotionError(f"{url} came back truncated; local copy left as it was")
    return page["markdown"]


def toggle(markdown, name):
    found = re.search(
        rf'^<toggle heading="h2"[^>]*>\n{re.escape(name)}[ \t]*$.*?^</toggle>$',
        markdown,
        re.MULTILINE | re.DOTALL,
    )
    return found[0] if found else ""


def rewrite(page, name, lines, above=""):
    shown = fetch(page)
    old = toggle(shown, name)
    if above and not old and not lines:
        return
    head = old.split("\n", 1)[0] or '<toggle heading="h2">'
    body = "\n\n".join(filter(None, [name, "\n".join(lines)]))
    new = f"{head}\n{body}\n</toggle>"
    if new == old:
        return
    edit = {"content": new, "position": {"type": "end"}}
    kind = "insert_content"
    anchor = old or (above and toggle(shown, above))
    if anchor:
        new = new if old else f"{new}\n\n{anchor}"
        edit = {"content_updates": [{"old_str": anchor, "new_str": new}]}
        kind = "update_content"
    call("PATCH", f"/pages/{page_id(page)}/markdown", {"type": kind, kind: edit})
