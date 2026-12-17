---
name: tasks-prune
description: >-
  Verify the session tasks file against live code, MR state, `daily`, and its docs, then clean it: close landed lines, close `me:` lines whose `daily` item is done, close `decide:` lines whose question is resolved, add `decide:` lines for unmirrored Open Questions, close dropped lines as won't-fix, rewrite drifted text. Defaults to the session tasks file. Auto-fires when user says "prune my tasks", "prune the list", "clean up the list", "is this list still valid", "what's stale on my list", or invokes /tasks-prune. /babysit calls it with --mr --auto; /wrap runs its classify pass. Flags: --file, --mr, --auto, --dry-run.
---

Docs and MRs are the source of truth; the tasks file is the work record (`feature-management` `## Tasks contract`). A line closes once its code is pushed in an MR or on the default branch. `decide:` lines mirror doc Open Questions 1:1. `me:` lines point at owed `daily` items written by `scripts/owe.py`. Edit the file directly; lines are never deleted or renumbered.

## Target

- `--file <path>` → verbatim. Else `file:` in the SessionStart `tasks` block. Re-derive on cwd / branch / feature change: `python3 ~/.claude/hooks/tasks_prime.py --meta --cwd "$(pwd)"`.
- `--mr <iid|url>` → only lines tagged with that MR or PR, or whose sub-bullets name its URL or source branch. Skips the unmirrored scan.
- File missing → report it, stop. Never create it.

## Classify

Every open line. Evidence is live, this run: `glab mr view` / `gh pr view` for any MR or PR named; `git -C <repo> fetch` then `git log` / `git grep` against the default branch and the line's branch; reads of the files, symbols, and docs it names. Sub-bullets are hints, not proof. `daily` item state: `doit call get_todo '{"list":"daily","id":"<id>"}'`.

| verdict | when | action |
|---|---|---|
| landed | the change the line names is committed and pushed in an open or merged MR/PR, or on the default branch | close, add `(mr …)` or `(sha …)` |
| me-done | `me:` line whose `daily` item is done | close |
| me-gone | `me:` line whose `daily` item no longer exists | ask in the batched ask |
| decide-resolved | `decide:` line whose doc no longer lists the question | close |
| unmirrored | a `## Open Questions for User` entry in the scope's docs with no `decide:` line | interactive: ask it first; `Decide later` or `--auto`: add the line |
| moot | MR closed unmerged, branch gone with nothing landed, target file or symbol gone, superseded (name the handle) | close WONTFIX with reason |
| drifted | text names stale files or symbols | rewrite the text, keep the handle |
| open | accurate | keep |
| unknown | evidence unreachable (glab auth, repo not on disk, network) | keep; name what is missing |

Close = `- [x]` plus the tag. WONTFIX = `- [x] N.M ~~text~~ WONTFIX <reason>`.

**Unmirrored scan** (skipped with `--mr`): read `## Open Questions for User` in the scope's docs (the feature dir for a feature file; the repo's `.giantmem/` docs outside features for the worktree file). An entry with no `decide:` line naming its doc is a question nobody asked. Interactive run: ask it before the batched ask (AskUserQuestion, one per call, `Decide later` last); answered → write the answer into the doc body and drop the entry; `Decide later` → add `- [ ] N.M decide: <short question> (decide: <doc path>)` (`feature-management` → `### Deferred decisions`). `--auto`: add the line, no ask. `--dry-run`: list it.

## Apply

1. `--dry-run` → table only, no writes. Stop.
2. `landed`, `me-done`, `decide-resolved`, and `--auto` unmirrored adds → apply now, no ask.
3. `--auto` (babysit and other loops) → stop after step 2. No asks, no WONTFIX closes, no rewrites. Output one line: `tasks <file>: <n> closed, <m> to prune (/tasks-prune)`.
4. Everything else → print the table, then ONE `AskUserQuestion`: apply all / apply except handles I name / none. `me-gone` lines: still needed → `owe.py add` again and retag; else close WONTFIX. Run WONTFIX closes and rewrites after the answer.

## Output

Unknowns lead.

```
tasks-prune: .giantmem/features/auth/tasks.md  9 open -> 4 kept
unknown   2.4  cc-wt/stage not on disk
landed    1.3 2.1  (mr cc!5 merged) closed
me-done   3.2  (daily 1797516780_7131899 done) closed
resolved  3.4  (proposal.md Q2) closed
mirrored  +2 decide: lines from plan.md
moot      2.6  (cc!8 closed unmerged) closed, won't-fix
drifted   2.2  rewritten
open      2.3 2.5 4.1
```
