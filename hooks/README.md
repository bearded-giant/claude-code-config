# Claude Code Hooks

Hooks that run at various Claude Code lifecycle events.

Some launch paths run hooks under macOS `/usr/bin/python3` (3.9), where an `X | None` annotation raises at import. A hook that uses one starts with `from __future__ import annotations`. Tests: `python3 hooks/test_py39_compat.py`.

## workspace_session_end.py

**Hook:** `SessionEnd`

Writes one session file per session, appends an index line, regenerates the Features and Timeline tables in `WORKSPACE.md`, then spawns a detached child that summarizes the session with `claude -p --model haiku`. Auto-initializes a minimal `.giantmem/` if none exists. Full behavior and file formats: `docs/workspace-hooks.md`.

### Output Files

| File | Description |
|------|-------------|
| `.giantmem/history/sessions/{timestamp}_{session_id}.md` | Session file: topic, brief, outcomes, final report (`giantmem session report`), commits, prompts, files touched, tool usage, commands |
| `.giantmem/history/sessions.md` | Index with one line per session |
| `.giantmem/WORKSPACE.md` | `## Features` and `## Timeline` regenerated |

### Auto-Init Behavior

If `.giantmem/` doesn't exist when the session ends, the hook creates:

```
.giantmem/
  .gitkeep
  WORKSPACE.md          # with project name, date, git branch
  context/
  plans/
  history/
    sessions/
  filebox/
  research/
  reviews/
```

## workspace_session_hook.py

**Hook:** `SessionStart`

On `startup` in a dir without `.giantmem/`, runs `workspace_init` from `workspace-lib.sh` (`lib/workspace/`). Then injects `.giantmem/WORKSPACE.md` as session context, plus `.giantmem/plans/current.md` when it holds more than frontmatter, headings, and comments.

On `clear`, warns `FULL RESTART REQUIRED` when `~/.claude/plugins/installed_plugins.json` is newer than the running `claude` process, since `/clear` does not reload plugins. Finds the process by walking the parent chain; no `claude` ancestor means no warning.

## clear_capsule.py

**Hook:** `SessionStart` (via dispatch)

`/clear` keeps the `claude` process and starts a new session id, so every SessionStart records `{session_id, transcript_path, lstart}` in `/tmp/claude-clear-capsule-<claude pid>.json`. On `source: clear` it reads the entry left by the session that was just cleared and starts a detached `clear_capsule.py --handoff <id> <transcript> <out>`, so the hook returns at once. The handoff lands in `$OBSIDIAN_VAULT/areas/<project>/handoffs/clear/<YYYYMMDD_HHMMSS>_<id8>.md` (`<project>` from `tasks_prime.vault_project`). It never touches the `handoffs/<branch>.md` or `handoffs/features/<name>.md` handoff that `/wrap` writes. The prompt tells the writer to redact secrets, since the vault syncs to GitHub. The hook prints a `systemMessage` with the path, which the terminal shows as `SessionStart:clear says: handoff for cleared session <id8>: <path>`. The new session also gets a short reminder with the path, the `claude --resume <id>` line, and the last three user asks.

The writer builds an extract of the transcript. It starts with the last compaction summary, then lists each later user ask, assistant reply, thinking block (first 1,500 chars; transcripts drop many text blocks, and the thinking often holds the finding), and tool call (one line, tool output dropped), then every edited file, capped at 240k chars with the head and tail kept. The prompt tells the writer to mark claims found only in thinking as inferred. It sends the extract and `config/compact-instructions.md` to `claude -p --model sonnet` with `--setting-sources ""` and a one-line system prompt, so the child loads no CLAUDE.md and runs no hooks. The note gets handoff frontmatter (`status: ready`, `lifecycle: candidate`) and ends with `## Start here`. A small session is written in seconds and a long one in about a minute. When the summarizer fails, the file holds the tail of the extract, so the path always points at something.

Keying on the pid avoids depending on SessionEnd finishing first. The process start time in the marker rejects one left by a dead process that had the same pid. Skips `claude -p` children. Tests: `python3 hooks/test_clear_capsule.py`.

## agent_model_default.py

**Hook:** `PreToolUse` (matcher: Agent, Task)

Fills in `model: haiku` for `Explore` and `model: sonnet` for `general-purpose` calls that pass no `model`, through `updatedInput`. Both otherwise inherit the session model. `CLAUDE_CODE_SUBAGENT_MODEL` can't do this: built-in Explore is pinned to `inherit` and ignores it. An explicit `model` on the call always wins, and agent types outside the table keep their frontmatter. Tests: `python3 hooks/test_agent_model_default.py`.

## debug_stop_check.py

**Hook:** `Stop`

Prevents Claude from stopping when there are active (unresolved) debug sessions. Works with the persistent debug state protocol in `agents/debugger.md`.

