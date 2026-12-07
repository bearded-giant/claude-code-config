from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

HOOKS = Path(__file__).resolve().parent


def load_mod():
    spec = importlib.util.spec_from_file_location(
        "claude_context", HOOKS / "claude_context.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _init_bare_worktree(tmp_path: Path) -> tuple[Path, Path, Path]:
    wt_parent = tmp_path / "ai-platform-wt"
    bare = wt_parent / ".bare"
    wt_main = wt_parent / "main"
    wt_parent.mkdir(parents=True)
    subprocess.run(
        ["git", "init", "--bare", str(bare)], check=True, capture_output=True
    )
    seed = tmp_path / "seed"
    subprocess.run(
        ["git", "clone", str(bare), str(seed)], check=True, capture_output=True
    )
    subprocess.run(
        ["git", "-C", str(seed), "config", "user.email", "t@example.com"], check=True
    )
    subprocess.run(["git", "-C", str(seed), "config", "user.name", "Test"], check=True)
    (seed / "README.md").write_text("hi\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(seed), "add", "README.md"], check=True)
    subprocess.run(
        ["git", "-C", str(seed), "commit", "-m", "init"],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(seed), "branch", "-M", "main"],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(seed), "push", "-u", "origin", "main"],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", f"--git-dir={bare}", "worktree", "add", str(wt_main), "main"],
        check=True,
        capture_output=True,
    )
    return wt_parent, bare, wt_main


def test_path_to_project_id_matches_claude_slugs():
    mod = load_mod()
    assert (
        mod.path_to_project_id("/Users/bryan/dev/ai/ai-platform-wt/.bare")
        == "-Users-bryan-dev-ai-ai-platform-wt--bare"
    )
    assert (
        mod.path_to_project_id("/Users/bryan/dev/lua/do-it.nvim")
        == "-Users-bryan-dev-lua-do-it-nvim"
    )
    assert (
        mod.path_to_project_id("/Users/bryan/dev/infra/gcp_project")
        == "-Users-bryan-dev-infra-gcp-project"
    )


def test_startup_loads_bare_memory_parent_and_repo_claude_md(tmp_path):
    mod = load_mod()
    wt_parent, bare, wt_main = _init_bare_worktree(tmp_path)
    projects_dir = tmp_path / "projects"
    state_dir = tmp_path / "state"

    bare_slug = mod.path_to_project_id(str(bare.resolve()))
    mem_dir = projects_dir / bare_slug / "memory"
    mem_dir.mkdir(parents=True)
    (mem_dir / "MEMORY.md").write_text(
        "- [Prod tunnel](remi-prod-thread-read.md) — port 6380\n", encoding="utf-8"
    )

    (wt_parent / "CLAUDE.md").write_text("# Parent worktree rules\n", encoding="utf-8")
    (wt_main / "CLAUDE.md").write_text("# Repo main rules\n", encoding="utf-8")
    (wt_main / "CLAUDE.local.md").write_text("# Local overrides\n", encoding="utf-8")
    (wt_main / "apps" / "engine").mkdir(parents=True)
    (wt_main / "apps" / "engine" / "CLAUDE.md").write_text(
        "# Engine rules\n", encoding="utf-8"
    )

    out = mod.build_startup_context(
        str(wt_main),
        session_id="conv-1",
        projects_dir=projects_dir,
        state_dir=state_dir,
        home_dir=tmp_path,
        global_reals=set(),
    )
    assert "=== CLAUDE AUTO-MEMORY ===" in out
    assert f"Memory directory: {mem_dir}" in out
    assert "remi-prod-thread-read.md" in out
    assert "=== PROJECT CLAUDE INSTRUCTIONS ===" in out
    assert "# Parent worktree rules" in out
    assert "# Repo main rules" in out
    assert "# Local overrides" in out
    assert "Nested CLAUDE.md files" in out
    assert "apps/engine/CLAUDE.md" in out
    assert "# Engine rules" not in out


def test_startup_skips_native_symlink_and_global_claude_md(tmp_path):
    mod = load_mod()
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "CLAUDE.md").write_text("# Shared\n", encoding="utf-8")
    (repo / "AGENTS.md").symlink_to("CLAUDE.md")

    out = mod.build_startup_context(
        str(repo),
        session_id="conv-sym",
        projects_dir=tmp_path / "projects",
        state_dir=tmp_path / "state",
        home_dir=tmp_path,
        global_reals=set(),
    )
    assert out == ""

    repo2 = tmp_path / "repo2"
    repo2.mkdir()
    global_claude = repo2 / "CLAUDE.md"
    global_claude.write_text("# Global\n", encoding="utf-8")
    out2 = mod.build_startup_context(
        str(repo2),
        session_id="conv-glob",
        projects_dir=tmp_path / "projects",
        state_dir=tmp_path / "state",
        home_dir=tmp_path,
        global_reals={str(global_claude.resolve())},
    )
    assert out2 == ""


def test_startup_strips_at_agents_import_only_stub(tmp_path):
    mod = load_mod()
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")
    (repo / "CLAUDE.md").write_text("@AGENTS.md\n", encoding="utf-8")

    out = mod.build_startup_context(
        str(repo),
        session_id="conv-stub",
        projects_dir=tmp_path / "projects",
        state_dir=tmp_path / "state",
        home_dir=tmp_path,
        global_reals=set(),
    )
    assert out == ""

    (repo / "CLAUDE.md").write_text(
        "@AGENTS.md\n\n## Extra\nKeep this.\n", encoding="utf-8"
    )
    out2 = mod.build_startup_context(
        str(repo),
        session_id="conv-extra",
        projects_dir=tmp_path / "projects",
        state_dir=tmp_path / "state",
        home_dir=tmp_path,
        global_reals=set(),
    )
    assert "@AGENTS.md" not in out2
    assert "Keep this." in out2


