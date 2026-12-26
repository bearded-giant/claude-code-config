---
description: Autonomous mode for a defined scope (reviewed plan, task list, handoff, named branches). Analyzes the scope and asks every clarification before it starts, then works end to end without mid-run questions, ships every tested piece through ship-it, babysits each MR, logs every call made without asking in the feature's `decisions.md`, and ends with the `wrap` skill as the done signal. `/auto off` aborts. Rules of engagement below; entry and hard stops in CLAUDE.md `### Autonomous mode`.
argument-hint: "<plan | tasks | handoff path | branches> | off"
---

Autonomous mode for: $ARGUMENTS

`hooks/auto_mode.py` (UserPromptSubmit) already turned the mode on for this session, or off for `/auto off`. After `off` there is nothing else to do.

1. Load the scope. Read the plan, task list, or handoff named above. Empty argument → the plan or scope agreed earlier in this conversation; no such scope → AskUserQuestion for it. Every piece of work becomes a line in the session tasks file (`file:` in the SessionStart `tasks` block; `feature-management` `## Tasks contract`): paths and commands in sub-bullets, `(dep N.M)` where one piece waits on another. Lines already in the file stay as they are.
2. Analyze, unless this session planned the scope (drafted or reviewed it with me in this conversation, so its asks are settled). Read the scope end to end and check it against live state: branches and MR/PR state, files and symbols it names, task lines it references, a handoff's `Start here` and `Open edges`. List what the run cannot settle alone: ambiguous or contradictory steps, product or design forks, rebuild-priced guesses, credentials or access, hard stops it will hit, claims the code contradicts.
3. Clarify. Each entry from step 2 → AskUserQuestion, one per call, recommended option first, `Decide later` last. `hooks/decision_log.py` logs each question, its options, and the answer to `decisions.md`; fold the answer into the scope doc where it changes a step. `Decide later` → the line it touches goes BLOCKED per `## Rules of engagement`. Nothing to ask → one line saying so.
4. Start. Post a line opening with `AUTO RUN STARTED`: the lines in work order, the hard stops that apply, and the `decisions.md` path. Do not wait for a reply. From this line on, no AskUserQuestion.
5. Work per `## Rules of engagement` below and the hard stops in CLAUDE.md `### Autonomous mode`, in file order.
6. End when every line is done or BLOCKED behind a `(me: …)` or `(decide: …)` line, and every MR is READY, BLOCKED, or has a babysit loop running: run `python3 ~/.claude/hooks/auto_mode.py --off`, then invoke the `wrap` skill in the same turn. Its output is the exit report and tells me the run is done (`wrap` `## End of an auto run`). The Stop hook blocks once when `--off` ran and `wrap` did not.

## Decision log

`decisions.md` in the active `in_progress` feature dir (`.giantmem/features/<name>/decisions.md`; `feature new` scaffolds it). Missing because the feature predates the scaffold → create it with `type: notes` frontmatter and the table header below. No active feature → `.giantmem/context/decisions.md`, same shape.

- One row per call, written when the call is made, never batched at the end: `| # | decision | options | choice | by | why |`.
- `by` = `Claude`: every row you write. Asks log themselves (`hooks/decision_log.py` writes `user, asked <date> (session <id>)` rows on every AskUserQuestion); never add a row for one.
- Every call counts: reading of an ambiguous step, option picked at a fork, BLOCKED verdicts and the gate they wait on, fixes taken or skipped, scope cut or added.
- Append-only. A reversed call → new row naming the row it revises.

## Rules of engagement

- Decide, don't ask, once the run has started. Scope settles ambiguity → take the fitting option, log the row. Only I can settle it (product choice, credentials, rebuild-priced fork) → line BLOCKED: `python3 ~/.claude/scripts/owe.py add` the ask and tag a line `(me: daily <id>)`, or write the `(decide: <doc>)` line for a doc Open Question; the work line gets `(dep N.M)`; next line. No AskUserQuestion after `AUTO RUN STARTED`; overrides Wizard-Style Prompts and the Strategy-visibility ask for the run.
- Two failed attempts on a line → BLOCKED the same way, evidence in a `BLOCKED <ts>` sub-bullet. Never a third variation, never a stopped run.
- Ship every tested piece via `ship-it` chain on its branch, most urgent first, no per-branch ask. Grill gate runs `/grill` without asking. Pushed branch with no MR = unfinished work. Every MR and PR gets `/loop 5m /babysit <worktree path>`, Greptile repo or not, until READY or BLOCKED. Personal GitHub PR: `gh pr checks <n> --watch`, fix until green. Babysit sign-off threads stay deferred for the report. Never `-q` on `git push` (gate reads its output).
- Coverage: scope's lines and branches + follow-up fixes landing on those branches. Follow-up needing its own branch outside scope ships the same way (CLAUDE.md git_rules).
- `hooks/auto_mode.py`: re-injects a one-line reminder each prompt while on (survives compaction); Stop blocks once while the session tasks file holds a ready line (open, no open deps, not waiting on the user) and none of the session's subagents is mid-turn, or a branch pushed since entry has no MR/PR, and once after `--off` until `wrap` runs.
- Parked decisions get asked in `wrap` (its step 2), not mid-run. An answer that unblocks work goes in the handoff's `Start here`; resume with `/auto <handoff path>`.
- Mid-run handoff says `auto mode: on`, carries scope, the `decisions.md` path, and the MR list.
