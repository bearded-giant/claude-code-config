import argparse
import html
import importlib.util
import io
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
import urllib.error
from pathlib import Path
from typing import Any

import pytest

os.environ.setdefault("LANEWATCH_STATE", str(Path(tempfile.mkdtemp()) / "state"))


def load() -> Any:
    spec = importlib.util.spec_from_file_location(
        "slack_intake", Path(__file__).with_name("slack_intake.py")
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    # the engine's own tests load these under a state dir of their own
    for shared in ("lanewatch_tick", "lane_tasks", "context_reset"):
        sys.modules.pop(shared, None)
    return module


mod = load()
REAL_RUN = mod.run
REAL_POST = mod.post
SRC, SRC2, HOME = "C0AAAAAAAA1", "C0AAAAAAAA2", "C0HOMEHOME1"
ME, OTHER = "U0OWNER0001", "U0OTHER0001"
TOKEN = "xoxb-111-222-sEcReT"
NOW = time.time()
VARS = {
    "conversations": [
        {"id": SRC, "name": "explorer talk"},
        {"id": SRC2, "name": "haku asks"},
    ],
    "home": HOME,
    "home_user": ME,
    "dry": False,
}
GATE = """
import re
FIX = {"data-warden": re.compile(r"factory/maint/data-warden/x"), "ask": re.compile(r"factory/maint/ask/[1-9][0-9]*-[a-z0-9-]+")}
ROUTED = re.compile(
    r"(?:^|/)(?:page|layout|route)\\.[jt]sx?$"
)
NEVER = ("ci/", "components/ui/")
NEVER_FILES = {"package.json"}
"""
ALLOWED = {"paths": ["components/", "app/(app)/*/_components/", "docs/"]}
TOP = "cancelled orders vanish from the churn page when i filter by plan and then by month"


def ts(offset=0.0):
    return f"{NOW + offset:.6f}"


class World:
    def __init__(self):
        self.argv, self.posts, self.messages = [], [], []
        self.down, self.token = set(), TOKEN
        self.prs, self.tasks, self.files, self.tags = [], [], {}, []
        self.variables = {"FACTORY_APP": "ai-reports-factory"}
        self.allowed = None
        self.die_after_post = False
        self.page = "https://klaviyo-data-explorer.vercel.app/x\nTitle\nbody"

    def ran(self, *words):
        return [a for a in self.argv if all(w in a for w in words)]

    def run(self, argv, timeout=30):
        argv = [str(a) for a in argv]
        self.argv.append(argv)
        line = " ".join(argv)
        for down in self.down:
            if down in line:
                raise mod.Fail(f"{down}: down")
        if argv[0] == "security":
            if not self.token:
                raise mod.Fail("security: not found")
            return self.token + "\n"
        if "board tasks ai-reports/feedback" in line:
            labels = dict(
                argv[i + 1].split("=", 1) for i, a in enumerate(argv) if a == "--label"
            )
            state = argv[argv.index("--state") + 1]
            hit = [
                {"message": t}
                for t in self.tasks
                if state in ("all", t["task"]["state"])
                and all(t["labels"].get(k) == v for k, v in labels.items())
            ]
            return json.dumps({"tasks": hit, "cursor": None})
        if argv[:3] == ["gh", "pr", "list"]:
            return json.dumps(self.prs)
        if argv[:3] == ["gh", "pr", "view"]:
            pr = next(p for p in self.prs if str(p["number"]) == argv[3])
            return json.dumps(pr)
        if argv[:3] == ["gh", "variable", "list"]:
            return json.dumps(
                [{"name": k, "value": v} for k, v in self.variables.items()]
            )
        if "graphql" in line:
            nodes = [
                {"name": n, "target": {"oid": o, "committedDate": d}}
                for n, o, d in self.tags
            ]
            return json.dumps({"data": {"repository": {"refs": {"nodes": nodes}}}})
        if "contents/factory/maint/ask.json" in line:
            if self.allowed is None:
                raise mod.Fail("gh api: gh: Not Found (HTTP 404)")
            return json.dumps(self.allowed)
        if "contents/ci/automerge.py" in line:
            return GATE
        if "/files" in line:
            number = line.split("/pulls/")[1].split("/")[0]
            return "\n".join(self.files.get(number, []))
        if argv[0] == "node":
            Path(argv[3] + ".txt").write_text(self.page)
            Path(argv[3] + ".links.txt").write_text("a | b")
        return "done\n"

    def post(self, url, form, headers, timeout):
        assert headers["Authorization"] == f"Bearer {self.token}"
        assert form["channel"] == HOME
        method = url.rsplit("/", 1)[1]
        if method == "chat.postMessage":
            at = f"{time.time() + len(self.posts) / 1000:.6f}"
            self.posts.append(form)
            self.say(form["text"], at, form.get("thread_ts"), bot=True)
            if self.die_after_post:
                self.die_after_post = False
                raise TimeoutError(TOKEN)
            return {"ok": True, "ts": at}
        if method == "conversations.replies":
            got = [
                m
                for m in self.messages
                if form["ts"] in (m["ts"], m.get("thread_ts"))
                and (m["ts"] == form["ts"] or m["ts"] > form.get("oldest", ""))
            ]
        else:
            got = [m for m in self.messages if not m.get("thread_ts")]
            got = [m for m in got if m["ts"] > form.get("oldest", "")][::-1]
        return {"ok": True, "messages": got}

    def say(self, text, at, thread=None, user=OTHER, bot=False):
        m = {"ts": at, "text": text, "user": user}
        if bot:
            m["bot_id"] = "B0BOT"
        if thread:
            m["thread_ts"] = thread
            top = next(x for x in self.messages if x["ts"] == thread)
            top["latest_reply"] = max(at, top.get("latest_reply", ""))
        self.messages.append(m)


@pytest.fixture(name="w")
def world(monkeypatch, tmp_path):
    w = World()
    w.config = tmp_path / "lanewatch.json"
    monkeypatch.setattr(mod.engine, "BASE", tmp_path / "tick")
    monkeypatch.setattr(mod.engine.lane_tasks, "CONFIG", w.config)
    monkeypatch.setattr(mod, "run", w.run)
    monkeypatch.setattr(mod, "post", w.post)
    w.dir = tmp_path / "tick" / "slack-intake"
    configure(w)
    return w


def configure(w, **changes):
    block = {"tick": {"vars": {**VARS, **changes}}}
    w.config.write_text(
        json.dumps({"slack-intake": block, "slack-intake-replay": block})
    )


@pytest.fixture(name="cli")
def runner(w, monkeypatch, capsys):
    assert w

    def call(*args, stdin=""):
        monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
        capsys.readouterr()
        rc = mod.main([str(a) for a in args])
        got = capsys.readouterr()
        assert TOKEN not in got.out + got.err
        return rc, got.out.strip(), got.err.strip()

    return call


def msg(at, text=TOP, **more):
    m = {"conversation": SRC, "ts": at, "class": "ask", "from": "Dana Reyes"}
    return {**m, "text": text, **more}


def filed(cli, request="12", at=None):
    at = at or ts(1)
    cli("conversations")
    assert cli("add", stdin=json.dumps(msg(at)))[0] == 0
    assert cli("settle", f"{SRC}:{at}", "filed", "--request", request)[0] == 0
    return f"{SRC}:{at}"


def pull(number=701, state="OPEN", kind="ask", request="12", **more):
    pr = {
        "number": number,
        "state": state,
        "isDraft": False,
        "author": {"login": "app/ai-reports-factory", "is_bot": True},
        "title": "fix(ui): keep cancelled orders",
        "url": f"https://github.com/RechargePayments/haku-reporting/pull/{number}",
        "headRefName": f"factory/maint/{kind}/{request}-cancelled-orders",
        "headRefOid": "abcdef0123456789",
        "mergedAt": None,
        "mergeCommit": None,
    }
    return {**pr, **more}


def task(request="12", state="ready", job="feedback", **labels):
    return {
        "id": f"msg_{job}-{request}_1",
        "channel": "ai-reports/feedback",
        "labels": {"job": job, "repo": "ai-reports", "key": request, **labels},
        "task": {"state": state, "blocked": None},
    }


def texts(w):
    return [html.unescape(p["text"]) for p in w.posts]


def rows(w):
    return [json.loads(ln) for ln in (w.dir / "ledger.jsonl").read_text().splitlines()]


def test_a_message_lands_once_and_an_edit_reopens_it(w, cli):
    key = filed(cli)
    rc, _, err = cli("add", stdin=json.dumps(msg(ts(1))))
    assert (rc, "already here, filed" in err, len(rows(w))) == (2, True, 1)
    rc, out, _ = cli("add", stdin=json.dumps(msg(ts(1), "only the plan filter")))
    assert (rc, out) == (0, f"{key} reopened: its text changed")
    row = rows(w)[0]
    assert (row["status"], row["requests"], row["text"]) == (
        "pending",
        ["12"],
        "only the plan filter",
    )
    assert json.loads(cli("open")[1])["key"] == key


@pytest.mark.parametrize(
    "bad",
    [
        {"conversation": "C0ELSEWHERE"},
        {"ts": "yesterday"},
        {"class": "urgent"},
        {"from": " "},
        {"text": ""},
        {"channel": SRC},
        {"thread": "-1"},
    ],
)
def test_a_malformed_message_is_refused_and_nothing_lands(w, cli, bad):
    both = json.dumps([msg(ts(1)), {**msg(ts(2)), **bad}])
    assert cli("add", stdin=both)[0] == 2
    assert not (w.dir / "ledger.jsonl").exists()


def test_a_raw_newline_in_the_json_is_refused(cli):
    assert (
        cli("add", stdin=json.dumps(msg(ts(1), "a b")).replace("a b", "a\nb"))[0] == 2
    )


def test_filed_needs_a_request_and_a_closed_row_is_not_open(cli):
    cli("add", stdin=json.dumps([msg(ts(1)), msg(ts(2), **{"class": "none"})]))
    assert cli("settle", f"{SRC}:{ts(1)}", "filed")[0] == 2
    assert cli("settle", f"{SRC}:{ts(9)}", "none")[0] == 2
    assert [json.loads(x)["ts"] for x in cli("open")[1].splitlines()] == [ts(1)]
    assert cli("settle", f"{SRC}:{ts(1)}", "listed", "--row", "24")[0] == 0
    assert cli("open")[1] == ""


def test_a_cursor_never_moves_back_nor_into_the_future(w, cli):
    cli("cursor", SRC, ts(-100))
    rc, out, _ = cli("cursor", SRC, ts(-200))
    assert (rc, out) == (0, f"{SRC} kept at {ts(-100)}")
    assert cli("cursor", SRC, ts(9999))[0] == 2
    assert cli("cursor", HOME, ts(-50))[0] == 2
    cli("cursor", SRC, ts(-300), "--thread", ts(-400))
    cli("cursor", SRC, ts(-350), "--thread", ts(-400))
    at = json.loads((w.dir / "cursors.json").read_text())[SRC]
    assert at == {"ts": ts(-100), "threads": {ts(-400): ts(-300)}}


def test_a_new_conversation_starts_at_now_and_keeps_that_start(cli):
    before = f"{time.time():.6f}"
    first = json.loads(cli("conversations")[1])
    assert [c["id"] for c in first] == [SRC, SRC2]
    assert before <= first[0]["oldest"] <= f"{time.time():.6f}"
    assert json.loads(cli("conversations")[1]) == first
    assert cli("seen", SRC, ts(-3600))[1] == ""


def test_seen_waits_for_a_cursor(cli):
    assert cli("seen", SRC, ts(1))[0] == 2


def test_parents_are_a_week_of_messages_with_their_last_reply(cli):
    cli("cursor", SRC, ts(-50), "--thread", ts(-90))
    cli("cursor", SRC, ts(-8 * 86400), "--thread", ts(-9 * 86400))
    reply = msg(ts(-10), thread=ts(-20), **{"class": "none"})
    cli("add", stdin=json.dumps([msg(ts(-8 * 86400)), msg(ts(-20)), reply]))
    parents = json.loads(cli("conversations")[1])[0]["parents"]
    assert parents == [
        {"ts": ts(-90), "last_reply": ts(-50)},
        {"ts": ts(-20), "last_reply": ts(-10)},
    ]
    got = cli("seen", SRC, ts(-40), ts(-60), ts(-90), "--thread", ts(-90))[1]
    assert got == ts(-40)


def test_101_messages_over_two_pages_are_all_seen_oldest_first(cli):
    cli("conversations")
    stamps = [ts(10 + i) for i in range(101)]
    pages = stamps[1:][::-1] + stamps[:1]
    assert cli("seen", SRC, *pages)[1].splitlines() == stamps
    assert cli("add", stdin=json.dumps([msg(t) for t in pages]))[0] == 0
    assert [json.loads(x)["ts"] for x in cli("open")[1].splitlines()] == stamps
    assert cli("seen", SRC, *pages)[1] == ""


def test_two_processes_adding_at_once_both_land(w, tmp_path):
    code = (
        "import sys, json, io; from pathlib import Path; sys.path.insert(0, sys.argv[1])\n"
        "import slack_intake as m\n"
        "m.engine.lane_tasks.CONFIG = Path(sys.argv[2])\n"
        "for x in json.loads(sys.argv[3]):\n"
        "    sys.stdin = io.StringIO(json.dumps(x))\n"
        "    assert m.main(['add']) == 0\n"
    )
    env = {**os.environ, "LANEWATCH_STATE": str(tmp_path)}
    argv = [sys.executable, "-c", code, str(mod.HERE), str(w.config)]
    split = [[msg(ts(100 * p + i)) for i in range(20)] for p in (1, 2)]
    procs = [
        subprocess.Popen(argv + [json.dumps(part)], env=env, cwd=tmp_path)
        for part in split
    ]
    assert [p.wait(60) for p in procs] == [0, 0]
    assert len(rows(w)) == 40


def test_a_broken_ledger_stops_everything_rather_than_starting_over(w, cli):
    filed(cli)
    (w.dir / "ledger.jsonl").write_text('{"key": ')
    rc, _, err = cli("add", stdin=json.dumps(msg(ts(1))))
    assert (rc, "does not parse" in err) == (1, True)
    assert (w.dir / "ledger.jsonl").read_text() == '{"key": '


def test_tell_opens_one_thread_an_item_and_posts_a_key_once(w, cli):
    key = filed(cli)
    assert cli("tell", "--item", key, stdin="which page <!channel> & plan?")[0] == 0
    assert w.posts[0]["text"] == "which page &lt;!channel&gt; &amp; plan?"
    assert "thread_ts" not in w.posts[0]
    assert (
        "already told"
        in cli("tell", "--item", key, stdin="which page <!channel> & plan?")[1]
    )
    cli("tell", "--item", key, "--key", "again", stdin="still waiting")
    cli("tell", "--item", key, "--key", "again", stdin="still waiting, reworded")
    assert len(w.posts) == 2
    assert w.posts[1]["thread_ts"] == w.messages[0]["ts"]
    assert cli("tell", "--item", f"{SRC}:{ts(77)}", stdin="x")[0] == 2
    assert cli("tell", stdin=" ")[0] == 2


def test_tell_refuses_a_conversation_it_reads(w, cli):
    for dry in (False, True):
        configure(w, home=SRC, dry=dry)
        rc, _, err = cli("tell", stdin="hello")
        assert (rc, "never posted" in err) == (2, True)
    assert not w.posts and not w.ran("security")


def test_a_tell_that_died_after_slack_took_it_is_not_posted_again(w, cli):
    key = filed(cli)
    w.die_after_post = True
    rc, _, err = cli("tell", "--item", key, stdin="see https://x.y/z & answer")
    assert (rc, err) == (1, "slack chat.postMessage: TimeoutError")
    w.messages[0]["text"] = "see <https://x.y/z> &amp; answer"
    assert cli("tell", "--item", key, stdin="see https://x.y/z & answer")[0] == 0
    assert len(w.posts) == 1
    cli("tell", "--item", key, stdin="next")
    assert w.posts[1]["thread_ts"] == w.messages[0]["ts"]


def test_a_tell_slack_never_took_is_posted_on_the_next_try(w, cli):
    w.token = ""
    rc, _, err = cli("tell", "--key", "k", stdin="hello")
    assert (rc, "no bot token" in err) == (1, True)
    assert cli("replies")[0] == 1
    w.token = TOKEN
    assert cli("tell", "--key", "k", stdin="hello")[0] == 0
    assert len(w.posts) == 1


def test_replies_are_the_owners_alone_until_handled(w, cli):
    key = filed(cli)
    cli("tell", "--item", key, stdin="go ahead?")
    top = w.messages[0]["ts"]
    w.say("yes do it", ts(20), top)
    w.say("yes &amp; now", ts(21), top, user=ME)
    w.say("yes", ts(22), top, user=ME, bot=True)
    w.say("yes", ts(23), user=ME)
    got = json.loads(cli("replies")[1])
    assert got == [{"item": key, "thread": top, "ts": ts(21), "text": "yes & now"}]
    assert cli("watch")[1] == "1 new from the owner in home: run replies"
    assert cli("handled", top, ts(21))[0] == 0
    assert json.loads(cli("replies")[1]) == []
    assert cli("watch")[1] == ""
    before = len(w.argv)
    cli("replies")
    assert len(w.argv) == before + 1


def test_a_thread_slack_gives_no_latest_reply_for_is_still_read(w, cli):
    cli("tell", "--key", "k", stdin="go ahead?")
    w.say("no", ts(20), w.messages[0]["ts"], user=ME)
    del w.messages[0]["latest_reply"]
    w.messages[0]["reply_count"] = 1
    assert [r["text"] for r in json.loads(cli("replies")[1])] == ["no"]


def test_an_answer_goes_in_the_thread_of_a_tell_that_had_a_key_alone(w, cli):
    assert cli("tell", "--key", "pr-60-row-24", stdin="row 24")[0] == 0
    assert cli("tell", "--item", "pr-60-row-24", "--key", "re-1", stdin="ok")[0] == 0
    first, second = w.messages
    assert second["thread_ts"] == first["ts"]
    assert cli("tell", "--item", "pr-61-row-25", stdin="who")[0] == 2


def test_text_comes_from_one_file_once(w, cli):
    cli("conversations")
    given = w.dir / "in.txt"
    odd = 'it\'s `x` $(id)\nEOF\n{"a": 1}'
    given.write_text(json.dumps([msg(ts(1), odd)]))
    assert cli("add", "--file", stdin="not read")[0] == 0
    assert rows(w)[0]["text"] == odd and not given.exists()
    rc, _, err = cli("add", "--file")
    assert (rc, str(given) in err) == (2, True)
    given.write_text("a table that sorts by name")
    assert cli("check-text", f"{SRC}:{ts(1)}", "--file")[:2] == (0, "ok")
    given.write_text("seen\n\ntwice")
    assert cli("tell", "--key", "one", "--file")[0] == 0
    assert texts(w) == ["seen\n\ntwice"]


def test_a_text_is_checked_against_every_message_it_draws_on(w, cli):
    cli("conversations")
    two = [msg(ts(1)), {**msg(ts(2), "same here"), "from": "Priya Shah"}]
    assert cli("add", stdin=json.dumps(two))[0] == 0
    keys = [r["key"] for r in rows(w)]
    assert cli("check-text", keys[0], stdin="priya also asked")[0] == 0
    assert cli("check-text", *keys, stdin="priya also asked")[0] == 2


def test_the_token_never_leaves(w, cli, monkeypatch):
    def refuse(url, form, headers, timeout):
        raise urllib.error.HTTPError(url, 500, TOKEN, headers, None)

    monkeypatch.setattr(mod, "post", refuse)
    assert cli("tell", stdin="hello")[0] == 1
    assert cli("replies")[0] == 1
    assert cli("watch")[0] == 0
    # a token urllib would refuse as a header, and quote while refusing
    monkeypatch.setattr(mod, "post", REAL_POST)
    w.token = f"{TOKEN}\nX-Bad: 1"
    assert cli("replies")[2].startswith("no bot token")
    cli("watch")
    for path in w.dir.rglob("*"):
        assert TOKEN not in path.read_text()
    assert not [a for a in w.argv if TOKEN in " ".join(a)]


def test_a_failed_command_gives_one_line_and_never_its_output(monkeypatch):
    monkeypatch.setattr(mod, "run", REAL_RUN)
    with pytest.raises(mod.Fail) as got:
        mod.run(("sh", "-c", "echo se''cret; printf 'a\\nlast' >&2; exit 3"))
    assert str(got.value).endswith("last") and "secret" not in str(got.value)
    with pytest.raises(mod.Fail, match="TimeoutExpired"):
        mod.run(("sleep", "5"), timeout=0.1)


@pytest.mark.parametrize(
    "text",
    [
        "Dana wants the churn page fixed",
        "asked by dana reyes",
        "from the Explorer Talk group",
        f"seen in {SRC2.lower()}",
        "https://recharge.slack.com/archives/x/p1",
        "Churn page: when I filter by plan, and nothing shows",
    ],
)
def test_check_text_refuses_what_gives_the_source_away(cli, text):
    key = filed(cli)
    assert cli("check-text", key, stdin=text)[0] == 2


def test_check_text_passes_a_rewording(cli):
    key = filed(cli)
    text = "Churn page: cancelled orders are missing once the plan and month filters are both set"
    assert cli("check-text", key, stdin=text)[:2] == (0, "ok")
    assert cli("check-text", key, stdin="filter by plan and then by month")[0] == 0
    assert cli("check-text", key)[0] == 2


def test_watch_is_silent_and_calls_nothing_when_nothing_is_open(w, cli):
    assert cli("watch") == (0, "", "")
    assert not w.ran("gh") and not w.ran("vercel") and not w.posts


def test_an_open_pull_request_waits_while_there_is_no_list(w, cli):
    key = filed(cli)
    w.prs, w.files = [pull()], {"701": ["components/table.tsx"]}
    for _ in range(3):
        assert cli("watch")[1] == ""
    assert len(w.posts) == 1
    assert texts(w)[0].endswith("is open and waits for you: no list yet")
    assert (
        mod.Intake("slack-intake").state()["threads"][w.messages[0]["ts"]]["item"]
        == key
    )


@pytest.mark.parametrize(
    "files, maint, change, said",
    [
        (["components/a.tsx", "app/(app)/x/_components/b.tsx"], "ask", {}, None),
        (["components/a.tsx"], "finding, ask", {}, None),
        (["components/a.tsx"], "", {}, "asks do not merge alone yet"),
        (["components/a.tsx"], "finding", {}, "asks do not merge alone yet"),
        (["components/a.tsx", "lib/b.ts"], "ask", {}, "lib/b.ts is outside the list"),
        (["app/(app)/x/y/_components/b.tsx"], "ask", {}, "outside the list"),
        (["components/ui/a.tsx"], "ask", {}, "components/ui/a.tsx is always yours"),
        (["docs/page.tsx"], "ask", {}, "docs/page.tsx is always yours"),
        (["docs/../ci/a.py"], "ask", {}, "is always yours"),
        ([], "ask", {}, "it changes no file"),
        (["docs/a"], "ask", {"kind": "feedback"}, "a store user wrote the request"),
        (
            ["docs/a"],
            "ask",
            {"author": {"login": "someone", "is_bot": False}},
            "the factory did not open it",
        ),
        (
            ["docs/a"],
            "ask",
            {"headRefName": "factory/maint/ask/12-Bad"},
            "its branch is not one the gate knows",
        ),
    ],
)
def test_the_reason_it_waits_is_the_gates_own(w, cli, files, maint, change, said):
    filed(cli)
    w.allowed, w.variables["FACTORY_MAINT"] = ALLOWED, maint
    w.prs, w.files = [pull(**change)], {"701": files}
    cli("watch")
    if said:
        assert "waits for you: " in texts(w)[0] and texts(w)[0].endswith(said)
    else:
        assert "merges alone once its checks and review pass" in texts(w)[0]


def test_an_unreadable_rule_never_reads_as_merging_alone(w, cli):
    filed(cli)
    w.allowed, w.variables["FACTORY_MAINT"] = ALLOWED, "ask"
    w.prs, w.files = [pull()], {"701": ["components/a.tsx"]}
    w.down = {"variable list"}
    cli("watch")
    cli("watch")
    assert [t.split(" is open and ")[1] for t in texts(w)] == [
        "waits for you: what merges alone could not be read"
    ]
    w.down = set()
    cli("watch")
    assert "merges alone once" in texts(w)[1]


def test_what_was_told_stands_while_the_rules_cannot_be_read(w, cli):
    filed(cli)
    w.allowed, w.variables["FACTORY_MAINT"] = ALLOWED, "ask"
    w.prs, w.files = [pull()], {"701": ["components/a.tsx"]}
    cli("watch")
    w.down = {"variable list"}
    cli("watch")
    assert ["merges alone once" in t for t in texts(w)] == [True]


def test_only_a_push_that_changes_the_answer_is_told(w, cli):
    filed(cli)
    w.allowed, w.variables["FACTORY_MAINT"] = ALLOWED, "ask"
    w.prs, w.files = [pull()], {"701": ["components/a.tsx"]}
    cli("watch")
    cli("watch")
    assert len(w.ran("--paginate")) == 1
    w.prs[0]["headRefOid"] = "7654321aaaa"
    cli("watch")
    assert (len(w.ran("--paginate")), len(w.posts)) == (2, 1)
    w.prs[0]["headRefOid"] = "1234567aaaa"
    w.files["701"].append("lib/x.ts")
    cli("watch")
    assert [("merges alone" in t, "lib/x.ts" in t) for t in texts(w)] == [
        (True, False),
        (False, True),
    ]
    assert w.posts[1]["thread_ts"] == w.messages[0]["ts"]


def test_a_draft_or_a_closed_or_another_requests_pull_request_says_nothing(w, cli):
    filed(cli)
    w.prs = [
        pull(isDraft=True),
        pull(702, "CLOSED"),
        pull(703, request="13"),
        pull(704, kind="finding"),
    ]
    cli("watch")
    assert not w.posts


def merged(ago):
    at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - ago))
    return pull(state="MERGED", mergedAt=at, mergeCommit={"oid": "f00d"})