Checks `.giantmem/debug/` and any `features/{name}/debug/` directories for markdown files that don't have a filled-in Resolution section. If found, blocks the stop and tells Claude to update `next_action` or move the file to `debug/resolved/`.

Skips the check when `stop_hook_active` is true (already continuing from a prior stop hook) to prevent infinite loops.

## open_edges_gate.py

**Hook:** `Stop` (via dispatch)

Mechanical half of CLAUDE.md `### Proactive execution` report-time triage. Reads the last assistant turn from the transcript, finds an `Open edges` / `Not done` section, and blocks the stop once when an item there has a shape the rule says to close or verify rather than report: `I haven't checked / tested / run X`, `not verified`, `say "ship it" and I'll`, an MR waiting on "ship it" (`until you say "ship it"`, `waits for "ship it"`; tagged `SHIP` and caught even beside a gate marker, since shipping never waits on the user), a pre-existing failure the session did not touch, a line queued for `/burn`, a scratch clone or `/private/tmp` path, `not committed` / `not pushed` / `no MR`. An item that names an owed twin (`daily #N`), states an expectation (`expect`, `to check:`, `on failure`), or carries a dependency (`dep on`, `blocked by`, `waits on`) is already a gate or a sequenced item and is skipped. Scanning stops at the next heading, so a `What changed` list is never matched. The block reason quotes each item with its tag, and the model gets one turn to do the work or restate the item as a GATE or LIMIT.

It also blocks on `UNASKED`: a question parked instead of asked (CLAUDE.md `### Strategy visibility`, ask never park). It scans `Open questions` / `Decisions for you` sections and every `GATE` / `LIMIT` / `SEQUENCE` item, even outside a section, for a question mark, `non-blocking`, `your call`, `whether to`, `until you say` (not `"ship it"`), `say "X" and`, or a decision item or mirror. It also scans the whole message for prose like `three non-blocking decision mirrors`. An item marked `deferred` or `Decide later` passes, as does a clause about a settled decision (`resolved`, `answered`, `closed`). The reason tells the model to ask each one via AskUserQuestion with `Decide later` last. The question check skips while `/auto` is on (`hooks/auto_mode.py` state), since a run asks nothing mid-run. A section ends at a heading, a bold label line, a short capitalized label line (`Done`, `Work performed:`), or after 60 lines.

It also blocks on `BACKREF`: a step that points the user at an earlier turn (`my earlier message`, `from the previous reply`, `earlier in this conversation`, `the commands I gave earlier`, `as I listed before`), anywhere in the message outside code, since that turn scrolls away and a resumed session never sees it. The reason tells the model to restate the command or steps inline. A pointer within the same message (`the table above`) passes, and BACKREF runs in `/auto` too.

Skips when `stop_hook_active` is true, so a report blocked once goes through on the second stop. `OPEN_EDGES_GATE=off` in the environment disables it. Tests: `python3 hooks/test_open_edges_gate.py`.

## doit_ref_gate.py

**Hook:** `Stop` (via dispatch)

Mechanical half of the CLAUDE.md `### Format` ref rule for doit items: a `daily #N` ref (or one on another named list) carries its label (`daily #12 (rotate vault creds)`), never a bare number. Reads the final message (fenced code skipped) line by line and resolves each `#N` against the doit lists: a word before it that names a list (or is the unique suffix of one, so `bulk-run-3` finds `investigator-bulk-run-3`) sets the list for that ref and later bare refs on the line; a bare `#N` with no list before it on the line is no doit ref. Item numbers come from the text convention (`claude: [type] N. body (dep on #M)`), done items included. A ref passes when `(` follows it, when the line already holds two words of the item's label, when it sits in a `dep on` list, after `PR`/`MR`/`issue`/`Pasted text`/`Image`, after a hyphenated name that is not a list (a repo), or when the number is no item on that list. Otherwise the stop blocks once, listing each ref with its real label and the line it came from.

Skips when `stop_hook_active` is true, so a report blocked once goes through on the second stop. `DOIT_REF_GATE=off` in the environment disables it. Tests: `python3 hooks/test_doit_ref_gate.py`.

## created_links_gate.py

**Hook:** `Stop` (via dispatch)

