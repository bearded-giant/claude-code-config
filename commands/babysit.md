---
description: Auto-address open review threads on the MR or PR for the CURRENT worktree branch, or the MR/PR at a given URL, GitLab or GitHub. Scoped to one MR — the one whose source branch == the worktree's branch. Idempotent — safe to /loop inside a worktree. Trigger phrases - "babysit this MR", "babysit this PR", "babysit <mr url>", "address review comments", "/babysit", or invoked via `/loop 5m /babysit`. Ends its own loop once the pipeline or checks are green and, on Greptile MRs, Greptile has reviewed the head; on `babysit-merge` repos it squash-merges the PR itself.
argument-hint: "[worktree path | MR/PR url]"
allowed-tools: Bash, Read, Agent, AskUserQuestion, ToolSearch, ScheduleWakeup, CronList, CronDelete
---

Poll: !`python3 ~/.claude/scripts/babysit_poll.py "$ARGUMENTS" 2>&1`

The poll fingerprints the MR/PR (state, draft, head sha, CI, review threads and notes, Greptile summary, the 15-minute age mark) and reports `changed` on every 6th idle tick anyway. The poll already ran: never run it again this turn. Only when the `Poll:` line above shows the unexpanded command instead of an `idle`/`changed` result (a host that does not run it) run `python3 ~/.claude/scripts/babysit_poll.py "<arguments>"` once and use its output.

1. **Busy**: a babysit subagent you spawned for these arguments has not returned yet → reply `busy <ref>: full run still going` and end the turn.
2. **Idle**: poll says `idle`, and since the last babysit run the user has not signed off a deferred thread, answered a babysit question, or asked anything about this MR → reply with the poll line alone and end the turn, no tool calls.
3. **Full run**: anything else. Spawn one subagent: Agent tool, `subagent_type: general-purpose`, `model: sonnet`, description `babysit <ref>`, prompt:
   ```
   Read ~/.claude/config/babysit-procedure.md and run it in full.
   Arguments: <$ARGUMENTS, or "none (session cwd <cwd>)">
   Poll: <poll line>
   Signed off: <deferred-thread numbers the user signed off in chat since the last run, with any plan edits, or none>
   Design decisions: <one line per decision or known reason from this session that bears on this MR's code, or none>
   Greptile cap: <"5 more rounds" or "stop" if the user answered the cap question since the last run, else none>
   ```
   When its output returns (this turn or as a later notification), relay it verbatim and act on its last-line state:
   - `READY`, `MERGED`, `needs approval`, `BLOCKED: ...` → stop the loop (below). Keep the MR/PR url as the last line of your message.
   - `greptile cap <rounds>/<cap>` → AskUserQuestion, in full sentences: `<ref> has had <rounds> Greptile rounds; request 5 more or stop the loop?`, options "5 more rounds (Recommended)" and "Stop the loop". Then spawn the subagent again with the answer under `Greptile cap`.
   - anything else → the loop continues.

**Stop the loop** (deferred tools, load via ToolSearch first): dynamic `/loop /babysit` → `ScheduleWakeup` with `stop: true`; interval `/loop <n> /babysit` → `CronList`, then `CronDelete` the job whose prompt is this invocation (`/babysit`, `/babysit <path>`, or `/babysit <url>`), never another path's or URL's job; one-shot `/babysit` → nothing to stop.

**Dynamic loop** (`/loop /babysit`, no interval): every turn that does not stop the loop schedules the next wakeup, idle ones included: `ScheduleWakeup` 300s, or 1800s while a deferred thread waits on sign-off.
