---
description: Auto-address open review threads on the MR or PR for the CURRENT worktree branch, or the MR/PR at a given URL, GitLab or GitHub. Scoped to one MR — the one whose source branch == the worktree's branch. Idempotent — safe to /loop inside a worktree. Trigger phrases - "babysit this MR", "babysit this PR", "babysit <mr url>", "address review comments", "/babysit", or invoked via `/loop 5m /babysit`. Ends its own loop once the pipeline or checks are green and, on Greptile MRs, Greptile has reviewed the head; on `babysit-merge` repos it squash-merges the PR itself.
argument-hint: "[worktree path | MR/PR url]"
allowed-tools: Bash, Read, Edit, Write, Grep, Glob, Skill, ToolSearch, ScheduleWakeup, CronList, CronDelete
---

Poll: !`python3 ~/.claude/scripts/babysit_poll.py "$ARGUMENTS" 2>&1`

The poll fingerprints the MR/PR (state, draft, head sha, CI, review threads and notes, Greptile summary, the 15-minute age mark) and reports `changed` on every 6th idle tick anyway.

- Poll says `idle`, and since the last babysit run you have not signed off a deferred thread or asked anything about this MR: reply with the poll line alone and end the turn, no tool calls. A dynamic loop (`/loop /babysit`, no interval) still schedules its next wakeup: `ScheduleWakeup` 300s, or 1800s while a deferred thread waits on sign-off.
- Anything else (`changed`, a pending sign-off or question): Read `~/.claude/config/babysit-procedure.md` and run it in full with arguments `$ARGUMENTS`.
- No poll line above (the `!` line did not run): run `python3 ~/.claude/scripts/babysit_poll.py "<arguments>"` yourself, then apply the two rules above to its output.
