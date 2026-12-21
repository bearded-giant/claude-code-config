# MR loop commands

Worktree-scoped command for the MR/PR lifecycle, GitLab or GitHub. One MR per loop: the branch checked out in the worktree passed as the argument, the worktree that has an MR/PR URL's source branch checked out, else the session cwd. One session can loop several MRs with one `/loop 5m /babysit <worktree path or MR url>` each. Every MR/PR a session opens gets one (CLAUDE.md git_rules).

## `/babysit`

Address open review threads on the worktree's MR. Loop: `/loop 5m /babysit [<worktree path> | <mr url>]`; it stops itself at READY (pipeline green, and on Greptile MRs, Greptile has reviewed the head, posting `@greptile review` itself, 5 rounds then it asks for 5 more) or BLOCKED (red pipeline, a conflict it cannot resolve, round cap declined, Greptile silent 15 min). A conflict with the target branch shows in the poll and is merged in (never rebased) when each hunk only adds on both sides. A URL with no local worktree on its branch exits clean; babysit never clones or creates one.

Each tick polls first: `scripts/babysit_poll.py` fingerprints the MR/PR (state, draft, head sha, CI, threads and notes, Greptile summary, 15-minute age mark) with plain `glab`/`gh` calls before the model sees the prompt. Unchanged → the tick replies one `idle` line with no tool calls; every 6th idle tick runs a full check anyway. Changed → the host spawns a Sonnet `general-purpose` subagent that reads `config/babysit-procedure.md` and runs the full procedure in a fresh context, from a brief the host writes (arguments, poll line, signed-off threads, session design decisions, Greptile cap answer). The host relays its output, stops the loop on `READY`, `MERGED`, `needs approval`, or `BLOCKED`, asks the Greptile cap question itself, and spawns no second subagent while one runs.

The host side runs on the session's model. A pinned model on a command that runs inside a long session rewrites the session's whole prompt cache on the next call each time the model switches, in both directions, so the command pins none; the cheaper model only runs inside the subagent's own context.

The full run resolves the MR via `glab --source-branch=$BRANCH --state=opened`. Fetches unresolved discussions (`resolved=false`, author != self).

Classifies + acts:

| Class | Action |
|---|---|
| `actionable_simple` (rename / typo / nit / null check) | fix |
| `actionable_complex` (design / ambiguous) | defer to chat (no MR note), skip; sign off in chat |
| `informational` | skip |

Flow: rebase → edit → `py-check`/`ts-check` → commit `review: ...` → push → reply one line per addressed item (`config/voice.md`) → resolve. Max 5 threads/run. Skip Draft MRs unless `[babysit-ok]` in description.

## Safety

Never push to `main`/`master`/`stage`, never force-push, never amend, never checkout foreign branch. Exit 0 on auth/network/conflict/ambiguity.

## Antigravity and Codex

Antigravity has a scheduler. `scripts/sync-antigravity.py` maps `/loop 5m /babysit <x>` to its `schedule` tool (`CronExpression: "*/5 * * * *"`, `Prompt: "/babysit <x>"`) and the loop stop to `manage_task` list, then kill.

Codex has no scheduler, so `scripts/codex_babysit_loop.py <x>` stands in for the loop. Start it from inside Codex: it reads `CODEX_THREAD_ID`, and it needs network, so the start runs with escalated permissions. It runs detached and polls every 5 minutes with `babysit_poll.py`. On `changed` it queues `$babysit <x>` plus the poll line into the thread with `codex queue --resume`, so the turn runs whether or not a TUI is attached. `--stop <x>` ends it, and it exits on its own after 72 hours. Its pid files and logs live in `~/.codex/babysit-loops/`.

## Recommended bring-up

```bash
claude -p "/babysit"                          # one-shot, observe
/loop 5m /babysit <worktree path>             # only after one-shot looks correct
```

## Composes with

`kai:glab` (glab syntax), `kai:gitlab-inline-comments` (DiffNote replies), `kai:debugging-pipelines` (red pipeline escalation), `kai:open-mr` (MR creation), `py-check`/`ts-check`, `caveman-commit`, `ship-it` (MR desc + open; GitLab with `glmon-jirad` enabled syncs a Jira ticket; starts `/loop 5m /babysit <worktree>` on every MR/PR it opens or updates), `greptile` (`@greptile review` trigger, `.greptile/` rules), `loop`.

## Files

`commands/babysit.md` (dispatcher: poll line, idle/busy/full-run rules, loop stop), `config/babysit-procedure.md` (full procedure the subagent runs), `scripts/babysit_poll.py` (fingerprint; state in `$TMPDIR/claude-babysit-poll/`; tests `scripts/test_babysit_poll.py`), `scripts/codex_babysit_loop.py` (Codex loop; tests `hooks/test_codex_babysit_loop.py`). All stowed under `~/.claude/`.
