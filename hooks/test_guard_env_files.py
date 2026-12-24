import json
import subprocess
import sys
from pathlib import Path

import pytest

HOOK = Path(__file__).with_name("guard_env_files.py")


@pytest.fixture(name="repo")
def _repo(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".gitignore").write_text(".env.*\n", encoding="utf-8")
    return tmp_path


def asks(tool_name, file_path):
    event = {"tool_name": tool_name, "tool_input": {"file_path": str(file_path)}}
    out = subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return (
        bool(out)
        and json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "ask"
    )


def test_creating_an_ignored_env_file_passes(repo):
    assert not asks("Write", repo / ".env.stage_proof")
    assert not asks("Write", repo / "new" / "dir" / ".env.local")


def test_overwriting_an_ignored_env_file_asks(repo):
    (repo / ".env.local").write_text("KEY=live", encoding="utf-8")
    assert asks("Write", repo / ".env.local")
    (repo / ".env.link").symlink_to(repo / "gone")
    assert asks("Write", repo / ".env.link")


def test_creating_an_env_file_git_would_commit_asks(repo):
    assert asks("Write", repo / ".env")


def test_creating_an_env_file_outside_a_repo_asks(tmp_path):
    assert asks("Write", tmp_path / ".env")


@pytest.mark.parametrize("tool_name", ["Read", "Edit", "MultiEdit"])
def test_every_other_tool_asks(repo, tool_name):
    assert asks(tool_name, repo / ".env.stage_proof")


def test_other_files_pass(repo):
    assert not asks("Read", repo / ".env.example")
    assert not asks("Write", repo / "main.py")