Makes the links a turn created land where the user sees them. It reads the turn (records since the last real user prompt; teammate messages, task notifications, and local command output are not prompts) plus every subagent transcript under `<session>/subagents/` with records inside that window, and collects what was created: MRs/PRs from `glab mr create` / `gh pr create` (matched in the command, or `Creating merge request for` in the output when a script ran it), dashboards from the `splunk|chronosphere|newrelic` `create|put|update_dashboard` MCP tools (the result's `url` field, else its first https URL), and Chronosphere dashboards after a `chronoctl apply` / `create` that was not `--dry-run`. chronoctl prints no URL, so any `https://<tenant>.chronosphere.io/dashboards/<slug>` that shows up later in that transcript's tool results or the agent's own text counts. A URL `gh` prints after `already exists:` never counts. A create whose output hid the URL (`gh pr create ... | tail -2` cuts it, since `gh` prints a `gh event listen` hint after it) takes the first harness `pr-link` URL that shows up after the create's tool call and was not seen earlier in the session; a `pr-link` alone never counts, since the harness keeps writing one for the branch's PR, an older or merely viewed one included.

Each new link opens once in the browser (macOS `open`). A link another session already opened is dropped before anything else, so a session continuing a branch from a handoff never reopens or re-demands the earlier session's MRs. The hook then blocks the stop once when a link is missing from the last 12 non-empty lines of the final message, listing each as `<repo>!N <url>`, `<repo>#N <url>`, or `<kind> dashboard <url>`. A link that reached those last lines once is marked delivered and never demanded again. State lives in `/tmp/claude-created-links/<session>.json` (`opened`, `delivered`).

Every MR/PR gets babysat (CLAUDE.md git_rules), so the same block also fires when the turn opened an MR/PR (personal `bearded-giant` repos aside) and its main transcript holds no babysit start: a `Skill`, `CronCreate`, or `ScheduleWakeup` call whose input names `babysit`. One start covers every MR the turn opened. Subagent transcripts count for created MRs, not for starts, since the loop has to run in the main session.

Skips `claude -p` children and `stop_hook_active` stops (a blocked report goes through on the second stop; opening still runs). `CREATED_LINKS_GATE=off` disables it. Tests: `python3 hooks/test_created_links_gate.py`.

## auto_mode.py

**Hook:** `UserPromptSubmit` and `Stop` (via dispatch)

Backs CLAUDE.md `### Autonomous mode` (entry, hard stops) and `commands/auto.md` `## Rules of engagement`. A prompt of `/auto <scope>` writes `/tmp/claude-auto-mode/<session>.json` (`started`, `scope`, `shipped`), and `/auto off` deletes it (an abort: no wrap owed). While the file exists, every prompt gets a one-line reminder of the mode, the ask window, the decision log, and the exit, so the mode survives compaction. `python3 ~/.claude/hooks/auto_mode.py --on [scope]` / `--off` does the same from a Bash call, keyed on `CLAUDE_CODE_SESSION_ID`, for a session that enters the mode without typing `/auto`. `--off` marks the run's end: it also writes `<session>.wrap` holding the time, and the next Stop blocks once unless a `Skill` call with skill `wrap` (or a typed `/wrap`) came after that time. The marker goes on that Stop either way, and `--on` or `/auto off` clears it.

At Stop it blocks once when either holds: the session tasks file (`tasks_prime.tasks_file`) holds a ready line (open, no `(me: …)` or `(decide: …)` tag, and every `(dep N.M)` handle it carries is closed), or a branch pushed since entry has no MR/PR. Pushes come from Bash results in the transcript: each `To <remote>` line followed by ` <flag> ... <src> -> <dst>`, skipping rejected refs and `main`/`master`/`stage`/`develop`/`HEAD`. The remote is normalized to `host/group/repo` (glab `-R` rejects the scp form) and checked live with `glab mr list --source-branch <b> --all` or `gh pr list --head <b> --state all`. A branch with an MR is cached in `shipped`; a failed lookup fails open. A line only the user can unblock drops out once it carries `(me: daily <id>)` from `scripts/owe.py add`. Ready lines do not block while a subagent of the session is mid-turn: the Stop input's `background_tasks` lists a running `subagent` or `teammate`, and a transcript under `<session>/subagents/` was written in the last 15 minutes and does not end on a finished turn (an idle teammate stays `running` in that list). The other two checks still block then.

Skips `claude -p` children and `stop_hook_active` stops. `AUTO_MODE_GATE=off` disables the Stop gate. Tests: `python3 hooks/test_auto_mode.py`.

## guard_protected_paths.py

**Hook:** `PreToolUse` (matcher: Write, Edit, MultiEdit)

Blocks writes under `~/.claude/plugins` and this repo's `archive/`, plus any `node_modules/`. Returns a top-level block decision, which a permission decision would not do here: `defaultMode` is `bypassPermissions`, so `ask` and `deny` are advisory and only a block actually stops the write.

Matching is on the resolved path, anchored to those roots — an earlier version matched `/archive/` and `/plugins/cache/` as substrings, which silently blocked those directory names in every repo on the machine.

Bash is not in the matcher, so this guards tool-driven edits only. A `sed -i` or heredoc into a protected path goes through.

## greptile_rereview.py

PostToolUse on Bash. Greptile reviews a GitLab MR or a GitHub PR only when it opens, so every later push needs an `@greptile review` comment (`@greptileai review` on GitHub, where `@greptile` is not the bot). After a session runs `git push`, this posts that comment on the GitLab MR of the pushed branch and, when origin is a skio-org / RechargePayments GitHub repo or the repo has a `github` twin remote, on the branch's open PR too (only when `.greptile/` exists or the PR body carries Greptile's summary), and tells the session so it does not post a second one. It skips when Greptile already reviewed the pushed head.

