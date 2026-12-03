# MR loop commands

Worktree-scoped command for the MR/PR lifecycle, GitLab or GitHub. One MR per loop: the branch checked out in the worktree passed as the argument, the worktree that has an MR/PR URL's source branch checked out, else the session cwd. One session can loop several MRs with one `/loop 5m /babysit <worktree path or MR url>` each. Every MR/PR a session opens gets one (CLAUDE.md git_rules).

## `/babysit`

Address open review threads on the worktree's MR. Loop: `/loop 5m /babysit [<worktree path> | <mr url>]`; it stops itself at READY (pipeline green, and on Greptile MRs, Greptile has reviewed the head, posting `@greptile review` itself, 5 rounds then it asks for 5 more) or BLOCKED (red pipeline, conflict, round cap declined, Greptile silent 15 min). A URL with no local worktree on its branch exits clean; babysit never clones or creates one.

Resolves MR via `glab --source-branch=$BRANCH --state=opened`. Fetches unresolved discussions (`resolved=false`, author != self).

Classifies + acts:

| Class | Action |
|---|---|
| `actionable_simple` (rename / typo / nit / null check) | fix |
| `actionable_complex` (design / ambiguous) | defer to chat (no MR note), skip; sign off in chat |
| `informational` | skip |

Flow: rebase → edit → `py-check`/`ts-check` → commit `review: ...` → push → reply one line per addressed item (`config/voice.md`) → resolve. Max 5 threads/run. Skip Draft MRs unless `[babysit-ok]` in description.

## Safety

Never push to `main`/`master`/`stage`, never force-push, never amend, never checkout foreign branch. Exit 0 on auth/network/conflict/ambiguity.

## Recommended bring-up

```bash
claude -p "/babysit"                          # one-shot, observe
/loop 5m /babysit <worktree path>             # only after one-shot looks correct
```

## Composes with

`kai:glab` (glab syntax), `kai:gitlab-inline-comments` (DiffNote replies), `kai:debugging-pipelines` (red pipeline escalation), `kai:open-mr` (MR creation), `py-check`/`ts-check`, `caveman-commit`, `ship-it` (MR desc + open; GitLab with `glmon-jirad` enabled syncs a Jira ticket; starts `/loop 5m /babysit <worktree>` on every MR/PR it opens or updates), `greptile` (`@greptile review` trigger, `.greptile/` rules), `loop`.

## Files

`commands/babysit.md` — stowed to `~/.claude/commands/`.
