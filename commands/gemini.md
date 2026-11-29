---
description: Turn the Gemini bridge off or on for this session only. `/gemini off` sends every gemini-neon, gemini-carbon, and `[gemini:*]` call back to Claude; `/gemini on` re-enables; bare `/gemini` shows the state.
argument-hint: "off | on"
---

`hooks/gemini_delegate.py` (UserPromptSubmit) already applied `$ARGUMENTS` for this session. Reply with the bridge state for this session in one line; there is nothing else to do.
