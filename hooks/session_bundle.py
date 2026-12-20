#!/usr/bin/env python3
import argparse
import datetime as dt
import fcntl
import glob
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ARCHIVE_BASE = Path(
    os.environ.get("GIANTMEM_ARCHIVE_BASE", os.path.expanduser("~/giantmem_archive"))
)
BUNDLES = ARCHIVE_BASE / "bundles"
PROJECTS = Path.home() / ".claude" / "projects"
AGY_BRAIN = Path.home() / ".gemini" / "antigravity-cli" / "brain"
TMP_GLOBS = ("/private/tmp/claude-*", "/tmp/claude-*")
FULL_EVENTS = {"PreCompact", "SessionEnd"}
CLAUDE_PARTS = ("subagents", "workflows", "tool-results")
USER_REQ_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL)
AGY_INGEST_STAMP = Path.home() / ".cache" / "giantmem" / "last-agy-ingest"
AGY_INGEST_INTERVAL_SEC = 30
SID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
MAX_SIZE = "20m"
EXCLUDES = [
    ".venv/",
    "venv/",
    "node_modules/",
    "__pycache__/",
    ".git/",
    ".mypy_cache/",
    ".pytest_cache/",
    ".ruff_cache/",
    "*.pyc",
    "*.so",
    "*.dylib",
    "*.whl",
    ".DS_Store",
    ".env",
    ".env.local",
]
KINDS = {
    "script": {
        ".py",
        ".sh",
        ".bash",
        ".js",
        ".mjs",
        ".ts",
        ".sql",
        ".jq",
        ".lua",
        ".go",
    },
    "patch": {".patch", ".diff"},
    "doc": {".md", ".txt", ".html"},
    "data": {".json", ".csv", ".tsv", ".yaml", ".yml", ".parquet"},
    "log": {".log", ".output"},
}
# a dir holding one of these is a venv or a browser profile (cookies, saved logins), whatever its name
MARKERS = {"pyvenv.cfg", "Local State"}
MANIFEST = "bundle.json"
LOCK = ".bundle.lock"
PROMPT_SCAN = 400


def nonempty(path):
    return path.is_dir() and any(p.is_file() for p in path.rglob("*"))


def tmp_roots():
    return sorted({Path(p).resolve() for g in TMP_GLOBS for p in glob.glob(g)})


def tmp_dirs(sid):
    return sorted(
        {
            Path(p).resolve()
            for g in TMP_GLOBS
            for p in glob.glob(f"{g}/*/{sid}")
            if Path(p).is_dir()
        }
    )


def kind_of(rel):
    if rel.parts[0] in ("claude", "agy", "codex"):
        if rel.suffix == ".jsonl":
            return "transcript"
        if rel.parts[1:2] == ("workflows",) and rel.suffix == ".js":
            return "workflow"
    for kind, exts in KINDS.items():
        if rel.suffix.lower() in exts:
            return kind
    return "other"


def is_agy_transcript(path):
    if not path:
        return False
    s = str(path).replace("\\", "/")
    return "/antigravity-cli/brain/" in s or s.endswith("/agy/transcript.jsonl")


def slug_from_cwd(cwd):
    if not cwd:
        return "agy"
    return re.sub(r"[^A-Za-z0-9_-]", "-", str(cwd))


def unwrap_user_request(text):
    m = USER_REQ_RE.search(text or "")
    return (m.group(1) if m else (text or "")).strip()


def marker_excludes(src):
    out = []
    for dirpath, dirnames, filenames in os.walk(src):
        if MARKERS & set(filenames):
            out.append(f"/{Path(dirpath).relative_to(src)}/")
            dirnames[:] = []
            continue
        dirnames[:] = [d for d in dirnames if f"{d}/" not in EXCLUDES]
    return out


def rsync(src, dst, exclude=True):
    dst.parent.mkdir(parents=True, exist_ok=True)
    args = ["rsync", "-a", "--no-links"]
    # the size cap guards scratch junk; transcripts and subagents are the only copy, so never cap them
    if exclude:
        args += [f"--max-size={MAX_SIZE}"]
        args += [f"--exclude={e}" for e in EXCLUDES + marker_excludes(src)]
    src_arg = f"{src}/" if src.is_dir() else str(src)
    dst_arg = f"{dst}/" if src.is_dir() else str(dst)
    subprocess.run(
        args + [src_arg, dst_arg], capture_output=True, timeout=300, check=False
    )


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(
            b.get("text", "")
            for b in content
            if isinstance(b, dict) and b.get("type") == "text"
        )
    return ""


