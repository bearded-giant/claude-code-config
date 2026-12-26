import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "tasks_prime", Path(__file__).with_name("tasks_prime.py")
)
assert spec and spec.loader
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

CASES = [
    # one list per repo: worktree and feature never add a segment
    ("/dev/cc-wt/sec-auth0-fix", "cc"),
    ("/dev/recharge-auth-wt/better-redis-search", "auth"),
    ("/dev/recharge-merchant-mcp-wt/legacy-oauth-connectors", "merchant-mcp"),
    ("/dev/investigator-v2-wt/golden-runs-tooling", "investigator-v2"),
    ("/dev/remi-wt/main", "remi"),
    # plain repos keep their whole name up to the cap
    ("/dev/claude-code-config", "claude-code-config"),
    ("/dev/dapr/auth-session-sync", "auth-session-sync"),
    ("/dev/giant-tooling", "giant-tooling"),
    ("/dev/do-it.nvim", "do-it.nvim"),
    # over the cap: trailing words shed, never cut mid-word
    ("/dev/recharge-really-long-repository-name-here-wt/x", "really-long-repository"),
    # a bare "claude" list makes its daily twins read as `claude:` burn items
    ("/dev/claude", "claude-repo"),
]

WORKTREES = [
    ("/dev/cc-wt/sec-auth0-fix", "sec-auth0-fix"),
    ("/dev/remi-wt/main", "main"),
    ("/dev/do-it.nvim", None),
]


def write_list(name, todos):
    with open(os.path.join(mod.LISTS_DIR, f"{name}.json"), "w", encoding="utf-8") as fh:
        json.dump({"todos": todos}, fh)


def todo(id_, text, done=False, twin=None):
    item = {"id": id_, "text": text, "done": done}
    if twin:
        item["twin"] = {"list": twin[0], "id": twin[1]}
    return item


def run_main(stdin_text):
    saved = sys.stdin
    sys.stdin = io.StringIO(stdin_text)
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            mod.main()
    finally:
        sys.stdin = saved
    return buf.getvalue()


def block_cases(tmp):
    root = os.path.join(tmp, "proj")
    # not a repo: file none, the session and handoff lines, nothing below
    out = run_main(json.dumps({"session_id": "abc"}))
    lines = out.splitlines()
    assert lines[1] == "tasks (the session work list; one file per scope):", lines
    assert lines[2] == "  file: none (not a git repo)", lines
    assert lines[3] == "  session: abc  tmux: none", lines
    assert lines[4] == f"  resume line for owed items: cd {root} && claude --resume abc"
    assert (
        lines[-1] == "</system-reminder>" and "open:" not in out and "Rules" not in out
    )
    agy = run_main(json.dumps({"session_id": "abc", "provider": "agy"}))
    assert f"cd {root} && agy --resume abc" in agy
    codex = run_main(json.dumps({"session_id": "abc", "provider": "codex"}))
    assert f"cd {root} && codex resume abc" in codex
    opencode = run_main(json.dumps({"session_id": "abc", "provider": "opencode"}))
    assert f"cd {root} && opencode --session abc" in opencode
    for stdin_text in ("", "not json", "[1, 2]"):
        out = run_main(stdin_text)
        assert (
            "  session: ?  tmux: none" in out
            and f"cd {root} && claude --continue" in out
        )
    assert "doit session list" not in out

    repo = os.path.join(tmp, "blockrepo")
    git("init", "-q", repo)
    git("-C", repo, "commit", "-q", "--allow-empty", "-m", "x")
    git("-C", repo, "checkout", "-q", "-b", "feat")
    os.environ["CLAUDE_PROJECT_DIR"] = repo
    try:
        # worktree scope, file missing: the --init hint, no OPEN block
        out = run_main(json.dumps({"session_id": "abc"}))
        wt_file = os.path.join(repo, ".giantmem", "tasks.md")
        assert (
            f"  file: {wt_file} (missing; create: python3 ~/.claude/hooks/tasks_prime.py "
            f"--init --cwd {repo})"
        ) in out, out
        assert "  scope: worktree blockrepo" in out and "  open: 0 of 0" in out, out
        assert "OPEN (" not in out and "WAITING ON THE USER" not in out
        assert (
            "  - this file is the only work list: no doit repo list, no doit MCP" in out
        )

        feats = Path(repo, ".giantmem", "features")
        (feats / "auth").mkdir(parents=True)
        (feats / "features.json").write_text(
            json.dumps({"auth": {"status": "in_progress", "branch": "feat"}})
        )
        body = ["- [x] 1.1 done already (sha abc1234)", "- [ ] 1.1 ..."]
        body += [f"- [ ] 2.{n} line {n}" for n in range(1, 17)]
        body += [
            "- [ ] 3.1 rotate key (me: daily d_done)",
            "- [ ] 3.2 sign in (me: daily d_gone)",
            "- [ ] 3.3 approve app (me: daily d_open)",
        ]
        (feats / "auth" / "tasks.md").write_text("\n".join(body) + "\n")
        write_list(
            "daily",
            [
                todo("d_done", "[gate] blockrepo: rotate key", done=True),
                todo("d_open", "[gate] blockrepo: approve app"),
            ],
        )
        out = run_main(json.dumps({"session_id": "abc"}))
        lines = out.splitlines()
        assert lines[2] == f"  file: {feats / 'auth' / 'tasks.md'}", lines[2]
        assert lines[3] == "  scope: feature auth", lines[3]
        assert "  open: 19 of 20" in out, out
        head = lines.index("OPEN (file order; the first is next):")
        assert (
            lines[head + 1] == "  2.1 line 1" and lines[head + 15] == "  2.15 line 15"
        )
        assert lines[head + 16] == "  ... 4 more in the file", lines[head + 16]
        wait = lines.index("WAITING ON THE USER, NOW DONE (close these lines):")
        assert lines[wait + 1 : wait + 3] == [
            "  3.1 rotate key: daily item d_done is done",
            "  3.2 sign in: daily item d_gone is gone",
        ], lines[wait : wait + 4]
        assert "approve app: daily" not in out and lines[wait + 3] == "Rules:"
        # no daily list on this machine: nothing is claimed gone
        os.remove(os.path.join(mod.LISTS_DIR, "daily.json"))
        assert "WAITING ON THE USER" not in run_main("{}")
    finally:
        os.environ["CLAUDE_PROJECT_DIR"] = root