## voice_gate.py

**Hook:** `PreToolUse` (matcher: Bash, the Slack send/draft/schedule MCP tools, Jira `addCommentToJiraIssue`)

Lints text posted under the user's name against `config/voice.md`. That covers MR/PR notes and thread replies (`glab mr note`, `gh pr comment|review`, and `glab api`/`gh api`/`curl` posts to notes, discussions, comments), Slack messages, and Jira comments. MR descriptions are out of scope. It blocks on capitalized sentence starts, first person (except on Slack), a lowercase `i`, em/en dashes, code outside backticks, markdown headers/tables/bold, unicode emoji, filler, Claude attribution, and length over the surface cap (reply 80 words, comment 150, Slack 80, Jira 150). The block reason lists each violation, so the model rewrites and retries.

The body is read from `-m`, `--body`, `--body-file`, `--input`, `-F body=@file`, `$(cat file)`, `--data @file`, and heredocs written earlier in the same command. A body it can't read (a shell variable, JSON built by a script) blocks with instructions to post from a file. `VOICE_GATE=off` in the command skips the check and is for the user's own verbatim words only; MCP calls have no bypass.

A capitalized sentence start is flagged only when the word is common English (a starter list plus `/usr/share/dict/words`), so names and product names pass. It returns the legacy top-level `decision: block` for the same reason as `guard_protected_paths.py`. The hook command in `settings.json` runs a shell `case` first and only starts python when the payload mentions `glab`, `gh`, `curl`, or `mcp__`, so an ordinary Bash call costs about 10ms instead of a pyenv-shimmed interpreter start. Tests: `python3 hooks/test_voice_gate.py`.

## standing_constraints.py

**Hook:** `UserPromptSubmit`

Prints `config/standing-constraints.md` to re-assert scope / artifact-vs-execution / precedence invariants late in context, where they survive conflicts with project-level instructions.

It does not fire every prompt. UserPromptSubmit context accumulates in the transcript, so injecting 1.6KB per turn cost roughly 40k tokens by turn 100, re-stating rules CLAUDE.md already holds in the system prompt for the whole session. What actually erodes those rules is compaction, so it fires on the first prompt after each compact (reading the marker the PreCompact hook writes) and every 25 prompts as a drift backstop. It skips the session's first prompt: CLAUDE.md is fresh in context then, and every rule here also lives in CLAUDE.md or `tasks_prime`'s tasks block. Per-session counters live in `$TMPDIR/claude-standing-constraints/`.

Edit the md file to change the injected rules, keeping it in sync with the matching CLAUDE.md sections. Keep it under about 7,000 characters: Claude Code saves any hook stdout over 10,000 characters to a file and shows the model only a 2,000-character preview, and dispatch prints these rules in the same stdout as the giantmem recall hits. Override path via `CLAUDE_STANDING_CONSTRAINTS`. Best-effort: missing file prints nothing. Tests: `python3 hooks/test_standing_constraints.py`.

## session_label.py

**Hook:** `SessionStart`, `UserPromptSubmit` (via dispatch)

Names and colors each session so a glance at the prompt box tells which worktree is doing what. The name goes out as `hookSpecificOutput.sessionTitle`, which Claude Code applies like `/rename` (prompt box, `/resume` picker, terminal title). Pick order:

1. A `/new-feature`, `/start-feature`, or `/reopen-feature` prompt with a name names the session after that feature right away, even when it lands `pending`.
2. The worktree's `in_progress` feature (`.giantmem/features/features.json` under `CLAUDE_PROJECT_DIR`) names the session at startup and `/clear`, and again on the next prompt whenever that feature changes.
3. With no feature, the session takes Claude Code's own `ai-title` (Haiku's summary of the first prompt) as its name. That row appears after the first turn starts, so the name lands on the second prompt.

A name already in the transcript (`/rename`, `--name`) is kept, and a resumed session keeps whatever name it had.

Color has no hook output field. On the first prompt of a tmux session (`TMUX_PANE` set) the hook types `/color <c>` into its own pane 0.4s after the submit. `/color` is an immediate command: it runs mid-turn and never reaches the model. The color comes from `red blue green yellow purple orange pink cyan`, seeded by `CLAUDE_PID`, so a `/clear` in the same process re-sends the same color. A transcript that already holds an `agent-color` row (a resumed session) is left alone. Sessions outside tmux get a name but no color. Skips `claude -p` children. Per-session state lives in `$TMPDIR/claude-session-label/`. Tests: `python3 hooks/test_session_label.py`.

## giantmem_recall.py

