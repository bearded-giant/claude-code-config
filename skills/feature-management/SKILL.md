---
name: feature-management
description: Feature folder lifecycle, scoping, and feature-scoped output routing for .giantmem/features/. Auto-fires when user says "create a plan", "draft a plan", "plan this out", "new feature", or invokes /new-feature, /plan-feature, /start-feature, /pause-feature, /complete-feature, /abandon-feature, /reopen-feature, /list-features, /feature-facts, /feature-report. Also fires before writing to .giantmem/features/** or when checking which feature is active, when user says "feature todos" / "add to the feature todo list" / "sync feature todos", or when multi-step work hits code that must wait on the user (operator detail or a dangerous change) and needs a task line.
---

Feature system for `.giantmem/features/`. Persistent capabilities that span sessions.

## Folder structure

```
features/
├── features.json          # cache, every command reads/writes
├── _index.md              # human-readable registry
├── {feature-name}/
│   ├── proposal.md        # intent + scope + approach (renamed from spec.md)
│   ├── design.md          # optional — technical approach + architecture decisions
│   ├── specs/{domain}/    # delta-specs — ADDED/MODIFIED/REMOVED Requirements
│   │   └── spec.md        # behavior contract relative to source-of-truth
│   ├── tasks.md           # checkbox list, status auto-derives from %
│   ├── facts.md           # beta flags, config, test commands
│   ├── decisions.md       # decision log: answers asked + calls made without asking
│   ├── meta.json          # machine-readable (swarm)
│   ├── plan.md            # /plan-feature output
│   ├── plans/current.md   # transient session scratchpad (deleted on complete)
│   ├── research/          # scoped research
│   ├── reviews/           # scoped reviews
│   └── filebox/           # scoped data
```

## Three-spec split (post-OpenSpec-hybrid)

| Artifact | Role | When written |
|---|---|---|
| `features/{name}/proposal.md` | Intent — why this exists, scope, approach. NOT behavior. | `/new-feature` scaffolds. User refines. |
| `features/{name}/specs/{domain}/spec.md` | Delta-spec — `## ADDED` / `## MODIFIED` / `## REMOVED Requirements`. Behavior contract. Each Requirement has Given/When/Then scenarios (RFC 2119). | User/Claude writes when designing behavior. Empty allowed. |
| `.giantmem/specs/{domain}/spec.md` | Source-of-truth. Accumulated behavior across all completed features. | `/complete-feature` merges delta-specs in. Never hand-edited mid-feature. |

Legacy `features/{name}/spec.md` symlinks → `proposal.md` for 30-day muscle-memory back-compat (set by `migrate_spec_to_proposal.py`).

## Lifecycle (per-artifact)

Every artifact written under `features/{name}/` carries a `lifecycle:` field in addition to `status:`. Defaults stamped by `/new-feature` templates:

| Lifecycle | Used for | Behavior |
|---|---|---|
| `durable` | All `/new-feature` scaffolds (proposal, delta-spec, tasks, design, facts). Source-specs after `/complete-feature` merge. | Never auto-pruned. |
| `candidate` | AI-captured research, mid-session notes. | Listed by `/review-memory`. User promotes → durable or demotes → deprecated. |
| `deprecated` | Previously useful, now rejected. | Kept on disk. Excluded from stale reports. |

`/complete-feature` flips merged delta-specs to `lifecycle: durable` if not already (they should be — they came from a durable template).

## Cache discipline — CRITICAL

Every feature command (new/start/pause/complete/abandon/reopen) MUST update both:
- `.giantmem/features/features.json`
- `.giantmem/features/_index.md`

When adding beta flags or key config, add to Quick Reference section.

## When to create a feature folder

- Distinct capability, not a bug fix
- Spans multiple sessions
- Has identifiable artifacts (beta flag, endpoints)

## Commands

| Command | Purpose |
|---|---|
| `/list-features` | display registry |
| `/new-feature <name>` | scaffold folder (auto-detects pending vs in_progress) |
| `/plan-feature [name]` | ground on the code areas a feature touches, draft plan |
| `/feature-facts <name>` | quick lookup |
| `/feature-report [feature]` | validation report (parses delta-spec Requirements) |
| `/feature-validate <name> [--fix]` | lint structure; `--fix` auto-repairs |
| `/feature-next [name]` | informational status: DAG next artifact + tasks file + open MRs, next split user vs claude |
| `/wrap [--feature]` | pre-exit gate (session end or feature close): git/MR, tasks, docs, processes, handoff; runs before complete/abandon |
| `/start-feature <name>` | promote pending → in_progress |
| `/pause-feature` | mark current paused |
| `/complete-feature` | mark complete, merge delta-specs to source-of-truth |
| `/abandon-feature <name>` | framed but not building it: mark abandoned, NO spec merge, then archive (docs stay in live.db) |
| `/reopen-feature <name>` | complete → in_progress |

`complete` works from any status except `archived` — a `pending` feature can be closed out without walking it through `/start-feature`. Use `/abandon-feature` instead of `/complete-feature` when the work never happened: complete merges delta-specs into the source-spec (claiming behavior that does not exist), abandon does not.

Adjacent CLI surface (not Claude commands — terminal):

| Command | Purpose |
|---|---|
| `giantmem artifact list` | typed artifact query in current repo |
| `giantmem artifact list -f {feature}` | per-feature view |
| `giantmem artifact list --type delta-spec --status ready` | filter |
| `giantmem artifact reindex` (MCP `reindex_artifacts`) | rebuild `.giantmem/artifacts.json` |
| `giantmem artifact show {id}` | print frontmatter + body |
| `giantmem artifact orphans` (MCP `orphan_artifacts`) | files lacking frontmatter |
| MCP `feature` (CLI `giantmem feature <verb>`) | every lifecycle verb: new, start, pause, reopen, complete, abandon, next, facts, list, archive, move |

## "Create a plan" disambiguation — CRITICAL

When user says "create a plan", "plan this out", "draft a plan", or similar, MUST emit AskUserQuestion BEFORE any file write:

```
Question: feature (persistent, spans sessions) or session work (transient)?
Options:
  1. feature → /new-feature → features/{name}/proposal.md (+ delta-specs in specs/)
  2. session work → plans/current.md
```

Ask first. Write second. User often forgets which context they're in.

## Feature-scoped output routing

When a feature has status `in_progress` in `features.json`, it is the **active feature**. All session output that would normally go to top-level `.giantmem/` subdirectories MUST instead go inside the active feature's directory:

| Without active feature | With active feature `{name}` |
|---|---|
| `.giantmem/plans/current.md` | `.giantmem/features/{name}/plans/current.md` |
| `.giantmem/research/{topic}.md` | `.giantmem/features/{name}/research/{topic}.md` |
| `.giantmem/reviews/{subject}.md` | `.giantmem/features/{name}/reviews/{subject}.md` |
| `.giantmem/filebox/*` | `.giantmem/features/{name}/filebox/*` |

## Living feature notes (`{name}-notes.md`) — append during work

`/new-feature` seeds `features/{name}/{name}-notes.md` with minimal frontmatter and a single hint comment. Treat it as a **living cheat sheet**. Append silently as work happens — no permission ask, no chat announcement.

### Silent-background contract (CRITICAL — overrides default no-write bias)

When the active feature has status `in_progress` and an append trigger fires below, the model MUST:

1. **Append without asking.** Skip "should I save this?" — the trigger list IS the permission. Notes file exists (seeded), so it's an `Edit`, not a new-file `Write` — the global no-write-without-permission rule does not apply.
2. **Append silently.** Do NOT mention the append in chat. No "saved to notes", no "added to cheat sheet". Pure background. User reads the file when they want.
3. **Append in the same tool batch as the action being captured.** Don't defer to end-of-turn — model forgets. The Bash that runs a `kubectl` command and the Edit that appends it ship in one batch.
4. **Tiebreaker: append.** When unsure if a command is "reusable enough," append. Cost of noise in notes < cost of forgetting the command. Only skip if confidently single-use boilerplate.

### When to append (moderate — reusable signal)

- Bash / shell one-liner authored together OR pasted by the user (will likely re-run)
- `redis-cli`, `kubectl`, `gcloud`, `gh`, `glab`, `psql`, `mysql`, `curl`, `bq`, `vault`, `aws` commands that returned useful state or are worth re-running
- DB query that surfaced a non-obvious row / state worth re-querying
- env var, config knob, beta flag, or feature flag discovered mid-session (also mirror flag/endpoints into `facts.md`)
- Specific identifier worth keeping (e.g. `shop_id 47281 reproduces the bug`, `job_id abc123 = stuck task`, customer email, MR URL, Jira ticket)
- Script / function written for the feature, even tiny
- Path to a useful log file, dashboard URL, monitoring query, repro endpoint
- User explicitly says "save this" / "good for later" / "note that" / "we'll need this again" — append immediately, override every skip rule

### When NOT to append

- Single-use debug command obviously throwaway (e.g. one-shot `ls`, `cat <file>` to peek)
- Generic Linux commands every dev already knows (`git status`, `ls -la`)
- Content that belongs in another feature artifact — put it there instead:
  - intent / scope / approach → `proposal.md`
  - beta flag / endpoints / test commands / key files → `facts.md`
  - checkbox work items → `tasks.md`
  - behavior contracts (Requirements / Scenarios) → `specs/{domain}/spec.md`
- Spec quote, RFC 2119 wording — those are normative, live in delta-specs
- Anything inside `/complete-feature` execution — see Lifecycle below

### Sensitive data — REDACT before append

NEVER append raw:
- `Authorization: Bearer ...` tokens, API keys, vault tokens, OAuth secrets
- DB connection strings with embedded passwords
- Customer PII (email, phone, address) unless the user explicitly said save it
- `.env` file contents, GPG keys, SSH private keys

Redact with `<REDACTED:token>`, `<REDACTED:password>`, `<REDACTED:pii>` placeholders. Keep the surrounding command shape so it's still re-runnable after the user re-injects the secret.

### Format — VERY loose, no prescribed structure

- Append-only. Never reorder past entries. Never reformat past entries. Never delete past entries unless user explicitly asks.
- Group loosely by topic if helpful, otherwise chronological is fine.
- Code blocks for commands — preserve EXACTLY, no caveman compression inside fenced blocks.
- Prose around the block: caveman style, one short line, *why* not *what*.
- No section banners (`# === foo ===`), no decorative headers.
- Do NOT touch the seed frontmatter — append below it.

### Read on session resume — `non-empty` semantics

Read `{name}-notes.md` on resume when file has **content past the seed line** — i.e. >1 line of body beyond the frontmatter + seed `<!-- ... -->` comment. A file containing only frontmatter + seed comment counts as empty for resume purposes; skip it, do not surface the seed comment in chat.

When body content exists and resumed work touches a captured command/snippet, surface the relevant entry once ("last session we used: `<cmd>`") so it gets reused. Don't dump the whole file.

### When no feature is `in_progress`

Skip notes capture entirely. Do NOT buffer to a scratch file, do NOT prompt user to create a feature. Useful commands from session work go in `.giantmem/plans/current.md` if relevant to the current task, otherwise let them go. Notes file is feature-scoped by design.

### Lifecycle

- **During in_progress:** append per rules above.
- **During `/pause-feature`:** stop appending. Resume on `/start-feature` or `/reopen-feature`.
- **During `/complete-feature` execution itself:** do NOT append further. File freezes as durable reference at the moment `/complete-feature` starts.
- **After complete:** file stays in `features/{name}/`. Not merged into source-specs. Not pruned by `giantmem artifact stale`. Treated as `lifecycle: durable` per its frontmatter.

## Decision log (`decisions.md`)

`/new-feature` scaffolds `features/{name}/decisions.md`: `type: notes` frontmatter, then `| # | decision | options | choice | by | why |`. Missing (feature predates the scaffold) → create it with that shape on the first row.

- Asks log themselves: `hooks/decision_log.py` (PostToolUse) appends every AskUserQuestion, its options with descriptions, the answer, and the user's notes (`by` = `user, asked <date> (session <id>)`), here or, with no active feature, in `.giantmem/context/decisions.md`. Never write a row for an ask.
- Any session in an `in_progress` feature writes a row, silently and when the call is made, for each call made without asking that picks between real options, one a reversal would change code, behavior, or scope (`by` = `Claude`). Not for trivia (names, formatting, test layout).
- `/auto` runs log every call (`commands/auto.md` `## Decision log`).
- `why` cites evidence (`file:line`, review thread, MR) when the call rests on it. Append-only; a reversed call is a new row naming the row it revises.
- Paused, complete, or no active feature: no `Claude` rows, except an `/auto` run with no feature (`.giantmem/context/decisions.md`).

## Tasks contract (`tasks.md` is the work list)

One markdown file holds a session's work list. No doit repo list, no doit MCP. doit is the user's `daily` list only, written through `scripts/owe.py`.

### File

- Feature `in_progress` on this branch (else the only `in_progress` one) with a `tasks.md` → `.giantmem/features/{name}/tasks.md`.
- Otherwise → `<worktree>/.giantmem/tasks.md`, the worktree tasks file. Missing → `python3 ~/.claude/hooks/tasks_prime.py --init --cwd "$(pwd)"` writes the scaffold; never hand-write its frontmatter.
- `hooks/tasks_prime.py` owns the resolution. The SessionStart `tasks` block prints `file:`, the open count, and the open lines; use that path verbatim. Re-derive only when cwd, branch, or feature changed: `python3 ~/.claude/hooks/tasks_prime.py --meta --cwd "$(pwd)"`.
- Work for another feature (a `pending` one just made by `/new-feature`, a sibling) goes in that feature's `tasks.md`.
- Work unrelated to the resolved feature (common in a plain clone, where the feature sits on the default branch) goes in the worktree file; the Stop gate accepts a touch of either file.

### Line

`- [ ] N.M verb + object (tag) (tag)`

- `N.M` is a fixed handle: section number, then the next free number in it. Never renumber, never reuse.
- Text is a label, 60 chars or fewer. Paths, commands, sub-steps, options, and rationale go in sub-bullets indented under the line. Commands and paths exact; secrets redacted (`<REDACTED:token>`).
- Tags sit at the end of the line, each in its own parentheses:

| Tag | Means |
|---|---|
| `(dep 2.1)` | waits until that handle is closed; several: `(dep 2.1, 2.2)` |
| `(mr <repo>#N)` / `(mr <repo>!N)` | the PR or MR that carries the line |
| `(sha abc1234)` | the commit that landed it, when no MR |
| `(me: daily <id>)` | waits on an action only the user can do; `<id>` is what `owe.py add` printed |
| `(decide: <doc path>)` | waits on a decision the user deferred; that doc's `## Open Questions for User` holds it |
| `(review: cross-model)` | the plan flagged the piece (`Review: cross-model`): its MR/PR opens as Draft and waits for the check in `### Flagged pieces` |

- Order is file order: the first open line is next. `/burn` takes it. To change priority, move the line; its handle stays.

### When a line is written

- Before starting any piece that will not land in the same turn.
- For every SEQUENCE verdict and every piece left open at report time (CLAUDE.md `### Proactive execution`).
- For each piece of a plan or scope a session takes on (`/auto`, a handoff's `Start here`).
- Code follow-ups the session can do now get done, not listed. Model-only next steps inside one turn are not lines.
- Also on explicit phrasing: "feature todos", "add to the task list", "add a task".

### Closing a line

- Landed: close it in the turn its commit lands and add `(sha …)` or `(mr …)`. Never leave a landed line open.
- Dropped (won't-fix, MR closed unmerged, superseded, target gone): close it, strike the text, append the reason: `- [x] 2.4 ~~wire retries~~ WONTFIX superseded by 2.6`.
- Never delete a line: the archived file is the record giantmem searches.
- `hooks/tasks_md_gate.py` (Stop) blocks once when a turn commits and this file was not touched.

### Flagged pieces

A plan step with `Review: cross-model` (`/plan-feature`: a framework integration point, auth, money, a migration, the release pipeline) puts `(review: cross-model)` on its task line. Its MR/PR opens as Draft (`ship-it` step 4), so no auto-merge lands it before the check. The check is `grill` MR mode on the MR/PR URL, whose `### Plan check` holds the fixed list, run by a model of another family than the one that built the piece: a Claude session or subagent (`model: "opus"`) for a piece a Gemini model built, since the check reads framework source and runs tests. Rating SHIP IT → the session that ran the check marks the MR/PR ready and starts its babysit loop. Any other rating → the findings go back to the building session, or are fixed where they were found, and the check runs again on the new head. An unflagged piece gets no such check: pipeline Greptile and babysit own it.

### Deferred decisions

A question gets asked first (AskUserQuestion, recommended option first, `Decide later` last). Answered → the answer goes in the doc body, no line. `Decide later`, or nobody to ask (`/auto` run, subagent, workflow, babysit loop) → the doc gains a `## Open Questions for User` entry and the tasks file gains one line: `- [ ] N.M decide: <short question> (decide: <doc path>)`. Work that waits on it carries `(dep N.M)`. Resolve the doc first, then close the line. One line per entry; `/tasks-prune` repairs drift either way.

### Owed actions → `daily`

`daily` is the user's one dashboard across 4-6 parallel projects: core, actionable signal, not a log of every user-shaped step. The tasks file keeps the work record; `daily` holds only owed actions that pass the bar.

- Bar: owe only when all four hold.
  1. Only the user can do it: credentials or access, a console (vault, DNS, cert, IdP, GCP, beta admin), or outward comms (ping, share, file a ticket). A decision or question is never owed: ask it (CLAUDE.md `### Strategy visibility`).
  2. Actionable now: not waiting on another reviewer's approval, a release, a cutover window, a conflict fix, or another item.
  3. Something waits on it: blocked work, or a security or prod risk.
  4. Not routine flow (the never-owe list below).
- Never owe (routine flow, or it has a better home):
  - resuming a session or paused work: the handoff's `Start here` carries it, and SessionStart lists every `status: ready` handoff in the repo.
  - review / approve / merge an MR, tag or deploy after a merge: glmon, `giantmem mr list`, and `/feature-next` show MR state.
  - watch or verify on a future event (next release, first merchant, after cutover): the handoff's `Open edges`, or a task line with `(dep …)`.
  - stage or prod verification (post-merge or post-deploy smoke, check on stage/prod, watch a deploy): no line and no owed item, and no tracking in report or handoff. One exception: a stage check that gates later work (prod promotion, a merge, another item) gets one line the gated work deps on.
  - "say ship it", or approving a diff proposed in chat: ask in chat at the time.
  - anything the model can run itself (installs, scripts, doc triage): do it now, or a task line.
  - model next-steps, design decisions (`decide:` lines, per `### Deferred decisions`), FYIs, suggestions that block nothing.
- Conditional asks (fail only bar 2): a task line with `(dep …)`, no owed item. Owe it once the dep clears.
- One console session = one owed item with a checklist in `do:`, never one item per setting.
- How: write the description to a scratchpad file, then `python3 ~/.claude/scripts/owe.py add --text "<action>" --type <type> [--priority urgent] --task N.M --desc-file <file>`. It prints `daily <id> (<label>)`. Tag the waiting line `(me: daily <id>)`, or add a line for the action and tag it. Never call doit any other way.
- Gate: no ask once the bar passes. Write when the need appears, then name it in the report's open edges as `daily (<label>)`. `owe.py` refuses a duplicate of an open item and prints the existing id.
- Type: `gate` (run / confirm / verify that blocks a rollout), `sec`, `setup`, `setting`, `ping`, `unblock`.
- Priority: blocks the critical path → `urgent`; else none. `due` only for a real date.
- Text: the action as an imperative the user can do cold, ≤ 40 chars. Name the thing (`rotate shppa_ token for store 109866`), not the activity (`check token`).
- Description, for the user reading it days later. `owe.py` writes its first line (`ref: <tasks path> N.M`); the template below follows it. Labeled sections, blank line between, empty rows omitted:

  ```
  why:
  <one line: what is waiting on this>

  do:
  <exact command / URL / click path>
  expect: <what success looks like>

  links:
  - repo: <worktree abs path> [branch <name>]
  - mr: <url>
  - handoff: <abs path>
  - doc: <abs path of the .giantmem doc>
  - vault: <abs path of the vault note>
  - artifact: <claude.ai url>

  resume:
  tmux: <session>:<window>
  cd <worktree abs path> && claude --resume <session id>
  giantmem://session/<session id>
  ```

  The SessionStart tasks block prints the session id, the tmux `session:window`, and the ready-made resume line. Link every vault note, artifact, and `.giantmem` doc this session wrote that the action touches.
- Close: action done (user says so, MR merged, doc resolved) → close the line and `python3 ~/.claude/scripts/owe.py done <id> --note "<evidence>"`. Dropped → close the line WONTFIX and `owe.py done <id> --wontfix "<reason>"`.
- Drift: the SessionStart tasks block lists `me:` lines whose `daily` item is done or gone; close those first.

## Always global — NEVER feature-scoped

- `history/` — session log spans all features
- `prompts/` — reusable templates
- `context/patterns.md` — curated architectural patterns (repo-level)
- `WORKSPACE.md`, `features/_index.md`, `features.json`

Create subdirectories inside feature folder on first write. Don't require upfront.

When no feature is `in_progress`, use top-level `.giantmem/` subdirectories.

## Session start check

SessionStart hooks already inject WORKSPACE.md, top-level `plans/current.md`, the active feature name, and the tasks block (file path and open lines); do not re-read them unless the injected block is truncated. When resuming active-feature work, read only:
1. Active feature's `plans/current.md`
2. Active feature's `{name}-notes.md` if non-empty — living cheat sheet, surface relevant commands when resuming related work
3. The tasks file itself, only when the block ends `… more in the file`

## Three-Spec Model (per-feature → repo-truth)

| Artifact | Lives at | Holds |
|---|---|---|
| `proposal` | `features/{name}/proposal.md` | intent + scope + approach (NOT behavior) |
| `delta-spec` | `features/{name}/specs/{domain}/spec.md` | `## ADDED / MODIFIED / REMOVED Requirements` blocks. Each `### Requirement:` carries one or more `#### Scenario:` (GIVEN / WHEN / THEN, RFC 2119). |
| `source-spec` | `.giantmem/specs/{domain}/spec.md` | accumulated behavior across all completed features. Written ONLY by `/complete-feature` merging delta-specs in. Never hand-edit mid-feature. |

Legacy `features/{name}/spec.md` is a symlink → `proposal.md` (30-day muscle-memory back-compat from the `migrate_spec_to_proposal.py` rename).
