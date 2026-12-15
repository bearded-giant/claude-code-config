#!/usr/bin/env python3
# usage: lane_tasks.py --print <tmux session> | --once [--force] | --loop <seconds>
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config" / "overwatch.json"
STATE = Path(
    os.environ.get("OVERWATCH_STATE")
    or Path.home() / ".local" / "state" / "claude-overwatch"
)
START, END = "<!-- lane-tasks:start -->", "<!-- lane-tasks:end -->"
BOX = re.compile(r"^(\s*)- \[([ xX])\] (.*)$")
ITEM = re.compile(r"^\[([ ~])\] (.*?)\s*\[id:([^\]]+)\]\s*$")
TAG = re.compile(r"\s*\[(wt|feat):([^\]]*)\]")
LIST_TTL = 60
FACTS_TTL = 60
_lists_cache: dict = {}
_facts_cache: dict = {}
_tag_cache: dict = {}
SHOW_OPEN = 6


def run(*args, cwd=None, timeout=60):
    try:
        r = subprocess.run(
            list(args),
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc)
    return r.returncode, (r.stdout + r.stderr).strip()


def log(msg):
    STATE.mkdir(parents=True, exist_ok=True)
    with open(STATE / "events.log", "a", encoding="utf-8") as fh:
        fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")


def config():
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def panes(session):
    fmt = "#{window_name}\t#{pane_current_path}\t#{@claude_session_id}\t#{@claude_state}\t#{@claude_ctx}"
    _, out = run("tmux", "list-panes", "-s", "-t", session, "-F", fmt)
    rows = []
    for line in out.splitlines():
        parts = (line.split("\t") + [""] * 5)[:5]
        if parts[2]:
            rows.append(dict(zip(("window", "path", "sid", "state", "ctx"), parts)))
    return rows


def feature_of(path):
    rc, root = run("git", "-C", path, "rev-parse", "--show-toplevel")
    if rc:
        return None
    try:
        feats = json.loads(
            (Path(root) / ".giantmem" / "features" / "features.json").read_text(
                encoding="utf-8"
            )
        )
    except (OSError, ValueError):
        return None
    _, branch = run("git", "-C", path, "rev-parse", "--abbrev-ref", "HEAD")
    live = {
        k: v
        for k, v in feats.items()
        if isinstance(v, dict) and v.get("status") == "in_progress"
    }
    name = next((k for k, v in live.items() if v.get("branch") == branch), None)
    if name is None and len(live) == 1:
        name = next(iter(live))
    if name is None:
        return None
    tasks = Path(root) / ".giantmem" / "features" / name / "tasks.md"
    return (Path(root).name, name, tasks) if tasks.exists() else None


def summarize(tasks):
    done, open_ = 0, []
    for line in tasks.read_text(encoding="utf-8").splitlines():
        m = BOX.match(line)
        if not m:
            continue
        if m.group(2) == " ":
            text = m.group(3).strip()
            open_.append(text if len(text) <= 110 else text[:107] + "...")
        else:
            done += 1
    return done, open_