UserPromptSubmit hook. Two arms run concurrently: a keyword OR-query through `giantmem find -s memory --json` (FTS5 bm25 over live workspace docs plus archived memory docs) and the full prompt through `giantmem artifact search --repo all --json` (chunked bge vectors; only real `vector_score > 0` hits kept, so a cold daemon degrades to FTS). Repo-first: current-repo hits fill first, at most `GIANTMEM_RECALL_CROSS_MAX` (default 1) lines come from other repos, worktree siblings of one doc collapse to one line. Each hit includes its `~`-shortened file path when available so truncated snippets can be opened directly. Output is packed into `GIANTMEM_RECALL_BUDGET` tokens (default 600, `ceil(len/4)`), with `GIANTMEM_RECALL_LIMIT` lines (default 8) as a ceiling and `GIANTMEM_RECALL_SNIPPET_CHARS` (default 400) per passage. Best-effort: prints nothing on miss/timeout so the prompt is never blocked. Query terms present in more than `GIANTMEM_RECALL_MAX_DF` of `live_docs` (default 0.2; `session`, `giantmem`, `config` in this corpus) are dropped before the FTS arm runs, so the overlap floor counts only discriminative terms. Other tunables: `GIANTMEM_RECALL_SINCE`, `GIANTMEM_RECALL_MIN_OVERLAP`, `GIANTMEM_RECALL_SEMANTIC`. Every injected line is also appended to `live.db.recall_log` (session, rank, signal, slot, path); `giantmem recall report --since 30d` joins that against the session transcript and `live_docs` writes to report precision per signal, slot, and rank, so ranker changes are compared on numbers. Regression checks: `python3 hooks/giantmem_recall_check.py`. Replaced the dead RLabs `:8765` hooks (`memory_inject`, `memory_session_start`, `memory_curate`).

## claude_context.py

**Hook:** Antigravity `SessionStart` and `PreToolUse` (`read_file|write_file|edit_file`, wired via `scripts/sync-antigravity.py` and `hooks/agy_adapter.py`; not registered in Claude Code `settings.json`, since Claude loads these natively).

At `SessionStart`, loads the project's Claude auto-memory (`~/.claude/projects/<project-id>/memory/MEMORY.md`, capped at 200 lines / 25 KB, with the memory directory path for reading linked topic files) by resolving `git rev-parse --git-common-dir` (using the `.bare` dir directly for bare worktree repos, parent of `.git` for plain repos, plus `cwd` fallback). Also injects ancestor/worktree-parent/repo/local/personal `CLAUDE.md` files and unconditional `.claude/rules/**/*.md`, deduplicating against global `CLAUDE.md` and sibling `AGENTS.md`/`GEMINI.md` symlinks, capping oversized files (>40 KB) to a heading TOC plus preview, and listing shallow nested `CLAUDE.md` paths.

On allowed `PreToolUse` reads/writes inside the workspace, lazily injects newly entered subdirectory `CLAUDE.md` files and matching `paths:`-scoped `.claude/rules/**/*.md` once per conversation (queued through `agy_adapter.py` into `PreInvocation`), emitting a compact heading TOC with line ranges for files over 24 KB. Per-conversation state lives in `$TMPDIR/agy-claude-context/`. Tests: `pytest hooks/test_claude_context.py`.

## codex_adapter.py

`scripts/sync-codex.py` registers the adapter in the user Codex hooks file. Review the generated commands in `/hooks`. A separate SessionStart command refreshes the projection. The adapter skips tidelock workers.

- SessionStart supplies workspace, feature, memory, personal and repo Claude context, session tasks and daily notes. Prompt submission handles recall, standing constraints and `$auto`. SubagentStart supplies shared constraints.
- PreToolUse and PostToolUse translate multi-file `apply_patch` edits, including move destinations. Protected and environment-file patches are denied because Codex does not support the Claude guard's interactive ask result. Shell reads and writes have no equivalent file guard. Bash and MCP calls use the artifact and voice gates. Post-edit hooks refresh the index, notes and handoffs.
- Stop runs shared checks with Codex's last reply and available JSONL tool history. A second stop skips further continuations. When Codex provides compatible transcript records, the normalized session bundle uses `codex resume <id>`. Without a transcript, history-dependent checks have limited coverage.
- The adapter and `codex_statusline.js` set `@claude_provider=codex`, model, pane state, context and subagent counts. Interrupt restores ready state. SessionEnd clears the pane.

## opencode_adapter.py

`scripts/sync-opencode.py` stows `opencode_plugin.js` into the OpenCode config directory as `plugins/claude-hooks.js`. The plugin turns OpenCode's hooks into Claude hook payloads, pipes each one to `opencode_adapter.py`, and applies the answer. The adapter translates tool names and argument keys, then reuses the Codex adapter's routing. It skips tidelock workers.

