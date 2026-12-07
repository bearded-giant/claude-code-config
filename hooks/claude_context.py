#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

STATE_DIR = Path(os.environ.get("TMPDIR", "/tmp")) / "agy-claude-context"
MAX_MEMORY_LINES = 200
MAX_MEMORY_BYTES = 25_000
MAX_STARTUP_FILE_BYTES = 40_000
MAX_STARTUP_TOTAL_BYTES = 64_000
MAX_LAZY_FILE_BYTES = 24_000
OVERSIZED_PREVIEW_BYTES = 4_000
MAX_TOC_HEADINGS = 40
MAX_NESTED_DEPTH = 3
MAX_NESTED_LIST = 20

SKIP_SCAN_DIRS = {
    ".git",
    ".bare",
    ".giantmem",
    ".claude",
    ".next",
    ".turbo",
    ".venv",
    "venv",
    "node_modules",
    "dist",
    "build",
    "target",
    "vendor",
    "marketplaces",
    "__pycache__",
}


def _safe_id(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "", value or "") or "global"


def path_to_project_id(path: str) -> str:
    return re.sub(r"[^A-Za-z0-9-]", "-", path)


def _git_info(cwd: str) -> tuple[str | None, str | None]:
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--git-common-dir", "--show-toplevel"],
            capture_output=True,
            text=True,
            cwd=cwd,
            timeout=3,
            check=False,
        )
        if res.returncode == 0:
            lines = [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
            if len(lines) >= 2:
                common, top = lines[0], lines[1]
                if not os.path.isabs(common):
                    common = os.path.normpath(os.path.join(cwd, common))
                if not os.path.isabs(top):
                    top = os.path.normpath(os.path.join(cwd, top))
                return common, top
    except (OSError, subprocess.SubprocessError):
        pass
    return None, None


def _candidate_project_roots(
    cwd: str, common_dir: str | None, toplevel: str | None
) -> list[str]:
    roots: list[str] = []
    if common_dir:
        # bare worktree repos key Claude auto-memory on `.bare` itself; plain repos key on parent of `.git`
        if Path(common_dir).name == ".git":
            roots.append(str(Path(common_dir).parent))
        else:
            roots.append(common_dir)
    if toplevel:
        roots.append(toplevel)
    roots.append(cwd)

    out: list[str] = []
    seen: set[str] = set()
    for raw in roots:
        for variant in (os.path.abspath(raw), os.path.realpath(raw)):
            if variant not in seen:
                seen.add(variant)
                out.append(variant)
    return out


def _global_claude_realpaths() -> set[str]:
    repo_claude = Path(__file__).resolve().parents[1] / "CLAUDE.md"
    home_claude = Path.home() / ".claude" / "CLAUDE.md"
    return {
        os.path.realpath(str(p))
        for p in (repo_claude, home_claude)
        if p.exists() or p.is_symlink()
    }


def _native_rule_realpaths(directory: Path) -> set[str]:
    out: set[str] = set()
    for name in ("AGENTS.md", "GEMINI.md"):
        cand = directory / name
        if cand.exists():
            out.add(os.path.realpath(str(cand)))
    return out


def _strip_native_imports(directory: Path, text: str) -> str:
    kept: list[str] = []
    for line in text.splitlines():
        s = line.strip()
        if s in ("@AGENTS.md", "@GEMINI.md") and (directory / s[1:]).exists():
            continue
        kept.append(line)
    return "\n".join(kept).strip()


def _parse_paths_frontmatter(text: str) -> list[str]:
    m = re.match(r"^---\s*\n(.*?)\n---\s*(?:\n|$)", text, re.DOTALL)
    if not m:
        return []
    fm = m.group(1)
    lines = fm.splitlines()
    globs: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        km = re.match(r"^paths\s*:\s*(.*)$", line.strip())
        if not km:
            i += 1
            continue
        rest = km.group(1).strip()
        if rest:
            if rest.startswith("[") and rest.endswith("]"):
                for item in rest[1:-1].split(","):
                    val = item.strip().strip('"').strip("'")
                    if val:
                        globs.append(val)
            else:
                val = rest.strip('"').strip("'")
                if val:
                    globs.append(val)
            i += 1
            continue
        i += 1
        while i < len(lines):
            sub = lines[i]
            if not sub.strip():
                i += 1
                continue
            if not sub.startswith((" ", "\t")):
                break
            sm = re.match(r"^\s*-\s+(.*)$", sub)
            if sm:
                val = sm.group(1).strip().strip('"').strip("'")
                if val:
                    globs.append(val)
            i += 1
    return globs


def glob_matches(rel_path: str, pattern: str) -> bool:
    rel = rel_path.replace("\\", "/").lstrip("/")
    pat = pattern.replace("\\", "/").lstrip("/")
    if not pat:
        return False
    regex_parts = ["^"]
    i = 0
    n = len(pat)
    while i < n:
        if pat[i : i + 3] == "**/":
            regex_parts.append("(?:.*/)?")
            i += 3
        elif pat[i : i + 2] == "**":
            regex_parts.append(".*")
            i += 2
        elif pat[i] == "*":
            regex_parts.append("[^/]*")
            i += 1
        elif pat[i] == "?":
            regex_parts.append("[^/]")
            i += 1
        else:
            regex_parts.append(re.escape(pat[i]))
            i += 1
    regex_parts.append("$")
    return bool(re.match("".join(regex_parts), rel))


def _heading_toc(text: str) -> list[str]:
    lines = text.splitlines()
    total = len(lines)
    positions: list[tuple[int, str]] = []
    in_fence = False
    for idx, line in enumerate(lines, 1):
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if re.match(r"^#{1,3}\s+\S", line):
            positions.append((idx, line.strip()[:120]))
    if not positions:
        return []
    toc: list[str] = []
    for i, (start, heading) in enumerate(positions[:MAX_TOC_HEADINGS]):
        end = positions[i + 1][0] - 1 if i + 1 < len(positions) else total
        toc.append(f"L{start}-L{end}: {heading}")
    if len(positions) > MAX_TOC_HEADINGS:
        toc.append(f"... ({len(positions) - MAX_TOC_HEADINGS} more headings)")
    return toc


def _truncate_utf8(text: str, max_bytes: int) -> str:
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    cut = raw[:max_bytes].decode("utf-8", errors="ignore")
    if "\n" in cut:
        cut = cut.rsplit("\n", 1)[0]
    return cut.rstrip()


def _format_doc(
    path: Path,
    text: str,
    max_bytes: int,
    include_preview: bool = True,
) -> str:
    size = len(text.encode("utf-8"))
    line_count = len(text.splitlines())
    if size <= max_bytes:
        return f"--- {path} ---\n{text}"
    toc = _heading_toc(text)
    header = (
        f"--- {path} (index only: {size} bytes, {line_count} lines; "
        "read needed sections with read_file StartLine/EndLine) ---"
    )
    parts = [header]
    if toc:
        parts.append("\n".join(toc))
    if include_preview and OVERSIZED_PREVIEW_BYTES > 0:
        preview = _truncate_utf8(text, OVERSIZED_PREVIEW_BYTES)
        if preview:
            parts.append(
                preview + "\n[... truncated; read specific lines with read_file]"
            )
    return "\n".join(parts)


def _load_memory_section(
    cwd: str,
    common_dir: str | None,
    toplevel: str | None,
    projects_dir: Path,
) -> str:
    if not projects_dir.is_dir():
        return ""
    blocks: list[str] = []
    seen_dirs: set[str] = set()
    for root in _candidate_project_roots(cwd, common_dir, toplevel):
        mem_dir = projects_dir / path_to_project_id(root) / "memory"
        if not mem_dir.is_dir():
            continue
        real_dir = os.path.realpath(str(mem_dir))
        if real_dir in seen_dirs:
            continue
        seen_dirs.add(real_dir)
        mem_file = mem_dir / "MEMORY.md"
        if mem_file.is_file():
            try:
                raw = mem_file.read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                continue
            if not raw:
                continue
            lines = raw.splitlines()
            clipped = False
            if len(lines) > MAX_MEMORY_LINES:
                raw = "\n".join(lines[:MAX_MEMORY_LINES])
                clipped = True
            if len(raw.encode("utf-8")) > MAX_MEMORY_BYTES:
                raw = _truncate_utf8(raw, MAX_MEMORY_BYTES)
                clipped = True
            note = f"\n[truncated; read full index at {mem_file}]" if clipped else ""
            blocks.append(
                f"Memory directory: {mem_dir}\n"
                f"Relative links resolve under {mem_dir}/ (use read_file on "
                f"{mem_dir}/<file> before probing live infra, flags, or ports). "
                "Durable project notes written here are shared with Claude Code "
                "and indexed by giantmem.\n\n"
                f"{raw}{note}"
            )
        else:
            md_files = sorted(
                p.name
                for p in mem_dir.iterdir()
                if p.is_file() and p.suffix == ".md" and not p.name.startswith(".")
            )
            if md_files:
                blocks.append(
                    f"Memory directory: {mem_dir}\nTopic files: " + ", ".join(md_files)
                )
    if not blocks:
        return ""
    return "=== CLAUDE AUTO-MEMORY ===\n" + "\n\n".join(blocks)


def _ancestor_dirs(cwd: Path, home_dir: Path) -> list[Path]:
    resolved_cwd = cwd.resolve()
    resolved_home = home_dir.resolve()
    chain: list[Path] = []
    cur = resolved_cwd
    while True:
        if cur == resolved_home:
            break
        chain.append(cur)
        parent = cur.parent
        if parent == cur:
            break
        cur = parent
    chain.reverse()
    return chain


def _discover_nested_claude_files(root: Path, seen_reals: set[str]) -> list[str]:
    found: list[str] = []

    def walk(directory: Path, depth: int) -> None:
        if depth > MAX_NESTED_DEPTH or len(found) >= MAX_NESTED_LIST:
            return
        try:
            entries = sorted(directory.iterdir(), key=lambda p: p.name)
        except OSError:
            return
        for entry in entries:
            if len(found) >= MAX_NESTED_LIST:
                return
            if entry.is_dir() and not entry.is_symlink():
                if entry.name in SKIP_SCAN_DIRS or entry.name.startswith("."):
                    continue
                if depth >= 1:
                    native = _native_rule_realpaths(entry)
                    for fname in ("CLAUDE.md", "CLAUDE.local.md"):
                        cand = entry / fname
                        if not cand.is_file():
                            continue
                        real = os.path.realpath(str(cand))
                        if real in seen_reals or real in native:
                            continue
                        try:
                            rel = str(cand.relative_to(root))
                        except ValueError:
                            rel = str(cand)
                        found.append(rel)
                walk(entry, depth + 1)

    walk(root, 1)
    return found


def _collect_dir_instruction_files(
    directory: Path,
    seen_reals: set[str],
    global_reals: set[str],
    scoped_rules: list[dict],
) -> list[tuple[Path, str]]:
    native = _native_rule_realpaths(directory)
    items: list[tuple[Path, str]] = []

    for rel in ("CLAUDE.md", ".claude/CLAUDE.md", "CLAUDE.local.md"):
        cand = directory / rel
        if not cand.is_file():
            continue
        real = os.path.realpath(str(cand))
        if real in seen_reals or real in global_reals or real in native:
            seen_reals.add(real)
            continue
        try:
            raw = cand.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        cleaned = _strip_native_imports(directory, raw)
        seen_reals.add(real)
        if cleaned:
            items.append((cand, cleaned))

    rules_dir = directory / ".claude" / "rules"
    if rules_dir.is_dir():
        for rule_file in sorted(rules_dir.rglob("*.md")):
            if not rule_file.is_file():
                continue
            real = os.path.realpath(str(rule_file))
            if real in seen_reals or real in global_reals:
                continue
            try:
                raw = rule_file.read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                continue
            if not raw:
                seen_reals.add(real)
                continue
            globs = _parse_paths_frontmatter(raw)
            if globs:
                scoped_rules.append(
                    {
                        "real": real,
                        "path": str(rule_file),
                        "base": str(directory),
                        "globs": globs,
                    }
                )
            else:
                seen_reals.add(real)
                items.append((rule_file, raw))
    return items


def _collect_personal_claude_files(
    cwd: str,
    common_dir: str | None,
    toplevel: str | None,
    *,
    projects_dir: Path,
    seen_reals: set[str],
    global_reals: set[str],
) -> list[tuple[Path, str]]:
    candidates: list[Path] = []
    for root in _candidate_project_roots(cwd, common_dir, toplevel):
        candidates.append(projects_dir / path_to_project_id(root) / "CLAUDE.md")
    repo_parent = str(Path(common_dir).parent) if common_dir else cwd
    candidates.append(Path(repo_parent) / "wt-bootstrap" / "CLAUDE.md")
    candidates.append(Path(repo_parent) / ".claude.personal.md")

    items: list[tuple[Path, str]] = []
    for cand in candidates:
        if not cand.is_file():
            continue
        real = os.path.realpath(str(cand))
        if real in seen_reals or real in global_reals:
            continue
        try:
            raw = cand.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        seen_reals.add(real)
        if raw:
            items.append((cand, raw))
    return items


def _state_path(state_dir: Path, session_id: str) -> Path:
    return state_dir / f"{_safe_id(session_id)}.json"


def _load_state(state_dir: Path, session_id: str) -> dict:
    try:
        data = json.loads(
            _state_path(state_dir, session_id).read_text(encoding="utf-8")
        )
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(state_dir: Path, session_id: str, state: dict) -> None:
    try:
        state_dir.mkdir(parents=True, exist_ok=True)
        _state_path(state_dir, session_id).write_text(
            json.dumps(state), encoding="utf-8"
        )
    except OSError:
        pass


def build_startup_context(
    cwd: str,
    session_id: str = "",
    *,
    projects_dir: Path | None = None,
    state_dir: Path | None = None,
    home_dir: Path | None = None,
    global_reals: set[str] | None = None,
) -> str:
    if not cwd or not os.path.isdir(cwd):
        return ""
    proj_dir = (
        projects_dir
        if projects_dir is not None
        else Path.home() / ".claude" / "projects"
    )
    st_dir = state_dir if state_dir is not None else STATE_DIR
    h_dir = home_dir if home_dir is not None else Path.home()
    g_reals = global_reals if global_reals is not None else _global_claude_realpaths()

    common_dir, toplevel = _git_info(cwd)
    sections: list[str] = []

    mem_section = _load_memory_section(cwd, common_dir, toplevel, proj_dir)
    if mem_section:
        sections.append(mem_section)

    seen_reals: set[str] = set()
    scoped_rules: list[dict] = []
    docs: list[tuple[Path, str]] = []

    cwd_path = Path(cwd).resolve()
    for anc in _ancestor_dirs(cwd_path, h_dir):
        docs.extend(
            _collect_dir_instruction_files(anc, seen_reals, g_reals, scoped_rules)
        )
    docs.extend(
        _collect_personal_claude_files(
            cwd,
            common_dir,
            toplevel,
            projects_dir=proj_dir,
            seen_reals=seen_reals,
            global_reals=g_reals,
        )
    )

    rendered_docs: list[str] = []
    used_bytes = 0
    for path, content in docs:
        remaining = MAX_STARTUP_TOTAL_BYTES - used_bytes
        if remaining >= MAX_STARTUP_FILE_BYTES:
            cap = MAX_STARTUP_FILE_BYTES
        elif remaining > 0:
            cap = remaining
        else:
            cap = 0
        block = _format_doc(path, content, cap, include_preview=cap > 0)
        used_bytes += len(block.encode("utf-8"))
        rendered_docs.append(block)

    nested = _discover_nested_claude_files(cwd_path, seen_reals | g_reals)
    if nested:
        rendered_docs.append(
            "Nested CLAUDE.md files (auto-loaded when you touch those dirs): "
            + ", ".join(nested)
        )

    if rendered_docs:
        sections.append(
            "=== PROJECT CLAUDE INSTRUCTIONS ===\n" + "\n\n".join(rendered_docs)
        )

    if session_id:
        _save_state(
            st_dir,
            session_id,
            {
                "cwd": str(cwd_path),
                "repo_root": (
                    str(Path(toplevel).resolve()) if toplevel else str(cwd_path)
                ),
                "seen": sorted(seen_reals),
                "checked_dirs": [str(cwd_path)],
                "scoped_rules": scoped_rules,
            },
        )

    return "\n\n".join(sections)


def build_lazy_context(
    cwd: str,
    file_path: str,
    session_id: str = "",
    state_dir: Path | None = None,
    global_reals: set[str] | None = None,
) -> str:
    if not file_path or not cwd:
        return ""
    st_dir = state_dir if state_dir is not None else STATE_DIR
    g_reals = global_reals if global_reals is not None else _global_claude_realpaths()

    cwd_path = Path(cwd).resolve()
    raw_target = Path(os.path.expanduser(file_path))
    if not raw_target.is_absolute():
        raw_target = cwd_path / raw_target
    target = raw_target.resolve()
    target_real = os.path.realpath(str(target))

    state = _load_state(st_dir, session_id) if session_id else {}
    root = Path(state.get("repo_root") or cwd_path).resolve()
    boundary = root if (target == root or root in target.parents) else cwd_path
    if target != boundary and boundary not in target.parents:
        return ""

    seen_reals: set[str] = set(state.get("seen") or [])
    checked_dirs: set[str] = set(state.get("checked_dirs") or [])
    scoped_rules: list[dict] = list(state.get("scoped_rules") or [])

    target_dir = target if target.is_dir() else target.parent
    new_blocks: list[str] = []
    dirty = False

    if str(target_dir) not in checked_dirs:
        walk_dirs: list[Path] = []
        cur = target_dir
        while True:
            if cur == boundary:
                break
            if str(cur) in checked_dirs:
                break
            walk_dirs.append(cur)
            if cur.parent == cur:
                break
            cur = cur.parent
        walk_dirs.reverse()
        for d in walk_dirs:
            checked_dirs.add(str(d))
            dirty = True
            items = _collect_dir_instruction_files(d, seen_reals, g_reals, scoped_rules)
            for path, content in items:
                if os.path.realpath(str(path)) == target_real:
                    continue
                new_blocks.append(
                    _format_doc(
                        path,
                        content,
                        MAX_LAZY_FILE_BYTES,
                        include_preview=False,
                    )
                )

    for rule in scoped_rules:
        real = rule.get("real") or ""
        if not real or real in seen_reals or real in g_reals:
            continue
        base = Path(rule.get("base") or boundary).resolve()
        if target != base and base not in target.parents:
            continue
        rel = str(target.relative_to(base))
        if any(glob_matches(rel, pat) for pat in (rule.get("globs") or [])):
            rule_path = Path(rule.get("path") or "")
            if not rule_path.is_file():
                seen_reals.add(real)
                dirty = True
                continue
            try:
                raw = rule_path.read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                continue
            seen_reals.add(real)
            dirty = True
            if raw:
                new_blocks.append(
                    _format_doc(
                        rule_path,
                        raw,
                        MAX_LAZY_FILE_BYTES,
                        include_preview=False,
                    )
                )

    if dirty and session_id:
        state["cwd"] = str(cwd_path)
        state["repo_root"] = str(root)
        state["seen"] = sorted(seen_reals)
        state["checked_dirs"] = sorted(checked_dirs)
        state["scoped_rules"] = scoped_rules
        _save_state(st_dir, session_id, state)

    if not new_blocks:
        return ""
    return "=== DIRECTORY CLAUDE INSTRUCTIONS ===\n" + "\n\n".join(new_blocks)


def main() -> None:
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        return
    if not isinstance(data, dict):
        return
    cwd = data.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    session_id = data.get("session_id") or ""
    event = data.get("hook_event_name") or ""

    if event == "PreToolUse":
        tool_input = data.get("tool_input") or {}
        file_path = tool_input.get("file_path") or ""
        out = build_lazy_context(cwd, file_path, session_id=session_id)
    else:
        out = build_startup_context(cwd, session_id=session_id)
    if out:
        print(out)


if __name__ == "__main__":
    main()
