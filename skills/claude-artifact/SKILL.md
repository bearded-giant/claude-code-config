---
name: claude-artifact
description: Rules for team-shared claude.ai Artifacts (the `Artifact` tool) - system overviews, design theory, feature details, decision cases written for other engineers. Every artifact carries a visible `Rev N · timestamp` stamp and never reads like a changelog or exposes the operator's working process. Built from a vault note and linked back (artifact URL, rev, and claude.ai account in its frontmatter). Auto-fires when the user says "share this", "share with the team", "make it an artifact", "claude artifact", "artifact this", "artifact from note", "update the artifact", invokes /claude-artifact <note.md>, says "to the hub" or "hub note", or before any Artifact or hub publish of a page meant for other people. "publish" alone means the vault (`obsidian-note`), not this.
---
<!-- caveman:compressed -->

Vault note = working source, for the user. Artifact = distilled team view, always built from a note. Each publish is logged to the vault daily note by the `daily_note` hook; don't log it by hand.

## Route

| Ask | Do |
|---|---|
| "publish", "note this", "write this up", any durable doc | `obsidian-note` only. Never publish a new artifact unasked; the user runs `/claude-artifact <note.md>` later |
| work that made an existing artifact wrong, or `/wrap` | update its note, then `## From a note` (or `## Hub`) on its URL, no ask; wrap never ends with it stale |
| "share", "for the team", "artifact" in a session | write or update the vault note, then `## From a note` on it |
| `/claude-artifact <note.md>` | `## From a note` |
| re-share a note whose frontmatter has `artifact:` | update that URL (read it first), never a new artifact |
| "hub", "to the hub", `/claude-artifact <note.md> --hub` | `## Hub`, document kind; never also claude.ai unless asked |
| "hub note", "note to the hub", "my copy on the hub", `--hub --note` | `## Hub`, note kind |

## From a note

The note's `artifact_account` owns the artifact: only a session on that account can update it.

1. `python3 ~/.claude/skills/obsidian-note/scripts/note.py account <note.md>`. Prints this session's claude.ai label (`rc-inc`, `rc-team`) from its keychain slot; tell the user it before anything else. Non-zero = the artifact lives in the other account; stop, relay the message.
2. Read the whole note. `artifact:` present: read that URL, N = old stamp + 1, publish with `url`. The read is not `writer`: the artifact lives in the other account (linked before accounts were recorded); stop and say so, never publish a second artifact. Absent: N = 1, new artifact.
3. Build + publish per `## Build`, distilling per `## Content`. The note is the only source; no session context.
4. `note.py link` per Build step 4. It records `artifact_account` from the session.
5. Report: URL, account, rev. Nothing else. No sharing advice: artifacts stay org-internal, never public or outside-org.

`scripts/from-note.sh [-y] [--account rc-inc|rc-team] <note.md>` opens this as an interactive session (tmux window, else a wezterm window) on that account's keychain slot (`CLAUDE_SECURESTORAGE_CONFIG_DIR`, the `claude-team` / `claude-ent` dirs), after a confirm unless `-y`. Account defaults to `artifact_account`, else the caller's login. nvim `<leader>oA` calls it. `claude -p` has no Artifact tool, so headless runs cannot publish.

## Hub

