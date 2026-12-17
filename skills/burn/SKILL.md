---
name: burn
description: >-
  Burn down the ready lines of the session tasks file in file order, each worked end-to-end and closed with its `(sha …)` or `(mr …)` tag (normal git/confirm gates still apply). Defaults to the session tasks file; `--file` targets another. Auto-fires when user says "burn my todos", "burn down", "burn the queue", "work my todos", or invokes /burn. Flags: --file, --section, --max, --dry-run.
---
<!-- caveman:compressed -->

Worker queue. The session tasks file (`feature-management` `## Tasks contract`) holds the work, and every open line without a `(me: …)` or `(decide: …)` tag is model work. `/burn` takes the ready lines in file order and works them down. No doit list, no claim step, no marker prefix.

## Target file

1. `--file <path>` → verbatim.
2. Else `file:` in the SessionStart `tasks` block. Re-derive only when cwd, branch, or feature changed mid-session:

```bash
python3 ~/.claude/hooks/tasks_prime.py --meta --cwd "$(pwd)"
```

3. File missing or no open line → nothing to burn, report it. Never create the file on a read.

ONE file per run.

## Build the queue

1. Ready lines, file order: open (`- [ ]`), no `(me: …)` or `(decide: …)` tag, and every `(dep N.M)` handle closed in this file. A dep naming a handle that does not exist counts as unmet.
2. `--section <N>` → only lines whose handle starts `N.`.
3. `--max <N>` → cap lines this run.
4. A `(me: daily <id>)` line whose `daily` item is done (the SessionStart block's `WAITING ON THE USER` list, or `doit call get_todo '{"list":"daily","id":"<id>"}'`) → close it and continue. Other `me:` and `decide:` lines → skip; name them in the End summary.

## Burn loop (per line, autonomous)

1. **Read**: the line and its indented sub-bullets (paths, commands, test).
2. **Work**: end-to-end. Existing gates HOLD:
   - commit / push / MR → CLAUDE.md git_rules: commit each line on green, push when the branch is the user's own (feature branch, or main of their personal repos); on a feature branch, run the `ship-it` chain (open or update the MR/PR) without asking.
   - destructive / irreversible / outward-facing NOT named in the line → pause, surface, don't execute.
   - sev-5 (data loss, security, prod mutation) → stop, flag for human.
3. **Close (success)**: in the turn the commit lands, check the box and append `(sha <7 hex>)` or `(mr <repo>#N)`. A sub-bullet only for output the next reader needs (key result, decision made). Identifiers exact, secrets redacted.
4. **Blocked** (missing info / needs decision / external dep): add a sub-bullet `- BLOCKED <ts>: <what is needed>` (timestamp from `date "+%Y-%m-%d %H:%M %Z"`) and leave the line open. Then:
   - A question only the user can answer (missing info, design decision) → collect it and continue; when the queue stops, ask each via AskUserQuestion (one per call, recommended first, `Decide later` last). Answered → write the answer as a sub-bullet and burn the line this run. `Decide later` → the doc's Open Questions entry plus a `decide:` line, and the blocked line gets `(dep N.M)` on it (`feature-management` → `### Deferred decisions`).
   - An action only the user can do (credentials, console) → `python3 ~/.claude/scripts/owe.py add --text "<action>" --type unblock --task N.M --desc-file <file>` now, then tag the line `(me: daily <id>)` (`feature-management` → `### Owed actions → daily` bar).
   - External dep (another team, a release, an MR merge) → `(dep N.M)` on the line it waits for, or the BLOCKED sub-bullet naming it. No owed item.
5. Next line.

## Stop conditions

- Queue empty
- sev-5 / destructive line → pause for human
- User interrupt
- 2 consecutive hard failures → stop, report

NOT stop conditions while ready lines remain: a summary naming the next line with no tool call; an offer to keep going; a decision list when none blocks the remaining lines (the blocked line goes to step 4, move on); a finished line or long turn. Status lines ride with the next tool call. Before the End summary, re-read the file; any ready line within `--max` keeps burning. Step 2 gates still hold.

## Flags

| Flag | Effect |
|---|---|
| `--file <path>` | target tasks file override |
| `--section <N>` | only lines in section N |
| `--max <N>` | cap lines this run |
| `--dry-run` | print the ordered queue + per-line plan, execute nothing |

## End summary

Table: `handle | line | result (done / blocked / skipped) | note`. Blocked and skipped `me:` / `decide:` lines listed with what is needed from the user.

## Recurring

`/loop 10m /burn` → periodic drain. The `loop` skill owns scheduling; `/burn` runs once per fire (idempotent: closed lines drop out of the queue). Lines never auto-burn: `/burn` is the gate.
