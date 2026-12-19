#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

STATE_DIR = Path(os.environ.get("TMPDIR", "/tmp")) / "claude-babysit-poll"
MAX_IDLE = 6
REPEAT_WINDOW = 60
AGE_MARK = 15 * 60
BASE_BRANCHES = {"main", "master", "stage", ""}

GL_URL = re.compile(r"https?://([^/]+)/(.+?)/-/merge_requests/(\d+)")
GH_URL = re.compile(r"https?://github\.com/([^/]+)/([^/]+)/pull/(\d+)")
REMOTE = re.compile(r"(?:\w+://)?(?:[^@/]+@)?([^:/]+)(?::\d+)?[:/](.+?)(?:\.git)?/?$")

GH_FIELDS = (
    "number state isDraft headRefOid createdAt reviewDecision body mergeable"
    " reviews(last:50){nodes{id state}}"
    " comments(last:100){nodes{id updatedAt}}"
    " reviewThreads(first:100){nodes{id isResolved comments(last:1){nodes{id updatedAt}}}}"
    " commits(last:1){nodes{commit{statusCheckRollup{state}}}}"
)
GH_BY_BRANCH = (
    "query($o:String!,$r:String!,$b:String!){repository(owner:$o,name:$r)"
    "{pullRequests(headRefName:$b,states:OPEN,first:2){nodes{FIELDS}}}}"
)
GH_BY_NUMBER = (
    "query($o:String!,$r:String!,$n:Int!){repository(owner:$o,name:$r)"
    "{pullRequest(number:$n){FIELDS}}}"
)


def run(*cmd: str, cwd: str | None = None) -> str:
    out = subprocess.run(
        cmd, cwd=cwd, capture_output=True, text=True, timeout=60, check=False
    )
    if out.returncode:
        tail = (out.stderr or out.stdout).strip().splitlines()[-1:] or ["failed"]
        raise RuntimeError(f"{cmd[0]} {cmd[1]}: {tail[0]}")
    return out.stdout


def digest(obj) -> str:
    return hashlib.sha1(json.dumps(obj, sort_keys=True).encode()).hexdigest()[:12]


def aged(created_at: str) -> bool:
    created = datetime.fromisoformat(created_at)
    return (datetime.now(UTC) - created).total_seconds() >= AGE_MARK


def json_pages(text: str) -> list:
    dec, i, items = json.JSONDecoder(), 0, []
    text = text.strip()
    while i < len(text):
        page, i = dec.raw_decode(text, i)
        items.extend(page)
        while i < len(text) and text[i].isspace():
            i += 1
    return items


def remote(path: str, name: str) -> tuple[str, str] | None:
    try:
        url = run("git", "-C", path, "remote", "get-url", name).strip()
    except RuntimeError:
        return None
    m = REMOTE.match(url)
    return (m.group(1), m.group(2)) if m else None


def targets(arg: str) -> tuple[list[tuple], dict]:
    if m := GL_URL.match(arg):
        return [("gitlab", m.group(1), m.group(2), int(m.group(3)), None)], {}
    if m := GH_URL.match(arg):
        return [("github", m.group(1), m.group(2), int(m.group(3)), None)], {}
    path = arg or os.getcwd()
    branch = run("git", "-C", path, "branch", "--show-current").strip()
    local = {
        "branch": branch,
        "dirty": bool(run("git", "-C", path, "status", "--porcelain").strip()),
    }
    if branch in BASE_BRANCHES:
        return [], local
    found = []
    origin = remote(path, "origin")
    if origin and "gitlab" in origin[0]:
        found.append(("gitlab", origin[0], origin[1], None, branch))
    for rem in (origin, remote(path, "github")):
        if rem and rem[0] == "github.com" and not rem[1].startswith("bearded-giant/"):
            owner, repo = rem[1].split("/", 1)
            if ("github", owner, repo, None, branch) not in found:
                found.append(("github", owner, repo, None, branch))
    return found, local


def gitlab(host: str, project: str, iid: int | None, branch: str | None):
    enc = quote(project, safe="")
    name = project.rsplit("/", 1)[-1]

    def api(path: str, *flags: str) -> str:
        return run("glab", "api", "--hostname", host, *flags, path)

    if iid is None:
        mrs = json.loads(
            api(
                f"projects/{enc}/merge_requests?state=opened"
                f"&source_branch={quote(branch or '', safe='')}"
            )
        )
        if len(mrs) != 1:
            return f"{name}:{branch}", {"open": sorted(m["iid"] for m in mrs)}
        iid = mrs[0]["iid"]
    mr = json.loads(api(f"projects/{enc}/merge_requests/{iid}"))
    discussions = json_pages(
        api(
            f"projects/{enc}/merge_requests/{iid}/discussions?per_page=100",
            "--paginate",
        )
    )
    threads = sorted(
        (d["id"], notes)
        for d in discussions
        if (
            notes := [
                (n["id"], n.get("updated_at"), n.get("resolved"))
                for n in d.get("notes", [])
                if not n.get("system")
            ]
        )
    )
    return f"{name}!{iid}", {
        "state": mr.get("state"),
        "draft": mr.get("draft"),
        "sha": (mr.get("sha") or "")[:10],
        "ci": (mr.get("head_pipeline") or {}).get("status"),
        "conflict": bool(mr.get("has_conflicts")),
        "babysit_ok": "[babysit-ok]" in (mr.get("description") or ""),
        "aged": aged(mr["created_at"]),
        "threads": digest(threads),
    }