Opt-in side path, only when the user says hub; the claude.ai flow above stays the default. Hub = `~/dev/ai/artifact-publish` (GitHub `RechargePayments/ai-artifacts-hub`; Next.js app in `hub/`, Vercel project `artifacts-hub-next`, https://artifacts.beardedgiant.tools). Readers sign in with a rechargeapps.com Google account, and every artifact starts closed to everyone but the hub admins (the user) until shared in the hub UI (Share dialog). Any claude.ai account publishes.

Two kinds, never mixed on one page:

| Kind | Reader | Content | Slug | Filed in | Note keys |
|---|---|---|---|---|---|
| document (default) | whoever the user shares it with, often right after review | distilled per `## Content`; the gate lints it | `<name>` | project collection or root | `artifact_hub`, `artifact_hub_rev` |
| note | the user alone | the vault note as written: names, dates, open threads, meeting prep, who to ask all stay; secrets, tokens, customer PII still out | `<name>-note` | `notes` collection | `artifact_hub_note`, `artifact_hub_note_rev` |

Kind = note only when the user says note; anything else is a document. A note page is never shared and never suggested for sharing. Asked to share one: build a document from the same vault note under its own slug; the note page stays private.

1. Read the whole note. Pick the kind. N = that kind's rev key + 1, else 1. Name = last path segment of that kind's URL key (`artifact_hub:` or `artifact_hub_note:`), else the note stem lowercased, plus `-note` for a note page. Linking a page's URL under the other kind's flag moves its keys, so a page changes kind without a new slug. A republish of the same slug creates a new version; another note holding the slug means use `<stem>-<domain>` and say so.
2. Build. Document: distill per `## Content`, then `build_doc.py <note.md> --out <scratchpad>/<name>.html --rev N --hub [...]` per `## Build`. Note: `build_doc.py ... --hub --note`, which adds `<meta name="artifact-kind" content="note">` and a visible `Private note · not for sharing` line above the stamp. Both kinds show the slug on its own line under the stamp, so a reader can hand it to Claude: `build_doc.py --hub` takes it from the `--out` stem, so that stem must be the slug. HTML note: copy, drop the metadata comment, add the stamp, then `<p class="meta"><code><name></code></p>` right under it; a note page also gets that meta in `<head>` and that line under the `<h1>`. Every page is a full document with nothing from claude.ai's runtime (`window.claude`, `window.storage`); hub validation rejects those.
3. From `~/dev/ai/artifact-publish`: `pnpm --filter art art publish <absolute path> --title "<note title>" --slug <name> --label "Rev N" [--collection <notes id>] --json` prints `{id, slug, version, url}`. Notes id: `art collections --json`, the one named `notes`; none yet: `art collection add notes --json` once. The CLI holds the user's hub login in `~/.config/art/tokens.json` (`ART_TOKEN_STORE=file` exported in the shell profile, so no keychain password prompt; `pnpm --filter art art whoami --json` shows it; `art login --hub https://artifacts.beardedgiant.tools` when it is missing, the user's step). `--slug` appends a version to the artifact holding it, else creates it; same content is unchanged, new content is a new version. Fallback with no login: `cd hub && pnpm exec tsx scripts/import.ts <absolute path> [slug]` with the production env (`DATABASE_URL`, `DATABASE_URL_UNPOOLED`, `BLOB_READ_WRITE_TOKEN`, `ADMIN_EMAILS`, `HEADING_FONT_URL=fonts/heading.woff2`, `HUB_ORIGIN`, `AUTH_PROVIDER=none`, `DB_DRIVER=neon`, `BLOB_DRIVER=vercel`, `ORG_NAME=Recharge`), which writes as the owner directly. `hooks/artifact_gate.py` reads the page on `art publish`, `art import`, `import.ts`, and the hub MCP publish and import calls: a document without the stamp, with history headings, or with audience steering is blocked; either kind whose `--slug` is not shown under the stamp is blocked; a note page without its visible line is blocked; a page path it cannot read (held in a shell variable, or a relative path that misses) is blocked too, so pass the literal absolute path. Never mark a page a note to get past it.
4. `note.py link <note.md> --hub --url <url> --rev N --log "<one line>"` (note page: `--hub-note`): writes that kind's keys, logs `- rev N · <ts> · hub <url> · <log>` (`hub note <url>`), other keys untouched.
5. Share: documents only, only when the user names people or says everyone, through the hub UI Share dialog (rechargeapps.com addresses only), which is the user's step. Never everyone unasked.
6. Report: URL, kind, rev, and for a document who it is shared with (from the hub UI).

## Build