def test_a_merge_is_told_with_its_release_and_ends_the_request(w, cli):
    key = filed(cli)
    w.prs = [merged(600)]
    w.tags = [("v0.1.1", "0ld", "2020-01-01T00:00:00Z")]
    cli("watch")
    assert not w.posts
    w.tags += [
        ("v0.1.3", "beef", "2999-01-02T00:00:00Z"),
        ("v0.1.2", "f00d", "2999-01-01T00:00:00Z"),
    ]
    cli("watch")
    assert texts(w)[0].endswith(
        "merged, out in v0.1.2. revert: gh pr revert 701 -R RechargePayments/haku-reporting"
    )
    assert [(r["key"], r["status"]) for r in rows(w)] == [(key, "merged")]
    before = len(w.ran("gh"))
    cli("watch")
    assert (len(w.ran("gh")), len(w.posts)) == (before, 1)


def test_a_merge_no_release_took_is_told_after_an_hour(w, cli):
    filed(cli)
    w.prs = [merged(4000)]
    cli("watch")
    assert "merged, in no release yet" in texts(w)[0]


def test_a_blocked_run_is_told_once_with_its_question(w, cli):
    filed(cli, "7")
    finding = task("7", "blocked", "finding")
    mine = task("7", "blocked")
    for t, why in ((finding, "not this"), (mine, "decline, dup or plan?")):
        t["task"]["blocked"] = {"kind": "needs_input", "reason": why}
    w.tasks = [finding, mine]
    cli("watch")
    cli("watch")
    assert texts(w) == ["request 7: its run is blocked: decline, dup or plan?"]


