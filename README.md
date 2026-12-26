# BG's Claude Code Configuration

My personal Claude Code configuration with custom commands, hooks, agents, skills, and plugins. Managed via GNU stow from `~/dev/claude-code-config` and symlinked to `~/.claude`.

## Dependencies

This config is **not** standalone. It requires a companion repo for workspace lifecycle, archive search, and worktree management.

| Repo | What it provides |
|------|-----------------|
| [claude-code-config](https://github.com/bearded-giant/claude-code-config) (this repo) | CLAUDE.md, hooks, commands, agents, skills, settings, MCP configs |
| [giant-tooling](https://github.com/bearded-giant/giant-tooling) | Workspace library, giantmem search/archive/sessions, worktree helpers |

The workspace library (`workspace-lib.sh`) lives in giant-tooling and is symlinked into this repo at `lib/workspace/`. Session hooks, slash commands, and archive scripts all depend on it.

## Install

```bash
git clone https://github.com/bearded-giant/claude-code-config.git
cd claude-code-config
./install.sh
```

Clone it wherever you want. The install script detects its own location and clones giant-tooling as a sibling directory. To put giant-tooling somewhere else:

```bash
./install.sh --tooling-dir ~/my/path/giant-tooling
```

The install script handles everything:

1. Checks prerequisites (git, stow, python3)
2. Clones [giant-tooling](https://github.com/bearded-giant/giant-tooling) as a sibling directory if missing
3. Creates symlink: `lib/workspace/` -> `giant-tooling/workspace/`
4. Runs stow to wire `~/.claude`, then seeds `~/.claude/settings.json` with `sync_settings.py`
5. Projects the Claude setup into Antigravity, Codex and OpenCode when installed
6. Prints any shell env lines you need to add
7. Verifies the install, including the giantmem CLI from giant-tooling, and exits non-zero if anything is missing

After install, restart Claude Code.

### Shell setup

The install script will tell you what to add. Typically:

```bash
export GIANT_TOOLING_DIR="$HOME/dev/giant-tooling"
source "$GIANT_TOOLING_DIR/workspace/workspace-lib.sh"
```

### Prerequisites

Required: git, stow, python3 (3.10+), Claude Code CLI, and the giantmem CLI (run `make bootstrap` in giant-tooling, which installs it to `~/.local/bin/giantmem`)

Optional: fzf (interactive search picker), bat (search previews)

## Structure

```
.claude/
  CLAUDE.md              # global instructions (loaded every session)
  settings.json          # permissions, hooks, MCP servers, env vars
  commands/              # 40+ slash commands
  agents/                # 10 specialized agent definitions
  hooks/                 # Python/JS lifecycle hooks
  scripts/               # utility scripts (session-search, sync-preprod)
  skills/                # multi-file skill definitions
  plugins/               # plugin config and runtime
  mcp/                   # MCP server configs
  lib/workspace/         # -> giant-tooling/workspace/ (symlink)
  docs/                  # reference docs
```

## Hook Pipeline

All hooks are Python (stdlib only) except statusline (Node.js), `claude_tmux_state.sh` (bash, since it runs on every tool call), and `gemini_delegate.py`, whose PreToolUse side runs from a uv venv at `~/.claude/.venv` holding `google-genai` (`requirements-gemini-bridge.txt`). Configured in `settings.json`.

| Event | Hook | Purpose |
|-------|------|---------|
| SessionStart | `sync_settings.py` | Merges repo `settings.json` into live `~/.claude/settings.json` (see note below) |
| SessionStart | `session_prime.py` | Injects giantmem workspace/feature primer, open MRs/PRs opened or touched by this project's sessions, and the last two session history lines with their files (final report + commits) |
| SessionStart | `tasks_prime.py` | Prints the session's tasks file (the in-progress feature's `tasks.md` on this branch, else the only one in progress, else the worktree's `.giantmem/tasks.md`), its scope, the session id, tmux window, resume line, ready handoffs, the open lines in file order (up to 15), and `(me: daily <id>)` lines whose `daily` item is done or gone, then the tasks rules |
| SessionStart | `workspace_session_hook.py` | Bootstraps `.giantmem/`, injects workspace context |
| SessionStart | `clear_capsule.py` | After `/clear`, writes a handoff of the cleared session in the background (sonnet over a transcript extract, using `config/compact-instructions.md`) and shows its path; the new session gets the path, the last asks, and the `claude --resume <id>` line |
| SessionStart | `memory_ingest.py` | Detached `giantmem db ingest --source memory-md`: harness memory into archives.db (durable, backed up, survives a live.db rebuild) |
| SessionStart | `worktree_gc.py` | Detached `wt_gc` (giant-tooling `worktree-core.sh`) at most every 30 minutes: removes Claude-made worktrees whose MR/PR merged at the local tip or whose feature closed, never one that is dirty, that a process sits in, or whose open feature still has `- [ ]` tasks; removals and failures append to `~/.claude/state/worktree_gc.log` |
| SessionStart | `repo_autopull.py` | Detached fetch of claude-code-config, dotfiles, do-it.nvim and giant-tooling at most every 10 minutes, plus a 10-minute timer it installs on first run (systemd user `repo-autopull.timer`, or launchd `com.beardedgiant.repo-autopull` on macOS); fast-forwards each one that is on its default branch, has no local commits and no tracked edits, and leaves the rest alone. After a claude-code-config pull it re-stows `~/.claude`, so new top-level entries get linked. As a PostToolUse hook (`--push`), a session `git push` from one of those four repos on the laptop runs the devbox's pull right away over ssh (`$VPS_HOST`, default `devbox`) instead of waiting for its timer. The next session start prints what the last run pulled or skipped; every non-current result also appends to `~/.claude/state/repo_autopull.log` |
| SessionStart | `devbox_sync.py` | Laptop only. When the laptop's user and project MCP servers (`~/.claude.json`) or its `enabledPlugins` changed since the last push, pushes them to the devbox in the background: servers go in through the box's `claude mcp add-json` and `remove`, box-only servers such as `discord` stay, a command whose path is not on the box is looked up on its PATH, and an entry whose script path is missing keeps the box's own copy. It also mirrors `~/dotfiles/shell` to the box (the rsync bootstrap does), so worktree configs and aliases on the box match the laptop's. `--now` runs it in the foreground; `lift` runs it before starting the box session. Output goes to `~/.claude/state/devbox_sync.log`. Each HTTP server still needs its own sign-in on the box |
| SessionStart | `worktree_deps.py` | Devbox only. When the session's worktree has no `node_modules`/`.venv` or its lockfiles changed since the last good install (giant-tooling `wt_deps_current`), runs `wt_ensure_deps` in the background through a login shell and tells the session to wait for `done rc=0` in `~/.claude/state/worktree_deps.log` before running tests or tools. `lift` runs the same install in the foreground before it starts the box session |
| UserPromptSubmit | `giantmem_recall.py` | Injects top giantmem FTS5 hits for the prompt (cross-project recall) |
| PreCompact | `config/compact-instructions.md` (printed with `cat`) | Its stdout becomes the compaction's custom instructions, so any compact (auto or `/compact`) keeps files, findings, commits, decisions, and open state (see `docs/autocompact.md`) |
| SessionEnd | `session_end_ingest.py` | Ingests the session transcript into giantmem |
| SessionEnd | `workspace_session_end.py` | Writes the session file and index line, refreshes WORKSPACE.md tables, spawns the haiku summarizer (see `docs/workspace-hooks.md`) |
| Stop | `debug_stop_check.py` | Blocks a stop while an unresolved `.giantmem/debug/` file has a stale `next_action` |
| Stop | `open_edges_gate.py` | Blocks a report once when its open-edges list holds work the session could do itself (CLOSE or VERIFY shapes, not gates), a question parked in tasks.md or a doc instead of asked via AskUserQuestion, or a step that points back at an earlier message instead of restating its command; `OPEN_EDGES_GATE=off` bypasses |
| Stop | `doit_ref_gate.py` | Blocks a stop once when the final message cites a doit item by list and number without its label (`daily #12` alone); a bare `#N` with no list name is no doit ref. The reason lists each ref with its real label from the list. `DOIT_REF_GATE=off` bypasses |
| Stop | `created_links_gate.py` | Opens the MRs/PRs and dashboards a turn created (main transcript and its subagents) in the browser once (never one another session already opened), and blocks a stop once when they are missing from the last lines of the final message, so links never hide in tool output. Skips `claude -p` children; `CREATED_LINKS_GATE=off` bypasses |
| Stop | `tasks_md_gate.py` | Every interactive session. Blocks a stop once when the turn ran `git commit`, `git push`, `gh pr create` or `glab mr create` and the session tasks file was not written since the turn's prompt: the feature `tasks.md` on any ship; the worktree `.giantmem/tasks.md` on a commit while it holds open lines, or on two or more commits while it is missing or fully closed. A write to the worktree file also satisfies the feature rule. Only in the tmux sessions `config/context_reset.json` lists or `scripts/lanewatch.sh on` turned on (tmux option `@lanewatch on`), it also blocks once per line and PR when the first open line carrying `(mr <repo>#N)` for this checkout's GitHub `origin` names a merged PR (one `gh pr view` per stop): close the line or add a sub-bullet saying why it stays open. `TASKS_MD_GATE=off` bypasses |
| Stop | `context_reset.py` | Every tmux pane: a final message with a line starting `safe to exit: yes` or `no` sets the pane option `@claude_wrapped`, which turns the tmux window tab white until the next typed prompt, `/clear`, or exit. The rest runs only in the tmux sessions `config/context_reset.json` lists or `scripts/lanewatch.sh on` turned on (tmux option `@lanewatch on`; `off` and `status` beside it), and in any pane whose own option `@claude_rollover` is `on`, which the `orchestrate` skill sets for its pane. When the pane's gauge (`@claude_ctx`, points left before auto-compact) is below `below`, blocks the stop once and has the session run the wrap skill; when that wrap ends `safe to exit: yes` naming a `ready` handoff written after it (an absolute or `~/` path), a detached worker waits for the pane to go idle, types `/exit`, confirms Claude's "Background work is running" question with its first choice (Exit and stop tasks) when live crons or background shells raise it, waits for that Claude process to end, and types `cd <pane dir> && <alias> --permission-mode bypassPermissions "$(cat <prompt file>)"` at the shell, the prompt file holding the handoff's `## Paste prompt`. The alias is the dotfiles one for the pane's model (`@claude_model`): `clco`, `clcf`, `clcs` (team account), or `clcoe`, `clcfe`, `clcse` (enterprise) when the `team_label` org in `~/.cache/claude-usage/cache.json` has 5h use at `team_max_5h` or more, 7d or that model's 7d use at `team_max_7d` or more, or the cache is missing or older than `usage_max_age` seconds. A pane whose root process is Claude itself, with no shell to return to, gets `/clear` and the pasted prompt instead. `python3 hooks/context_reset.py --launcher <o|f|s>` prints the alias it would pick and why. `safe to exit: no` or no ready handoff leaves the pane and sends a notification. `scripts/lanewatch.sh install` runs this loop, `scripts/lane_tasks.py --loop 20` and `scripts/lanewatch_tick.py --loop 60` as launchd agents (`com.beardedgiant.lanewatch-reset`, `-lanes`, `-tick`; KeepAlive, logs in `~/.local/state/claude-lanewatch/`). The tick is lanewatch itself, with no long-lived session to compact or reset: for each `config/lanewatch.json` entry with a `tick` block it queues events (a hold comes due, a PR merges, production's version changes, this hook sends a notification, `heartbeat_minutes` pass with nothing else, or `--event <name> <kind> <text>` from anywhere) and runs one fresh `claude -p` per batch: the block's `model` on the team or enterprise profile by the same limits, `--permission-mode bypassPermissions`, hooks off, only the `mcp` servers it names, under a lock, `min_gap_seconds` apart and at most `max_per_hour`, prompted by `config/lanewatch_tick.md` with the block's `brief`, the instance's `state.md` and the events. A block may name its own `prompt` template in place of that file, literal `servers` beside the named `mcp` ones, and an `allow` list of tools, which swaps bypass for `--permission-mode dontAsk` with only those tools and adds `--setting-sources local`, so the user's settings, whose allow rules would widen the list, and the user `CLAUDE.md` are not loaded. Its `vars` (an object) fill `{{key}}` in the prompt, strings as they are and other values as JSON; the built-in keys (`name`, `brief`, `now`, `tick`, `state_path`, `state`, `events`) win over a var of the same name. Its `watch` (a command as a list of arguments, no shell, 20 s) runs on every pass with no model: the first line it prints becomes one `watch` event, nothing printed means no event, a line printed while a `watch` event is still queued is dropped, and a failure or timeout only goes to `tick.log`. An entry with no `tmux_session` watches only its holds and its heartbeat, and the lane tracker skips an entry with no `note`. A failed tick keeps its events and backs off. `--hold <name> <when> <note>` (local `YYYY-MM-DD HH:MM` or `+30m`, `+2h`, `+1d`), `--holds <name>` and `--drop-hold <name> <id>` manage the timed checks a tick schedules in place of session crons; `--run <name>` forces a tick of that instance alone, `--once [name]` makes one pass over every instance or the one named, `scripts/lanewatch.sh watch <instance> [seconds]` runs `--once <instance>` on a launchd timer (`com.beardedgiant.lanewatch-tick-<instance>`, every 900 s unless told) with none of the three loops installed, `unwatch <instance>` removes it, and `--status <name>` shows the queue, holds and last ticks. `--knows <pane|session|worktree|agent> <term>...` searches that session's transcript (found through tmux's `@claude_session_id`) for the terms and prints dated mentions (exit 0 found, 1 none, 2 no transcript); a tick runs it before every SendMessage so a lane is never told what it already saw. State under `~/.local/state/claude-lanewatch/tick/<name>/`. `python3 hooks/context_reset.py --loop 15` is the fallback for a low pane that sits idle with no stop (idle for `idle_seconds`, no background task: types `/wrap`, then the same reset). State and `events.log` in `~/.local/state/claude-context-reset/` |
| PostToolUse | `live_index.py` | Indexes `.giantmem/` + harness memory `*.md` writes into giantmem live.db |
| PostToolUse | `code_comment_nudge.py` | Flags comment shapes CLAUDE.md forbids in non-test `.py` — 2+ line comment blocks, docstrings, banners, ticket refs |
| PreToolUse | `artifact_gate.py` | Blocks an `Artifact` publish, an `art publish`/`art import`/`import.ts` run, or a hub MCP publish whose page lacks a visible `Rev N · YYYY-MM-DD HH:MM` stamp, carries a changelog-shaped heading, or carries audience steering (exec titles, decision-owner columns, meeting prep). Hub note pages (`artifact-kind` meta) skip the content checks but must show their not-for-sharing line. An `art publish --slug` page must show that slug under the stamp (`claude-artifact` skill) |
| PreToolUse | `notion_gate.py` | Blocks a Notion page created with no parent, a `Docs` row with no Project or Kind, a hand-made `Daily` row, and any Notion write whose text matches a credential pattern. Ids in `config/notion-docs.json` |
| SessionStart | `vault_sync.py` | Detached: stamps `updated` on vault notes, keeps the Notion `Projects` and `Worktrees` rows current, copies feature and branch handoffs to Notion `Handoffs`, writes session and link lines into the day's Notion `Daily` page. Also started by `handoff_stamp.py` and `note.py new` |
| launchd, every 5 min | `session_cards.py` | Pushes one card per session on the last seven day pages to the hosted app (`giantmem-web`), built by `giantmem session card`: summary, links and resume command, never a prompt; credentials are held back. Off without `cards` in `config/notion-docs.json` |
| PreToolUse | `agent_model_default.py` | Gives `Explore` agents `model: haiku` and `general-purpose` agents `model: sonnet` when the call passes no model, since both otherwise inherit the session model and built-in Explore ignores `CLAUDE_CODE_SUBAGENT_MODEL` |
| PreToolUse, UserPromptSubmit | `gemini_delegate.py` | Sends `gemini-neon` (sync) and `gemini-carbon` (background, with `scripts/gemini_poll.py`) Agent calls, or any agent prompt tagged `[gemini:neon]` / `[gemini:carbon]`, to Gemini 4 and returns the answer as the deny reason; only inside `allowed_repo_globs` of `config/gemini-bridge.json`. On UserPromptSubmit it handles the per-session `/gemini` switch: `neon` or `carbon` hands the session's task work to that model, `off` sends routed calls back to Claude, `on` restores the default, and the model gets a reminder each prompt while a mode is set (code changes through the `tidelock` skill), or a one-line blocked notice when the bridge is disabled or the repo is outside `allowed_repo_globs` |
| PostToolUse | `greptile_rereview.py` | After a session `git push` to an MR branch in a Greptile repo, posts `@greptile review` on the GitLab MR, and `@greptileai review` on the GitHub PR (skio-org / RechargePayments origin, or a `github` twin remote), since Greptile reviews only on open |
| PreToolUse | `guard_protected_paths.py` | Blocks writes to protected directories |
| PreToolUse | `voice_gate.py` | Blocks MR/PR comments, thread replies, Jira comments, and Slack messages posted as the user that break `config/voice.md` (capitalized starts, first person, dashes, code outside backticks, length) |
| SessionStart, UserPromptSubmit, PreToolUse (AskUserQuestion/ExitPlanMode), PostToolUse, PermissionRequest, Notification, Stop, SessionEnd, SubagentStart, SubagentStop | `claude_tmux_state.sh` | Sets the pane options `@claude_state` (`busy`/`ask`/`ready`, unset on exit), `@claude_state_at`, and `@claude_agents` (running subagent count) so tmux-sessionx and status bar formats can show what each Claude pane is doing; `err`/`errclear` (called by the statusline) set `@claude_err`; drops `@claude_attention` (set by `request_attention.py`) and `@claude_wrapped` (set by `context_reset.py`) on a typed prompt, not on a `/babysit` tick or a background task notice; `ask`, `ready`, and `err` post a tmux `display-message` toast when the pane is off screen. The statusline also writes `@claude_ctx` and `@claude_model` to the pane, and `usage-fetch.py` writes `usage.tmux` next to its cache for a status bar chip |

Unlike everything else here, `settings.json` is **not** a stow symlink. Claude Code rewrites that file at runtime (theme, model, plugin toggles, survey state), so a symlink either gets clobbered by the app's atomic save or pollutes the git tree with machine-local state. Instead `sync_settings.py` runs each session start and merges: the repo wins for structural config (hooks, env, statusLine, mcpServers, marketplaces, permission mode); `enabledPlugins`, `permissions.allow` and `permissions.deny` are unioned so runtime additions survive (for `enabledPlugins` the live value wins when both files have the plugin, so flipping an existing toggle in the repo also needs `claude plugin enable|disable <plugin>`); `permissions.ask` is repo-owned instead, since union is write-once and one "don't ask again" click would pin a rule no repo edit could ever remove; and `model`, `effortLevel`, `theme`, `feedbackSurveyState` stay whatever the live file says. Edit structural config in the repo and it goes live next session — no restow, no manual copy. It only writes the home file, never the repo copy, so `git status` stays clean.

`.stow-local-ignore` is what keeps `settings.json` out of the stow, along with repo-only files like `install.sh`, `package.json`, `node_modules/` and `kai-local/`, plus editor and cache junk. It replaces stow's built-in ignore list, so the defaults (`.git`, `README*`, `LICENSE*`) are repeated at the top. Add a line there before you drop anything into the repo root that shouldn't land in `~/.claude`.

## Antigravity Projection

This repository also drives Google Antigravity (`~/.gemini/config/` and `~/.gemini/antigravity-cli/`) from the same source files without maintaining a second config tree. Run `python3 scripts/sync-antigravity.py` directly (or let `./install.sh` and Antigravity's `SessionStart` hook run it) to generate the gitignored `antigravity/` stow package and GNU-stow it into `~/.gemini/config/`. Only runtime-mutated files (`mcp_config.json` and `antigravity-cli/settings.json`, matching `~/.claude/settings.json`) are merged in place.

| Source in this repo | Projected target in `~/.gemini/` | How it maps |
|---|---|---|
| `CLAUDE.md` + `config/repos.csv` | `config/rules/*.md` | Splits `CLAUDE.md` under Antigravity's 24 KB per-file rule cap, inlines `repos.csv`, adds a `tidelock` worker scope guard, and adds Antigravity tool-equivalence plus subagent/context-hygiene rules |
| `skills/*/SKILL.md` + `settings.json` `skillOverrides` | `config/skills.json` | Points directly at `skills/` with zero file copy and mirrors `"off"` exclusions |
| `commands/*.md` | `config/skills-from-commands/<name>/SKILL.md` | Projects portable slash commands into skills so they register as `/<name>` |
| `agents/*.md` | `config/agents/<name>.md` | Maps Claude model aliases (`opus` to `pro`, `sonnet` to `inherit`) and skips Gemini-bridge proxies |
| `hooks/*.py` + `hooks/agy_adapter.py` + `hooks/claude_context.py` | `config/hooks.json` | Translates Antigravity camelCase hook payloads and tool names into the existing Python hooks, injects Claude project auto-memory (`MEMORY.md`, including bare worktree `--git-common-dir` slugs), repo/parent/personal `CLAUDE.md`, and `.claude/rules/` (eagerly at `SessionStart` and lazily on `read_file`/`write_file`/`edit_file`), queues nudges into `PreInvocation`, tags tmux panes with `@claude_provider` and `@claude_model`, and no-ops inside `tidelock` worktrees |
| `hooks/statusline.js` + `settings.json` | `antigravity-cli/settings.json` | Configures `statusLine.command` to share `hooks/statusline.js` (rendering Antigravity quota/subagents and writing `@claude_provider`, `@claude_model`, `@claude_ctx`, `@claude_agents`, `@claude_err`, and `@claude_state` to tmux) while preserving local `statusLine` overrides |
| `settings.json` + `~/.claude.json` | `config/mcp_config.json` + `antigravity-cli/settings.json` | Merges stdio and Streamable HTTP MCP servers and portable CLI preferences while preserving machine-local settings |
| `kai-local/plugins/kai` + Claude user plugins | `config/plugins/` | Imported via `agy plugin import` when passing `--include-plugins` or running `scripts/sync-kai-local.sh` |

## Codex Projection

Run `python3 scripts/sync-codex.py` with Python 3.11+ and Node.js 18+ or use `./install.sh`. Start a new Codex CLI session and review the commands in [`/hooks`](https://learn.chatgpt.com/docs/hooks). Codex skips untrusted hooks. Use `/mcp` to check connections and sign in where necessary.

Edit the Claude sources here. The trusted Codex SessionStart hook refreshes the projection, using committed `CLAUDE.md`, `config/repos.csv` and `settings.json` plus live skills, commands, agents and enabled user plugins. `scripts/sync-kai-local.sh` also refreshes Codex. Run the sync manually before launching Codex for immediate changes to startup settings. `--dry-run` previews paths and `--check` exits 1 on drift. Add `--from-head` to match the startup hook.

| Claude source | Codex behavior |
|---|---|
| Personal guidance and repo map | Linked from the ignored `codex/` package to `~/.codex/AGENTS.md`. Existing local files take precedence. Project Claude rules and memory arrive via hooks. |
| Skills, commands and enabled plugin workflows | [Codex skills](https://learn.chatgpt.com/docs/build-skills) in `~/.agents/skills/`. Use `$new-feature`, `$ship-it`, `$babysit`, `$wrap` or `/skills`. Plugin names flatten to the skill name, e.g. `$open-mr`. Native names and existing skills win, then personal skills, commands and plugins. Disabled skills stay out and explicit-only workflows keep that policy. |
| Agents | `~/.codex/agents/*.toml` inherits the Codex model and permissions. Gemini proxies, Claude-only handoff, JS swarm, artifact and account-switching workflows are omitted. Scheduled loops require a scheduler. |
| Settings and MCP | `~/.codex/config.toml` defaults to `model_context_window = 872000` and `model_auto_compact_token_limit = 784800`. Sync also adds the footer, bell, tips, instruction budget and stdio/HTTP servers. Existing values, model choice, sandbox, approvals and trust stay local. No Claude credentials are read from the keychain. Keep machine-specific MCP settings and backups private. |
| Hooks | `~/.codex/hooks.json` runs `hooks/codex_adapter.py` for context, guards, tasks, stop checks and pane state. See [hook coverage](hooks/README.md#codex_adapterpy). |
| Status line | The `claude-code-statusline` MCP server uses the shared `hooks/statusline.js` layout. Pick **Claude Code Config** in `/statusline` if you already have a footer. In tmux, white identifies Codex, blue Antigravity and orange Claude. Red means attention. |

The first row shows the model, reasoning effort, working directory, Git branch and remaining context. Codex shows quota gauges and reset times when it supplies rate limits. Otherwise the footer shows context tokens used against the window size. The second row includes cumulative input and output tokens, credits and cost when reported.

Re-auth warnings stay on the first row so they survive a one-row footer. A red `✗` means the check failed. A dim `~` means the check could not reach the service. The provider forwards CLI configuration paths and Vault connection settings for gcloud, ADC, GitLab, GitHub and Vault checks. The footer runs independently of hook approval and skips Claude account switching.

Only generated links and files are pruned. Runtime files get a private `.sync.bak` before a merge. Editing a generated TOML value makes it a local override. Remove its line to resume syncing that setting. With a custom `CODEX_HOME`, skills default to its `skills/` directory. Use `--skills-dir` to select a different destination.

## OpenCode Projection

Run `python3 scripts/sync-opencode.py` with Python 3.11+ and GNU stow, or use `./install.sh`. It writes the gitignored `opencode/` package and stows it into `~/.config/opencode/` (or `$OPENCODE_CONFIG_DIR`), file by file, so anything else living in that directory stays put. `--dry-run` previews paths and `--check` exits 1 on drift. Add `--from-head` to read `CLAUDE.md`, `config/repos.csv` and `settings.json` from the last commit, which is what the plugin does each time it loads.

OpenCode reads both `opencode.json` and `opencode.jsonc` from its config directory and merges them. The projection owns `opencode.jsonc`, so keep your own settings (model, theme, keybinds, instructions) in `opencode.json` and `cli.json`. Mine live in a separate dotfiles stow package that targets the same directory.

| Claude source | OpenCode behavior |
|---|---|
| Personal guidance and repo map | `AGENTS.md`, with a short section up top that maps Claude tool names to OpenCode ones. Project `CLAUDE.md` files load natively wherever a directory has no `AGENTS.md`; the rest (a `CLAUDE.md` beside an `AGENTS.md`, `.claude/rules/`, project memory) arrives through the hooks. |
| Skills, commands and enabled plugin workflows | `skills/` and `commands/`. Every workflow keeps its slash name (`/wrap`, `/ship-it`, `/babysit`), and a command the model may run on its own is also projected as a skill. Plugin names flatten to the skill name, so `kai:open-mr` is `open-mr`. Explicit-only workflows stay hidden from the model, and names already taken by a built-in command or by a file you put there yourself are left alone. |
| Disabled and Claude-only skills | `permissions` deny rules in `opencode.jsonc`. OpenCode also reads `~/.claude/skills` and `~/.agents/skills` on its own, so anything the projection leaves out is denied by name. |
| Agents | `agents/*.md` as subagents. `opus`, `sonnet` and `haiku` map to the matching Anthropic model; anything else inherits the session model. Gemini bridge proxies are omitted. |
| MCP servers | `mcp.servers` in `opencode.jsonc`, from `~/.claude.json`, `settings.json` and enabled plugins. Run `opencode mcp list`, then `opencode mcp auth <name>` for each HTTP server that wants a sign-in. |
| Hooks | `plugins/claude-hooks.js` hands each event to `hooks/opencode_adapter.py`. See [hook coverage](hooks/README.md#opencode_adapterpy). |

Only generated links and files are pruned. OpenCode has no scheduler, so `/loop` workflows run once per ask. The server runs hooks, not the terminal you type in, so tmux pane state is not tracked for OpenCode sessions.

## Key Commands

### Search and History

| Command | Purpose |
|---------|---------|
| `scripts/session-search` (`css` alias) | Search/list Claude JSONL sessions across projects |

### Analysis (read-only)

| Command | Purpose |
|---------|---------|
| `/swarm <task>` | Aspect-parallel analysis via `workflows/swarm-analyze.js`, per-agent artifacts on disk (`--no-artifacts` to skip) |
| Workflow `lens-review` | Pre-ship branch review via `workflows/lens-review.js`: one finder per lens over `git diff <base>...HEAD`, each finding attacked by skeptics, survivors returned. Args: `worktree` (required), `base`, `spec`, `plan`, `context`, `knownGaps`, `lenses` or `extraLenses`, `skeptics`, `commands`, `scratch` |

### Execution (read-write)

| Command | Purpose |
|---------|---------|
| `/swarm-exec <plan>` | Parallel execution via `workflows/swarm-exec.js`: plan -> implementers -> validator + tests (never commits) |
| `/orchestrate [--supervised] <scope>` | Long-horizon work in one self-managing session, any repo. Autonomous by default: turns auto mode on, asks every clarification up front, then hands each piece to a subagent with its own context and worktree, verifies, ships and babysits itself, and has `context_reset.py` roll its pane over to a fresh session from its handoff when context runs low. `--supervised` keeps mid-run questions |

### Features

| Command | Purpose |
|---------|---------|
| `/new-feature <name>` | Scaffold a feature folder |
| `/plan-feature` | Ground on the code areas a feature touches, draft implementation plan |
| `/list-features` | Show feature registry |
| `/complete-feature` | Mark feature complete, update tracking |
| `/abandon-feature` | Drop a framed-but-dead feature: mark abandoned, no spec merge, archive |

### Workspace

| Command | Purpose |
|---------|---------|
| `/ws-init` | Initialize `.giantmem/` workspace |
| `/wrap [--feature]` | Pre-exit check before you end a session or close a feature: git and MR state, tasks file sync, docs, running processes, and a handoff for the next session. Ends with `safe to exit: yes/no` |
| `/mr-trace [ref]` | Find the Claude session and worktree behind an MR/PR (`repo!N`, a URL, or a bare `!N` that lists every repo with that number), or list the open MRs/PRs your sessions opened or touched, with live status. Wraps `giantmem mr whose` and `giantmem mr list` |
| `/eod-status [--days N] [--dry-run]` | Draft the end-of-day status DM to your manager. Reads Slack (the manager DM, the manager's asks, your own messages), your GitLab MRs and reviews, your GitHub PRs, release-central releases that carry your MRs, and the Claude activity in the vault daily notes, then sends the draft to your self-DM for a hand copy. Work in personal tooling repos (`INTERNAL_REPOS` in `skills/eod-status/scripts/eod.py`) never makes the draft. `--days 3` or `--days 7` rolls the window up by topic. Per-person IDs live in `~/.config/eod-status/config.json`; `eod: <rule>` self-DMs teach it standing rules. Optional weekday launchd schedule in `skills/eod-status/scripts/eod-status.plist` |
| `/artifact-comments <note.md\|url>` | Work the reader comment threads on a published artifact: fix what they caught in the vault note and body, answer each thread in a closing "Questions readers asked" section (one or two bullets each), republish the next rev, resolve the threads sent to Claude, list the rest for the user |
| `/jira-status [ref]` | Read-only check of the Jira ticket behind the current branch, another branch, or an MR: key, status, and whether it matches what the MR implies. Wraps `glmon-jirad --lookup` |
| `/sec-ticket <key or url>... [--repo alias] [--fix] [--status s] [--queue] [--sweep]` | Research a security or bug ticket against the code: confirm it, find the root cause, propose the fix, each scored 1-5, as a vault note `areas/<repo>/<KEY>-<slug>.md` with rev, modified, and status (`new` `ready` `blocked` `in_progress` `in_review` `done` `wont_fix`). One item per ticket on doit list `security-tickets` holds the session log. `--fix` implements a note on a `<KEY>-<slug>` branch per repo with the key in every commit subject; `--fix --status ready` works every approved note. `--sweep` closes tickets whose MRs merged |
| `/golden-run <questions.csv\|batch_id> [--against <batch_id>] [--base-url <url>] [--no-run]` | Replay a CSV of golden churn questions against an investigator-v2 deployment (`make golden-run`), pull every run's `full.json` (`make golden-pull`), grade each run with a per-row opus subagent (answered, correct, evidence, failure class), diff against an earlier batch (`make golden-diff`), and write the report into the active feature |

### Slack intake

Two `config/lanewatch.json` instances read the Slack conversations listed under `vars.conversations`, as the signed-in user and read only. `slack-intake-gate` (Haiku) looks for messages the reader has not read and wakes it. `slack-intake` (Fable) classes each one, tests claims on Haku's data, files asks and bugs as Haku requests, and posts the rest to one private channel, `vars.home`. Both run on an allow list, and their one Bash rule is `scripts/slack_intake.py`, which owns every other outside call. To read another conversation, add an `{id, name}` object: it is read from that moment on. The instance ships with `vars.dry` true: the script then posts, syncs and labels nothing, and the prompt tells the tick to file nothing and only write down what it would have done. Set it to false to go live.

| Path | Purpose |
|---------|---------|
| `config/slack_intake/gate.md`, `config/slack_intake/tick.md` | The two prompts. `{{key}}` is filled from the instance's `vars` |
| `scripts/slack_intake.py [--instance <name>] <subcommand>` | The ledger (`conversations`, `seen`, `add`, `settle`, `cursor`, `open`), the private channel (`tell`, `replies`, `handled`), the checks and reads (`check-text`, `explorer-prs`, `list-pull`, `list-push`, `capture`), and the acts on a request or its pull request (`release`, `decline`, `hold`). `watch` runs on every pass with no model, `wake` queues a tick, and `--help` lists all. With `vars.dry` true nothing is posted, synced or labelled |
| `scripts/cdp.mjs <url> <out prefix>` | Text, links and a picture of a page in the debug Chrome on port 9222. `capture` calls it for one site only |

`add`, `tell` and `check-text` take their text on stdin, or with `--file` from `in.txt` in the instance's state folder, which they then delete. The bot token for `vars.home` is in the Keychain (service `slack-intake`, account `bot`).

## Archive Search

Unified FTS5 search across workspace archives and session transcripts. See [giant-tooling/docs/search-usage.md](https://github.com/bearded-giant/giant-tooling/blob/main/docs/search-usage.md) for full usage.

```bash
giantmem find "jwt refresh"               # live docs + archives + sessions
giantmem find "jwt refresh" -s session    # sessions only
giantmem find "auth flow" -p my-repo      # one project
giantmem stats                            # index breakdown
```

Also available as MCP tool `search_archive` for agent use.

## License

MIT
