import atexit
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any


def load(name) -> Any:
    spec = importlib.util.spec_from_file_location(
        name, Path(__file__).with_name(f"{name}.py")
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mod = load("auto_mode")
tmp = Path(tempfile.mkdtemp())
atexit.register(shutil.rmtree, tmp, ignore_errors=True)
mod.STATE_DIR = tmp / "state"


class Prime:
    @staticmethod
    def interactive():
        return True


real_load = mod.load
mod.load = lambda name: Prime if name == "tasks_prime" else real_load(name)
ready_now: list = []
real_session_tasks = mod.session_tasks
mod.session_tasks = lambda _cwd: (Path("/r/.giantmem/tasks.md"), ready_now)
mr_answers: dict = {}
lookups: list = []


def fake_has_mr(repo, branch):
    lookups.append((repo, branch))
    return mr_answers.get((repo, branch))


mod.has_mr = fake_has_mr


def run(payload):
    sys.stdin = io.StringIO(json.dumps(payload))
    buf = io.StringIO()
    with redirect_stdout(buf):
        mod.main()
    return buf.getvalue().strip()


def transcript(*push_outputs):
    path = tmp / f"t{time.time_ns()}.jsonl"
    ts = "2099-01-01T00:00:00Z"
    recs = []
    for i, out in enumerate(push_outputs):
        recs.append(
            {
                "type": "assistant",
                "timestamp": ts,
                "message": {
                    "content": [
                        {
                            "type": "tool_use",
                            "id": f"u{i}",
                            "name": "Bash",
                            "input": {"command": "git push"},
                        }
                    ]
                },
            }
        )
        recs.append(
            {
                "type": "user",
                "timestamp": ts,
                "message": {
                    "content": [
                        {"type": "tool_result", "tool_use_id": f"u{i}", "content": out}
                    ]
                },
            }
        )
    path.write_text("\n".join(json.dumps(r) for r in recs))
    return str(path)


GITLAB_NEW = (
    "remote: To create a merge request for feat-x, visit:\nremote: \n"
    "To gitlab.rechargeapps.net:ai-tooling/monitor.git\n"
    " * [new branch]      feat-x -> feat-x\n"
    "branch 'feat-x' set up to track 'origin/feat-x'."
)
GITHUB_MAIN = "To github.com:me/cfg.git\n   014e774..c016f8d  HEAD -> main"
REJECTED = "To gitlab.rechargeapps.net:g/p.git\n ! [rejected]        feat-y -> feat-y (fetch first)"
FORCED = "To https://gitlab.rechargeapps.net/g/p.git\n + 1a2b3c...4d5e6f  feat-z -> refs/heads/feat-z (forced update)"

# push parsing: new branch, default branch skipped, rejected skipped, url forms normalized
assert mod.parse_pushes(GITLAB_NEW) == [
    ("gitlab.rechargeapps.net/ai-tooling/monitor", "feat-x")
]
assert mod.parse_pushes(GITHUB_MAIN) == []
assert mod.parse_pushes(REJECTED) == []
assert mod.parse_pushes(FORCED) == [("gitlab.rechargeapps.net/g/p", "feat-z")]
assert mod.repo_of("ssh://git@host:2222/g/p.git") == "host/g/p"
assert mod.repo_of("git@github.com:me/r.git") == "github.com/me/r"

# ready lines: open, every dep closed, not waiting on the user
repo_dir = tmp.resolve() / "repo"
subprocess.run(["git", "init", "-q", str(repo_dir)], check=True)
(repo_dir / ".giantmem").mkdir()
(repo_dir / ".giantmem" / "tasks.md").write_text(
    "- [ ] 1.1 fix parser\n"
    "- [ ] 1.2 wire flag (dep 1.3)\n"
    "- [ ] 1.3 pick flag name (me: daily 17_1)\n"
    "- [ ] 1.4 docs (dep 1.5)\n"
    "- [x] 1.5 old (sha abc1234)\n"
    "- [ ] 1.6 pick scope (decide: design.md)\n"
)
mod.load = real_load
try:
    tasks_path, ready = real_session_tasks(str(repo_dir))
    assert tasks_path == repo_dir / ".giantmem" / "tasks.md", tasks_path
    assert [i["handle"] for i in ready] == ["1.1", "1.4"], ready
    (repo_dir / ".giantmem" / "tasks.md").unlink()
    assert real_session_tasks(str(repo_dir))[1] == []
    assert real_session_tasks(str(tmp / "state")) == (None, [])
finally:
    mod.load = lambda name: Prime if name == "tasks_prime" else real_load(name)

# /auto on writes state and reminds; other prompts keep reminding; /auto off clears
out = run(
    {
        "hook_event_name": "UserPromptSubmit",
        "session_id": "s1",
        "prompt": "/auto ship plan.md",
    }
)
assert "AUTO MODE on (scope: ship plan.md)" in out, out
assert mod.read_state(mod.state_path("s1"))["scope"] == "ship plan.md"
assert "AUTO MODE on" in run(
    {"hook_event_name": "UserPromptSubmit", "session_id": "s1", "prompt": "status?"}
)
assert (
    run(
        {
            "hook_event_name": "UserPromptSubmit",
            "session_id": "s2",
            "prompt": "/autocomplete x",
        }
    )
    == ""
)
assert (
    run(
        {
            "hook_event_name": "UserPromptSubmit",
            "session_id": "s1",
            "prompt": "/auto off",
        }
    )
    == "AUTO MODE off."
)
assert mod.read_state(mod.state_path("s1")) is None

# stop with mode off: silent
assert (
    run(
        {
            "hook_event_name": "Stop",
            "session_id": "s1",
            "transcript_path": transcript(GITLAB_NEW),
        }
    )
    == ""
)

# stop in auto mode: ready item + pushed branch with no MR -> block naming both
mod.turn_on("s3", "plan.md")
ready_now[:] = ready
key = ("gitlab.rechargeapps.net/ai-tooling/monitor", "feat-x")
mr_answers[key] = False
out = json.loads(
    run(
        {
            "hook_event_name": "Stop",
            "session_id": "s3",
            "transcript_path": transcript(GITLAB_NEW, GITHUB_MAIN),
        }
    )
)
assert out["decision"] == "block"
assert (
    "fix parser" in out["reason"] and "ai-tooling/monitor feat-x" in out["reason"]
), out["reason"]
assert "wire flag" not in out["reason"]
assert (
    "Ready lines in /r/.giantmem/tasks.md (no open deps):\n  1.1 fix parser\n  1.4 docs"
    in out["reason"]
), out["reason"]
assert "(me: daily <id>)" in out["reason"]

# retry stop passes
assert (
    run(
        {
            "hook_event_name": "Stop",
            "session_id": "s3",
            "stop_hook_active": True,
            "transcript_path": transcript(GITLAB_NEW),
        }
    )
    == ""
)


# subagents: one mid-turn silences the ready lines, whichever kind the harness calls it
def with_subagents(*subs):
    main = Path(transcript(GITLAB_NEW))
    folder = main.with_suffix("") / "subagents"
    folder.mkdir(parents=True)
    for i, (stop_reason, age) in enumerate(subs):
        f = folder / f"agent-a{i}.jsonl"
        recs = [
            {"type": "user", "message": {"content": "go"}},
            {"type": "assistant", "message": {"stop_reason": stop_reason}},
            {"type": "api-request"},
        ]
        f.write_text("\n".join(json.dumps(r) for r in recs))
        os.utime(f, (time.time() - age,) * 2)
    return str(main)


def stop_with(path, *kinds, status="running"):
    return run(
        {
            "hook_event_name": "Stop",
            "session_id": "s3",
            "transcript_path": path,
            "background_tasks": [{"type": k, "status": status} for k in kinds],
        }
    )


mr_answers[key] = None
RUNNING, FINISHED, STALE = ("tool_use", 5), ("end_turn", 5), ("tool_use", 3600)
for kind in ("subagent", "teammate"):
    assert stop_with(with_subagents(FINISHED, RUNNING), kind) == "", kind
    for quiet in ((FINISHED,), (STALE,), (FINISHED, STALE), ()):
        assert "1.1 fix parser" in stop_with(with_subagents(*quiet), kind), quiet

# a fresh transcript whose agent the harness no longer runs does not count
assert "1.1 fix parser" in stop_with(with_subagents(RUNNING))
assert "1.1 fix parser" in stop_with(with_subagents(RUNNING), "shell")
assert "1.1 fix parser" in stop_with(
    with_subagents(RUNNING), "subagent", status="completed"
)

# the other two checks still block while a subagent runs
mr_answers[key] = False
out = stop_with(with_subagents(RUNNING), "subagent")
assert "ai-tooling/monitor feat-x" in out and "fix parser" not in out, out
mod.turn_off("s3w", wrap=True)
out = run(
    {
        "hook_event_name": "Stop",
        "session_id": "s3w",
        "transcript_path": with_subagents(RUNNING),
        "background_tasks": [{"type": "subagent", "status": "running"}],
    }
)
assert "`wrap` skill" in out, out

# MR exists and nothing ready -> pass, and the branch is cached so it is not looked up again
ready_now.clear()
mr_answers[key] = True
path = transcript(GITLAB_NEW)
assert (
    run({"hook_event_name": "Stop", "session_id": "s3", "transcript_path": path}) == ""
)
lookups.clear()
assert (
    run({"hook_event_name": "Stop", "session_id": "s3", "transcript_path": path}) == ""
)
assert lookups == [], lookups

# lookup failure (None) fails open
mr_answers[("gitlab.rechargeapps.net/g/p", "feat-z")] = None
assert (
    run(
        {
            "hook_event_name": "Stop",
            "session_id": "s3",
            "transcript_path": transcript(FORCED),
        }
    )
    == ""
)

# pushes before auto mode started are ignored
mod.turn_on("s4", "x")
state = mod.read_state(mod.state_path("s4"))
state["started"] = 4102444800 + 1  # after the fixture timestamp
mod.write_state(mod.state_path("s4"), state)
lookups.clear()
assert (
    run(
        {
            "hook_event_name": "Stop",
            "session_id": "s4",
            "transcript_path": transcript(GITLAB_NEW),
        }
    )
    == ""
)
assert lookups == []


# run end: --off leaves a wrap marker; stop blocks once until the wrap skill runs
def records(*blocks, kind="assistant"):
    path = tmp / f"w{time.time_ns()}.jsonl"
    recs = [
        {"type": kind, "timestamp": "2099-01-01T00:00:00Z", "message": {"content": b}}
        for b in blocks
    ]
    path.write_text("\n".join(json.dumps(r) for r in recs))
    return str(path)


SKILL_WRAP = [
    {"type": "tool_use", "id": "w1", "name": "Skill", "input": {"skill": "wrap"}}
]
SKILL_OTHER = [
    {"type": "tool_use", "id": "w2", "name": "Skill", "input": {"skill": "burn"}}
]
TYPED_WRAP = (
    "<command-message>wrap</command-message>\n<command-name>/wrap</command-name>"
)
ready_now.clear()

os.environ["CLAUDE_CODE_SESSION_ID"] = "s5"
mod.turn_on("s5", "plan.md")
buf = io.StringIO()
with redirect_stdout(buf):
    mod.cli(["--off"])
assert "wrap" in buf.getvalue(), buf.getvalue()
assert mod.read_state(mod.state_path("s5")) is None
assert mod.wrap_path("s5").exists()
out = json.loads(
    run(
        {
            "hook_event_name": "Stop",
            "session_id": "s5",
            "transcript_path": records(SKILL_OTHER),
        }
    )
)
assert out["decision"] == "block" and "`wrap` skill" in out["reason"], out
assert not mod.wrap_path("s5").exists()
assert (
    run(
        {
            "hook_event_name": "Stop",
            "session_id": "s5",
            "transcript_path": records(SKILL_OTHER),
        }
    )
    == ""
)

for wrapped in (records(SKILL_WRAP), records(TYPED_WRAP, kind="user")):
    mod.turn_off("s6", wrap=True)
    assert (
        run({"hook_event_name": "Stop", "session_id": "s6", "transcript_path": wrapped})
        == ""
    )
    assert not mod.wrap_path("s6").exists()

# a wrap from before --off does not count
mod.turn_off("s7", wrap=True)
mod.wrap_path("s7").write_text(str(4102444800 + 1))
assert (
    json.loads(
        run(
            {
                "hook_event_name": "Stop",
                "session_id": "s7",
                "transcript_path": records(SKILL_WRAP),
            }
        )
    )["decision"]
    == "block"
)

# /auto off typed by the user aborts: no wrap owed; re-entry clears a stale marker
mod.turn_off("s8", wrap=True)
run({"hook_event_name": "UserPromptSubmit", "session_id": "s8", "prompt": "/auto off"})
assert not mod.wrap_path("s8").exists()
mod.turn_off("s9", wrap=True)
mod.turn_on("s9", "next")
assert not mod.wrap_path("s9").exists()

# antigravity transcript: detects unshipped push, wrap skill read, and --session CLI without CLAUDE_CODE_SESSION_ID
agy_push = tmp / f"agy_push_{time.time_ns()}.jsonl"
agy_push.write_text(
    "\n".join(
        json.dumps(r)
        for r in [
            {
                "type": "USER_INPUT",
                "created_at": "2099-01-01T00:00:00Z",
                "content": "<USER_REQUEST>push</USER_REQUEST>",
            },
            {
                "type": "PLANNER_RESPONSE",
                "created_at": "2099-01-01T00:00:01Z",
                "content": "",
                "tool_calls": [
                    {
                        "name": "run_command",
                        "args": {
                            "CommandLine": json.dumps("git push -u origin feat-x")
                        },
                    }
                ],
            },
            {
                "type": "GENERIC",
                "created_at": "2099-01-01T00:00:02Z",
                "status": "DONE",
                "content": GITLAB_NEW,
            },
        ]
    )
)
saved_sid = os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
try:
    buf = io.StringIO()
    with redirect_stdout(buf):
        mod.cli(["--session", "s-agy", "--on", "agy plan"])
    assert "AUTO MODE on (scope: agy plan)" in buf.getvalue()
    mr_answers[key] = False
    out = json.loads(
        run(
            {
                "hook_event_name": "Stop",
                "session_id": "s-agy",
                "transcript_path": str(agy_push),
            }
        )
    )
    assert out["decision"] == "block" and "ai-tooling/monitor feat-x" in out["reason"]
    buf = io.StringIO()
    with redirect_stdout(buf):
        mod.cli(["--session", "s-agy", "--off"])
    agy_wrap = tmp / f"agy_wrap_{time.time_ns()}.jsonl"
    agy_wrap.write_text(
        "\n".join(
            json.dumps(r)
            for r in [
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2099-01-01T00:00:01Z",
                    "content": "",
                    "tool_calls": [
                        {
                            "name": "read_file",
                            "args": {
                                "Path": json.dumps(
                                    "/Users/bryan/dev/claude-code-config/skills/wrap/SKILL.md"
                                )
                            },
                        }
                    ],
                }
            ]
        )
    )
    assert (
        run(
            {
                "hook_event_name": "Stop",
                "session_id": "s-agy",
                "transcript_path": str(agy_wrap),
            }
        )
        == ""
    )
finally:
    if saved_sid is not None:
        os.environ["CLAUDE_CODE_SESSION_ID"] = saved_sid

print("ok")