def test_one_failing_call_neither_stops_the_others_nor_is_forgotten(w, cli):
    key = filed(cli)
    cli("tell", "--item", key, stdin="go?")
    w.say("yes", ts(30), w.messages[0]["ts"], user=ME)
    blocked = task(state="blocked")
    blocked["task"]["blocked"] = {"reason": "which page?"}
    w.prs, w.tasks = [pull()], [blocked]
    w.down = {"vercel"}
    rc, out, _ = cli("watch")
    assert (rc, out) == (0, "1 new from the owner in home: run replies")
    cli("watch")
    assert ["is open and" in t for t in texts(w)] == [False, True]
    log = (w.dir / "tick.log").read_text()
    assert log.count("intake: vercel: down") == 1
    w.down = {"gh pr list"}
    assert cli("watch")[1] == "1 new from the owner in home: run replies"
    assert texts(w)[-1].endswith("blocked: which page?")


def test_a_failed_tell_is_tried_again(w, cli):
    filed(cli)
    w.prs, w.token = [pull()], ""
    assert cli("watch")[:2] == (0, "")
    w.token = TOKEN
    cli("watch")
    assert len(w.posts) == 1


def test_a_quiet_gate_is_told_once_but_not_when_the_mac_slept(w, cli, monkeypatch):
    gate = {"tick": {}}
    cfg = json.loads(w.config.read_text())
    w.config.write_text(json.dumps({**cfg, "slack-intake-gate": gate}))
    clock = {"at": NOW}
    monkeypatch.setattr(mod.time, "time", lambda: clock["at"])
    log = mod.engine.home("slack-intake-gate") / "ticks.jsonl"
    lines = [
        {"start": NOW - 60, "ok": True, "result": "woke: 2 new"},
        {"start": NOW, "ok": False, "result": "quiet"},
    ]
    log.write_text("\n".join(json.dumps(ln) for ln in lines))
    cli("watch")
    clock["at"] += 9 * 3600
    cli("watch")
    assert not w.posts
    for _ in range(9):
        clock["at"] += 900
        cli("watch")
    assert len(w.posts) == 1 and "slack-intake-gate has had no good run" in texts(w)[0]


