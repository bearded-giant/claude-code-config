---
description: Hand this session to the devbox in one step. Once this turn ends it sends /exit to the pane and runs `lift` there, which carries the code and transcript, starts the session on the box on this session's login (team or ent), and confirms it is up with its Discord thread. Every step lands in ~/.claude/state/lift.log. Flags only (`-a` attaches, `--acct team|ent` overrides the login, `--model`, `--effort`); any other text is refused.
argument-hint: "[-a] [--acct team|ent] [--model <m>] [--effort <e>]"
---

Run this with the Bash tool, exactly once:

```
bash ~/.claude/scripts/lift-from-session.sh $ARGUMENTS
```

Reply with its output line and end the turn: no other tool calls and no summary. Ending the turn is what lets the /exit through. Pass only the flags from the arguments; drop any other text. If it refuses (a non-flag argument, no team or ent login slot, not in tmux, no session id on the pane, box unreachable), relay the error: the session stays up, and the fallback is `/exit` and then `lift --acct team|ent` in the same directory.
