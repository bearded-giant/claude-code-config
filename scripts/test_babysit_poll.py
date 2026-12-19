import importlib.util
import tempfile
from pathlib import Path
from typing import Any


def load() -> Any:
    spec = importlib.util.spec_from_file_location(
        "babysit_poll", Path(__file__).with_name("babysit_poll.py")
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mod = load()
STATE = Path(tempfile.mkdtemp())
mr = {"ci": "running", "threads": "aaaaaaaaaaaa", "sha": "abc"}


def fake_targets(_arg):
    return [("gitlab", "gitlab.example", "g/remi", 7, None)], {}


mod.targets = fake_targets
mod.gitlab = lambda *_: ("remi!7", dict(mr))


def tick(target="t1", max_idle=3, repeat_window=0):
    return mod.poll(target, max_idle, STATE, repeat_window)


def test_first_poll_is_changed_then_idle():
    assert tick("first") == "changed remi!7: first poll"
    assert tick("first").startswith("idle remi!7: no change since ")


def test_ci_change_names_transition():
    tick("ci")
    mr["ci"] = "success"
    try:
        assert tick("ci") == "changed remi!7: remi!7 ci running->success"
    finally:
        mr["ci"] = "running"


def test_conflict_with_target_names_transition():
    tick("conflict")
    mr["conflict"] = True
    try:
        assert tick("conflict") == "changed remi!7: remi!7 conflict None->True"
    finally:
        del mr["conflict"]


def test_github_reads_conflict_from_mergeable():
    def pr(mergeable):
        node = {
            "number": 402, "state": "OPEN", "isDraft": False, "headRefOid": "4b50f806d6aa",
            "createdAt": "2026-12-19T14:50:16Z", "reviewDecision": "", "body": "b", "mergeable": mergeable,
            "reviews": {"nodes": []}, "comments": {"nodes": []}, "reviewThreads": {"nodes": []},
            "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": "PENDING"}}}]},
        }
        return '{"data":{"repository":{"pullRequest":' + __import__("json").dumps(node) + "}}}"

    real = mod.run
    try:
        for mergeable, conflict in (("CONFLICTING", True), ("MERGEABLE", False), ("UNKNOWN", False)):
            mod.run = lambda *_a, m=mergeable, **_k: pr(m)
            ref, fp = mod.github("o", "r", 402, None)
            assert ref == "r#402" and fp["conflict"] is conflict
    finally:
        mod.run = real


def test_thread_digest_change_names_key_only():
    tick("thr")
    mr["threads"] = "bbbbbbbbbbbb"
    try:
        assert tick("thr") == "changed remi!7: remi!7 threads"
    finally:
        mr["threads"] = "aaaaaaaaaaaa"


def test_idle_valve_forces_full_check():
    tick("valve")
    assert tick("valve").endswith("(tick 1/3)")
    assert tick("valve").endswith("(tick 2/3)")
    assert tick("valve") == "changed remi!7: 3 idle ticks, full check"
    assert tick("valve").endswith("(tick 1/3)")


def test_poll_failure_hands_off_to_full_run():
    def boom(_arg):
        raise RuntimeError("glab api: 401")

    mod.targets = boom
    try:
        assert tick("err") == "changed err: poll failed (glab api: 401)"
    finally:
        mod.targets = fake_targets


def test_remote_parsing():
    m = mod.REMOTE.match("git@gitlab.example:group/sub/proj.git")
    assert m and m.groups() == ("gitlab.example", "group/sub/proj")
    m = mod.REMOTE.match("ssh://git@gitlab.example:2222/group/proj.git")
    assert m and m.groups() == ("gitlab.example", "group/proj")
    m = mod.REMOTE.match("https://github.com/o/r")
    assert m and m.groups() == ("github.com", "o/r")


def test_url_targets():
    real = load()
    assert real.targets("https://gitlab.example/a/b/-/merge_requests/12")[0] == [
        ("gitlab", "gitlab.example", "a/b", 12, None)
    ]
    assert real.targets("https://github.com/o/r/pull/5")[0] == [
        ("github", "o", "r", 5, None)
    ]


def test_paginated_json():
    assert mod.json_pages('[{"a":1}]\n[{"b":2}]') == [{"a": 1}, {"b": 2}]


def test_repeat_poll_keeps_change():
    assert tick("rep", repeat_window=60) == "changed remi!7: first poll"
    assert tick("rep", repeat_window=60) == "changed remi!7: first poll"
    assert tick("rep").startswith("idle remi!7")