@pytest.mark.parametrize(
    "said, good",
    [
        ("quiet", True),
        ("`quiet`\n", True),
        ("woke: 12 new", True),
        ("unread: haku asks", False),
        ("woke: 2 new\nunread: haku asks", False),
        ("Permission to use the tool was denied", False),
    ],
)
def test_a_gate_run_is_good_only_when_it_read_everything(w, said, good):
    assert w
    log = mod.engine.home("g-gate") / "ticks.jsonl"
    log.write_text(json.dumps({"start": NOW, "ok": True, "result": said}))
    assert mod.last_good("g-gate") == (NOW if good else 0)


def test_wake_queues_an_event_without_text(cli):
    assert cli("wake", "3")[0] == 0
    events = mod.engine.queued("slack-intake")
    assert [(e["kind"], e["text"]) for e in events] == [("slack", "3 new in Slack")]
    for bad in ("0", "three", "3; rm"):
        assert cli("wake", bad)[0] == 2


BOARD = ["--name", "factory", "--scope", "rechargeapps"]
VERCEL = ["env", "-u", "VERCEL_TOKEN", "vercel", "board"]


def test_release_labels_the_one_task_of_that_request(w, cli):
    w.tasks = [task("12", job="finding"), task("12"), task("13")]
    assert cli("release", "12")[0] == 0
    assert w.argv == [
        [*VERCEL, "tasks", "ai-reports/feedback", "--state", "all", "--label", "key=12"]
        + ["--label", "job=feedback", "--json", *BOARD],
        [*VERCEL, "label", "msg_feedback-12_1", "step=feedback", "--if-unset", "step"]
        + BOARD,
    ]