def test_lazy_loads_nested_claude_md_once_and_toc_for_huge(tmp_path):
    mod = load_mod()
    repo = tmp_path / "repo"
    (repo / "apps" / "hub").mkdir(parents=True)
    (repo / "apps" / "engine").mkdir(parents=True)
    (repo / "CLAUDE.md").write_text("# Root\n", encoding="utf-8")
    (repo / "apps" / "hub" / "CLAUDE.md").write_text(
        "# Hub rules\nUse Neon.\n", encoding="utf-8"
    )
    huge_body = (
        "# Engine\n## How a run works\n"
        + ("x" * 15_000)
        + "\n## Rules\n"
        + ("y" * 15_000)
        + "\n"
    )
    (repo / "apps" / "engine" / "CLAUDE.md").write_text(huge_body, encoding="utf-8")
    state_dir = tmp_path / "state"

    mod.build_startup_context(
        str(repo),
        session_id="conv-lazy",
        projects_dir=tmp_path / "projects",
        state_dir=state_dir,
        home_dir=tmp_path,
        global_reals=set(),
    )

    hub_first = mod.build_lazy_context(
        str(repo),
        str(repo / "apps" / "hub" / "route.ts"),
        session_id="conv-lazy",
        state_dir=state_dir,
        global_reals=set(),
    )
    assert "=== DIRECTORY CLAUDE INSTRUCTIONS ===" in hub_first
    assert "# Hub rules" in hub_first

    # second touch in same dir is a no-op
    hub_second = mod.build_lazy_context(
        str(repo),
        str(repo / "apps" / "hub" / "other.ts"),
        session_id="conv-lazy",
        state_dir=state_dir,
        global_reals=set(),
    )
    assert hub_second == ""

    # huge nested CLAUDE.md emits compact heading TOC instead of dumping 30KB
    eng_first = mod.build_lazy_context(
        str(repo),
        str(repo / "apps" / "engine" / "main.py"),
        session_id="conv-lazy",
        state_dir=state_dir,
        global_reals=set(),
    )
    assert "index only:" in eng_first
    assert "## How a run works" in eng_first
    assert "## Rules" in eng_first
    assert len(eng_first) < 1000


def test_lazy_skips_when_reading_claude_md_directly(tmp_path):
    mod = load_mod()
    repo = tmp_path / "repo"
    (repo / "apps" / "hub").mkdir(parents=True)
    hub_claude = repo / "apps" / "hub" / "CLAUDE.md"
    hub_claude.write_text("# Hub rules\n", encoding="utf-8")
    state_dir = tmp_path / "state"

    mod.build_startup_context(
        str(repo),
        session_id="conv-self",
        projects_dir=tmp_path / "projects",
        state_dir=state_dir,
        home_dir=tmp_path,
        global_reals=set(),
    )
    out = mod.build_lazy_context(
        str(repo),
        str(hub_claude),
        session_id="conv-self",
        state_dir=state_dir,
        global_reals=set(),
    )
    assert out == ""


def test_rules_unconditional_at_startup_and_scoped_lazily(tmp_path):
    mod = load_mod()
    repo = tmp_path / "repo"
    rules = repo / ".claude" / "rules"
    rules.mkdir(parents=True)
    (rules / "always.md").write_text("# Always rule\nCheck errors.\n", encoding="utf-8")
    (rules / "tests.md").write_text(
        '---\npaths:\n  - "**/*.test.ts"\n  - "**/__tests__/**"\n---\n# Test rule\nNo tautologies.\n',
        encoding="utf-8",
    )
    state_dir = tmp_path / "state"

    startup = mod.build_startup_context(
        str(repo),
        session_id="conv-rules",
        projects_dir=tmp_path / "projects",
        state_dir=state_dir,
        home_dir=tmp_path,
        global_reals=set(),
    )
    assert "# Always rule" in startup
    assert "# Test rule" not in startup

    non_match = mod.build_lazy_context(
        str(repo),
        str(repo / "src" / "app.ts"),
        session_id="conv-rules",
        state_dir=state_dir,
        global_reals=set(),
    )
    assert non_match == ""

    match = mod.build_lazy_context(
        str(repo),
        str(repo / "src" / "app.test.ts"),
        session_id="conv-rules",
        state_dir=state_dir,
        global_reals=set(),
    )
    assert "# Test rule" in match
    assert "No tautologies." in match

    # already loaded once, second test file does not re-inject
    match2 = mod.build_lazy_context(
        str(repo),
        str(repo / "src" / "__tests__" / "other.ts"),
        session_id="conv-rules",
        state_dir=state_dir,
        global_reals=set(),
    )
    assert match2 == ""


def test_memory_truncates_at_200_lines(tmp_path):
    mod = load_mod()
    repo = tmp_path / "repo"
    repo.mkdir()
    projects_dir = tmp_path / "projects"
    slug = mod.path_to_project_id(str(repo.resolve()))
    mem_dir = projects_dir / slug / "memory"
    mem_dir.mkdir(parents=True)
    (mem_dir / "MEMORY.md").write_text(
        "\n".join(f"- entry {i}" for i in range(1, 250)) + "\n", encoding="utf-8"
    )

    out = mod.build_startup_context(
        str(repo),
        session_id="conv-memcap",
        projects_dir=projects_dir,
        state_dir=tmp_path / "state",
        home_dir=tmp_path,
        global_reals=set(),
    )
    assert "- entry 200" in out
    assert "- entry 201" not in out
    assert "[truncated; read full index at" in out
