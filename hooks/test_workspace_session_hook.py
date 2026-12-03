import importlib.util
import os
import subprocess
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

spec = importlib.util.spec_from_file_location(
    "workspace_session_hook", Path(__file__).with_name("workspace_session_hook.py")
)
assert spec and spec.loader
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

end_spec = importlib.util.spec_from_file_location(
    "workspace_session_end", Path(__file__).with_name("workspace_session_end.py")
)
assert end_spec and end_spec.loader
end = importlib.util.module_from_spec(end_spec)
end_spec.loader.exec_module(end)


def main():
    now = time.time()
    with tempfile.TemporaryDirectory() as d:
        old, new, missing = Path(d) / "old", Path(d) / "new", Path(d) / "missing"
        old.write_text("x")
        new.write_text("x")
        os.utime(old, (now - 100, now - 100))
        os.utime(new, (now + 100, now + 100))
        assert mod.stale_plugins(now, [old, new, missing]) == [str(new)]

        vars(mod).update(PLUGIN_PATHS=[new])
        # not a /clear: never warn, even with stale paths
        assert mod.restart_notice("startup") == ""
        vars(mod).update(claude_process_start=lambda: now)
        notice = mod.restart_notice("clear")
        assert notice.startswith("FULL RESTART REQUIRED") and str(new) in notice
        vars(mod).update(claude_process_start=lambda: None)
        assert mod.restart_notice("clear") == ""

    template = "---\ntype: plan\nstatus: active\n---\n\n# Current Plan\n\n## Steps\n\n<!-- add -->\n"
    out = mod.format_context_output({"current_plan": template}, "/x/proj", False)
    assert "ACTIVE PLAN" not in out, out
    filled = template + "1. ship the cache fix\n"
    out = mod.format_context_output({"current_plan": filled}, "/x/proj", False)
    assert "=== ACTIVE PLAN ===" in out and "ship the cache fix" in out, out

    out = mod.format_context_output(
        {"workspace_md": "# ws\n", "current_plan": None}, "/x/proj", False
    )
    assert "=== WORKSPACE CONTEXT ===" in out and "ACTIVE PLAN" not in out, out

    ws = "# Workspace: p\n\n## Purpose\n<!-- describe -->\n\n## Features\n\n| a | b |\n\n## Notes\n<!-- notes -->\n"
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / ".giantmem").mkdir()
        (Path(d) / ".giantmem" / "WORKSPACE.md").write_text(ws)
        out = mod.format_context_output(mod.read_workspace_context(d), d, False)
    assert "<!--" not in out and "## Purpose" not in out and "## Notes" not in out, out
    assert "## Features\n\n| a | b |" in out and "# Workspace: p" in out, out

    for m in (mod, end):
        assert m.workspace_root("/r/.giantmem/features/x") == "/r"
        assert m.workspace_root("/r/.giantmem") == "/r"
        assert m.workspace_root("/r/src") == "/r/src"

    start = mod.claude_process_start()
    assert start is None or start <= time.time()

    session_end_history()
    print("ok")


def session_end_history():
    now = datetime.now(timezone.utc)
    with tempfile.TemporaryDirectory() as d:
        git = ["git", "-C", d]
        subprocess.run(git + ["init", "-q"], check=True)
        subprocess.run(git + ["config", "user.email", "me@example.com"], check=True)
        subprocess.run(git + ["config", "user.name", "me"], check=True)
        subprocess.run(
            git + ["commit", "-q", "--allow-empty", "-m", "feat: x"], check=True
        )
        subprocess.run(
            git
            + ["commit", "-q", "--allow-empty", "-m", "feat: theirs"]
            + ["--author", "them <them@example.com>"],
            check=True,
        )
        commits = end.session_commits(d, now - timedelta(hours=1), now)
        assert [c.split(" ", 1)[1] for c in commits] == ["feat: x"], commits
        later = now + timedelta(hours=1)
        assert end.session_commits(d, later, later) == []
        assert end.session_commits("/nonexistent", now, now) == []
        assert end.session_commits(d, None, now) == []

        ws = Path(d) / ".giantmem"
        f = end.create_session_file(
            ws, "abcd1234-ffff", now, now, "pending", "pending", ["do x"], {}, commits
        )
        assert f
        body = f.read_text()
        local = now.astimezone().strftime("%Y-%m-%d %H:%M")
        assert f"# Session: {local} - " in body, body
        assert body.index("## Commits\n- ") < body.index("## User Prompts"), body
        end.update_session_index(ws, "abcd1234-ffff", "pending", "pending", {}, "")

        haiku = "TOPIC: hist\nBRIEF: saved the final report\n- one\n"
        calls = []
        orig_report, orig_subprocess = end.final_report, end.subprocess
        vars(end).update(
            final_report=lambda sid: calls.append(sid) or "**Done.** shipped x",
            subprocess=SimpleNamespace(
                run=lambda *a, **k: SimpleNamespace(returncode=0, stdout=haiku)
            ),
        )
        try:
            end.summarize_session(f)
            end.summarize_session(f)
        finally:
            vars(end).update(final_report=orig_report, subprocess=orig_subprocess)
        body = f.read_text()
        assert calls == ["abcd1234-ffff", "abcd1234-ffff"], calls
        assert body.count("## Final report") == 1, body
        assert body.count("## Outcomes") == 1, body
        assert (
            body.index("Brief: saved the final report")
            < body.index("## Outcomes")
            < body.index("## Final report\n**Done.** shipped x\n")
            < body.index("## Commits")
        ), body
        index = (ws / "history" / "sessions.md").read_text()
        assert "[hist] abcd1234 - saved the final report" in index, index


if __name__ == "__main__":
    main()
