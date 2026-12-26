---
name: orchestrate
description: >-
  Long-horizon work in one session that manages itself: autonomous by default (it turns auto mode on, asks every clarification up front, then runs without questions), hands each piece to a subagent with its own context and worktree, ships and babysits itself, and rolls its own pane over to a fresh session from its handoff when context runs low, so nobody wraps or restarts by hand. Auto-fires when user says "orchestrate this", "orchestrated run", "supervised run", "be the orchestrator", "a subagent per piece", "run this long horizon", "manage the sessions yourself", or invokes /orchestrate [--supervised] <scope>, and when a handoff's paste prompt names it. Any repo. `--supervised` keeps mid-run questions.
---
<!-- caveman:compressed -->

Orchestrator session. Scope = `$ARGUMENTS` (plan, tasks file, handoff, branches), else the scope agreed in this conversation. Invoking this skill is the user's opt-in to one subagent a piece: it overrides CLAUDE.md `## Agent Tool Use` "MUST NOT spawn agents for single-file edits" for the pieces of this scope, and nothing else in it.

## Start

1. Mode. Default autonomous: `python3 ~/.claude/hooks/auto_mode.py --on "<scope>"`, then `commands/auto.md` steps 1 to 4 (load, analyze against live state, every clarification by AskUserQuestion, `AUTO RUN STARTED`) and its `## Rules of engagement`. `--supervised`, or the user says to ask as it goes: no auto mode, a question is asked when it is hit.
2. Resume. A handoff that says `auto mode: on` is this run continued: asks are settled, so no clarification unless live state contradicts the handoff. Restart a babysit loop for each open MR/PR it lists.
3. Rollover on for this pane: `tmux set-option -p -t "$TMUX_PANE" @claude_rollover on`. `hooks/context_reset.py` then orders a wrap when context runs low and starts a fresh session in the pane from the handoff's paste prompt. No `$TMUX_PANE`: say once that rollover is the user's, go on.
4. Tranches. A scope in tranches is worked in order in this one run. A tranche whose first step only the user can take: ask for it in step 1, or the line is BLOCKED and the run goes on with what does not depend on it.

## Who does what

| Orchestrator (this session) | Worker (one subagent a piece) |
|---|---|
| scope, tasks file, `decisions.md`, questions | reads the code, edits, runs the piece's tests |
| worktrees, briefs, order, parallelism | commits in its worktree, `caveman-commit` format |
| verify, push, `ship-it`, babysit loop, cross-model review | returns the result block, nothing else |
| the report, the wrap | never pushes, opens an MR/PR, merges, edits the tasks file or `.giantmem/` |

## Loop

1. Pieces. Every piece is a line in the session tasks file (`feature-management` `## Tasks contract`). One piece = one commit-sized change in one repo. Note each piece's deps and repo.
2. Worktree a repo. Own repo: the session worktree. Another repo: a worktree on the piece's branch (CLAUDE.md `## Branches and Worktrees`). Repo that commits on its default branch (claude-code-config, personal repos): its checkout.
3. Dispatch with the Agent tool, `subagent_type: "general-purpose"`, `model` set to this session's model by name (unset, a hook gives Sonnet), `name` = the task ref. One checkout holds one worker at a time. Run workers in parallel only across different worktrees.
4. Brief. It is all the worker knows:
   - goal in one sentence, the task ref with its label
   - doc and section to read first (plan step, finding ids), by path
   - files it may change, files it must not
   - the exact test command, and what done means
   - "commit, do not push; no question to the user: return it"
   - the result block below
5. Result block, 15 lines at most:
   ```
   status: done | blocked | failed
   commits: <sha> <subject>
   files: <paths>
   tests: <command> -> <counts>
   not done: <what, why>
   questions: <for the orchestrator>
   surprises: <a claim in the brief that the code proved false>
   ```
6. Verify cheaply: `git -C <wt> log --oneline -n <k>`, `git -C <wt> show --stat <sha>`, the piece's test command once, output to a scratchpad file and its last lines read. Read a diff only for a flagged or security-sensitive piece. Failed check: `SendMessage` the same worker with the failing lines. Two failed rounds: stop that piece (CLAUDE.md two-failures rule; in auto mode the line is BLOCKED).
7. Ship yourself: push, `ship-it`, `/loop 5m /babysit <worktree>` in the turn the MR/PR opens. A line tagged `(review: cross-model)` gets its review before it ships.
8. Record: close the line with `(sha …)` or `(mr …)`, write the `decisions.md` row for each call a worker's question or surprise forced.

## Keeping this session small

- Read no source file past about 100 lines; a worker reads it and returns the three lines that matter.
- Long command output goes to a scratchpad file; read its tail.
- Keep a worker's result block, drop its transcript. Never paste a worker's diff into the chat.
- A piece small enough to type (a label, a one-line doc fix) is still a worker when its repo has a worker running; otherwise do it.

## Questions and surprises

A worker never asks the user. Its `questions:` come to you: answer from the scope, the code or `decisions.md` and `SendMessage` it back. Only the user can settle it: `--supervised` AskUserQuestion; autonomous, the line is BLOCKED per `commands/auto.md` and asked in the wrap. A `surprises:` entry that breaks a later piece changes the scope doc before that piece is briefed.

## Rollover

The context-reset hook blocks a stop with a wrap order. Then:

1. Dispatch nothing new. Let running workers return; land or park their commits. The exit stops background work, babysit loops included.
2. Run the `wrap` skill. Handoff: `auto mode: on` when it is, the scope path, the `decisions.md` path, every open MR/PR, every unlanded commit by worktree and sha. Its paste prompt is `/orchestrate <handoff path>` (add `--supervised` when that is the mode).
3. End on wrap's `safe to exit: yes`. The hook exits this session and starts the next in this pane. Do not run `auto_mode.py --off`: the run is not over.

## End

Scope done: `python3 ~/.claude/hooks/auto_mode.py --off` when auto mode is on, `tmux set-option -p -u -t "$TMUX_PANE" @claude_rollover`, then the `wrap` skill. Its report is the exit report.

## Never

- Two workers in one checkout, or a worker in a worktree another session holds.
- A subagent whose only job is to check your own work.
- A worker that pushes, ships, merges, deploys, or writes outside its worktree.
- Building a piece yourself to save a dispatch while the scope still has pieces left: the context it costs is the session's life.
- Past a hard stop of CLAUDE.md `### Autonomous mode`: each blocks its own item, not the run.
