# Claude Code Skills

## History & Discovery

| Skill | Purpose |
|-------|---------|
| `/ws-history` | Show recent workspace sessions or `--search <q>` to grep |
| `/session-search {query}` | Search conversation content globally; `--list` for listing |
| `/mr-trace [ref]` | Which session opened or touched an MR/PR (`repo!N`, URL, or bare `!N` listing every match), its session dir, branch checkout, and resume line; or the running list of open MRs from Claude sessions with live status (`giantmem mr whose` / `giantmem mr list`) |

## Architecture

| Skill | Purpose |
|-------|---------|
| `/arch-brainstorm` | Two-phase architecture decision support |
| `/scope` | Create phased scope documents |

## Swarm

| Skill | Purpose |
|-------|---------|
| `/swarm` | Hierarchical multi-model analysis (usage inline at bottom of file) |
| `/swarm-plan` | Convert analysis/research into exec plan |
| `/swarm-exec` | Parallel execution with validation (usage inline at bottom of file) |

## Feature Management

| Skill | Purpose |
|-------|---------|
| `/new-feature {name}` | Create feature folder with templates |
| `/list-features` | Display feature registry |
| `/feature-facts {name}` | Quick lookup of feature details |
| `/complete-feature {name}` | Mark feature complete |
| `/abandon-feature {name}` | Abandon feature (no spec merge) + archive |
| `/feature-report {name}` | Generate QA validation report |
| `feature-management` | Feature folder lifecycle, "create a plan" disambiguation, feature-scoped output routing, tasks contract (the session work list; owed actions via `scripts/owe.py`) |
| `/wrap` | Pre-exit gate: git and MR state, tasks file sync, feature or repo docs, running processes, handoff; ends with `safe to exit: yes\|no` (`--feature`, `--no-handoff`) |

## Todos

| Skill | Purpose |
|-------|---------|
| `/burn` | Burn down the ready lines of the session tasks file in file order (`--file`, `--section`, `--max`, `--dry-run`) |
| `/auto <scope> \| off` | Autonomous mode: analyze the scope and ask every clarification up front, post `AUTO RUN STARTED`, then work end to end without questions, ship each tested piece, babysit every MR, log each call made alone in the feature's `decisions.md`, and end with `/wrap` as the done signal; `hooks/auto_mode.py` enforces it at Stop |
| `/orchestrate [--supervised] <scope>` | Long-horizon work in one self-managing session: auto mode on by default, a subagent a piece with its own context and worktree, ships and babysits itself, and its pane rolls over to a fresh session from its handoff when context runs low (`@claude_rollover`, `hooks/context_reset.py`). `--supervised` keeps mid-run questions |
| `/tasks-prune` | Verify the session tasks file against live code, MR state, `daily`, and its docs: close landed lines, close `me:` lines whose `daily` item is done and `decide:` lines whose question is resolved, add `decide:` lines for unmirrored Open Questions, close dropped lines as won't-fix, rewrite drifted ones (`--file`, `--mr`, `--auto`, `--dry-run`) |

## Workspace

