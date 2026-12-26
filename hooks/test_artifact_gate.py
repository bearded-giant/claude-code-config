import importlib.util
import io
import json
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "artifact_gate", Path(__file__).with_name("artifact_gate.py")
)
assert spec and spec.loader
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def call(tool_name, tool_input, cwd=None):
    sys.stdin = io.StringIO(
        json.dumps({"tool_name": tool_name, "tool_input": tool_input, "cwd": cwd})
    )
    buf = io.StringIO()
    with redirect_stdout(buf):
        mod.main()
    out = buf.getvalue().strip()
    return json.loads(out)["reason"] if out else ""


def run(**tool_input):
    return call("Artifact", tool_input)


def bash(command, cwd=None):
    return call("Bash", {"command": command}, cwd)


STAMP = "<p>Rev 2 · 2026-10-11 14:05 EDT</p>"
NOTE_META = '<meta name="artifact-kind" content="note">'


def main():
    with tempfile.TemporaryDirectory() as d:

        def page(name, body):
            p = Path(d, name)
            p.write_text(body, encoding="utf-8")
            return str(p)

        good = page(
            "good.html",
            '<html><head><meta name="source-note" content="areas/a/b/c.md"></head><body>'
            "<h1>Session store</h1><p class=rev><span>Rev 3</span> &middot; "
            "<time>2026-10-11 14:05 EDT</time></p><h2>How it works</h2>"
            "<p>A run calls the registry; tool calls for the data box are logged."
            " The improvement loop in section 6 reopens a task.</p></body></html>",
        )
        assert run(file_path=good) == ""

        nostamp = page("nostamp.html", "<h1>Session store</h1><p>2026-10-11</p>")
        assert "stamp" in run(file_path=nostamp)

        log = page(
            "log.html",
            "<h1>X</h1><p>Rev 2 · 2026-10-11 14:05</p><h2 id=c>Changelog</h2>"
            "<h3>What's new in rev 2</h3>",
        )
        reason = run(file_path=log)
        assert "`Changelog`" in reason and "What's new in rev 2" in reason, reason

        md = page("doc.md", "# X\n\nRev 1 · 2026-10-11T09:00\n\n## Revision history\n")
        assert "Revision history" in run(file_path=md)

        hidden = page(
            "hidden.html", "<h1>X</h1><script>// Rev 1 · 2026-10-11 10:00</script>"
        )
        assert "stamp" in run(file_path=hidden)

        steer = page(
            "steer.html",
            f"<h1>Wolf</h1>{STAMP}<p>Four calls for the CEO first. Each is a row of"
            " section 11.</p><table><tr><th>Decision</th><th>Review with</th></tr>"
            "<tr><td>Tenancy</td><td>Comms lead</td></tr></table>",
        )
        reason = run(file_path=steer)
        assert "calls for the CEO first" in reason, reason
        assert "`Review with`" in reason, reason

        for line in (
            "Do this before you talk to Dana.",
            "Talking points for the review.",
            "Run this by the CFO.",
            "Hold it for your 1:1.",
            "When you present it, lead with cost.",
            "Bring this to the chief product officer.",
        ):
            p = page("one.html", f"<h1>X</h1>{STAMP}<p>{line}</p>")
            assert "audience steering" in run(file_path=p), line

        who = page("who.md", f"# X\n\n{STAMP}\n\n## Who decides\n\nnothing else\n")
        assert "`Who decides`" in run(file_path=who)
        signoff = page("signoff.html", f"<h1>X</h1>{STAMP}<h2>8. Sign-off</h2>")
        assert "Sign-off" in run(file_path=signoff)

        design = page(
            "design.html",
            f"<h1>X</h1>{STAMP}<h2>2. Who decides what</h2><h3>The truth: who decides"
            " what is true</h3><h3>Proposed rewordings, awaiting analyst sign-off</h3>"
            "<p>40 CFO-grade questions answered.</p>"
            f"<p>{'A' * 60}xCEOx{'B' * 60} /CEO+{'C' * 90}</p>",
        )
        assert run(file_path=design) == "", run(file_path=design)

        note_body = (
            f"<html><head>{NOTE_META}</head><body><h1>Wolf</h1>{STAMP}"
            "<p>Private note &middot; not for sharing</p>"
            "<p>Four calls for the CEO first. Talk to Dana before Friday.</p>"
            "<h2>Changelog</h2></body></html>"
        )
        note = page("note.html", note_body)
        assert "hub only" in run(file_path=note)

        noflag = page(
            "noflag.html",
            f"<head>{NOTE_META}</head><h1>X</h1>{STAMP}<p>calls for the CEO</p>",
        )

        assert run(file_path=nostamp, action="read") == ""
        assert run(file_path=nostamp, asset=True, url="u") == ""
        assert run(file_path=page("img.png", "x")) == ""
        assert run(action="list") == ""

        assert bash(f"cat {nostamp}") == ""
        assert bash(f'grep -n "art publish" {nostamp}') == ""
        assert bash(f"git commit -m 'art publish {nostamp}'") == ""

        art = "pnpm --filter art art publish {} --title 'a.md' --slug my-doc --label 'Rev 2' --json"
        slugged = page("slugged.html", f"<h1>X</h1>{STAMP}<p><code>my-doc</code></p>")
        assert bash(art.format(slugged)) == "", bash(art.format(slugged))
        assert "`my-doc` not shown" in bash(art.format(good))
        assert "`my-doc` not shown" in bash(art.format(note))
        other = page("other.html", f"<h1>X</h1>{STAMP}<p>my-doc-note</p>")
        assert "`my-doc` not shown" in bash(art.format(other))
        above = page("above.html", f"<h1>X</h1><p>my-doc</p>{STAMP}")
        assert "`my-doc` not shown" in bash(art.format(above))
        assert bash(f"art publish {good}") == ""
        assert bash(f"art publish {note}") == ""
        reason = bash("cd ~/dev/ai/artifact-publish && " + art.format(steer))
        assert "steer.html: audience steering" in reason, reason
        assert "stamp" in bash(f"art publish {nostamp}")
        assert "not for sharing" in bash(f"art publish {noflag}")
        assert "audience steering" in bash(
            f"cd hub && pnpm exec tsx scripts/import.ts {Path(steer).name} slug", cwd=d
        )
        assert "cannot read" in bash("art publish missing.html", cwd=d)
        assert bash(f"art publish {good} | tee out.md", cwd=d) == ""
        assert "cannot read `$F`" in bash(f'F={nostamp}; art publish "$F" --title t')
        assert "cannot read" in bash('art publish "$S/page.html" --slug s', cwd=d)
        assert "cannot read" in bash('pnpm exec tsx scripts/import.ts "${PAGE}" slug')
        assert bash(f'art publish {good} --title "$T" > "$OUT" 2>&1', cwd=d) == ""
        assert bash(f'art publish {good} --slug=$SLUG --json 2>"$LOG"', cwd=d) == ""

        hub = "mcp__artifacts-hub__publish_artifact"
        assert call(hub, {"title": "t", "content": "<h1>X</h1><p>ok</p>"}) == ""
        assert "CEO" in call(hub, {"title": "t", "content": "<p>for the CEO</p>"})
        assert call(hub, {"title": "t", "content": note_body}) == ""
        assert call(hub, {"title": "t", "staged": "u1"}) == ""
        imp = "mcp__artifacts-hub__import_artifact"
        assert "Review with" in call(
            imp, {"title": "t", "content": "<th>Review with</th>"}
        )
    print("ok")


if __name__ == "__main__":
    main()