def test_decline_labels_then_cancels_and_closes_the_row(w, cli):
    filed(cli)
    w.tasks = [task()]
    assert cli("decline", "12", "Not planned,\n the export holds it.")[0] == 0
    note = "Not planned, the export holds it."
    assert w.ran("vercel")[1:] == [
        [*VERCEL, "label", "msg_feedback-12_1", "status=declined", f"note={note}"]
        + BOARD,
        [*VERCEL, "tasks", "cancel", "msg_feedback-12_1", f"declined: {note}"] + BOARD,
    ]
    assert rows(w)[0]["status"] == "declined"


def test_a_canceled_task_is_not_canceled_again(w, cli):
    w.tasks = [task(state="canceled")]
    assert cli("decline", "12", "no")[0] == 0
    assert not w.ran("cancel")


@pytest.mark.parametrize(
    "change",
    [
        {"channel": "ai-reports/other"},
        {"id": "--name"},
        {"labels": {"job": "feedback", "repo": "other", "key": "12"}},
    ],
)
def test_a_task_that_does_not_match_is_never_written(w, cli, change):
    w.tasks = [{**task(), **change}]
    assert cli("release", "12")[0] == 2
    assert cli("decline", "12", "no")[0] == 2
    assert len(w.argv) == 2


def test_no_task_or_two_tasks_are_never_written(w, cli):
    assert cli("release", "12")[0] == 1
    w.tasks = [task(), task()]
    assert cli("release", "12")[0] == 2
    assert not w.ran("label")