def prime():
    import importlib.util  # pylint: disable=import-outside-toplevel

    spec = importlib.util.spec_from_file_location(
        "doit_session_prime", ROOT / "hooks" / "doit_session_prime.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def parse_items(text):
    items = []
    for line in text.splitlines():
        m = ITEM.match(line)
        if not m:
            continue
        tags = dict(TAG.findall(m.group(2)))
        label = TAG.sub("", m.group(2)).strip()
        items.append(
            {
                "active": m.group(1) == "~",
                "label": label,
                "wt": tags.get("wt", ""),
                "feat": tags.get("feat", ""),
                "claude": "claude:" in label,
            }
        )
    return items


def list_items(name, now=None):
    now = now or time.time()
    hit = _lists_cache.get(name)
    if hit and now - hit[0] < LIST_TTL:
        return hit[1], hit[2]
    raw = ""
    for flt in ("in_progress", "pending"):
        _, out = run(
            "doit", "call", "list_todos", json.dumps({"list": name, "filter": flt})
        )
        raw += out + "\n"
    seen, items = set(), []
    for it in parse_items(raw):
        key = (it["label"], it["wt"])
        if key not in seen:
            seen.add(key)
            items.append(it)
    _lists_cache[name] = (now, items, hashlib.sha1(raw.encode()).hexdigest())
    return items, _lists_cache[name][2]


def lists_view(session):
    view = {"sessions": [], "yours": [], "sig": ""}
    p_ = prime()
    by_root, sigs, lists_seen = {}, [], set()
    for pane in panes(session):
        root = p_.git_root(pane["path"])
        if not root:
            continue
        if root not in by_root:
            found = feature_of(pane["path"])
            feature = found[1] if found else ""
            name, wt = p_.list_name(root), p_.worktree_name(root)
            items, sig = list_items(name)
            if name not in lists_seen:
                lists_seen.add(name)
                sigs.append(sig)
                view["yours"] += [(name, it) for it in items if not it["claude"]]
            mine = [
                it
                for it in items
                if it["wt"] == wt or (feature and it["feat"] == feature)
            ]
            active = "; ".join(it["label"] for it in mine if it["active"])
            by_root[root] = {
                "list": name,
                "wt": wt,
                "active": active,
                "count": len(mine),
            }
        view["sessions"].append({**pane, **by_root[root]})
    view["sig"] = "".join(sigs)
    return view


def local_time(iso):
    from datetime import datetime  # pylint: disable=import-outside-toplevel

    try:
        utc = iso.replace("Z", "+00:00")
        return datetime.fromisoformat(utc).astimezone().strftime("%m-%d %H:%M")
    except (AttributeError, ValueError):
        return ""


def release_of(checkout, sha):
    if not sha:
        return ""
    if sha in _tag_cache:
        return _tag_cache[sha]
    _, out = run("git", "-C", checkout, "tag", "--contains", sha, "--sort=v:refname")
    tag = out.splitlines()[0] if out and not out.startswith("error") else ""
    if tag:
        _tag_cache[sha] = tag
    return tag


def branch_windows(checkout, session_panes):
    _, out = run("git", "-C", checkout, "worktree", "list", "--porcelain")
    path, by_branch = "", {}
    for line in out.splitlines():
        if line.startswith("worktree "):
            path = line[9:]
        elif line.startswith("branch refs/heads/"):
            by_branch[line[18:]] = path
    windows = {}
    for branch, wt_path in by_branch.items():
        hit = next(
            (p["window"] for p in session_panes if p["path"].startswith(wt_path)), ""
        )
        windows[branch] = hit or Path(wt_path).name
    return windows


def facts(cfg, session_panes, now=None):
    now = now or time.time()
    key = json.dumps(cfg.get("repos", []), sort_keys=True)
    hit = _facts_cache.get(key)
    if hit and now - hit[0] < FACTS_TTL:
        return hit[1]
    fx: dict = {"prod": [], "open": [], "merged": []}
    for repo in cfg.get("repos", []):
        slug, checkout = repo["slug"], repo.get("checkout", "")
        name = slug.split("/")[-1]
        if repo.get("healthz"):
            _, out = run("curl", "-s", "-m", "8", repo["healthz"])
            try:
                fx["prod"].append((name, json.loads(out).get("version", "?")))
            except ValueError:
                fx["prod"].append((name, "unreachable"))
        if checkout:
            run("git", "-C", checkout, "fetch", "-q", "--tags", "origin")
        windows = branch_windows(checkout, session_panes) if checkout else {}
        _, out = run(
            "gh",
            "pr",
            "list",
            "-R",
            slug,
            "--state",
            "open",
            "--json",
            "number,title,isDraft,mergeStateStatus,headRefName,updatedAt",
        )
        try:
            for pr in json.loads(out or "[]"):
                state = ("draft, " if pr["isDraft"] else "") + pr[
                    "mergeStateStatus"
                ].lower()
                fx["open"].append(
                    {
                        "ref": f"{name}#{pr['number']}",
                        "url": f"https://github.com/{slug}/pull/{pr['number']}",
                        "title": pr["title"],
                        "lane": windows.get(pr["headRefName"], pr["headRefName"]),
                        "state": state,
                        "updated": local_time(pr["updatedAt"]),
                    }
                )
        except (ValueError, KeyError, TypeError):
            pass
        _, out = run(
            "gh",
            "pr",
            "list",
            "-R",
            slug,
            "--state",
            "merged",
            "--limit",
            "8",
            "--json",
            "number,title,mergedAt,mergeCommit",
        )
        try:
            for pr in json.loads(out or "[]"):
                sha = (pr.get("mergeCommit") or {}).get("oid", "")
                fx["merged"].append(
                    {
                        "ref": f"{name}#{pr['number']}",
                        "url": f"https://github.com/{slug}/pull/{pr['number']}",
                        "title": pr["title"],
                        "merged": local_time(pr["mergedAt"]),
                        "release": release_of(checkout, sha) if checkout else "",
                    }
                )
        except (ValueError, KeyError, TypeError):
            pass
    fx["sig"] = hashlib.sha1(json.dumps(fx, sort_keys=True).encode()).hexdigest()
    _facts_cache[key] = (now, fx)
    return fx


def lanes(session):
    seen, rows = set(), []
    for p in panes(session):
        found = feature_of(p["path"])
        if not found or found[2] in seen:
            continue
        seen.add(found[2])
        worktree, feature, tasks = found
        done, open_ = summarize(tasks)
        rows.append(
            {
                "window": p["window"],
                "worktree": worktree,
                "feature": feature,
                "tasks": tasks,
                "mtime": tasks.stat().st_mtime,
                "done": done,
                "open": open_,
            }
        )
    return rows


def render(rows, view=None, fx=None):
    out = [
        START,
        "## Now",
        "",
        (
            "Rebuilt by the overwatch loop from production, GitHub, tmux, each lane's `tasks.md` "
            f"and its doit list whenever one of them changes. Read {time.strftime('%H:%M')} ET."
        ),
    ]
    if fx and fx["prod"]:
        out += [
            "",
            "Production: "
            + "; ".join(f"`{n}` runs `{v}`" for n, v in fx["prod"])
            + ".",
        ]
    if view and view["sessions"]:
        out += [
            "",
            "### Sessions",
            "",
            "| Window | Worktree | State | Context left | In progress (doit) | Open items |",
            "|---|---|---|---|---|---|",
        ]
        for r in view["sessions"]:
            active = r["active"] or ("none" if r["count"] else "")
            out.append(
                f"| `{r['window']}` | `{r['wt']}` | {r['state']} | {r['ctx']} | {active} | {r['count']} |"
            )
    if fx:
        out += ["", "### Open PRs", ""]
        if fx["open"]:
            out += ["| PR | Lane | State | Updated |", "|---|---|---|---|"]
            out += [
                f"| [{p['ref']}]({p['url']}) {p['title']} | `{p['lane']}` | {p['state']} | {p['updated']} |"
                for p in fx["open"]
            ]
        else:
            out.append("None.")
        if fx["merged"]:
            out += [
                "",
                "### Merged lately",
                "",
                "| PR | Merged | Release |",
                "|---|---|---|",
            ]
            out += [
                f"| [{p['ref']}]({p['url']}) {p['title']} | {p['merged']} | {p['release'] or 'not released yet'} |"
                for p in fx["merged"]
            ]
    out += [
        "",
        "### Feature tasks",
        "",
        "| Lane | Feature | Done | Open | Last change |",
        "|---|---|---|---|---|",
    ]
    for r in rows:
        changed = time.strftime("%m-%d %H:%M", time.localtime(r["mtime"]))
        out.append(
            f"| `{r['window']}` | `{r['feature']}` | {r['done']} | {len(r['open'])} | {changed} |"
        )
    for r in rows:
        if not r["open"]:
            continue
        out += ["", f"**{r['feature']}**, open:", ""]
        out += [f"- {t}" for t in r["open"][:SHOW_OPEN]]
        if len(r["open"]) > SHOW_OPEN:
            out.append(f"- and {len(r['open']) - SHOW_OPEN} more in `{r['tasks']}`")
    if view and view["yours"]:
        out += ["", "### Yours on the lists", ""]
        out += [
            f"- `{name}`: {it['label']}" + (f" (`{it['wt']}`)" if it["wt"] else "")
            for name, it in view["yours"]
        ]
    out.append(END)
    return "\n".join(out)


def write_section(note, section):
    text = Path(note).read_text(encoding="utf-8")
    if START in text and END in text:
        head, rest = text.split(START, 1)
        tail = rest.split(END, 1)[1]
        new = head + section + tail
    else:
        at = text.find("\n## ")
        new = (
            text[:at] + "\n\n" + section + "\n" + text[at:]
            if at != -1
            else text + "\n\n" + section + "\n"
        )
    if new != text:
        Path(note).write_text(new, encoding="utf-8")
        return True
    return False


def rev_of(note):
    m = re.search(
        r"^artifact_hub_note_rev:\s*(\d+)",
        Path(note).read_text(encoding="utf-8"),
        re.MULTILINE,
    )
    return int(m.group(1)) if m else 0


def publish(name, cfg):
    note = cfg["note"]
    rev = rev_of(note) + 1
    STATE.mkdir(parents=True, exist_ok=True)
    html = STATE / f"{name}.html"
    home = str(Path.home())
    steps = [
        (
            [
                "python3",
                f"{home}/.claude/skills/claude-artifact/scripts/build_doc.py",
                note,
                "--out",
                str(html),
                "--rev",
                str(rev),
                "--hub",
                "--note",
                "--eyebrow",
                cfg["eyebrow"],
            ],
            None,
        ),
        (
            [
                "pnpm",
                "--silent",
                "--filter",
                "art",
                "art",
                "publish",
                str(html),
                "--title",
                cfg["title"],
                "--slug",
                cfg["slug"],
                "--label",
                f"Rev {rev}",
                "--collection",
                cfg["collection"],
                "--json",
            ],
            f"{home}/dev/ai/artifact-publish",
        ),
        (
            [
                "python3",
                f"{home}/.claude/skills/obsidian-note/scripts/note.py",
                "link",
                note,
                "--hub-note",
                "--url",
                cfg["url"],
                "--rev",
                str(rev),
                "--log",
                "Now section rebuilt by the overwatch loop",
            ],
            None,
        ),
    ]
    for cmd, cwd in steps:
        rc, out = run(*cmd, cwd=cwd, timeout=180)
        if rc:
            log(f"{name} publish failed at {cmd[1]}: {out[-300:]}")
            return False
    log(f"{name} published rev {rev}")
    return True


def load_state(name):
    try:
        return json.loads((STATE / f"{name}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(name, st):
    STATE.mkdir(parents=True, exist_ok=True)
    (STATE / f"{name}.json").write_text(json.dumps(st), encoding="utf-8")


def signature(rows):
    raw = json.dumps(
        [(r["window"], str(r["tasks"]), r["mtime"]) for r in rows], sort_keys=True
    )
    return hashlib.sha1(raw.encode()).hexdigest()


def sessions_sig(view):
    raw = json.dumps(
        [(r["window"], r["state"], r["active"], r["count"]) for r in view["sessions"]]
    )
    return hashlib.sha1(raw.encode()).hexdigest()


def once(force=False):
    for name, cfg in config().items():
        st = load_state(name)
        rows = lanes(cfg.get("tmux_session", name))
        session = cfg.get("tmux_session", name)
        view = lists_view(session)
        fx = facts(cfg, panes(session))
        sig = signature(rows) + view["sig"] + fx["sig"] + sessions_sig(view)
        if sig != st.get("sig") or force:
            # force also carries hand edits outside the section
            if write_section(cfg["note"], render(rows, view, fx)) or force:
                st["pending"] = True
                log(f"{name} now section rebuilt ({len(rows)} lanes)")
            st["sig"] = sig
        gap = int(cfg.get("min_publish_gap", 300))
        due = st.get("pending") and (
            force or time.time() - st.get("published", 0) >= gap
        )
        if due and publish(name, cfg):
            st["pending"] = False
            st["published"] = time.time()
        save_state(name, st)


def loop(seconds):
    STATE.mkdir(parents=True, exist_ok=True)
    pidfile = STATE / "loop.pid"
    try:
        os.kill(int(pidfile.read_text()), 0)
        print("lane_tasks loop already running")
        return
    except (OSError, ValueError):
        pidfile.write_text(str(os.getpid()))
    log(f"loop started, every {seconds}s")
    while True:
        try:
            once()
        # pylint: disable-next=broad-exception-caught
        except Exception as exc:  # noqa: BLE001
            log(f"once error {exc!r}")
        time.sleep(seconds)


def main():
    args = sys.argv[1:]
    if args[:1] == ["--print"] and len(args) > 1:
        rows = lanes(args[1])
        cfg = next(
            (c for c in config().values() if c.get("tmux_session") == args[1]), {}
        )
        print(render(rows, lists_view(args[1]), facts(cfg, panes(args[1]))))
    elif args[:1] == ["--once"]:
        once(force="--force" in args)
    elif args[:1] == ["--loop"]:
        loop(int(args[1]) if len(args) > 1 else 20)
    else:
        print(
            "usage: lane_tasks.py --print <tmux session> | --once [--force] | --loop <seconds>"
        )


if __name__ == "__main__":
    main()