1. Load `artifact-design` (and `artifact-diagramming` when a picture shows the mechanism). Author HTML.
   Doc-shaped note (sections, tables, prose): default to the house doc template, sticky TOC sidebar + Spark role colors (blue band and h2, teal h3 and code, lime number chips, tinted table heads). Never a monochrome page.
   ```bash
   python3 ~/.claude/skills/claude-artifact/scripts/build_doc.py <note.md> --out <scratchpad>/<stem>.html --rev N \
     [--source-note <vault note.md>] [--doc-title "<Name>"] [--eyebrow "<Area · Kind>"] \
     [--companion-url <url> --companion-name "<bold text in note>"] [--logo <mark.svg>] \
     [--replace "<note-only line>" "<artifact line>"] [--docx <note dir>/gdoc/<stem>.docx]
   ```
   HTML note (`.html`): the note is already the page and `build_doc.py` reads md only. Copy it to the scratchpad, drop the leading `<!-- --- ... --- -->` metadata comment, distill per `## Content`, add the stamp (step 2) and `source-note` meta (step 3), publish that copy; hub takes the same file. No TOC is added: the note's layout stands.
   Input is the note or a distilled copy of it; a copy outside the vault needs `--source-note <the vault note>`, else the meta holds the bare filename. Renders into `doc-template/template.html`, stamps Rev N, sets `source-note`, builds the TOC from `## N. Title` / `## A. Title` headings. Anything between `<!-- note-only:start -->` and `<!-- note-only:end -->` stays out of the page. Diagrams: `![alt](diagrams/x.png)` in the note with a sibling `x.mmd`; the page gets the raw mermaid source and the host renders it natively. Don't theme or card it: forced themes fight the host's dark mode and look worse. Screenshots and mockups: `![caption](shots/x.svg)` on its own line; the SVG file is inlined as a figure that enlarges on click (path relative to the note, or to `--source-note`). `--docx` writes the Google Docs import (Drive upload, Open with Google Docs): PNGs embedded, frontmatter and `## Artifact revisions` stripped, Spark-styled (blue Georgia headings, teal h3 and Inconsolata code, Inter body, shaded table heads, blue row labels, direct table borders). Docx only; never touches the artifact. Republish = same `--out` path. Mackinac face reads from the recharge-auth checkout (`$ARTIFACT_DISPLAY_FONT` overrides); never commit the font, the github remote is public.
2. Stamp, directly under the `<h1>`, visible: `Rev N · YYYY-MM-DD HH:MM TZ`. First publish N=1. Republish: read the artifact, parse the old stamp, N+1. Time = publish time, local tz. `hooks/artifact_gate.py` blocks any publish without it.
3. Source link, when a vault note exists: `<meta name="source-note" content="areas/<project>/<stem>.md">` (`.html` for an html note) in `<head>`. Vault-relative, invisible to readers.
4. Publish. Then, when a note exists:
   ```bash
   python3 ~/.claude/skills/obsidian-note/scripts/note.py link <note.md> --url <artifact url> --rev N --log "<what changed, one line>"
   ```
   Writes `artifact:` + `artifact_rev:` + `artifact_account:` frontmatter and appends `- rev N · <ts> · <log>` under the note's `## Artifact revisions`. The change history lives there, only there.

## Content

Audience: engineers and leads reading a principal engineer's account of a system, and any person the page names. State the current design as fact. Applies to claude.ai artifacts and hub documents; hub notes are exempt.

Never in an artifact (hook blocks the headings, the rest is on you):
- changelog shapes: revision history, what's new, changes in/since rev N, release notes, update log
- delta prose: "updated to", "now does", "previously", "no longer", "fixed", "was changed", "as of", "currently", "recently"
- dates other than the stamp; deploy, merge, MR, ticket, or rollout status
- process: grill runs, swarm, doit, giantmem, sessions, worktrees, branches, "I tried", "we found while", review back-and-forth
- audience steering: who to bring it to or who decides ("four calls for the CEO", a `Review with` / `Who decides` / `Sign-off` column or section, "run this by X", "before you talk to Y"), meeting prep, talking points, what to raise first with someone. Exec titles (CEO, CTO, CFO and the rest) are blocked outright: name the function (finance, product, legal) or drop the line. An open decision states its options and the direction taken, never whose call it is
- local paths, store/user IDs, secrets, tokens, customer PII

Republish = rewrite to the current truth, not append. A section that only existed to explain a change gets folded into the design or dropped.

Note → artifact is a distill, not a transcribe: the note may hold dates, logs, and open threads; the artifact keeps the durable design.

Reader comments on a published artifact: `artifact-comments` skill (body rewritten to the current code, each thread answered in a closing `## N. Questions readers asked` section, threads sent to Claude resolved, the rest listed for the user).