- SessionStart fires on a session's first prompt and supplies workspace, feature, memory and repo Claude context, session tasks and daily notes. It leaves out any `CLAUDE.md` OpenCode already loads on its own (a directory with no `AGENTS.md`). Prompt submission handles recall, standing constraints and `/auto`. Both arrive as `<context key="claude-session">` and `<context key="claude-prompt">` instruction blocks; the prompt block is replaced on every prompt.
- A generated command opens with its own `/name <args>` line, and only that line is sent as the prompt, so hooks that match a typed slash command still do.
- PreToolUse covers `shell`, `edit`, `write`, `patch` and any tool that is not built in. A deny from a guard fails the tool call with the guard's reason. PostToolUse covers `shell`, `edit`, `write` and `patch`: index, notes, handoff stamps, Greptile re-review.
- Stop runs when the session goes idle, with a transcript built from the turn's prompt and tool calls plus the last reply. A block is sent back as a follow-up message; a second stop in a row is let through.
- The plugin runs inside the OpenCode server, which may not be the pane you type in, so `TMUX` and `TMUX_PANE` are removed before any hook runs and pane state is not updated. Subagent sessions get no session or stop hooks.
- When it loads, the plugin runs `scripts/sync-opencode.py --from-head --quiet` in the background to refresh the projection.

Tests: `pytest hooks/test_opencode_adapter.py hooks/test_sync_opencode.py`.

## Hook Wiring Summary

Most events run through `dispatch.py`, which loads several modules in one process so an event pays one interpreter start instead of N. It calls each module's `main()` with the same stdin, merges every `additionalContext` into one object, joins any `systemMessage` notices and a `sessionTitle` into that object, and lets a control object (a block or permission decision) win alone. It catches everything a module raises, including `SystemExit`, and logs the traceback to `~/.cache/giantmem/hook.log` — without that log a crashing hook is indistinguishable from a quiet one.

The caveman plugin registers its own SessionStart and UserPromptSubmit hooks through its `plugin.json`, so `settings.json` is not the whole picture.

