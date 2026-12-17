---
name: wrap
description: >-
  Pre-exit gate for any one-way door, with or without a feature: ending a session, moving to a new one, or completing / abandoning a feature. Checks git and MR state, syncs the doit list, updates every doc and republishes every artifact the session made stale, settles running processes, writes the handoff, and ends with `safe to exit: yes|no`. Auto-fires when user says "wrap up", "wrap this up", "update feature docs and I'll end session", "once you confirm I'll exit", "I'll end the session", "starting a new session", "create a handoff", "new session prompt", "close this out", or invokes /wrap. Also runs before /complete-feature and /abandon-feature. Flags: --feature, --no-handoff.
---

The user is about to lose this session's context or close a feature. Anything not written down is gone. Run the checklist, fix what is safe to fix, and report the rest.

Without asking: commit, push, and ship tested work (`ship-it` chain opens or updates the MR/PR; CLAUDE.md git_rules), run branch cleanup (CLAUDE.md `## Branches and Worktrees`), and delete what this session created. Never remove a worktree by hand or offer to, including the one this session runs in; Claude-made ones go through `wt_gc` in branch cleanup. Merge, killing a process, and any other deletion go into ONE batched AskUserQuestion at the end of the checklist, and only when one of them is live.

## Mode

| Mode | When | Extra checks |
|---|---|---|
| `session` (default) | ending or restarting a session, in a bare repo or a feature | none |
| `feature` | `--feature`, "close out this feature", or before `/complete-feature` / `/abandon-feature` | every `tasks.md` box checked, feature MRs merged; on pass, offer `/complete-feature` (or `/abandon-feature`) in the batched ask |

Scope is the active `in_progress` feature (the one whose `branch` matches HEAD). With no feature, scope is the repo's `.giantmem/`.

## End of an auto run

An `/auto` run invokes wrap itself after `auto_mode.py --off` (`commands/auto.md` step 6), so the user is likely away and this output is the signal the run is done. Same checklist, plus:
- Step 2 asks every decision the run parked (its `gate` / `decision` items, Open Questions it wrote). An answer that unblocks work → recorded per step 2 (the hook logs the ask), and the unblocked item into the handoff's `Start here` (resume with `/auto <handoff path>`); no more work this turn.
- Output: the header reads `mode: auto run`. Gaps lead with BLOCKED items and the gate each waits on. A `Decisions` block follows `Fixed`: the `decisions.md` path, then one line per row the run made without asking (`#N <decision>: <choice>`).

## Checklist

Gather first, in parallel, using the same sources as `/feature-next` Gather steps 1 to 3: artifacts, the doit list, and MRs. Then walk:

1. **Git**, for every repo touched this session: cwd, any repo edited or named this session, and the repos of paired sessions.
   - `git status --short`, `git log @{u}.. --oneline`, branch, HEAD sha
   - open MRs: state, pipeline, unresolved threads. Include MRs this session opened on other repos: `giantmem mr list --project <repo>` (the `/feature-next` gather already runs it)
   - Uncommitted or unpushed work: tested → commit and push it. Untested, or another live session's → a gap, left as is.
   - Branch cleanup per CLAUDE.md `## Branches and Worktrees`: run `wt_gc` (Claude-made worktrees whose MR/PR merged or feature closed, kept while an open feature has tasks left), then delete branches of MRs/PRs merged or closed as unneeded, then the merged-branch sweep. List what went under `Fixed`.
   - Links: every MR/PR this session opened (`giantmem mr list --project <repo>`) and every dashboard, artifact, or ticket it created, with URL.
2. **doit** (always pass `list=`):
   - Run the `doit-prune` skill's classify + `landed` steps on the session list (pushed in an MR counts as landed). Its deletes and rewrites ride the batched ask, not a second ask.
   - New items: code follow-ups should already be done (CLAUDE.md `### Proactive execution`). Work the session could do but did not finish goes in the handoff's `Start here`, not doit. Code blocked on me (operator detail, dangerous change) gets a code item that deps on its owed or deferred decision item. Open decisions get asked before the batched ask (AskUserQuestion, one per call, `Decide later` last): answered → into the doc body, no item; `Decide later` → the doc's Open Questions + mirror per `feature-management` → `### Decision mirror`. User actions that pass the daily bar (`feature-management` → `### Owed items → daily twin`) become owed items (`add_todo owe=true`), no ask; the handoff's `Open edges` lists them by `daily #N (<label>)`. Review/merge asks, tags, deploys, and conditional confirms go in the handoff's `Open edges` as plain lines, never owed. Stage or prod verification gets no item and no `Open edges` line, except a stage check that gates later work (one `gate` item, CLAUDE.md `### What I owe`). New items pass the SessionStart block's `worktree` / `feature` params. Last doit call: leave this worktree's next item `in_progress` (`start_todo`): the one waiting on me, else the top pending one; when no item covers the ask the session stops on, create none (the handoff's `Open edges` carries it). Never add a todo for obvious follow-through (review, merge, tag or deploy after a merge).
   - Every `claude:` item must be burnable cold: `ref:` line, paths, commands, and identifiers in its text or description. Fill thin ones in.
   - Any mode: the repo list persists. Never offer `clear_done` or `delete_list` for it, even at 0 pending. Leftover per-feature lists are `/doit-prune`'s (`merge_list`), not wrap's.
3. **Docs:**
   - Feature: `tasks.md` checkboxes match reality, `{name}-notes.md` / `facts.md` hold this session's new identifiers, commands, and gotchas, and `decisions.md` holds a `Claude` row for each real-option call the session made without asking (asks log themselves; `feature-management` `## Decision log`).
   - Bare repo: route per workspace-rules (`context/`, `plans/current.md`).
   - Docs created this session outside the scope dir (vault notes, other repos, hub or claude.ai artifacts): collect absolute paths and URLs for the handoff's `External docs`, plus this session's bundle dir `~/giantmem_archive/bundles/<slug>/<session id>/` (scripts and drafts from the scratchpad land there).
   - Shared docs touched this session: recheck the shared-docs rule (no dates, changelogs, or local paths).
   - Stale docs and artifacts: every doc the session's work made wrong (vault notes, repo docs, feature docs, hub pages, claude.ai artifacts linked by a note's `artifact:` / `artifact_hub:` / `artifact_hub_note:`) is updated, and every published one republished, before the verdict, no ask (`claude-artifact` `## From a note` / `## Hub`). Find them by grepping vault notes and repo docs for the terms the change touched, not only the files edited this session. A republish that cannot run (other account, missing CLI login) is a gap.
