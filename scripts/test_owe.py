import importlib.util
import io
import json
import os
import subprocess
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

TMP = Path(os.path.realpath(tempfile.mkdtemp()))


def load(name) -> Any:
    spec = importlib.util.spec_from_file_location(
        name, Path(__file__).with_name(f"{name}.py")
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mod = load("owe")
prime = mod.prime()
prime.LISTS_DIR = str(TMP / "lists")
os.makedirs(prime.LISTS_DIR)
mod.prime = lambda: prime
mod.piped_body = lambda: ""
calls: list = []
ANSWER = {"rc": 0, "out": "", "err": ""}


def fake_run(cmd, **kw):
    calls.append((cmd, json.loads(kw["input"])))
    return subprocess.CompletedProcess(cmd, ANSWER["rc"], ANSWER["out"], ANSWER["err"])


mod.RUN = fake_run
REPO = TMP / "res"
subprocess.run(["git", "init", "-q", str(REPO)], check=True)


def owe(*argv):
    calls.clear()
    out, err = io.StringIO(), io.StringIO()
    code = 0
    with redirect_stdout(out), redirect_stderr(err):
        try:
            mod.main(list(argv))
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 1
            err.write(str(exc.code))
    return code, out.getvalue(), err.getvalue()


def write_daily(todos):
    (Path(prime.LISTS_DIR) / "daily.json").write_text(json.dumps({"todos": todos}))


def test_add_sends_the_payload_and_prints_the_id():
    write_daily([])
    desc = TMP / "desc.md"
    desc.write_text("why: vault creds expired\n")
    ANSWER.update(
        rc=0,
        out='Added to "daily": [gate] res: rotate key [id:1797516780_7131899]\n',
    )
    code, out, _ = owe(
        "add", "--text", "rotate key", "--type", "gate", "--priority", "urgent",
        "--task", "3.1", "--desc-file", str(desc), "--cwd", str(REPO),
    )  # fmt: skip
    assert code == 0 and out == "daily 1797516780_7131899 (res: rotate key)\n", out
    cmd, payload = calls[0]
    assert cmd[1:] == ["call", "add_todo", "-", "-l", "daily"], cmd
    assert payload == {
        "list": "daily",
        "text": "res: rotate key",
        "type": "gate",
        "description": f"ref: {REPO}/.giantmem/tasks.md 3.1\n\nwhy: vault creds expired\n",
        "priority": "urgent",
    }, payload


def test_an_open_item_with_the_same_text_is_reused():
    write_daily(
        [
            {"id": "old_1", "text": "[gate] res: rotate key", "done": True},
            {"id": "open_2", "text": "[gate] res: rotate key", "done": False},
        ]
    )
    code, out, err = owe(
        "add", "--text", "rotate key", "--type", "gate", "--cwd", str(REPO)
    )
    assert code == 0 and out == "daily open_2 (res: rotate key)\n" and "exists" in err
    assert not calls


def test_dry_run_prints_the_payload_only():
    write_daily([])
    plain = TMP / "plain"
    plain.mkdir(exist_ok=True)
    code, out, _ = owe(
        "add", "--text", "sign in", "--type", "setup", "--cwd", str(plain), "--dry-run"
    )
    assert code == 0 and not calls
    payload = json.loads(out)
    # not a repo: no ref line
    assert payload["description"] == "" and payload["text"] == "plain: sign in"


def test_failures_exit_one():
    write_daily([])
    ANSWER.update(rc=1, out="", err="doitd: list locked\n")
    code, _, err = owe("add", "--text", "x", "--type", "ping", "--cwd", str(REPO))
    assert code == 1 and "list locked" in err
    ANSWER.update(rc=0, out="Added without an id\n", err="")
    code, out, _ = owe("add", "--text", "y", "--type", "ping", "--cwd", str(REPO))
    assert code == 1 and "without an id" in out


def test_done_completes_then_notes():
    ANSWER.update(rc=0, out="ok\n", err="")
    code, out, _ = owe("done", "17_1", "--note", "rotated, CI green")
    assert code == 0 and "17_1 closed: DONE " in out
    (c1, p1), (c2, p2) = calls
    assert c1[2] == "complete_todo" and p1 == {"list": "daily", "id": "17_1"}
    assert c2[2] == "add_note" and p2["id"] == "17_1"
    assert p2["note"].startswith("DONE ") and p2["note"].endswith(" rotated, CI green")
    code, _, _ = owe("done", "17_2", "--wontfix", "vendor dropped", "--list", "x")
    assert calls[0][0][-1] == "x" and calls[1][1]["note"].startswith("WONTFIX ")
    assert calls[1][1]["note"].endswith(" vendor dropped")


def main():
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("ok")


if __name__ == "__main__":
    main()
