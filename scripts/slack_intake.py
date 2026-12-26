#!/usr/bin/env python3
# usage: slack_intake.py [--instance <name>] <subcommand> ...   (--help lists them)
import argparse
import ast
import calendar
import hashlib
import html
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.parse
import urllib.request
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import lanewatch_tick as engine  # pylint: disable=wrong-import-position

DEFAULT = "slack-intake"
REPO = "RechargePayments/haku-reporting"
EXPLORER_REPO = "RechargePayments/klaviyo-data-explorer"
EXPLORER_HOST = "klaviyo-data-explorer.vercel.app"
CHANNEL = "ai-reports/feedback"
VERCEL = ("env", "-u", "VERCEL_TOKEN", "vercel", "board")
BOARD = ("--name", "factory", "--scope", "rechargeapps")
NOTE = Path.home() / ".claude/skills/obsidian-note/scripts/note.py"
LIST = Path.home() / (
    "Recharge-Notes/areas/ai-reports/"
    "customer-journey-forecast-the-claims-checked-against-the-data.md"
)
RAW = ("-H", "Accept: application/vnd.github.raw+json")
TAGS = (
    'query={repository(owner:"RechargePayments",name:"haku-reporting"){refs(refPrefix:"refs/tags/",first:100,'
    "orderBy:{field:TAG_COMMIT_DATE,direction:DESC}){nodes{name target{oid ... on Commit{committedDate}"
    " ... on Tag{target{oid ... on Commit{committedDate}}}}}}}}"
)
METHODS = {"chat.postMessage", "conversations.replies", "conversations.history"}
CLASSES = ("claim", "ask", "bug", "feedback", "not_haku", "needs_bryan", "none")
FIELDS = {"conversation", "ts", "thread", "class", "from", "area", "text"}
SETTLED = ("listed", "filed", "told", "none", "dropped")
OPEN = ("pending", "filed", "told")
CONVERSATION = r"[CDG][A-Z0-9]{8,12}"
TS = r"\d{10}\.\d{6}"
TOKEN = re.compile(r"xoxb-[A-Za-z0-9-]+")
REQUEST = re.compile(r"[1-9]\d{0,8}")
BRANCH = re.compile(r"factory/maint/(ask|feedback)/(\d+)-.+")
LANE = re.compile(r"factory/maint/(ask|feedback|finding)/.+")
DAY = 86400
PARENT_DAYS = 7
HOME_DAYS = 60
RUN_LENGTH = 8
RELEASE_WAIT = 3600
GATE_QUIET = 7200
GATE_READ = re.compile(r"\W*(quiet|woke: \d+ new)\W*")
# a longer gap between two passes means the mac slept, and the gate with it
ASLEEP = 3600
# the engine kills a watch at 20 s and drops what it printed
WATCH_SECONDS = 16
UNTIL = {"at": 0.0}


class Fail(Exception):
    code = 1


class Refused(Fail):
    code = 2


def left(seconds):
    if not UNTIL["at"]:
        return seconds
    rest = UNTIL["at"] - time.monotonic()
    if rest < 1:
        raise Fail("out of time: the next pass goes on from here")
    return min(seconds, rest)


def run(argv, timeout=30):
    words = argv[3:] if argv[0] == "env" else argv
    what = " ".join(str(w) for w in words[:3])
    try:
        r = subprocess.run(
            [str(a) for a in argv],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=left(timeout),
            check=False,
        )
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise Fail(f"{what}: {type(exc).__name__}") from None
    if r.returncode:
        said = (r.stderr.strip() or r.stdout.strip() or f"exit {r.returncode}")[-300:]
        raise Fail(f"{what}: {said.splitlines()[-1]}")
    return r.stdout


def matched(pattern, value, what):
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise Refused(f"not {what}: {str(value)[:60]!r}")
    return value


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def load(path, default):
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return default
    try:
        if path.suffix == ".jsonl":
            return [json.loads(ln) for ln in text.splitlines()]
        return json.loads(text)
    except ValueError:
        # read as empty, a broken file would file and tell everything again
        raise Fail(f"{path} does not parse: nothing done") from None