| Event | Scripts | Context injection? |
|-------|---------|-------------------|
| SessionStart | `giantmem daemon start`, then dispatch: `sync_settings`, `workspace_session_hook`, `clear_capsule`, `ensure_personal_claude`, `session_prime`, `session_label`, `tasks_prime`, `daily_note`, `vault_sync`, `memory_ingest` | Yes (one-time, ~4KB; `clear_capsule` adds up to ~1KB after `/clear` only, plus a `systemMessage` naming the handoff file; `session_label` adds only a `sessionTitle`) |
| UserPromptSubmit | dispatch: `standing_constraints`, `giantmem_recall`, `auto_mode`, `session_label`; plus `caveman-mode-tracker.js` | Yes (recall every prompt, constraints on the cadence above, one auto mode line while it is on; `session_label` adds only a `sessionTitle`) |
| PreCompact | timestamp file, then `precompact_capture.py`, then `cat ~/.claude/config/compact-instructions.md` | Yes: PreCompact stdout becomes the compaction's custom instructions (merged with `/compact <args>`), so the summary keeps files, findings, commits, decisions, and open state for the next task. Every other PreCompact hook must keep stdout empty. The window stays at each model's default (`docs/autocompact.md`) |
| SessionEnd | dispatch: `workspace_session_end`, `session_end_ingest` | No (stderr + file writes) |
| PreToolUse | `guard_protected_paths.py` (Write/Edit/MultiEdit) | No (JSON decision only) |
| PreToolUse | `agent_model_default.py` (Agent/Task) | No (`updatedInput` only) |
| PreToolUse | `voice_gate.py` (Bash, Slack send/draft/schedule, Jira comment) | No (JSON decision only) |
| PostToolUse | `greptile_rereview.py` (Bash, `git push` only) | Yes (one line after it posts) |
| PostToolUse | `decision_log.py` (AskUserQuestion): appends one row per answered question to `decisions.md` (`| # | decision | options | choice | by | why |`) in the active feature dir, else `.giantmem/context/decisions.md`; no `.giantmem/` → nothing. Decision = `[header] question`, options = every `label: description`, choice = the answer, by = `user, asked <date> (session <id8>)`, why = the user's notes. Creates the file with `type: notes` frontmatter, numbers past the highest row, bumps `updated:`, `flock`s the write. `DECISION_LOG=off` disables it. Tests: `python3 hooks/test_decision_log.py` | No (file write only) |
| SessionStart, PostToolUse | `daily_note.py` (Artifact, Notion create-pages, Write/Edit/MultiEdit, Bash `note.py new`): appends to the vault daily note `daily/<date>.md`, creating it from `templates/dailytemplate.md`; with no template (a vault copy still syncing) it writes nothing rather than a stub. Day and times follow `TZ` from `settings.json` `env`, so a UTC devbox files lines under the Eastern day. One `## CLAUDE SESSIONS` line per interactive session (repo list, tmux, `claude --resume <id>`; headless `sdk-cli` runs skipped), one `## CLAUDE LINKS` line per artifact publish, Notion page created, vault note write, or vault `areas/<project>/handoffs/**` write. flock-guarded, section-scoped dedupe. `vault_sync.py` `sync_days` copies the last seven days to the Notion `Daily` database, newest line first, laptop-only links dropped, and lists the `daily` items finished each day under DONE (read from doit's local `lists/daily.json`, `DOIT_DATA_DIR` overrides; unreadable leaves DONE as it is). Tests: `python3 hooks/test_daily_note.py`, `python3 hooks/test_vault_sync.py` | No (file write only) |
| PostToolUse | `handoff_stamp.py` (Write/Edit/MultiEdit, via dispatch): on a write under the vault `areas/<project>/handoffs/**.md`, sets frontmatter `updated` to now in ET (`America/New_York`) and `created` to now on a new file, else to the earlier version's timestamp converted to ET (a bare date with no earlier timestamp stays). Adds a missing key; skips a file with no frontmatter. Tells the session to re-read the file before its next Edit. Also runs on Bash (own entry, only when the command holds `handoffs/`): each handoff path the command names (absolute, `~`, or relative to the hook's `cwd`) gets stamped when the file changed in the last 10 minutes and its `updated` is missing, a bare date, or more than 2s off its mtime, so heredoc and `sed -i` rewrites carry the real time instead of a hand-typed one; `created` keeps its value. A path built at runtime (`$(...)`, `cd` then a relative name) is not seen. Tests: `python3 hooks/test_handoff_stamp.py` | Yes (one line per stamped handoff) |
| Stop, PreCompact, SessionEnd | `session_bundle.py`: detached rsync of the session's `/private/tmp/claude-*/<slug>/<sid>/{scratchpad,tasks}` (purged by macOS) into `~/giantmem_archive/bundles/<slug>/<sid>/`, skipping `.venv`, `node_modules`, caches, binaries, files over 20MB, and symlinks. PreCompact and SessionEnd also copy `~/.claude/projects/<slug>/<sid>/{subagents,workflows,tool-results}` and the transcript into `claude/` with no size cap, so every session's transcript (screenshots included) outlives Claude Code's `cleanupPeriodDays` even when it left no working files. Writes `bundle.json` (cwd, branch, first prompt, resume command, file list with kinds). Archive only: files the session deletes stay. After the SessionEnd sync it re-runs `giantmem db ingest -s session-bundle`, so the final files are indexed even when `session_end_ingest` got there first. `--backfill [--from DIR]` sweeps existing tmp dirs or a saved copy. Tests: `python3 hooks/test_session_bundle.py` | No (file write only) |
| SessionStart | `session_prime.py` renders `giantmem prime --json`: active feature, recent `.giantmem/` writes, `open_mrs` (MRs/PRs this project's sessions opened or touched that are not merged or closed, one line each: `repo!N  state  opener  url`), and the last two `history_tail` lines, each followed by its session file path. Skips the prime only when all four are empty. Tests: `python3 hooks/test_session_prime.py` | Yes |
| SessionStart | `tasks_prime.py` also prints the session id + tmux `session:window` + `resume` line and the project's `status: ready` handoffs from `$OBSIDIAN_VAULT/areas/<project>/handoffs/` (`<project>` = the `origin` remote's repo name, lowercased, with `config/vault-names.csv` overrides; no remote falls back to the checkout dir minus `-wt`) (`--handoff-path [--feature <name>]` prints where `/wrap` writes one). `--meta` prints `tasks:` / `worktree:` / `feature:` lines for a mid-session re-derive; `--tasks-path` prints the resolved tasks file; `--init` writes the worktree tasks scaffold when no feature file resolves. Tests: `python3 hooks/test_tasks_prime.py` | Yes |
| Stop | dispatch: `debug_stop_check`, `open_edges_gate`, `doit_ref_gate`, `created_links_gate`, `auto_mode`, `tasks_md_gate`, `context_reset` | No (JSON decision only; `created_links_gate` also opens created links in the browser) |
| SessionStart, UserPromptSubmit, PreToolUse (AskUserQuestion/ExitPlanMode), PostToolUse, PermissionRequest, Notification, Stop, SessionEnd | `claude_tmux_state.sh` (bash, not dispatch: it runs on every tool call) | No (tmux pane options only) |
| PreToolUse (AskUserQuestion) | `discord_ask_relay.sh`: with `TMUX_PANE` and `DISCORD_DAEMON_TOKEN` set (devbox sessions), posts the question to the daemon's `/ask`; the daemon puts the numbered options in the session's thread, and the next thread reply while the pane is in `ask` state is typed into the dialog (a number picks that option, other text goes in as free text). One single-select question only; several questions or multi-select say to answer in tmux. A no-op elsewhere | No (never blocks; 3 s curl) |
| UserPromptSubmit, Stop | `discord_mirror.sh`: with `TMUX_PANE` and `DISCORD_DAEMON_TOKEN` set (devbox sessions), posts prompts typed in the terminal and the final reply of those turns to the daemon's `/mirror`, which puts them in the session's thread. A turn that came from Discord is tagged `@claude_turn_src discord` on the pane and skipped, since it and its reply are in the thread already; slash commands typed in the terminal are not posted, but their replies are. The Stop side runs only when no Stop gate blocked, so a turn posts once. A no-op elsewhere | No (never blocks; 3 s curl) |
| statusLine | `statusline.js` (spawns `usage-fetch.py`, `preflight_check.py`, `mr_status.py`, `mcp_status.py` detached; each writes a cache the next tick reads) | N/A (terminal only) |