| Skill | Purpose |
|-------|---------|
| `/ws-init` | Bootstrap .giantmem/ structure |
| `/ws-archive` | Archive .giantmem/ to ~/giantmem_archive/ |
| `/rules` | Re-inject output rules mid-session |
| `/eod-status [--days N] [--dry-run]` | Draft the EOD status DM to my manager from Slack, GitLab MRs and reviews, GitHub PRs, release-central deploys carrying my MRs, and the Claude activity in the vault daily notes; sends to my self-DM only. Skips personal tooling repos (`INTERNAL_REPOS`). `--days 3`/`7` writes a rollup. Learns rules from `eod:` self-DMs and edits to sent updates |
| `workspace-rules` | `.giantmem/` directory selection, format, verbosity, naming, handoff format; fires before any `.giantmem/**` write |
| `obsidian-note` | Write Claude-authored docs into the Obsidian vault `~/Recharge-Notes/areas/<project>/` (one folder per repo, named by its `origin` remote; handoffs in `<project>/handoffs/`) with the vault frontmatter contract plus `created`. HTML when the user asks for a doc (`html-template/note.html`: tokens + components, no TOC, layout per doc; metadata in a leading comment); `.md` for notes Claude starts on its own and on "create vault md". `scripts/note.py new` (title, area, tags, project auto from the cwd repo; `--body-file` extension picks the format), `list` (filter area/project/tag/since), `projects`, `link` (note to artifact URL + rev), `convert` (md files or dirs recursively to html, `--to md` back; sources kept; shell aliases `md2html`, `html2md`). Fires on "create vault doc", "create html doc", "create vault md", "publish", "note this", "write this up", "save to obsidian", any doc deliverable that is not feature state. Never Desktop Projects in `config/notion-docs.json` also get a Notion `Docs` page (`new --kind`, `push`, `pull`) |
| `claude-artifact` | Rules for team-shared claude.ai artifacts: visible `Rev N · timestamp` stamp (gated by `hooks/artifact_gate.py`), never a changelog or process detail, `source-note` meta + `note.py link` tie it to the vault note. `scripts/build_doc.py` renders a doc note into the house template (TOC sidebar, Spark role colors, native mermaid from sibling `.mmd`, optional Google Docs `.docx`). Opt-in `## Hub` publishes the same note, with its slug shown under the stamp, to the Vercel artifacts hub as a shareable document (`build_doc.py --hub`, `art publish`, `note.py link --hub`) or, when the user says note, as their own note page (`--note`, `notes` collection, `note.py link --hub-note`, never shared). Fires on "share this", "for the team", "make it an artifact" |

## Code Quality

| Skill | Purpose |
|-------|---------|
| `/ts-check` | TypeScript lint, typecheck, tests |
| `/py-check` | Python formatting and tests |

## Search & Analysis

| Skill | Purpose |
|-------|---------|
| `/categorize-search {csv}` | Categorize `gl search code` results |
| `knowledge-base` | Repo context from Greptile's per-repo Knowledge Base MCP (`recharge` and `skio` orgs): index routing table, invariants, subsystem docs, term search. Fires before "how does X work" / "where does Y live", on unfamiliar repos, and when planning in unread code; code wins on conflict |
| `/local-cerebro` | Code-level questions about repos indexed in local cerebro without checking them out; also adds, removes, and lists those repos |
| `/sec-ticket <KEY>` | Research a security or bug ticket against the code, write the review as a vault note, track it on `security-tickets`; `--fix` implements an approved note, `--queue` / `--sweep` manage the list |

## Git & CI

| Skill | Purpose |
|-------|---------|
| `/server-logs <env> [N]` | Tail preprod/prestage server.log |
| `/review-comment <mr-url>` | Session findings → human-voiced MR/PR comment, approve, post |
| `/ship-it` | Commit, push, MR description (GitLab concise-kai, GitHub bullets), open MR, Jira sync via `glmon-jirad`, babysit loop |
| `/grill [mr-url]` | Adversarial pre-ship loop: `greptile review --json` on the branch, triage and score each finding, auto-fix sev 2-4, sev-5 to human; MR URL runs read-only MR mode |
| `/greploop` | Greptile CLI review of the local branch, fix what survives triage, re-review until clean or three rounds |
| `greptile-cli` | Reference for the `greptile` CLI: `review`, `--json` findings, exit codes, auth, settings |
| `/jira-status [branch\|mr]` | Read-only Jira ticket lookup for the current branch or an MR via `glmon-jirad --lookup` |
| `/greptile [review [mr] [--force] \| init \| rule <note-url> \| sync [mr-url]]` | `review` posts `@greptile review` on the branch's MR (skips if head already reviewed). Own `.greptile/`: scaffold, invalid suggestion → repo rule (asks), auto-approve risk sync; babysit calls it for `greptile` threads |

## Development

| Skill | Purpose |
|-------|---------|
| `/mcp-builder` | Build MCP servers in TypeScript or Python |
| `/obsidian-preview` | Open a file in Obsidian with live reload; on request only, never auto-fires |
| `/keybindings-help` | Customize keyboard shortcuts |
| `gemini-delegate` | Read-only Gemini 4 work through the PreToolUse bridge: `gemini-neon` (sync) for plan, design and diff reviews, `gemini-carbon` (background) for long analysis; `/gemini neon\|carbon\|on\|off` per-session switch |
| `tidelock` | Gemini code changes through tidelock: contract, `tidelock start <name> --new-worktree --write --model gemini-4-<tier>`, background wait, answer or defer questions inside 100 s, land the run worktree's diff by patch, gate, commit, `tidelock archive` |