def write_handoff(path, status):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(
            f"---\ntype: handoff\nstatus: {status}\nupdated: 2026-10-17T09:30:00-04:00\n---\n"
        )


def handoff_cases(tmp):
    # proj is no git repo: project and branch both fall back to its dir name
    base = os.path.join(mod.AREAS, "proj", "handoffs")
    assert "handoff" not in run_main("")
    # a paused feature's handoff surfaces, but never as the one to act on first
    paused = os.path.join(base, "features", "paused.md")
    write_handoff(paused, "ready")
    write_handoff(os.path.join(base, "features", "closed.md"), "done")
    out = run_main("")
    assert (
        f"  other ready handoff: {paused} (updated 2026-10-17T09:30:00-04:00)" in out
    ), out
    assert "handoff ready:" not in out and "closed" not in out, out
    # a branch whose worktree is gone still surfaces, newest first
    gone = os.path.join(base, "old-branch.md")
    write_handoff(gone, "ready")
    os.utime(paused, (1, 1))
    # branch-level comes first, the rest follow as secondary lines
    own = os.path.join(base, "proj.md")
    write_handoff(own, "ready")
    lines = run_main("").splitlines()
    i = next(n for n, line in enumerate(lines) if "handoff ready:" in line)
    assert lines[i].startswith(f"  handoff ready: {own}"), lines[i]
    assert lines[i + 1].startswith(f"  other ready handoff: {gone}"), lines[i + 1]
    assert lines[i + 2].startswith(f"  other ready handoff: {paused}"), lines[i + 2]
    # another repo's handoffs never show
    write_handoff(os.path.join(mod.AREAS, "other", "handoffs", "main.md"), "ready")
    assert "other/handoffs/main.md" not in run_main("")
    shutil.rmtree(mod.AREAS)
    path_cases(tmp)


def git(*args):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        check=True,
        capture_output=True,
    )


