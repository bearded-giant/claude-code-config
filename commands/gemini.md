---
description: Per-session Gemini switch. `/gemini neon` or `/gemini carbon` hands this session's task work to that model until `/gemini on`; `/gemini off` sends every gemini-neon, gemini-carbon, and `[gemini:*]` call back to Claude; `/gemini on` restores the default; bare `/gemini` shows the state.
argument-hint: "neon | carbon | on | off"
---

`hooks/gemini_delegate.py` (UserPromptSubmit) already applied `$ARGUMENTS` for this session. Reply with the Gemini state for this session in one line; there is nothing else to do.
