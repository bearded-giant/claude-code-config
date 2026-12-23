---
name: tidelock
description: 'Gemini code changes through tidelock (agy over ACP, one worktree per task, questions relayed back, steer, follow-up, budget hand-off). Use when a code change goes to Gemini - `neon: <task>`, "use carbon for this", or a session in `/gemini neon|carbon` mode. Read-only Gemini work (plan, design, diff review, long analysis) stays on the `gemini-neon` / `gemini-carbon` bridge (`gemini-delegate` skill).'
---
<!-- caveman:compressed -->

Hand-maintained here: `~/.claude/skills` is this repo's `skills/`, so never run `tidelock skill install` (it would write into the repo; it refuses a differing file without `--force`, never pass it). Before the first tidelock command in a session run `tidelock guide`; `tidelock guide <contract|contract tests|supervise|review|recover>` and `tidelock <cmd> --help` are the flag authority.

## Loop

1. Contract: `tidelock guide contract > <scratchpad>/<name>.md`, fill every placeholder, remove inapplicable sections. Outside every worktree. Run worktree has no `.giantmem/` (gitignored): inline the feature context the delegate needs. Delegate starts from `HEAD`: commit first, or put uncommitted content in the contract.
2. Start, from the session worktree: `tidelock start <name> --new-worktree --write --model gemini-4-<neon|carbon> --contract <file> [--budget 30m] [--setup "<install>"]`. Name = repo tag + task (`cc-`, `ap-`, `tl-`); names are global.
3. Wait: `tidelock wait <name>` as background Bash. Follow every printed `next:`. Never pipe wait through `head`/`grep`.
4. Questions (`waiting`, `q1`...): answer inside 100 s, `tidelock answer <name> q1 "<decision>"`, from the contract, code, CLAUDE.md. Needs the user: `tidelock defer <name> q1 "<why>"` at once, AskUserQuestion, then `tidelock answer` on the same id (late answers steer a running turn or start a follow-up).
5. Course: `tidelock steer <name> "<msg>" --wait` (running, no pending question), `tidelock followup <name> "<msg>" --wait` (idle/failed/interrupted), `tidelock interrupt <name>`. Budget hit = 10 min read-only hand-off, run `interrupted`; follow-up restores access.
6. Review: `tidelock result <name>` (digest + hand-off). `W=<run worktree>`; `git -C $W status --short`, `git -C $W diff`; every path vs scope and the digest's outside-May-change list; read Decisions, review findings, Look closer at.
7. Land:
   ```
   git -C $W add -N . && git -C $W diff HEAD > <scratchpad>/<name>.patch
   git -C <session-wt> apply --3way <scratchpad>/<name>.patch
   ```
   Refactor in the session worktree with your own tools, run the repo gate (py-check / ts-check / repo commands), commit per git_rules, ship per git_rules.
8. Archive:
   ```
   git -C $W reset --hard && git -C $W clean -fd
   tidelock archive <name>
   git worktree list; git branch --list 'tidelock/*'    # nothing for <name>
   ```
   Archive refuses (exit 8) a dirty worktree. Unfinished work kept on purpose: `--keep-worktree`, say why in the report.

## Layouts and setup

| Repo | Run worktree | `--setup` |
|---|---|---|
| plain (claude-code-config, dotfiles, giant-tooling, thirdbot) | `<repo>/.claude/worktrees/<name>`; `--worktree` refuses the main checkout (Rule 2) | none for python/shell |
| bare `-wt` (ai-platform, ...) | `<base>/.bare/.claude/worktrees/<name>` | JS: `pnpm install --frozen-lockfile && pnpm turbo run build --filter=<pkg>^...` (typecheck reads deps' `dist/`); no JS in task: `--skip-deps-check` |
| tidelock | `.claude/worktrees/<name>` | `bun install --frozen-lockfile` |

Plain repo: run worktree sits under gitignored `.claude/`, so `grep -r` / pytest from the root see a second tree until archive; use `rg`.

## Rules

- Run worktrees: only `tidelock start --new-worktree` creates them, only `tidelock archive` removes them. Never `git worktree remove`, `{prefix}r`, `giantmem worktree remove`. May outlive a turn or session while active.
- Delegate never writes `.giantmem/` or any gitignored path: dropped from the patch, deleted on archive. Durable hand-off decisions go into the feature notes/facts yourself.
- Never edit agy config, hooks or sign-in; never work around a guard or hook refusal (exit 10 = repo hooks untrusted): ask the user.
- Never commit delegated work without reviewing the diff and running the gate yourself. Name the model that did the work in the report.
- Stop every wait you started once its run is archived.
- Wrap: `tidelock status --all`; live runs go in the handoff (name, state, worktree), finished runs landed + archived or kept with a reason.
- Failure twice on the same run: stop, `tidelock guide recover`, ask.
- agy signed in again or switched accounts (or a start fails `AgyRpcError` while doctor says signed in): `tidelock daemon stop` with no run active; the daemon's agy keeps the old sign-in until it restarts.