def transcript_meta(transcript, cwd=""):
    meta = {}
    try:
        with open(transcript, encoding="utf-8") as fh:
            for i, line in enumerate(fh):
                if i >= PROMPT_SCAN:
                    break
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if rec.get("type") == "USER_INPUT":
                    if rec.get("created_at") and "started" not in meta:
                        meta["started"] = rec["created_at"]
                    if "first_prompt" not in meta:
                        text = unwrap_user_request(rec.get("content") or "")
                        if text:
                            meta["first_prompt"] = " ".join(text.split())[:300]
                    continue
                for key, field in (
                    ("cwd", "cwd"),
                    ("branch", "gitBranch"),
                    ("started", "timestamp"),
                ):
                    if rec.get(field) and key not in meta:
                        meta[key] = rec[field]
                if (
                    "first_prompt" in meta
                    or rec.get("type") != "user"
                    or rec.get("isMeta")
                ):
                    continue
                text = text_of((rec.get("message") or {}).get("content")).strip()
                # hook output and slash-command wrappers arrive as user turns too
                if text and not text.startswith("<"):
                    meta["first_prompt"] = " ".join(text.split())[:300]
    except OSError:
        pass
    if cwd and "cwd" not in meta:
        meta["cwd"] = cwd
    return meta


def write_manifest(dest, slug, sid, transcript, provider="claude", cwd=""):
    files = []
    for p in sorted(dest.rglob("*")):
        if p.is_file() and p.name not in (MANIFEST, LOCK):
            rel = p.relative_to(dest)
            files.append(
                {"path": str(rel), "size": p.stat().st_size, "kind": kind_of(rel)}
            )
    meta = {"session_id": sid, "slug": slug, "provider": provider}
    meta.update(
        transcript_meta(transcript, cwd=cwd)
        if transcript
        else ({"cwd": cwd} if cwd else {})
    )
    meta["updated"] = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    meta["resume"] = (
        f"codex resume {sid}" if provider == "codex" else f"{provider} --resume {sid}"
    )
    meta["files"] = files
    tmp = dest / f"{MANIFEST}.tmp"
    tmp.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    tmp.replace(dest / MANIFEST)