def test_release_leaves_a_released_or_finished_task(w, cli):
    w.tasks = [task(step="feedback")]
    assert cli("release", "12")[1] == "request 12 is released already"
    w.tasks = [task(state="completed")]
    assert cli("release", "12")[0] == 2
    assert not w.ran("label")


def test_a_note_that_names_the_requestor_is_refused(w, cli):
    filed(cli)
    w.tasks = [task()]
    assert cli("decline", "12", "Dana withdrew it")[0] == 2
    assert not w.ran("vercel")


def test_ids_that_look_like_options_are_refused(w, cli):
    for args in (
        ("release", "--", "--all"),
        ("release", "-1"),
        ("decline", "--", "-x", "no"),
        ("hold", "--", "--approve"),
        ("hold", "0"),
        ("explorer-prs", "--", "--method=POST"),
    ):
        rc, out, err = cli(*args)
        assert (rc, out, err.count("\n")) == (2, "", 0)
    assert not w.argv


def test_hold_asks_for_changes_on_this_lanes_open_pull_requests_only(w, cli):
    w.prs = [
        pull(),
        pull(702, "MERGED"),
        pull(703, headRefName="main-fix"),
        pull(704, kind="finding"),
    ]
    assert [cli("hold", n)[0] for n in (701, 702, 703, 704)] == [0, 2, 2, 0]
    held = w.ran("review")
    assert [a[3] for a in held] == ["701", "704"]
    assert "--request-changes" in held[0] and "--approve" not in held[0]


