#!/usr/bin/env python3
import fcntl
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import vault_sync  # pylint: disable=wrong-import-position
from vault_sync import note, notion_docs  # pylint: disable=wrong-import-position

STATE = vault_sync.CARDS_STATE
GIANTMEM = os.environ.get("GIANTMEM_BIN", "~/.local/bin/giantmem")
KEYCHAIN = "session-cards"
BATCH = 100
MAX_LINKS = 500
FIELDS = (
    "session_id",
    "provider",
    "project",
    "worktree",
    "branch",
    "topic",
    "summary",
    "resume",
    "first_ts",
    "last_ts",
)
HELD = "Summary held back: it matched a credential pattern."


class PushError(Exception):
    pass


def session_days(today):
    lines = [
        (day, line)
        for day, found in vault_sync.day_files(today)
        for name in vault_sync.DAY_SECTIONS
        for line in found[name]
    ]
    days = {}
    for day, line in lines:
        for sid in vault_sync.SESSION_ID.findall(line):
            days.setdefault(sid, set()).add(day)
    # a link line holds only the first 8 characters
    short = {sid[:8]: sid for sid in days}
    for day, line in lines:
        found = re.search(r" · s:(\w{8})$", line)
        if found and found[1] in short:
            days[short[found[1]]].add(day)
    return {sid: sorted(found) for sid, found in days.items()}


def rows(ids):
    if not ids:
        return []
    try:
        out = subprocess.run(
            [str(Path(GIANTMEM).expanduser()), "session", "card", *ids],
            capture_output=True,
            text=True,
            timeout=120,
            check=True,
        )
        return json.loads(out.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        detail = (getattr(exc, "stderr", "") or str(exc)).strip()
        raise PushError(f"giantmem session card: {detail[-200:]}") from exc


def link(raw):
    kind, target, label = raw["kind"], raw["target"], raw.get("label", "")
    if kind not in ("vault", "handoff"):
        web = kind in ("mr", "artifact") and target.startswith("https://")
        return {"kind": kind, "label": label or target, "url": target if web else None}
    path = Path(target)
    # a note that is gone cannot show that it was not a security note
    if not path.is_file() or note.fm_value(path, "area") == "security":
        return None
    rel = target.rsplit("/areas/", 1)[-1]
    if kind == "handoff":
        return {"kind": kind, "label": rel, "url": None}
    page = note.fm_value(path, "notion") or note.fm_value(path, "artifact_hub")
    if page.startswith("https://"):
        return {"kind": kind, "label": label or path.stem, "url": page}
    return {"kind": kind, "label": rel, "url": None}


def card(row, days, secrets):
    out = {k: "" if secrets(row[k]) else row[k] for k in FIELDS}
    out["days"] = days
    if secrets(row["summary"]):
        out["summary"] = HELD
    # the app refuses a card without a project
    out["project"] = out["project"] or "unknown"
    links = [link(raw) for raw in row["links"]]
    out["links"] = [
        x for x in links if x and not secrets(f"{x['label']}\n{x['url'] or ''}")
    ][:MAX_LINKS]
    return out


def place_handoffs(cards):
    found = [x for c in cards for x in c["links"] if x["kind"] == "handoff"]
    if not found:
        return
    source = notion_docs.gate().config()["handoffs"]
    pages = {
        vault_sync.plain(p, "Path"): p["id"].replace("-", "")
        for p in vault_sync.listed(source, "Path")
    }
    for x in found:
        if x["label"] in pages:
            x["url"] = f"https://app.notion.com/p/{pages[x['label']]}"


def token():
    try:
        return subprocess.run(
            ["security", "find-generic-password", "-s", KEYCHAIN, "-w"],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        raise PushError(f"no `{KEYCHAIN}` token in the keychain") from exc


def post(base, cards):
    req = urllib.request.Request(
        f"{base}/api/cards",
        data=json.dumps({"cards": cards}).encode(),
        headers={
            "Authorization": f"Bearer {token()}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            if json.load(resp).get("saved") != len(cards):
                raise PushError("the app did not confirm every card")
    except urllib.error.HTTPError as exc:
        try:
            answer = json.load(exc)
            index = answer.get("index")
            where = "" if index is None else f" ({cards[index]['session_id']})"
            detail = f"{answer.get('error', '')}{where}"
        except (ValueError, AttributeError, LookupError, TypeError):
            detail = ""
        raise PushError(f"HTTP {exc.code} {detail}".strip()) from exc
    except (OSError, ValueError, AttributeError) as exc:
        raise PushError(str(exc)) from exc


def load(name):
    try:
        found = json.loads((STATE / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def store(name, value):
    part = STATE / f"{name}.part"
    part.write_text(json.dumps(value), encoding="utf-8")
    part.replace(STATE / name)


def due(now):
    days = session_days(vault_sync.dt.datetime.fromtimestamp(now).astimezone().date())
    secrets = notion_docs.gate().secrets
    pushed, keep, changed = load("pushed.json"), {}, []
    for row in rows(sorted(days)):
        one = card(row, days[row["session_id"]], secrets)
        rev = notion_docs.digest(json.dumps(one, sort_keys=True))
        if pushed.get(one["session_id"]) == rev:
            keep[one["session_id"]] = rev
        else:
            changed.append((rev, one))
    place_handoffs([one for _, one in changed])
    return keep, changed


def push(base, now):
    keep, changed = due(now)
    for start in range(0, len(changed), BATCH):
        batch = changed[start : start + BATCH]
        post(base, [one for _, one in batch])
        keep.update((one["session_id"], rev) for rev, one in batch)
        store("pushed.json", keep)
    return len(changed)


def run(now, dry=False):
    base = notion_docs.gate().config().get("cards")
    if dry:
        return json.dumps(
            {"cards": [one for _, one in due(now)[1]]}, indent=1, ensure_ascii=False
        )
    if not base:
        return "off: no `cards` in config/notion-docs.json"
    STATE.mkdir(parents=True, exist_ok=True)
    with open(STATE / "lock", "w", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            sent = push(base.rstrip("/"), now)
        except (PushError, notion_docs.NotionError, OSError) as exc:
            store(
                "status.json",
                {"ok_at": load("status.json").get("ok_at"), "error": str(exc)},
            )
            return f"failed: {exc}"
        store("status.json", {"ok_at": now, "error": None})
    return f"sent {sent}"


def main():
    if "--run" not in sys.argv and "--dry-run" not in sys.argv:
        sys.exit("usage: session_cards.py --run | --dry-run")
    if not vault_sync.is_live():
        sys.exit(f"{note.vault()} is not the vault in config/notion-docs.json")
    print(run(time.time(), dry="--dry-run" in sys.argv))


if __name__ == "__main__":
    main()