4. **Running processes** started this session (tunnels, dev servers, background shells, watchers): name, how started, port/pid. If the next session can reuse one, leave it up; otherwise offer teardown in the batched ask. Record each one in the handoff either way. tidelock runs: `tidelock status --all`. A finished run of this session is landed and archived (`tidelock` skill) before the verdict, or kept with `--keep-worktree` and a stated reason; a live run goes into the handoff with its name, state and run worktree, and the next session resumes it with `tidelock wait <name>`. Never `git worktree remove` a run worktree.
5. **Handoff:** write or overwrite it per workspace-rules `## Handoff`. Its last section is always `## Paste prompt`, the fenced prompt for the next session; a handoff without it is unfinished. Skip it with `--no-handoff`. If nothing is left open, skip it and set any existing handoff to `status: done`; the wrap output is then the session's record (the SessionEnd hook saves the final report and the session's commits to `.giantmem/history/sessions/`, and the next SessionStart lists the last two), so it names what changed, by commit. A written handoff gets no doit item: SessionStart lists every `status: ready` handoff in the repo, and the handoff's `Start here` carries the resume. An open `resume` item on this list is a pointer: `delete_todo` it (its `daily` twin goes with it). The `daily_note` hook logs the handoff in the vault daily note on its own. Once written, run `open "<absolute handoff path>"` so it opens for the user; on the devbox (`DISCORD_DAEMON_TOKEN` set) skip `open`, since the user reads the thread, not the vault (see `## Output`).
6. **Batched ask**, then the verdict.

## Output

Gaps lead.

```
wrap: <feature or repo>  mode: session

Gaps
- recharge-auth: 2 unpushed commits on better-redis-search
- ngrok :4040 running, next session reuses it (recorded)
Fixed
- recharge-auth #12, #14 completed
- tasks.md 3.2 checked
- recharge-auth: deleted merged branches session-index-reads, sec-3897-logout-cutoff
Handoff
- tasks: ~/dev/<repo>/.giantmem/features/<name>/tasks.md
- model: opus (scoped follow-through: push, then babysit recharge-auth!47)
- ~/Recharge-Notes/areas/<project>/handoffs/features/<name>.md
safe to exit: no: push recharge-auth

recharge-auth!47 https://gitlab.rechargeapps.net/<group>/recharge-auth/-/merge_requests/47
splunk dashboard https://<tenant>.splunkcloud.com/en-US/app/search/<id>
```

`model:` sits above the handoff path and names who should run the handoff's `Start here`, with a short reason. `fable`: deep reasoning, such as an unexplained bug that needs a wide trace, a design or one-way-door call, a cross-repo contract, or a thread that stalled after two attempts. `opus`: scoped execution, such as a task list, a known fix, follow-through, or docs. Fable has its own weekly cap, so pick `opus` when either fits. No handoff written → no `model:` line.

`tasks:` leads the block: the scope feature's `tasks.md` as a real absolute or `~/` path, resolved from the worktree, never a placeholder. No feature in scope, or no `tasks.md` in it → no `tasks:` line.

The links close the output, one per line, after `safe to exit`. Omit the block when the session created none.

On the devbox (`DISCORD_DAEMON_TOKEN` set) with a handoff written, the handoff's `## Paste prompt` follows `safe to exit` (before the links) as a fenced block, verbatim. The user may be on Discord with no vault in reach: `!clear` in the thread, then pasting that block, starts the next session there.

`safe to exit: yes` requires all of these:
- no uncommitted or unpushed work the user hasn't waived
- the handoff is written, or nothing is open
- the doit list is synced
- no doc or published artifact the session made wrong is left stale

A gap the user waives in the ask is marked `waived`, stops blocking, and goes into the handoff's `Open edges`.
