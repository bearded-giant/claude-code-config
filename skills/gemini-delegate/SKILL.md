---
name: gemini-delegate
description: Delegate heavy multi-file analysis, security audits, architectural design, or long-horizon debugging from Claude Code to Gemini 4 Neon (sync) or Gemini 4 Carbon (async background) via the PreToolUse bridge hook.
---

# Gemini 4 Delegation Skill (`gemini-neon` / `gemini-carbon`)

Use this skill when a task benefits from Gemini 4's unified 1M-token context window, deep thinking (`high`/`xhigh`), or long background runs without burning Claude Enterprise subagent budget.

## When to Choose Neon vs. Carbon

| Tier | Subagent / Tag | Execution | Best For |
| :--- | :--- | :--- | :--- |
| **Neon** | `subagent_type: "gemini-neon"` or `[gemini:neon]` | **Sync** (default `high`; optional `[gemini:neon:xhigh]`) | Multi-file refactoring plans, large-repo architecture reviews, security/race-condition audits, root-cause analysis across 5+ files. |
| **Carbon** | `subagent_type: "gemini-carbon"` or `[gemini:carbon]` | **Async background** (`high`, server-managed long decode up to 128K output tokens) | Hardest long-horizon bugs where Claude or Neon stalled, formal/algorithmic proofs, exhaustive migration specs. |

## Prompting Rules for Maximum Cache Hits & Quality

1. **Inline files with `@path`:** List all relevant files using `@relative/path/to/file` (e.g., `@src/auth/session.ts @src/auth/middleware.ts`). The hook automatically packs them at the **top** of the prompt so Gemini 4's automatic 95% implicit caching (>=4,096 tokens) activates.
2. **Core rules are auto-injected:** `~/.claude/CLAUDE.md` and repo `AGENTS.md`/`CLAUDE.md` are automatically passed as `system_instruction` on fresh turns.
3. **Never pass secrets:** The hook blocks `.env*`, `*.pem`, `*secret*`, `*credential*`, etc., and only runs inside repos matching `allowed_repo_globs` in `~/.claude/config/gemini-bridge.json`.
4. **Ask for structured, actionable output:** Request unified diffs, exact file/line citations, or step-by-step patch plans that Claude Code can immediately verify and apply.
5. **Chain multi-turn work:** When following up on a previous Gemini output, include `[gemini:continue:<interaction_id>]` in the prompt so the Interactions API reuses server-side state and cached prefixes.
6. **Handling Carbon async jobs:** After dispatching `gemini-carbon`, do not busy-wait. Continue other tasks or tell the user the job ID and handoff path (`.giantmem/gemini-handoffs/<id>.md`). Check status with `python3 ~/.claude/scripts/gemini_status.py`.
7. **Session switch:** `/gemini neon` or `/gemini carbon` makes Gemini do each task's work for the rest of the session (reviews through the bridge, code changes through the `tidelock` skill, each in its own run worktree; a reminder rides every prompt, or a blocked notice when the bridge is disabled or the repo is outside `allowed_repo_globs`). This skill covers only the read-only bridge. `/gemini off` turns the bridge off for the session (routed calls are denied back to Claude); `/gemini on` restores the default, where work stays on Claude unless a prompt names Gemini.
