import atexit
import importlib.util
import io
import json
import shutil
import sys
import tempfile
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "decision_log", Path(__file__).with_name("decision_log.py")
)
assert spec and spec.loader
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

tmp = Path(tempfile.mkdtemp())
atexit.register(shutil.rmtree, tmp, ignore_errors=True)
feature = {"name": "feat-a"}


class Prime:
    @staticmethod
    def git_root(cwd):
        return cwd

    @staticmethod
    def active_feature(_root):
        return feature["name"]


mod.load = lambda name: Prime


def run(cwd, response, tool_input=None, tool="AskUserQuestion"):
    sys.stdin = io.StringIO(
        json.dumps(
            {
                "hook_event_name": "PostToolUse",
                "tool_name": tool,
                "session_id": "03f7373d-ab23",
                "cwd": str(cwd),
                "tool_input": tool_input or {},
                "tool_response": response,
            }
        )
    )
    mod.main()


Q1 = {
    "question": "Which store | which db?",
    "header": "Store",
    "options": [
        {"label": "Redis (Recommended)", "description": "fast,\nvolatile"},
        {"label": "Postgres", "description": "durable"},
    ],
    "multiSelect": False,
}
Q2 = {
    "question": "Ship now?",
    "header": "",
    "options": [{"label": "Yes", "description": "go"}],
}
Q3 = {"question": "Unanswered?", "options": []}
RESP = {
    "questions": [Q1, Q2, Q3],
    "answers": {Q1["question"]: "Postgres", Q2["question"]: "Yes"},
    "annotations": {Q1["question"]: {"notes": "we need replay"}},
}

repo = tmp / "repo"
(repo / ".giantmem" / "features").mkdir(parents=True)
run(repo, RESP)
log = repo / ".giantmem" / "features" / "feat-a" / "decisions.md"
text = log.read_text()
assert text.startswith("---\ntype: notes\nfeature: feat-a\n"), text
assert mod.HEADER in text
assert (
    "| 1 | [Store] Which store \\| which db? | Redis (Recommended): fast, volatile / Postgres: durable "
    "| Postgres | user, asked " in text
), text
assert "(session 03f7373d) | we need replay |" in text, text
assert "| 2 | Ship now? | Yes: go | Yes |" in text, text
assert "Unanswered" not in text

# numbering continues past hand-written rows; updated: bumps
log.write_text(
    text.replace("updated: ", "updated: 1999-01-01 old ")
    + "| 18 | hand row | a / b | a | Claude | x |\n"
)
run(repo, {"questions": [Q2], "answers": {Q2["question"]: "Yes"}})
text = log.read_text()
assert text.rstrip().endswith(
    "| 19 | Ship now? | Yes: go | Yes | user, asked "
    + text.rstrip().split("user, asked ")[-1]
), text
assert "1999-01-01" not in text

# answers only on tool_input: fall back to it
run(repo, {}, tool_input={"questions": [Q2], "answers": {Q2["question"]: "Yes"}})
assert "| 20 | Ship now?" in log.read_text()

# no active feature: repo-level context log
feature["name"] = None
run(repo, RESP)
ctx = repo / ".giantmem" / "context" / "decisions.md"
assert ctx.read_text().startswith("---\ntype: notes\nrepo: repo\n"), ctx.read_text()
assert "| 2 | Ship now?" in ctx.read_text()

# token-shaped free-text answer (pasted oauth code) never lands in the log
code = "9XXUQ4XNckCjr8cZ6qjTLfql74AJcJEGht8Hpdgn#01D_sHuRscXXjQh6Kf6iWrcEv"
run(repo, {"questions": [Q2], "answers": {Q2["question"]: code}})
assert code not in ctx.read_text()
assert "| 3 | Ship now? | Yes: go | <redacted> |" in ctx.read_text(), ctx.read_text()
plain = "Yes, but wait for the deploy"
run(repo, {"questions": [Q2], "answers": {Q2["question"]: plain}})
assert plain in ctx.read_text()

# no workspace, other tools, bypass: nothing written
bare = tmp / "bare"
bare.mkdir()
run(bare, RESP)
assert not any(bare.rglob("decisions.md"))
before = ctx.read_text()
run(repo, RESP, tool="Bash")
assert ctx.read_text() == before
mod.os.environ[mod.BYPASS_ENV] = "off"
run(repo, RESP)
assert ctx.read_text() == before
mod.os.environ.pop(mod.BYPASS_ENV, None)

# antigravity Stop logs ask_question answers from transcript once and redacts token-shaped values
mod.AGY_STATE_DIR = tmp / "agy-state"
agy_t = tmp / "agy_decisions.jsonl"
agy_t.write_text(
    "\n".join(
        json.dumps(r)
        for r in [
            {
                "step_index": 5,
                "type": "PLANNER_RESPONSE",
                "content": "",
                "tool_calls": [
                    {
                        "name": "ask_question",
                        "args": {
                            "questions": json.dumps(
                                [
                                    {
                                        "question": "Keep stale plugins?",
                                        "options": ["(Recommended) Remove", "Keep"],
                                    },
                                    {
                                        "question": "Paste token?",
                                        "options": ["Done"],
                                    },
                                ]
                            )
                        },
                    }
                ],
            },
            {
                "step_index": 6,
                "type": "GENERIC",
                "status": "DONE",
                "content": f"Created At: 2026-12-19\nA1: (Recommended) Remove\nA2: {code}",
            },
        ]
    )
)
sys.stdin = io.StringIO(
    json.dumps(
        {
            "hook_event_name": "Stop",
            "provider": "agy",
            "session_id": "agy-12345678",
            "cwd": str(repo),
            "transcript_path": str(agy_t),
        }
    )
)
mod.main()
after_first = ctx.read_text()
assert (
    "| Keep stale plugins? | (Recommended) Remove / Keep | (Recommended) Remove |"
    in after_first
), after_first
assert "| Paste token? | Done | <redacted> |" in after_first, after_first
assert code not in after_first
sys.stdin = io.StringIO(
    json.dumps(
        {
            "hook_event_name": "Stop",
            "provider": "agy",
            "session_id": "agy-12345678",
            "cwd": str(repo),
            "transcript_path": str(agy_t),
        }
    )
)
mod.main()
assert ctx.read_text() == after_first
print("ok")