def capture(slug, sid, srcs, full, transcript=None, provider="claude", cwd=""):
    if provider == "agy":
        tpath = (
            Path(transcript)
            if transcript
            else AGY_BRAIN / sid / ".system_generated" / "logs" / "transcript.jsonl"
        )
        agy_dir = (
            tpath.parents[2]
            if len(tpath.parents) >= 3 and tpath.parent.name == "logs"
            else AGY_BRAIN / sid
        )
        scratch = agy_dir / "scratch"
        artifacts = [
            p
            for p in (sorted(agy_dir.iterdir()) if agy_dir.is_dir() else [])
            if p.is_file() and not p.name.startswith(".")
        ]
        has_agy = tpath.is_file() or nonempty(scratch) or bool(artifacts)
        if not has_agy:
            return None
        dest = BUNDLES / slug / sid
        dest.mkdir(parents=True, exist_ok=True)
        with open(dest / LOCK, "w", encoding="utf-8") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return None
            if nonempty(scratch):
                rsync(scratch, dest / "scratch")
            for art in artifacts:
                rsync(art, dest / "artifacts" / art.name)
            if tpath.is_file():
                rsync(tpath, dest / "agy" / "transcript.jsonl", exclude=False)
            write_manifest(
                dest,
                slug,
                sid,
                tpath if tpath.is_file() else None,
                provider="agy",
                cwd=cwd,
            )
        return dest

    claude_dir = PROJECTS / slug / sid
    transcript = transcript or PROJECTS / slug / f"{sid}.jsonl"
    has_tmp = any(nonempty(s) for s in srcs)
    parts = CLAUDE_PARTS if provider == "claude" else ()
    has_claude = full and (
        Path(transcript).is_file() or any(nonempty(claude_dir / part) for part in parts)
    )
    if not (has_tmp or has_claude):
        return None
    dest = BUNDLES / slug / sid
    dest.mkdir(parents=True, exist_ok=True)
    with open(dest / LOCK, "w", encoding="utf-8") as lock:
        # a full sync is the only copy of subagents and the transcript: wait out a Stop sync, never skip
        try:
            fcntl.flock(lock, fcntl.LOCK_EX if full else fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return None
        for src in srcs:
            rsync(src, dest)
        if full:
            for part in parts:
                if (claude_dir / part).is_dir():
                    rsync(claude_dir / part, dest / "claude" / part, exclude=False)
            if Path(transcript).is_file():
                rsync(
                    Path(transcript),
                    dest / provider / "transcript.jsonl",
                    exclude=False,
                )
        write_manifest(
            dest,
            slug,
            sid,
            transcript if Path(transcript).is_file() else None,
            provider=provider,
            cwd=cwd,
        )
    return dest


def worker(sid, event, transcript, cwd=""):
    if is_agy_transcript(transcript):
        slug = slug_from_cwd(cwd)
        dest = capture(
            slug,
            sid,
            [],
            full=True,
            transcript=Path(transcript),
            provider="agy",
            cwd=cwd,
        )
        if dest or Path(transcript).is_file():
            reingest_agy()
        return

    srcs = tmp_dirs(sid)
    slug = (
        Path(transcript).parent.name
        if transcript
        else (srcs[0].parent.name if srcs else "")
    )
    if not slug:
        return
    dest = capture(
        slug,
        sid,
        srcs,
        event in FULL_EVENTS,
        Path(transcript) if transcript else None,
        provider="claude",
        cwd=cwd,
    )
    # session_end_ingest runs beside this worker and can index the bundle before the final sync lands
    if dest and event == "SessionEnd":
        reingest()


def reingest():
    binary = shutil.which("giantmem") or os.path.expanduser("~/.local/bin/giantmem")
    try:
        subprocess.run(
            [binary, "db", "ingest", "-s", "session-bundle"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=300,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass


def reingest_agy():
    # antigravity has no SessionEnd hook, so Stop triggers incremental agy+bundle ingest (throttled)
    now = dt.datetime.now().timestamp()
    try:
        if (
            AGY_INGEST_STAMP.exists()
            and now - AGY_INGEST_STAMP.stat().st_mtime < AGY_INGEST_INTERVAL_SEC
        ):
            return
        AGY_INGEST_STAMP.parent.mkdir(parents=True, exist_ok=True)
        AGY_INGEST_STAMP.write_text(str(int(now)), encoding="utf-8")
    except OSError:
        pass
    binary = shutil.which("giantmem") or os.path.expanduser("~/.local/bin/giantmem")
    try:
        subprocess.run(
            [binary, "db", "ingest", "-s", "agy-jsonl,session-bundle"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=300,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass


def backfill(roots):
    out = []
    for root in roots:
        for sess in sorted(Path(root).glob("*/*")):
            if sess.is_dir() and SID.match(sess.name):
                dest = capture(sess.parent.name, sess.name, [sess], full=True)
                if dest:
                    out.append(dest)
    return out


def spawn(args):
    subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), *args],
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return
    if (
        not isinstance(data, dict)
        or not data.get("session_id")
        or not shutil.which("rsync")
    ):
        return
    # detached: a first sync of a big scratchpad must never hold up the turn
    spawn(
        [
            "--worker",
            data["session_id"],
            data.get("hook_event_name") or "Stop",
            data.get("transcript_path") or "",
            "--cwd",
            data.get("cwd") or "",
        ]
    )


def cli():
    ap = argparse.ArgumentParser(prog="session_bundle.py")
    ap.add_argument("--worker", nargs=3, metavar=("SID", "EVENT", "TRANSCRIPT"))
    ap.add_argument("--cwd", default="")
    ap.add_argument("--backfill", action="store_true")
    ap.add_argument("--from", dest="roots", action="append", default=[])
    a = ap.parse_args()
    if a.worker:
        worker(*a.worker, cwd=a.cwd)
    elif a.backfill:
        roots = a.roots or [str(p) for p in tmp_roots()]
        for dest in backfill(roots):
            print(dest)
    else:
        main()


if __name__ == "__main__":
    # dispatch.py imports this module and calls main() under its own argv, so flags parse only here
    cli()