@pytest.mark.parametrize(
    "url",
    [
        "http://klaviyo-data-explorer.vercel.app/",
        "https://klaviyo-data-explorer.vercel.app.evil.com/",
        "https://klaviyo-data-explorer.vercel.app@evil.com/",
        "https://me@klaviyo-data-explorer.vercel.app/",
        "https://klaviyo-data-explorer.vercel.app:8443/",
        "https://klaviyo-data-explorer.vercel.app\\@evil.com/",
        "https://klaviyo-data-explorer.vercel.app/\n",
        "https://evil.com/https://klaviyo-data-explorer.vercel.app/",
        "javascript:alert(1)",
        "https://[",
        "",
    ],
)
def test_capture_refuses_a_foreign_url(w, cli, url):
    assert cli("capture", url)[0] == 2
    assert not w.argv


def test_capture_gives_the_text_and_keeps_no_file(w, cli, monkeypatch, tmp_path):
    url = "https://klaviyo-data-explorer.vercel.app/65874/x?y=1"
    monkeypatch.setattr(mod, "HERE", tmp_path)
    assert cli("capture", url)[0] == 1
    (tmp_path / "cdp.mjs").write_text("")
    rc, out, _ = cli("capture", url)
    assert (rc, "body" in out, "a | b" in out) == (0, True, True)
    node, script, asked, prefix = w.argv[0]
    assert (node, script, asked) == ("node", str(tmp_path / "cdp.mjs"), url)
    assert not Path(prefix).parent.exists()
    w.page = "https://accounts.google.com/signin\nSign in"
    assert cli("capture", url)[0] == 1


def test_the_explorer_repo_is_only_read(w, cli):
    assert cli("explorer-prs")[0] == 0
    assert cli("explorer-prs", "docs/research/LLM chart creation.md")[0] == 0
    assert all(a[:4] == ["gh", "api", "--method", "GET"] for a in w.argv)
    assert "docs/research/LLM%20chart%20creation.md" in w.argv[1][4]
    for bad in ("docs/research/../../.env", "docs/research", "app/page.tsx", "0"):
        assert cli("explorer-prs", bad)[0] == 2


def test_the_running_list_is_one_fixed_file(w, cli):
    cli("list-pull")
    cli("list-push")
    assert [a[2:] for a in w.argv] == [
        ["pull", str(mod.LIST)],
        ["push", str(mod.LIST)],
    ]


def test_dry_writes_nothing_outside_and_reads_no_token(w, cli):
    configure(w, dry=True)
    key = filed(cli)
    w.prs, w.tasks = [pull()], [task()]
    for args in (
        ("tell", "--item", key),
        ("list-pull",),
        ("list-push",),
        ("hold", "701"),
        ("release", "12"),
        ("decline", "12", "no"),
    ):
        rc, out, _ = cli(*args, stdin="hello")
        assert (rc, out[:10]) == (0, "dry: would")
    assert cli("replies")[1] == "[]"
    assert not w.argv
    rc, out, err = cli("watch")
    assert (rc, out, "waits for you" in err) == (0, "", True)
    assert not w.posts and not w.ran("security") and not w.ran("label")
    assert mod.Intake("slack-intake").state()["told"] == {}


def test_a_dry_that_is_no_plain_false_is_dry(w, cli):
    for value in ("false", 1, None):
        configure(w, dry=value)
        assert cli("release", "12")[1].startswith("dry: ")


def test_a_tick_uses_its_own_instance_when_the_flag_is_left_out(w, cli, monkeypatch):
    for name, used in (
        ("slack-intake-replay", "slack-intake-replay"),
        ("slack-intake-replay-gate", "slack-intake-replay"),
        ("slack-intake-gate", "slack-intake"),
    ):
        monkeypatch.chdir(mod.engine.home(name))
        assert mod.default_instance() == used
    monkeypatch.chdir(w.config.parent)
    assert mod.default_instance() == "slack-intake"
    assert cli("--instance", "nobody", "open")[0] == 1