def path_cases(tmp):
    # the -wt container names the project; a slash in the branch flattens
    repo = os.path.join(tmp, "cc-wt")
    git("init", "-q", repo)
    git("-C", repo, "commit", "-q", "--allow-empty", "-m", "x")
    git("-C", repo, "checkout", "-q", "-b", "feat/x")
    assert mod.project(repo) == "cc"
    # the main checkout is no worktree; a linked one is named by its dir, same repo list
    assert mod.worktree_name(repo) is None
    linked = os.path.join(tmp, "elsewhere", "golden-runs")
    git("-C", repo, "worktree", "add", "-q", "-b", "golden", linked)
    assert mod.worktree_name(linked) == "golden-runs"
    assert mod.repo_label(linked) == "cc"
    meta = subprocess.run(
        [
            sys.executable,
            str(Path(__file__).with_name("tasks_prime.py")),
            "--meta",
            "--cwd",
            linked,
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert meta == (
        f"tasks: {linked}/.giantmem/tasks.md\nworktree: golden-runs\nfeature: -\n"
    ), meta
    git("-C", repo, "worktree", "remove", "--force", linked)
    assert mod.handoff_path(repo) == os.path.join(
        mod.AREAS, "cc", "handoffs", "feat-x.md"
    )
    assert mod.handoff_path(repo, "auth") == os.path.join(
        mod.AREAS, "cc", "handoffs", "features", "auth.md"
    )
    out = subprocess.run(
        [
            sys.executable,
            str(Path(__file__).with_name("tasks_prime.py")),
            "--handoff-path",
            "--feature",
            "auth",
            "--cwd",
            repo,
        ],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "OBSIDIAN_VAULT": os.path.dirname(mod.AREAS)},
    ).stdout.strip()
    assert out == os.path.join(mod.AREAS, "cc", "handoffs", "features", "auth.md"), out
    # no origin: the checkout dir names the vault folder
    assert mod.vault_project(repo) == "cc"
    # origin names it, lowercased, whatever the checkout dir is called
    git("-C", repo, "remote", "add", "origin", "git@host:grp/sub/Custom-Checkout.git")
    assert mod.vault_project(repo) == "custom-checkout"
    git("-C", repo, "remote", "set-url", "origin", "https://host/grp/mirror")
    names = os.path.join(tmp, "vault-names.csv")
    with open(names, "w", encoding="utf-8") as fh:
        fh.write("remote,folder\nmirror,ai-mirror\n")
    saved = mod.VAULT_NAMES
    vars(mod).update(VAULT_NAMES=names)
    try:
        assert mod.vault_project(repo) == "ai-mirror"
    finally:
        vars(mod).update(VAULT_NAMES=saved)
    assert mod.vault_project(repo) == "mirror"
    shutil.rmtree(repo)
    # a submodule is its own project, not "modules" from the superproject's .git/modules
    sub_src = os.path.join(tmp, "monitor-src")
    git("init", "-q", sub_src)
    git("-C", sub_src, "commit", "-q", "--allow-empty", "-m", "x")
    sup = os.path.join(tmp, "tools")
    git("init", "-q", sup)
    git(
        "-C",
        sup,
        "-c",
        "protocol.file.allow=always",
        "submodule",
        "add",
        "-q",
        sub_src,
        "monitor",
    )
    sub = os.path.join(sup, "monitor")
    assert mod.project(sub) == "monitor", mod.project(sub)
    assert mod.repo_label(sub) == "monitor"
    assert mod.worktree_name(sub) is None
    assert mod.project(sup) == "tools"
    shutil.rmtree(sup)
    shutil.rmtree(sub_src)


def hook_cases() -> None:
    os.environ.pop("TMUX", None)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = os.path.realpath(tmp)
        os.makedirs(os.path.join(tmp, "proj"))
        os.makedirs(os.path.join(tmp, "lists"))
        os.environ["CLAUDE_PROJECT_DIR"] = os.path.join(tmp, "proj")
        saved = {"LISTS_DIR": mod.LISTS_DIR, "AREAS": mod.AREAS}
        vars(mod).update(
            LISTS_DIR=os.path.join(tmp, "lists"),
            AREAS=os.path.join(tmp, "vault", "areas"),
        )
        try:
            block_cases(tmp)
            handoff_cases(tmp)
        finally:
            vars(mod).update(saved)


PRIME = str(Path(__file__).with_name("tasks_prime.py"))

TASKS = """# Tasks
- [ ] 1.1 ...
- [ ] 2.3 wire token refresh (dep 2.1) (mr ai-platform#412)
  - files: src/auth/refresh.py
- [x] 2.1 land cache (sha abc1234)
* [X] 2.4 ~~wire retries~~ WONTFIX superseded by 2.6
  - [ ] 2.5 keep (shared cache) (depends on x) (mrs ok) (sha 256 support)
- [ ] 2.6 retry (dep on 2.1) (dep 2.2, 2.9a)
- [ ] 2.7 after refresh (dep 2.3)
- [ ] 3.1a owed thing (me: daily 1797516780_7131899)
- [ ] 3.2 settle scope (decide: .giantmem/features/x/design.md)
- [ ] loose line without a handle
- [ ] 3.3 bad tags (me: weekly 1) (mr nope) (decide: )
"""


def parse_cases():
    items = mod.parse_tasks(TASKS)
    by = {i["handle"]: i for i in items}
    # the feature.py placeholder is no work
    assert [i["handle"] for i in items] == [
        "2.3",
        "2.1",
        "2.4",
        "2.5",
        "2.6",
        "2.7",
        "3.1a",
        "3.2",
        "",
        "3.3",
    ], items
    first = by["2.3"]
    assert first == {
        "done": False,
        "handle": "2.3",
        "text": "wire token refresh",
        "raw": "2.3 wire token refresh (dep 2.1) (mr ai-platform#412)",
        "deps": ["2.1"],
        "mr": "ai-platform#412",
        "sha": "",
        "me": "",
        "decide": "",
        "line_no": 3,
    }, first
    assert by["2.1"]["done"] and by["2.1"]["sha"] == "abc1234"
    assert by["2.4"]["done"] and by["2.4"]["text"].startswith("~~wire retries~~")
    # look-alike parentheticals stay in the label
    assert by["2.5"]["text"] == (
        "keep (shared cache) (depends on x) (mrs ok) (sha 256 support)"
    ), by["2.5"]
    assert by["2.5"]["deps"] == [] and by["2.5"]["sha"] == ""
    assert by["2.6"]["deps"] == ["2.1", "2.2", "2.9a"], by["2.6"]
    assert by["3.1a"]["me"] == "daily 1797516780_7131899"
    assert by["3.2"]["decide"] == ".giantmem/features/x/design.md"
    assert by[""]["text"] == "loose line without a handle" and not by[""]["done"]
    bad = by["3.3"]
    assert bad["text"] == "bad tags (me: weekly 1) (mr nope) (decide: )", bad
    assert not (bad["me"] or bad["mr"] or bad["decide"])

    # 2.6 names a handle that is open and two that do not exist; 2.7 waits on open 2.3
    assert [i["handle"] for i in mod.ready(items)] == ["2.3", "2.5", "", "3.3"]
    # lines waiting on the user still show as next
    waiting = mod.parse_tasks("- [x] 1.2 a\n- [ ] 1.3 b (me: daily x1)\n")
    assert mod.next_item(waiting)["handle"] == "1.3" and not mod.ready(waiting)
    assert mod.next_item(items)["handle"] == "2.3"
    assert mod.next_item(mod.parse_tasks("- [x] 1.1 done\n- [ ] 1.1 ...\n")) is None


def resolver_cases():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = os.path.realpath(tmp)
        repo = os.path.join(tmp, "res")
        git("init", "-q", repo)
        git("-C", repo, "commit", "-q", "--allow-empty", "-m", "x")
        git("-C", repo, "checkout", "-q", "-b", "feat")
        feats = Path(repo, ".giantmem", "features")
        wt_file = Path(repo, ".giantmem", "tasks.md")

        def write_feats(data):
            feats.mkdir(parents=True, exist_ok=True)
            (feats / "features.json").write_text(json.dumps(data), encoding="utf-8")

        def feature(name):
            (feats / name).mkdir(parents=True, exist_ok=True)
            path = feats / name / "tasks.md"
            path.write_text("# Tasks\n", encoding="utf-8")
            return path

        def ip(branch):
            return {"status": "in_progress", "branch": branch}

        # no features.json: the worktree file, even while it is missing
        assert mod.tasks_file(repo) == (None, wt_file), mod.tasks_file(repo)
        solo, mine = feature("solo"), feature("mine")
        write_feats(
            {"solo": ip("other"), "old": {"status": "complete", "branch": "feat"}}
        )
        # the only in_progress feature wins off its branch
        assert mod.tasks_file(repo) == ("solo", solo)
        write_feats({"solo": ip("other"), "mine": ip("feat")})
        assert mod.tasks_file(repo) == ("mine", mine)
        write_feats({"solo": ip("other"), "mine": ip("x")})
        assert mod.tasks_file(repo) == (None, wt_file)
        (feats / "bare").mkdir()
        write_feats({"bare": ip("feat")})
        assert mod.tasks_file(repo) == (None, wt_file)
        plain = os.path.join(tmp, "plain")
        os.makedirs(plain)
        assert mod.tasks_file(plain) == (None, None)

        def cli(*args, check=True):
            return subprocess.run(
                [sys.executable, PRIME, *args],
                capture_output=True,
                text=True,
                check=check,
            )

        assert cli("--tasks-path", "--cwd", repo).stdout == f"{wt_file}\n"
        assert not wt_file.exists()
        # --init writes the scaffold once, then only prints the path
        assert cli("--init", "--cwd", repo).stdout == f"{wt_file}\n"
        body = wt_file.read_text(encoding="utf-8")
        assert body.startswith("---\ntype: tasks\nrepo: res\nstatus: draft\n"), body
        assert body.endswith("# Tasks\n\n## 1. Work\n\n") and "- [" not in body, body
        wt_file.write_text(body + "- [ ] 1.1 keep me\n", encoding="utf-8")
        assert cli("--init", "--cwd", repo).stdout == f"{wt_file}\n"
        assert "keep me" in wt_file.read_text(encoding="utf-8")
        # a resolved feature file is printed, never scaffolded over
        wt_file.unlink()
        write_feats({"solo": ip("feat")})
        assert cli("--init", "--cwd", repo).stdout == f"{solo}\n"
        assert not wt_file.exists() and solo.read_text(encoding="utf-8") == "# Tasks\n"
        out = cli("--init", "--cwd", plain, check=False)
        assert out.returncode == 1 and "not a git repo" in out.stderr, out
        assert not os.path.exists(os.path.join(plain, ".giantmem"))
        stamp_cases(repo, tmp)


def stamp_cases(repo, tmp):
    calls = []
    real_run = subprocess.run

    def fake_run(cmd, *a, **kw):
        if cmd[0] != "tmux":
            return real_run(cmd, *a, **kw)
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 1, "", "")

    saved_env = {
        k: os.environ.get(k) for k in ("TMUX", "TMUX_PANE", "CLAUDE_PROJECT_DIR")
    }
    saved_lists = mod.LISTS_DIR
    os.environ.update(TMUX="/no/such/socket,1,0", TMUX_PANE="%9")
    os.environ["CLAUDE_PROJECT_DIR"] = repo
    vars(mod).update(LISTS_DIR=tmp)
    subprocess.run = fake_run
    try:
        mod.stamp_pane()
        assert not calls, calls
        run_main(json.dumps({"session_id": "sid"}))
    finally:
        subprocess.run = real_run
        vars(mod).update(LISTS_DIR=saved_lists)
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    stamp = next(c for c in calls if "set-option" in c)
    assert stamp == [
        "tmux", "set-option", "-pq", "-t", "%9", "@claude_session_id", "sid",
    ], stamp  # fmt: skip
    assert not any("@tasks_file" in c for c in calls), calls
    assert not any("@doit-pane-list" in c for c in calls), calls


def main() -> None:
    for root, expected in CASES:
        got = mod.repo_label(root)
        assert got == expected, f"{root}: {got!r} != {expected!r}"
        assert len(got) <= mod.MAX_LIST_NAME
    assert not hasattr(mod, "list_name")
    parse_cases()
    resolver_cases()
    for root, expected in WORKTREES:
        assert mod.worktree_name(root) == expected, root

    # one word longer than the cap is hard cut
    long = mod.repo_label("/dev/" + "a" * 40)
    assert long == "a" * mod.MAX_LIST_NAME
    hook_cases()
    print("ok")


if __name__ == "__main__":
    main()