def save(path, data):
    tmp = path.with_suffix(path.suffix + ".tmp")
    if path.suffix == ".jsonl":
        text = "".join(json.dumps(r) + "\n" for r in data)
    else:
        text = json.dumps(data, indent=1)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with open(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    tmp.replace(path)


class Intake:
    def __init__(self, name):
        entry = engine.instances().get(name)
        if entry is None:
            raise Fail(f"no instance {name} in {engine.lane_tasks.CONFIG}")
        v = engine.settings(entry)["vars"]
        self.name = name
        self.dir = engine.home(name)
        # anything but a plain false is dry, so a typo in the config never posts
        self.dry = v.get("dry", False) is not False
        self.names = {
            matched(CONVERSATION, c["id"], "a conversation id"): c["name"]
            for c in v.get("conversations") or []
        }
        self.home_id = v.get("home")
        self.home_user = v.get("home_user")

    @property
    def home(self):
        if self.home_id in self.names:
            raise Refused("home is a conversation this reads: never posted to")
        return matched(CONVERSATION, self.home_id, "a home channel id")

    @contextmanager
    def lock(self):
        with engine.locked(self.dir / "intake.lock"):
            yield

    def rows(self):
        return load(self.dir / "ledger.jsonl", [])

    def save_rows(self, rows):
        save(self.dir / "ledger.jsonl", rows)

    def cursors(self):
        return load(self.dir / "cursors.json", {})

    def state(self):
        state = {"threads": {}, "told": {}, "requests": {}, "watch": {}}
        state.update(load(self.dir / "home.json", {}))
        return state

    def save_state(self, state):
        save(self.dir / "home.json", state)

    def listened(self, conversation):
        if conversation not in self.names:
            raise Refused(f"not a conversation this reads: {str(conversation)[:40]!r}")
        return conversation


def conversations(it):
    now = time.time()
    with it.lock():
        cursors = it.cursors()
        for cid in it.names:
            cursors.setdefault(cid, {"ts": f"{now:.6f}", "threads": {}})
        save(it.dir / "cursors.json", cursors)
        rows = it.rows()
    week = f"{now - PARENT_DAYS * DAY:.6f}"
    out = []
    for cid, name in it.names.items():
        mine = [r for r in rows if r["conversation"] == cid]
        last = {r["ts"]: r["ts"] for r in mine if not r["thread"]}
        for parent, ts in cursors[cid]["threads"].items():
            last[parent] = max(ts, last.get(parent, parent))
        for r in mine:
            if r["thread"]:
                last[r["thread"]] = max(r["ts"], last.get(r["thread"], r["thread"]))
        parents = [
            {"ts": p, "last_reply": t} for p, t in sorted(last.items()) if p >= week
        ]
        out.append(
            {
                "id": cid,
                "name": name,
                "oldest": cursors[cid]["ts"],
                "parents": parents,
            }
        )
    return json.dumps(out, indent=1)


def seen(it, conversation, stamps, thread):
    it.listened(conversation)
    known = {r["ts"] for r in it.rows() if r["conversation"] == conversation}
    at = it.cursors().get(conversation)
    if at is None:
        raise Refused("no cursor yet: run conversations first")
    if thread:
        matched(TS, thread, "a thread ts")
    floor = at["threads"].get(thread, thread) if thread else at["ts"]
    new = {matched(TS, t, "a message ts") for t in stamps} - known
    return "\n".join(sorted(t for t in new if t > floor))


def message(it, m):
    if not isinstance(m, dict) or set(m) - FIELDS:
        raise Refused(f"each message is an object of {', '.join(sorted(FIELDS))}")
    if m.get("class") not in CLASSES:
        raise Refused(f"class is one of {', '.join(CLASSES)}")
    for field in ("from", "text"):
        if not isinstance(m.get(field), str) or not m[field].strip():
            raise Refused(f"a message needs {field}")
    conversation = it.listened(m.get("conversation"))
    ts = matched(TS, m.get("ts"), "a message ts")
    thread = m.get("thread") or ""
    return {
        "key": f"{conversation}:{ts}",
        "conversation": conversation,
        "ts": ts,
        "thread": matched(TS, thread, "a thread ts") if thread else "",
        "class": m["class"],
        "from": m["from"].strip(),
        "area": str(m.get("area") or ""),
        "text": m["text"],
        "status": "none" if m["class"] == "none" else "pending",
        "requests": [],
        "row": None,
    }


def add(it, text):
    try:
        given = json.loads(text)
    except ValueError as exc:
        raise Refused(f"the text is not JSON: {exc}") from None
    new = [message(it, m) for m in (given if isinstance(given, list) else [given])]
    out, landed = [], False
    with it.lock():
        rows = it.rows()
        by_key = {r["key"]: r for r in rows}
        for m in sorted(new, key=lambda r: r["ts"]):
            old = by_key.get(m["key"])
            if old is None:
                rows.append(m)
                by_key[m["key"]] = m
                out.append(f"{m['key']} added")
            elif old["text"] != m["text"]:
                kept = {"requests": old["requests"], "row": old["row"]}
                old.update({**m, **kept})
                if old["requests"]:
                    old["status"] = "pending"
                out.append(f"{m['key']} reopened: its text changed")
            else:
                out.append(f"{m['key']} already here, {old['status']}")
                continue
            landed = True
        if landed:
            it.save_rows(rows)
    if not landed:
        raise Refused("; ".join(out) or "no message given")
    return "\n".join(out)


def row_of(rows, key):
    row = next((r for r in rows if r["key"] == key), None)
    if row is None:
        raise Refused(f"no row {key[:60]!r} in the ledger")
    return row


def settle(it, key, status, request, list_row):
    with it.lock():
        rows = it.rows()
        row = row_of(rows, key)
        if request:
            matched(REQUEST, request, "a request id")
            if request not in row["requests"]:
                row["requests"].append(request)
        if status == "filed" and not row["requests"]:
            raise Refused("filed needs --request")
        if list_row:
            row["row"] = int(matched(REQUEST, list_row, "a list row"))
        row["status"] = status
        it.save_rows(rows)
    return f"{key} {status}"


def cursor(it, conversation, ts, thread):
    it.listened(conversation)
    matched(TS, ts, "a message ts")
    if float(ts) > time.time() + 60:
        raise Refused("that ts is in the future")
    with it.lock():
        cursors = it.cursors()
        c = cursors.setdefault(conversation, {"ts": "", "threads": {}})
        if thread:
            matched(TS, thread, "a thread ts")
            now = c["threads"][thread] = max(ts, c["threads"].get(thread, ""))
        else:
            now = c["ts"] = max(ts, c["ts"])
        save(it.dir / "cursors.json", cursors)
    return f"{conversation} {'moved to' if now == ts else 'kept at'} {now}"


def open_rows(it):
    return "\n".join(json.dumps(r) for r in it.rows() if r["status"] in OPEN)


def token():
    try:
        got = run(
            ("security", "find-generic-password", "-s", DEFAULT, "-a", "bot", "-w")
        ).strip()
    except Fail:
        got = ""
    # urllib quotes a header it refuses in its error, so a malformed token never gets that far
    if not TOKEN.fullmatch(got):
        raise Fail("no bot token in the Keychain (service slack-intake, account bot)")
    return got


def post(url, form, headers, timeout):
    data = urllib.parse.urlencode(form).encode()
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def slack(it, method, **form):
    if method not in METHODS:
        raise Refused(f"slack {method} is not one this calls")
    form = {**form, "channel": it.home}
    auth = {"Authorization": f"Bearer {token()}"}
    try:
        got = post(f"https://slack.com/api/{method}", form, auth, left(10))
    except (OSError, ValueError) as exc:
        status = getattr(exc, "code", "")
        raise Fail(f"slack {method}: {type(exc).__name__} {status}".strip()) from None
    if not got.get("ok"):
        raise Fail(f"slack {method}: {got.get('error')}")
    return got


def pages(it, method, **form):
    out, at = [], ""
    while True:
        got = slack(it, method, limit=200, **form, **({"cursor": at} if at else {}))
        out += got.get("messages") or []
        at = (got.get("response_metadata") or {}).get("next_cursor")
        if not at:
            return out


def plain(text):
    bare = re.sub(r"<(https?://[^|>]+)(?:\|[^>]*)?>", r"\1", text)
    return " ".join(html.unescape(bare).split())


def thread_of(state, item):
    return next((ts for ts, t in state["threads"].items() if t["item"] == item), None)


def posted(it, state, past, thread):
    known = {t["ts"] for t in state["told"].values()}
    since = f"{past['at'] - 300:.6f}"
    if thread:
        found = pages(it, "conversations.replies", ts=thread, oldest=since)
    else:
        found = pages(it, "conversations.history", oldest=since)
    want = plain(html.escape(past["text"], quote=False))
    for m in found:
        if (
            m.get("bot_id")
            and m["ts"] not in known
            and plain(m.get("text", "")) == want
        ):
            return m["ts"]
    return None


def tell(it, text, item="", key=""):
    text = text.strip()
    if not text:
        raise Refused("nothing to tell")
    if key:
        matched(r"[A-Za-z0-9][A-Za-z0-9:._-]{0,80}", key, "a key")
    # a tell with a key alone opened a thread under that key: an answer goes there
    known = re.fullmatch(r"request-[1-9]\d{0,8}", item) or thread_of(it.state(), item)
    if item and not known:
        row_of(it.rows(), item)
    full = f"{item}|{key or digest(text)}"
    home = it.home
    if it.dry:
        return f"dry: would tell {home} {full}\n{text}"
    with it.lock():
        state = it.state()
        thread = thread_of(state, item) if item else None
        past = state["told"].get(full)
        if past and past["ts"]:
            return f"already told {full}"
        # an intent with no result: slack may have posted it before the process died
        ts = posted(it, state, past, thread) if past else None
        if not ts:
            state["told"][full] = {"at": time.time(), "ts": None, "text": text}
            it.save_state(state)
            form = {"thread_ts": thread} if thread else {}
            ts = slack(
                it,
                "chat.postMessage",
                text=html.escape(text, quote=False),
                unfurl_links="false",
                unfurl_media="false",
                **form,
            )["ts"]
        state["told"][full] = {"at": time.time(), "ts": ts}
        if not thread:
            state["threads"][ts] = {"item": item or key, "cursor": ts}
        it.save_state(state)
    return f"told {full}"


def unhandled(it):
    if it.dry:
        return []
    user = matched(r"[UW][A-Z0-9]{6,12}", it.home_user, "a home user id")
    threads = it.state()["threads"]
    since = f"{time.time() - HOME_DAYS * DAY:.6f}"
    out, moved = [], {}
    for top in pages(it, "conversations.history", oldest=since):
        ts, latest = top["ts"], top.get("latest_reply")
        known = threads.get(ts, {"item": "", "cursor": ts})
        if not latest and not top.get("reply_count"):
            continue
        if latest and latest <= known["cursor"]:
            continue
        got = pages(it, "conversations.replies", ts=ts, oldest=known["cursor"])
        new = [m for m in got if m["ts"] > known["cursor"] and m["ts"] != ts]
        # a message an app posts as the owner carries their user id and a bot_id: it is no yes
        mine = [m for m in new if m.get("user") == user and not m.get("bot_id")]
        out += [
            {
                "item": known["item"],
                "thread": ts,
                "ts": m["ts"],
                "text": html.unescape(m.get("text", "")),
            }
            for m in mine
        ]
        if new and not mine:
            moved[ts] = max(m["ts"] for m in new)
    for thread, ts in moved.items():
        handled(it, thread, ts)
    return sorted(out, key=lambda m: m["ts"])


def handled(it, thread, ts):
    matched(TS, thread, "a thread ts")
    matched(TS, ts, "a reply ts")
    with it.lock():
        state = it.state()
        t = state["threads"].setdefault(thread, {"item": "", "cursor": thread})
        t["cursor"] = max(ts, t["cursor"])
        it.save_state(state)
    return f"handled {thread} up to {t['cursor']}"


def wake(it, count):
    matched(r"[1-9]\d{0,3}", count, "a count")
    return f"queued {engine.enqueue(it.name, 'slack', f'{count} new in Slack')}"


def words(text):
    flat = unicodedata.normalize("NFKC", text).casefold()
    return re.findall(r"[^\W_]+", re.sub(r"['\u2019]", "", flat))


def leak(it, text, rows):
    if re.search(r"slack\.com|slack://|<[@#!]", text, re.IGNORECASE):
        return "a Slack link"
    flat = f" {' '.join(words(text))} "

    def holds(tokens):
        return bool(tokens) and f" {' '.join(tokens)} " in flat

    places = {**it.names, it.home_id or "": ""}
    for r in rows:
        places.setdefault(r["conversation"], "")
    if any(holds(words(cid)) or holds(words(name)) for cid, name in places.items()):
        return "a conversation's name or id"
    for r in rows:
        who = words(r["from"])
        if holds(who) or any(len(w) > 2 and holds([w]) for w in who):
            return "the requestor's name"
        said = words(r["text"])
        for i in range(len(said) - RUN_LENGTH + 1):
            if holds(said[i : i + RUN_LENGTH]):
                return f"{RUN_LENGTH} words in a row of the message"
    return None


def check_text(it, keys, text):
    if not text.strip():
        raise Refused("no text")
    rows = it.rows()
    found = leak(it, text, [row_of(rows, k) for k in keys])
    if found:
        raise Refused(f"the text holds {found}: reword it")
    return "ok"


def explorer(*args):
    return run(("gh", "api", "--method", "GET", *args))


def explorer_prs(what):
    base = f"repos/{EXPLORER_REPO}"
    if not what:
        return explorer(
            f"{base}/pulls?state=closed&sort=updated&direction=desc&per_page=50",
            "--jq",
            ".[] | select(.merged_at) | [.number, .merged_at, .title] | @tsv",
        ).strip()
    if REQUEST.fullmatch(what):
        pr = json.loads(explorer(f"{base}/pulls/{what}"))
        if not pr.get("merged_at"):
            raise Refused(f"pull request {what} is not merged")
        files = explorer(
            "--paginate", f"{base}/pulls/{what}/files", "--jq", ".[].filename"
        ).splitlines()
        out = {k: pr.get(k) for k in ("number", "merged_at", "title", "body")}
        out["research"] = [f for f in files if f.startswith("docs/research/")]
        return json.dumps(out, indent=1)
    path = r"docs/research(/[^/.\x00-\x1f][^/\x00-\x1f]*)+"
    matched(path, what, "a file of docs/research/")
    return explorer(f"{base}/contents/{urllib.parse.quote(what)}", *RAW)


def list_pull(it):
    if it.dry:
        return f"dry: would pull {LIST}"
    return run(("python3", NOTE, "pull", LIST), timeout=120).strip()


def list_push(it):
    if it.dry:
        return f"dry: would push {LIST}"
    return run(("python3", NOTE, "push", LIST), timeout=120).strip()


def on_explorer(url):
    # urlsplit drops a tab or newline and browsers read a backslash as a slash, so neither gets that far
    if not re.fullmatch(r"[!-\[\]-~]+", url):
        return False
    try:
        at = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    return at.scheme == "https" and at.netloc == EXPLORER_HOST


def capture(url):
    if not on_explorer(url):
        raise Refused(f"only pages of https://{EXPLORER_HOST}/ are opened")
    script = HERE / "cdp.mjs"
    if not script.exists():
        raise Fail(f"no {script}")
    with tempfile.TemporaryDirectory() as tmp:
        run(("node", script, url, f"{tmp}/p1"), timeout=60)
        text = Path(tmp, "p1.txt").read_text(encoding="utf-8")
        links = Path(tmp, "p1.links.txt").read_text(encoding="utf-8")
    if not on_explorer(text.partition("\n")[0]):
        raise Fail("the page went to another site, a sign-in most likely: not read")
    return f"{text}\n\nlinks:\n{links}"


def hold(it, number):
    matched(REQUEST, number, "a pull request number")
    if it.dry:
        return f"dry: would ask for changes on {REPO}#{number}"
    view = ("gh", "pr", "view", number, "-R", REPO, "--json", "headRefName,state")
    pr = json.loads(run(view))
    if pr["state"] != "OPEN" or not LANE.fullmatch(pr["headRefName"]):
        raise Refused(f"{REPO}#{number} is not an open pull request of this lane")
    run(
        (
            "gh",
            "pr",
            "review",
            number,
            "-R",
            REPO,
            "--request-changes",
            "--body",
            "held, not ready to merge yet",
        )
    )
    return f"held {REPO}#{number}"


def tasks(*args):
    argv = (*VERCEL, "tasks", CHANNEL, *args, "--label", "job=feedback", "--json")
    return [t["message"] for t in json.loads(run((*argv, *BOARD)))["tasks"]]


def task_of(request):
    matched(REQUEST, request, "a request id")
    found = tasks("--state", "all", "--label", f"key={request}")
    if not found:
        raise Fail(f"no task for request {request} on the board yet")
    want = {"job": "feedback", "repo": "ai-reports", "key": request}
    m = found[0]
    if (
        len(found) > 1
        or m["channel"] != CHANNEL
        or any(m["labels"].get(k) != v for k, v in want.items())
    ):
        raise Refused(f"the board's task is not request {request}: nothing written")
    matched(r"msg_[A-Za-z0-9_-]+", m["id"], "a task id")
    return m


def release(it, request):
    matched(REQUEST, request, "a request id")
    if it.dry:
        return f"dry: would release request {request}"
    task = task_of(request)
    if task["labels"].get("step"):
        return f"request {request} is released already"
    if task["task"]["state"] in ("completed", "failed", "canceled"):
        raise Refused(f"request {request} is {task['task']['state']}")
    label = (*VERCEL, "label", task["id"], "step=feedback", "--if-unset", "step")
    run((*label, *BOARD))
    return f"released request {request}"


def asking(rows, request):
    return [r for r in rows if request in r["requests"]]


def decline(it, request, note):
    matched(REQUEST, request, "a request id")
    note = " ".join(note.split())
    if not note or len(note) > 240:
        raise Refused("a note is 1 to 240 characters")
    found = leak(it, note, asking(it.rows(), request))
    if found:
        raise Refused(f"the note holds {found}: reword it")
    if it.dry:
        return f"dry: would decline request {request}: {note}"
    task = task_of(request)
    label = (*VERCEL, "label", task["id"], "status=declined", f"note={note}")
    run((*label, *BOARD))
    state = task["task"]["state"]
    if state not in ("completed", "canceled"):
        cancel = (*VERCEL, "tasks", "cancel", task["id"], f"declined: {note}")
        run((*cancel, *BOARD))
    finish(it, request, "declined")
    return f"declined request {request}, its task was {state}"


def finish(it, request, how):
    with it.lock():
        state = it.state()
        state["requests"].setdefault(request, {})["done"] = how
        it.save_state(state)
        rows = it.rows()
        for r in asking(rows, request):
            if r["status"] == "filed" and all(
                state["requests"].get(n, {}).get("done") for n in r["requests"]
            ):
                r["status"] = how
        it.save_rows(rows)


def item_of(state, rows, request):
    keys = [r["key"] for r in asking(rows, request)] + [f"request-{request}"]
    return next((k for k in keys if thread_of(state, k)), keys[0])


def pulls():
    fields = "number,state,isDraft,author,title,url,headRefName,headRefOid,mergedAt,mergeCommit"
    search = "head:factory/maint/ sort:created-desc"
    argv = ("gh", "pr", "list", "-R", REPO, "--state", "all", "--limit", "100")
    out = []
    for pr in json.loads(run((*argv, "--search", search, "--json", fields))):
        m = BRANCH.fullmatch(pr["headRefName"])
        if m:
            out.append({**pr, "origin": m[1], "request": m[2]})
    return out


def on_main(path):
    try:
        return run(("gh", "api", f"repos/{REPO}/contents/{path}?ref=main", *RAW))
    except Fail as exc:
        if "HTTP 404" in str(exc):
            return None
        raise


def literal(node):
    if isinstance(node, ast.Call):
        return ast.literal_eval(node.args[0])
    if isinstance(node, ast.Dict):
        pairs = zip(node.keys, node.values)
        return {ast.literal_eval(k): literal(v) for k, v in pairs if k}
    return ast.literal_eval(node)


# the gate's own rules, read off main so they never drift from what merges
def gate_rules():
    allowed = on_main("factory/maint/ask.json")
    if allowed is None:
        return None
    names = {"FIX", "ROUTED", "NEVER", "NEVER_FILES"}
    rules = {"paths": json.loads(allowed)["paths"]}
    for node in ast.parse(on_main("ci/automerge.py") or "").body:
        name = (
            getattr(node.targets[0], "id", "") if isinstance(node, ast.Assign) else ""
        )
        if isinstance(node, ast.Assign) and name in names:
            rules[name] = literal(node.value)
    if names - set(rules) or "ask" not in rules["FIX"]:
        raise Fail("ci/automerge.py on main does not read as expected")
    argv = ("gh", "variable", "list", "-R", REPO, "--json", "name,value")
    rules["vars"] = {v["name"]: v["value"] for v in json.loads(run(argv))}
    return rules


def outside(path, rules):
    if (
        path.startswith(rules["NEVER"])
        or path in rules["NEVER_FILES"]
        or re.search(rules["ROUTED"], path)
        or re.search(r"(?:^|/)\.{0,2}/", path)
    ):
        return f"{path} is always yours"
    for p in rules["paths"]:
        # a list's * is one folder's name
        pattern = re.escape(p).replace(r"\*", "[^/]+") + (".+" if p[-1:] == "/" else "")
        if re.fullmatch(pattern, path):
            return None
    return f"{path} is outside the list"


def waits(pr, rules, files):
    if pr["origin"] == "feedback":
        return "a store user wrote the request"
    if rules is None:
        return "no list yet"
    who = (pr["author"].get("login") or "").replace("app/", "").replace("[bot]", "")
    if not pr["author"].get("is_bot") or who != rules["vars"].get("FACTORY_APP"):
        return "the factory did not open it"
    if not re.fullmatch(rules["FIX"]["ask"], pr["headRefName"]):
        return "its branch is not one the gate knows"
    for path in files:
        why = outside(path, rules)
        if why:
            return why
    if not files:
        return "it changes no file"
    alone = {j.strip() for j in rules["vars"].get("FACTORY_MAINT", "").split(",")}
    return None if "ask" in alone else "asks do not merge alone yet"


def files_of(pr):
    q = ".[] | .filename, (.previous_filename // empty)"
    path = f"repos/{REPO}/pulls/{pr['number']}/files"
    return run(("gh", "api", "--paginate", path, "--jq", q)).splitlines()


def release_of(pr):
    out = json.loads(run(("gh", "api", "graphql", "-f", TAGS)))
    tags = []
    for node in out["data"]["repository"]["refs"]["nodes"]:
        at = node["target"].get("target") or node["target"]
        # main is linear, so a tag on a later commit holds this one
        if (
            at["oid"] == pr["mergeCommit"]["oid"]
            or at["committedDate"] > pr["mergedAt"]
        ):
            tags.append((at["committedDate"], node["name"]))
    return min(tags)[1] if tags else None


def say(it, text, item, key):
    out = tell(it, text, item, key)
    if it.dry:
        print(out, file=sys.stderr)
    return not it.dry


def tell_merged(it, pr, item):
    tag = release_of(pr)
    at = time.strptime(pr["mergedAt"], "%Y-%m-%dT%H:%M:%SZ")
    # the release runs for a while after the merge: one tell with its number beats two
    if not tag and time.time() - calendar.timegm(at) < RELEASE_WAIT:
        return
    out = f"out in {tag}" if tag else "in no release yet"
    text = (
        f"request {pr['request']}: {pr['url']} merged, {out}. "
        f"revert: gh pr revert {pr['number']} -R {REPO}"
    )
    if say(it, text, item, f"merged-{pr['number']}"):
        finish(it, pr["request"], "merged")


def tell_open(it, pr, item, rules):
    number = str(pr["number"])
    mine = it.state()["requests"].get(pr["request"], {}).get("prs", {}).get(number, {})
    failed = None
    files = []
    try:
        if pr["origin"] == "ask":
            if isinstance(rules, Fail):
                raise rules
            same = mine.get("head") == pr["headRefOid"]
            files = mine["files"] if same else files_of(pr)
        why = waits(pr, rules, files)
    except Fail as exc:
        # what was told last stands until the rules can be read again
        if mine:
            raise
        failed, why = exc, "what merges alone could not be read"
    said = (
        f"waits for you: {why}"
        if why
        else "merges alone once its checks and review pass. reply hold to stop it"
    )
    if said != mine.get("said"):
        text = f"request {pr['request']}: {pr['title']} {pr['url']} is open and {said}"
        head = pr["headRefOid"][:7]
        if not say(it, text, item, f"pr{number}-{head}-{digest(said)}"):
            return
    with it.lock():
        state = it.state()
        prs = state["requests"].setdefault(pr["request"], {}).setdefault("prs", {})
        head = "" if failed else pr["headRefOid"]
        prs[number] = {"head": head, "files": files, "said": said}
        it.save_state(state)
    if failed:
        raise failed


def track(it, step):
    state, rows = it.state(), it.rows()
    threads = [t["item"] for t in state["threads"].values()]
    ids = {n for r in rows for n in r["requests"]}
    ids |= {i[8:] for i in threads if re.fullmatch(r"request-\d+", i)}
    ids = {n for n in ids if not state["requests"].get(n, {}).get("done")}
    if not ids:
        return
    for m in step(tasks, "--state", "blocked") or []:
        request = m["labels"].get("key")
        if request in ids:
            why = (m["task"].get("blocked") or {}).get("reason") or "no reason given"
            text = f"request {request}: its run is blocked: {why}"
            key = f"blocked-{digest(m['id'] + why)}"
            step(say, it, text, item_of(it.state(), rows, request), key)
    prs = [p for p in step(pulls) or [] if p["request"] in ids]
    live = [p for p in prs if p["state"] == "OPEN" and not p["isDraft"]]
    rules = None
    if any(p["origin"] == "ask" for p in live):
        try:
            rules = gate_rules()
        except Fail as exc:
            rules = exc
    for pr in live:
        step(tell_open, it, pr, item_of(it.state(), rows, pr["request"]), rules)
    for pr in prs:
        if pr["state"] == "MERGED":
            step(tell_merged, it, pr, item_of(it.state(), rows, pr["request"]))


def last_good(gate):
    for ln in reversed(load(engine.home(gate) / "ticks.jsonl", [])):
        # a run that could not read slack still exits well: only its answer says so
        if ln.get("ok") and GATE_READ.fullmatch(ln.get("result") or ""):
            return ln["start"]
    return 0


def gate_alive(it):
    now, gate = time.time(), f"{it.name}-gate"
    with it.lock():
        state = it.state()
        w = state["watch"]
        if now - w.get("at", 0) > ASLEEP:
            w["awake"] = now
        w["at"] = now
        it.save_state(state)
    if gate not in engine.instances():
        return
    good = last_good(gate)
    if now - max(good, w["awake"]) > GATE_QUIET:
        since = f"since {engine.stamp(good)}" if good else "yet"
        text = f"the Slack reader {gate} has had no good run {since}. nothing new is read until it runs"
        say(it, text, "", f"gate-{int(good)}")


def watch(it):
    UNTIL["at"] = time.monotonic() + WATCH_SECONDS
    errors = []

    def step(fn, *args):
        try:
            return fn(*args)
        except Fail as exc:
            errors.append(str(exc))
        # pylint: disable-next=broad-exception-caught
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{fn.__name__}: {type(exc).__name__}")
        return None

    waiting = step(unhandled, it) or []
    step(gate_alive, it)
    step(track, it, step)
    UNTIL["at"] = 0.0
    with it.lock():
        state = it.state()
        # a fault that lasts is logged once, not every pass
        for e in sorted(set(errors) - set(state["watch"].get("errors", []))):
            engine.log(it.name, f"intake: {e}")
        state["watch"]["errors"] = sorted(set(errors))
        it.save_state(state)
    return f"{len(waiting)} new from the owner in home: run replies" if waiting else ""


def text_in(it, a):
    if not a.file:
        return sys.stdin.read()
    path = it.dir / "in.txt"
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise Refused(f"no {path}: write the text there first") from None
    path.unlink()
    return text


def default_instance():
    # the engine runs a tick in its instance's state dir, so a scratch instance that forgets the flag stays dry
    here = Path.cwd()
    if here.parent == engine.BASE.resolve():
        return re.sub(r"-gate$", "", here.name)
    return DEFAULT


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Refused(f"{self.prog}: {message}")


def parser():
    p = Parser(prog="slack_intake.py")
    p.add_argument("--instance")
    sub = p.add_subparsers(dest="cmd", required=True)

    def command(name, about, *args):
        c = sub.add_parser(name, help=about)
        for a in args:
            c.add_argument(a)
        return c

    def takes_text(c):
        # a message's own text in a heredoc could end it and run its next line
        c.add_argument("--file", action="store_true", help="in.txt, once, not stdin")

    command("conversations", "each conversation, its cursor and its 7-day parents")
    c = command("seen", "the ts not read yet, oldest first", "conversation")
    c.add_argument("ts", nargs="+")
    c.add_argument("--thread", default="")
    takes_text(command("add", "ledger rows from JSON, one object or a list"))
    c = command("settle", "how a row ended", "key")
    c.add_argument("status", choices=SETTLED)
    c.add_argument("--request", default="")
    c.add_argument("--row", default="")
    c = command("cursor", "move a cursor forward", "conversation", "ts")
    c.add_argument("--thread", default="")
    command("open", "the rows not finished, one JSON a line")
    c = command("tell", "post a text to home, in the item's thread, once a key")
    takes_text(c)
    c.add_argument("--item", default="")
    c.add_argument("--key", default="")
    command("replies", "the owner's replies in home not handled yet")
    command(
        "handled",
        "the owner's replies in a thread up to ts are dealt with",
        "thread",
        "ts",
    )
    command("watch", "tell what changed, print one line when the owner replied")
    command("wake", "queue the tick", "count")
    c = command("check-text", "refuse a text that gives away its messages' source")
    c.add_argument("key", nargs="+")
    takes_text(c)
    c = command("explorer-prs", "merged pull requests, one's body, a research file")
    c.add_argument("what", nargs="?", default="")
    command("list-pull", "refresh the running list from Notion")
    command("list-push", "send the running list to Notion")
    command("capture", "the text and links of an explorer page", "url")
    command("hold", "ask for changes on a pull request", "number")
    command("release", "let the factory run a request", "request")
    command("decline", "decline a request and cancel its task", "request", "note")
    return p


def dispatch(it, a):
    return {
        "conversations": lambda: conversations(it),
        "seen": lambda: seen(it, a.conversation, a.ts, a.thread),
        "add": lambda: add(it, text_in(it, a)),
        "settle": lambda: settle(it, a.key, a.status, a.request, a.row),
        "cursor": lambda: cursor(it, a.conversation, a.ts, a.thread),
        "open": lambda: open_rows(it),
        "tell": lambda: tell(it, text_in(it, a), a.item, a.key),
        "replies": lambda: json.dumps(unhandled(it), indent=1),
        "handled": lambda: handled(it, a.thread, a.ts),
        "watch": lambda: watch(it),
        "wake": lambda: wake(it, a.count),
        "check-text": lambda: check_text(it, a.key, text_in(it, a)),
        "explorer-prs": lambda: explorer_prs(a.what),
        "list-pull": lambda: list_pull(it),
        "list-push": lambda: list_push(it),
        "capture": lambda: capture(a.url),
        "hold": lambda: hold(it, a.number),
        "release": lambda: release(it, a.request),
        "decline": lambda: decline(it, a.request, a.note),
    }[a.cmd]()


def main(argv=None):
    try:
        a = parser().parse_args(argv)
        out = dispatch(Intake(a.instance or default_instance()), a)
    except Fail as exc:
        print(" ".join(str(exc).split()), file=sys.stderr)
        return exc.code
    # pylint: disable-next=broad-exception-caught
    except Exception as exc:  # noqa: BLE001
        print(f"slack_intake: {type(exc).__name__}", file=sys.stderr)
        return 1
    if out:
        print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
