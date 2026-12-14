---
description: Hand this session to the devbox in one step. Once this turn ends it sends /exit to the pane and runs `lift` there, which carries the code and transcript and starts the session on the box with its Discord thread. Flags go to lift (`-a` attaches, `--acct ent`, `--model`, `--effort`).
argument-hint: "[-a] [--acct ent] [--model <m>] [--effort <e>]"
---

Run this with the Bash tool, exactly once:

```
bash ~/.claude/scripts/lift-from-session.sh $ARGUMENTS
```

Reply with its output line and end the turn: no other tool calls and no summary. Ending the turn is what lets the /exit through. If it fails (not in tmux, no session id on the pane), relay the error; the fallback is `/exit` and then `lift` in the same directory.