def github(owner: str, repo: str, number: int | None, branch: str | None):
    query, arg = (
        (GH_BY_BRANCH.replace("FIELDS", GH_FIELDS), ["-f", f"b={branch}"])
        if number is None
        else (GH_BY_NUMBER.replace("FIELDS", GH_FIELDS), ["-F", f"n={number}"])
    )
    data = json.loads(
        run(
            "gh",
            "api",
            "graphql",
            "-f",
            f"query={query}",
            "-f",
            f"o={owner}",
            "-f",
            f"r={repo}",
            *arg,
        )
    )["data"]["repository"]
    if number is None:
        prs = data["pullRequests"]["nodes"]
        if len(prs) != 1:
            return f"{repo}:{branch}", {"open": sorted(p["number"] for p in prs)}
        pr = prs[0]
    else:
        pr = data["pullRequest"]
    commits = pr["commits"]["nodes"]
    rollup = (commits[0]["commit"].get("statusCheckRollup") or {}) if commits else {}
    activity = [
        pr["reviews"]["nodes"],
        pr["comments"]["nodes"],
        pr["reviewThreads"]["nodes"],
    ]
    return f"{repo}#{pr['number']}", {
        "state": pr["state"],
        "draft": pr["isDraft"],
        "sha": pr["headRefOid"][:10],
        "ci": rollup.get("state"),
        # UNKNOWN while GitHub recomputes after a push reads as no conflict, so it never flips the fingerprint on its own
        "conflict": pr.get("mergeable") == "CONFLICTING",
        "review": pr.get("reviewDecision"),
        "aged": aged(pr["createdAt"]),
        "body": digest(pr.get("body") or ""),
        "threads": digest(activity),
    }


def describe(key: str, old, new) -> str:
    if key.endswith((" threads", " body")) and old is not None and new is not None:
        return key
    return f"{key} {old}->{new}"


def poll(
    target: str,
    max_idle: int,
    state_dir: Path = STATE_DIR,
    repeat_window: float = REPEAT_WINDOW,
) -> str:
    key = hashlib.sha1((target or os.getcwd()).encode()).hexdigest()[:16]
    state_file = state_dir / f"{key}.json"
    try:
        prev = json.loads(state_file.read_text())
    except (OSError, ValueError):
        prev = {}
    # a second poll in the same tick must not swallow the change the first one saw
    if prev.get("line", "").startswith("changed") and (
        time.time() - prev.get("ts", 0) < repeat_window
    ):
        return prev["line"]
    try:
        found, fp = targets(target)
        refs = []
        for kind, a, b, num, branch in found:
            ref, parts = (gitlab if kind == "gitlab" else github)(a, b, num, branch)
            refs.append(ref)
            fp.update({f"{ref} {k}": v for k, v in parts.items()})
    except Exception as e:  # noqa: BLE001 - any poll failure means a full run
        return f"changed {target or 'cwd'}: poll failed ({e})"
    old = prev.get("fp", {})
    diff = sorted(k for k in fp.keys() | old.keys() if fp.get(k) != old.get(k))
    idle = prev.get("idle", 0) + 1
    label = ", ".join(refs) or target or "cwd"
    now = time.strftime("%H:%M")
    if not prev or diff or idle >= max_idle:
        if not prev:
            why = "first poll"
        elif diff:
            why = ", ".join(describe(k, old.get(k), fp.get(k)) for k in diff)
        else:
            why = f"{idle} idle ticks, full check"
        state = {"fp": fp, "idle": 0, "since": now}
        line = f"changed {label}: {why}"
    else:
        state = {"fp": fp, "idle": idle, "since": prev.get("since", now)}
        line = (
            f"idle {label}: no change since {state['since']} (tick {idle}/{max_idle})"
        )
    state_dir.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps({**state, "line": line, "ts": time.time()}))
    return line


def main() -> None:
    p = argparse.ArgumentParser(
        description="Fingerprint a babysat MR/PR; print idle or changed"
    )
    p.add_argument("target", nargs="?", default="", help="worktree path or MR/PR url")
    p.add_argument("--max-idle", type=int, default=MAX_IDLE)
    a = p.parse_args()
    print(poll(a.target.strip(), a.max_idle))


if __name__ == "__main__":
    main()