def test_the_watch_stops_calling_out_before_the_engine_kills_it(monkeypatch):
    monkeypatch.setitem(mod.UNTIL, "at", time.monotonic() + 5)
    assert mod.left(30) <= 5
    monkeypatch.setitem(mod.UNTIL, "at", time.monotonic())
    with pytest.raises(mod.Fail, match="out of time"):
        mod.left(30)


PROMPTS = Path(__file__).resolve().parent.parent / "config" / "slack_intake"
SCRIPT = "python3 /Users/bryan/.claude/scripts/slack_intake.py"


def prompt(name, **changes):
    more = {"me": OTHER, "store": 65874, "file_store": 184386}
    tick = {
        "prompt": str(PROMPTS / f"{name}.md"),
        "vars": {**VARS, **more, **changes},
    }
    event = {"at": NOW, "kind": "slack", "text": "2 new in Slack"}
    cfg = mod.engine.settings({"tick": tick})
    return mod.engine.prompt_for("slack-intake", cfg, [event], NOW)


@pytest.mark.parametrize("name", ["gate", "tick"])
def test_a_prompt_fills_and_names_only_commands_that_exist(w, name):
    assert w
    text = prompt(name)
    assert "{{" not in text and "}}" not in text
    spans = [s.strip() for s in re.findall(r"`([^`\n]+)`", text)]
    said = [
        s.removeprefix(lead)
        for s in spans
        for lead in (f"{SCRIPT} ", "intake ")
        if s.startswith(lead) and s not in ("intake X", f"{SCRIPT} X")
    ]
    assert len(said) > 3
    sub = next(
        a for a in mod.parser()._actions if isinstance(a, argparse._SubParsersAction)
    )
    takes_text = {n for n, c in sub.choices.items() if "--file" in c.format_help()}
    for command in said:
        argv = shlex.split(re.sub(r"<[^>]+>", "x", command))
        a = mod.parser().parse_args(argv)
        assert (a.cmd in takes_text) == getattr(a, "file", False)
    flags = {f for c in sub.choices.values() for f in c._option_string_actions}
    assert set(re.findall(r"--[a-z]+", text)) <= flags


def test_the_tick_prompt_edits_the_file_the_script_syncs(w):
    assert w
    text = prompt("tick", dry=True)
    assert f"`{mod.LIST}`" in text and "Dry run: true" in text


CONFIG = json.loads((PROMPTS.parent / "lanewatch.json").read_text(encoding="utf-8"))
STATE_DIR = Path.home() / ".local/state/claude-lanewatch/tick/slack-intake"
SLACK_READS = {
    f"mcp__plugin_slack_slack__slack_read_{t}" for t in ("channel", "thread")
}
HAKU = (
    "list_stores select_store catalog query_metrics sql list_tables get_table list_models get_model get_metric"
    " find_value list_filter_values list_sources"
    " list_feature_requests send_feature_request update_feature_request"
)
EDITS = {
    f"Edit(/{p})" for p in (mod.LIST, STATE_DIR / "state.md", STATE_DIR / "in.txt")
}
GATE_ALLOW = SLACK_READS | {f"Bash({SCRIPT}:*)"}
TICK_ALLOW = (
    GATE_ALLOW
    | EDITS
    | {f"Read(/{mod.LIST})", "mcp__plugin_slack_slack__slack_read_file"}
    | {f"mcp__haku-admin__{t}" for t in HAKU.split()}
)


@pytest.mark.parametrize(
    "name, page, allow",
    [("slack-intake", "tick", TICK_ALLOW), ("slack-intake-gate", "gate", GATE_ALLOW)],
)
def test_an_instance_holds_exactly_the_tools_its_prompt_needs(w, name, page, allow):
    assert w
    cfg = mod.engine.settings(CONFIG[name])
    assert sorted(cfg["allow"]) == sorted(allow)
    assert Path(cfg["prompt"]).samefile(PROMPTS / f"{page}.md")
    text = mod.engine.prompt_for(name, cfg, [], NOW)
    assert "{{" not in text
    named = {t for t in re.findall(r"mcp__[\w-]+", text) if not t.endswith("__")}
    assert named and named <= allow
    servers = {*cfg["mcp"], *(s.replace(":", "_") for s in cfg["servers"])}
    assert {t.split("__")[1] for t in allow if t.startswith("mcp__")} == servers


def test_it_ships_dry():
    # the cutover from the explorer watch sets this to false, here and in the config
    assert CONFIG["slack-intake"]["tick"]["vars"]["dry"] is True


def test_the_watch_command_is_this_instances_own():
    script, *args = CONFIG["slack-intake"]["tick"]["watch"][1:]
    assert SCRIPT == f"python3 {script}"
    a = mod.parser().parse_args(args)
    assert (a.instance, a.cmd) == ("slack-intake", "watch")
    assert not CONFIG["slack-intake-gate"]["tick"].get("watch")


def test_without_a_home_a_command_fails_plainly_and_the_watch_is_silent(w, cli):
    configure(w, home="", home_user="")
    cfg = json.loads(w.config.read_text())
    w.config.write_text(json.dumps({**cfg, "slack-intake-gate": {"tick": {}}}))
    key = filed(cli)
    w.prs = [pull()]
    for args in (("tell", "--item", key), ("replies",)):
        rc, out, err = cli(*args, stdin="hello")
        assert (rc, out, err.count("\n")) == (2, "", 0) and "home" in err
    for _ in range(2):
        assert cli("watch") == (0, "", "")
    log = (w.dir / "tick.log").read_text()
    assert log.count("not a home") == 2 and "Error" not in log
    assert not w.posts and not w.ran("security")
