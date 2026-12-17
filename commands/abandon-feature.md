---
description: "Abandon a feature: mark abandoned, skip spec merge, archive it (docs stay in live.db)"
argument-hint: "[feature-name] [--reason=...] [--no-archive]"
---

For a feature that got framed and is not getting built. NOT the same as complete — no delta-spec merge, so nothing leaks into a source-spec.

Before the CLI (it archives and removes the feature dir): for each open `(me: daily <id>)` line in the feature's `tasks.md`, run `python3 ~/.claude/scripts/owe.py done <id> --wontfix "feature abandoned: <reason>"`. Other open lines stay as written; the archived file is the record.

Call MCP `mcp__giantmem-search__feature` with `action: "abandon"`, `cwd` = the worktree, and `name`, `reason` (e.g. "scope died"), optional `no_archive`. MCP not connected → `giantmem feature abandon [feature] [--reason "..."] [--no-archive]` from the worktree.

Works from any status except `archived`/`abandoned`. Name required unless there's exactly one in_progress feature. The CLI:
- stamps `status: abandoned` + `abandoned: <date>` + `lifecycle: deprecated` on proposal.md, appends `## Abandoned` with the reason
- flips status across meta.json/features.json, drops the `_index.md` row
- skips the delta-spec merge entirely
- reindexes, then chains `giantmem feature archive {feature}` — verifies every file is in live.db, removes the dir, sets status=archived (`--no-archive` keeps the dir)

Artifacts are left untouched on the way out; `live_docs` rows stay searchable via `giantmem find`, MCP, and the GUI.

Ask the user for a `reason` if they didn't give one — it's the only record of why the feature died. Do not offer to salvage or re-scope the feature unless they ask.
