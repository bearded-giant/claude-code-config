import importlib.util
import io
import json
import os
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

os.environ["CLAUDE_CONFIG_DIR"] = tempfile.mkdtemp()
spec = importlib.util.spec_from_file_location(
    "gemini_delegate", Path(__file__).with_name("gemini_delegate.py")
)
assert spec and spec.loader
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def prompt(text, sid="s1"):
    sys.stdin = io.StringIO(
        json.dumps(
            {"hook_event_name": "UserPromptSubmit", "session_id": sid, "prompt": text}
        )
    )
    buf = io.StringIO()
    with redirect_stdout(buf):
        mod.main()
    return buf.getvalue()


def main():
    assert prompt("fix the bug") == ""
    assert "GEMINI BRIDGE on" in prompt("/gemini")
    assert "GEMINI MODE neon" in prompt("/gemini neon")
    # sticky: the reminder rides every later prompt, in that session only
    sticky = prompt("fix the bug")
    assert "agy -p" in sticky and "--model gemini-4-neon" in sticky
    assert "--print-timeout" in sticky
    assert prompt("fix the bug", sid="s2") == ""
    assert "GEMINI MODE carbon" in prompt("/gemini carbon")
    assert "GEMINI MODE" not in prompt("/gemini on")
    assert prompt("fix the bug") == ""
    # off clears the mode; picking a model clears off
    prompt("/gemini neon")
    assert "off for this session" in prompt("/gemini off")
    assert "GEMINI MODE" not in prompt("fix the bug")
    assert "GEMINI MODE carbon" in prompt("/GEMINI Carbon")
    assert "off for this session" not in prompt("fix the bug")
    print("ok")


if __name__ == "__main__":
    main()
