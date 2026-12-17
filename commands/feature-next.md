---
description: "Feature or repo status: next ready artifact (artifacts.json + artifact_dag.yaml), tasks file, and open MRs merged into one report, with what's next split user vs claude. Read-only. Auto-fires when user asks \"what's next\", \"what's left\", \"what is pending\", \"where are we\", \"where did I leave this\", \"levelset\", or invokes /feature-next."
argument-hint: "[feature-name]"
---

Read-only, informational. Never writes docs, task lines, or MRs, and never enforces the DAG. The user can skip any artifact; never push back.

## Gather (independent, run in parallel)

1. Artifacts:

   MCP `mcp__giantmem-search__feature` with `action: "next"`, `cwd` = the worktree, optional `name`. MCP not connected → `giantmem feature next [feature]` from the worktree.

   Feature is inferred from the in_progress one when omitted. An error with `no active feature` means bare-repo mode: skip this step, read the worktree tasks file in step 3, and keep the rest.

2. MRs / PRs: the current branch, every MR/PR URL in the feature dir, and every MR/PR this repo's Claude sessions opened or touched on any repo, since features span repos (a terraform MR opened from an auth worktree only shows up in the third source).

   ```bash
   grep -rhoE 'https://[^ )>"`]+/(merge_requests|pull)/[0-9]+' .giantmem/features/<name>/ | sort -u
   ```

   ```bash
   giantmem mr list --project "$(basename -s .git "$(git remote get-url origin)")" --json
   ```

   - GitLab origin: `glab mr list --source-branch "$(git branch --show-current)"`, and per URL `glab mr view <iid> -R <group/project>`
   - GitHub origin: `gh pr list --head "$(git branch --show-current)" --state open`, and per URL `gh pr view <url>`

   Pull the state (draft / open / merged / closed), the pipeline result, and the unresolved thread count.

3. Tasks file and handoff: open lines in the session tasks file (`file:` in the SessionStart `tasks` block, else `python3 ~/.claude/hooks/tasks_prime.py --tasks-path --cwd "$(pwd)"`; for a named feature, that feature's `tasks.md`). Also the handoff (`python3 ~/.claude/hooks/tasks_prime.py --handoff-path --feature <name> --cwd "$(pwd)"`, then the same without `--feature`) when it is `status: ready`: its `Open edges` feed Blocked and its `Start here` feeds Next. A ready handoff older than the branch's last commit is listed as stale (workspace-rules `## Handoff`).

## Output

Fixed order, blockers first. One line per item, with identifiers exact (`recharge-auth!43`, `tasks 2.3 (wire token refresh)`). MR refs always carry the repo, since repos share ids. Omit empty sections. No sources at all → say so in one line.

```
<feature or repo>  branch: <branch>

Blocked / needs decision
- ...
In flight
- recharge-auth!43  open, pipeline green, 2 unresolved threads
Next: user
1. ...
Next: claude
1. ...
Done
- ...
Artifacts
<feature next output, verbatim>
```

- Next leads with the tasks file's first open line (`next_item`), under its owner, then follows file order merged with MR state. `me:` and `decide:` lines and an MR waiting on review or merge are user items; name owed ones `daily (<label>)`. Every other open line, a failing pipeline, and an unresolved thread claude can fix are claude items. Refs print as `tasks 2.3 (label)`.
- Done covers merged MRs and closed lines for this feature. Cap it at 5.
- When sources disagree (a line is closed but its MR is open, or a line is open for a merged MR), list it under Blocked as stale and name both sources. Don't fix it. After the report, offer `/tasks-prune` in one batched AskUserQuestion.