Undocumented above but present: `live_index.py` (PostToolUse, indexes `.giantmem/` and memory writes into live.db), the PostToolUse nudges (`caveman_artifact_nudge`, `code_comment_nudge`), `artifact_gate.py` (PreToolUse on `Artifact`, the hub MCP publish and import tools, and Bash `art publish`/`art import`/`import.ts` behind a shell prefilter; blocks a page with no `Rev N · timestamp` stamp, a changelog heading, or audience steering, a hub note page without its not-for-sharing line, and an `art publish --slug` page that does not show the slug under the stamp; tests: `python3 hooks/test_artifact_gate.py`), `notion_gate.py` (PreToolUse on the Notion MCP create, update and attachment tools, any server name; blocks a page with no parent, a `Docs` row with no Project or Kind, and credential-shaped text; `note.py` reuses its patterns; tests: `python3 hooks/test_notion_gate.py`), `vault_sync.py` (SessionStart, and started by `handoff_stamp.py` and `note.py new`; detached and serialized by a lock; stamps `updated` on vault notes from mtime, upserts Notion `Projects` and `Worktrees` (last activity = newest transcript under `~/.claude/projects`), copies handoffs whose content hash changed; failures land in `~/.cache/vault-sync/status.json` and print at the next session start; refuses any vault but the one in `config/notion-docs.json`; with `cards` set there, each SESSIONS line ends in a link to its session card and the section opens with a link to the day's list; tests: `python3 hooks/test_vault_sync.py`), `session_cards.py` (not a hook: `scripts/launchd/com.bryan.session-cards.plist` runs it every 5 minutes; takes the session ids of the last seven vault daily files, gets their rows from `giantmem session card`, empties fields that match a credential pattern, swaps laptop paths for Notion or hub addresses, and posts changed cards to `<cards>/api/cards` with the keychain token `session-cards`; `~/.cache/session-cards/pushed.json` holds what the app accepted, `status.json` the last error, which `vault_sync.py` prints at session start once an hour has gone by without a good pass; `--dry-run` prints the payload and sends nothing; tests: `python3 hooks/test_session_cards.py`), `request_attention.py` (not a hook: babysit's full run, `config/babysit-procedure.md` step 7, calls it to set or `--clear` the pane option `@claude_attention`; a new reason sends a desktop notification, and `claude_tmux_state.sh submit` drops the flag on the next prompt unless that prompt is a `/babysit` tick), and `_giantmem_log.py`, a shared logger imported by several of them.

Run the statusline unit tests with `npm test` from this directory, and the fetcher tests with `python3 hooks/test_statusline_fetchers.py`.

Recall and workspace hooks all run on one local backend: giantmem (SQLite FTS5 + sqlite-vec). `giantmem_recall.py` reads it for cross-project recall; `session_prime.py`, `session_end_ingest.py`, `live_index.py`, and `precompact_capture.py` write sessions, `.giantmem/` artifacts, and harness memory files (`~/.claude/projects/<slug>/memory/*.md`, tagged `dir_type=memory`) into it.

Durability + speed: SessionStart runs `giantmem daemon start` (a unix-socket daemon that kills ~700ms cold starts, so per-prompt recall is sub-ms) and `memory_ingest.py` (detached `giantmem db ingest --source memory-md`, which lands every memory md in archives.db, the durable, backed-up store; `live_index.py` still writes them into live.db on PostToolUse for same-session recall, and the recall hook's `find -s memory` reads both).

Backup is handled by the giant-tooling db-backup script (`giantmem/scripts/giantmem-db-backup.sh`) on a launchd timer (`com.bryan.giantmem-db-backup`, every 2h), not a hook. Per db it takes a consistent `sqlite3 .backup` of `live.db` + `archives.db`, runs `PRAGMA integrity_check`, gpg-encrypts (asymmetric, key `33F36CDDD530C52910A4608D61258A79557ECB4A`), and publishes to iCloud Drive (`giantmem-db-backups/`), overwriting the single current copy only after validation (one `.prev` kept). The DBs already hold the ingested sessions + memory md, so they are the backed-up unit. Restore: `gpg --decrypt live.db.gpg > live.db` — needs the private key, stored in 1Password.
