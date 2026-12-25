Full `/babysit` run. You are a subagent: `commands/babysit.md` polls first and spawns you only when the MR/PR changed, a sign-off is pending, or every 6th idle tick. Its brief gives the arguments, the poll line, threads the user signed off in chat, design decisions from the session, and any Greptile cap answer. You never see the session itself. "Chat" below means your final output, which the dispatcher relays verbatim. The dispatcher owns AskUserQuestion and stopping the loop; you never call `AskUserQuestion`, `ScheduleWakeup`, `CronList`, or `CronDelete`.

Address open review comments on the MR or PR for **this** worktree's branch. "MR" below means either; `## Hosts` gives each call per host, and the steps name the GitLab form.

## Worktree scoping model

This command is worktree-scoped by design. One loop handles exactly one MR — the one matching the current branch of its worktree.

Argument: the arguments `/babysit` passed on, optional: a worktree path or an MR/PR URL. Empty → the session cwd.

- Path → start every Bash call with `cd <path> &&`, so one session can loop several MRs across repos (`/loop 5m /babysit <path>` per MR).
- URL (`https://<gitlab host>/<group/project>/-/merge_requests/<iid>`, `https://github.com/<o>/<r>/pull/<n>`) → resolve it to a worktree at the start of every run, then treat that worktree as the path:
  1. Branch and state: `glab mr view <iid> -R <group/project> -F json` → `source_branch`, `state` (GitHub: `gh pr view <url> --json headRefName,state`).
  2. Checkout: the `~/.claude/config/repos.csv` row whose origin is the URL's project, matched on host + project path (ssh or https form, `.git` dropped): `git -C <path> remote get-url origin`, or `git --git-dir=<path>/.bare remote get-url origin` when the path holds `.bare`. A twin row also matches on its `github` remote.
  3. Worktree: `.bare` container → `git --git-dir=<path>/.bare worktree list --porcelain`, the entry whose `branch` is `refs/heads/<branch>`; plain clone → the clone itself, only when `git -C <path> branch --show-current` is that branch.
  4. No row, or no worktree on the branch → exit clean: `no local worktree on <branch> for <url>`. Never clone, switch a checkout's branch, or create a worktree to get one.

  Step 1 then works the URL's MR by its number instead of the branch lookup (a GitHub twin still follows the Preconditions twin rule): merged → the merged path, closed → exit clean `<ref> closed`.

## Preconditions

- Host from `git remote get-url origin`: `gitlab` in the host → GitLab; `github.com` → GitHub, except owner `bearded-giant` (personal repos open no PR); anything else (personal GitHub, no remote) → skip + log `no reviewable remote`
- GitHub twin (CLAUDE.md `## Repo Map`: repos.csv note `github twin`, remote `github`) with an open PR for `$BRANCH` → this run works the GitHub PR (threads, approval, checks) and reads only the pipeline from the GitLab MR, when one exists (`merge: github` twins open none). No open PR there → the origin path as usual, except a `merge: github` twin, which takes the GitHub path for every step (the merged row included), with owner/repo from the `github` remote. A repo whose origin is GitHub takes the plain GitHub path
- `glab auth status` (GitLab) or `gh auth status` (GitHub) succeeds (skip + log if not)
- GitHub owner/repo = the origin URL path minus `.git` (`skio-org/frost`); every `gh` call below takes `-R <o/r>`
- Current branch is **not** `main` / `master` / `stage` — if it is, exit clean with `not on a feature branch — nothing to babysit`
- `git status --porcelain` is clean — if dirty, **abort** and report (do not stash user work)

## Hosts

| Need | GitLab | GitHub |
|---|---|---|
| open MR for branch | `glab mr list --source-branch="$BRANCH" -F json` → `iid`, `project_id`, `web_url` | `gh pr list --head "$BRANCH" --state open --json number,url,isDraft,headRefOid,body` → `number` (stands in for `iid`), `url` |
| merged MR for branch | `glab mr list --source-branch="$BRANCH" --merged -F json` | `gh pr list --head "$BRANCH" --state merged --json number,url` |
| threads | `glab api "projects/<project_id>/merge_requests/<iid>/discussions" --paginate` | the GraphQL query below, plus PR-level asks from `gh api repos/<o>/<r>/issues/<n>/comments` |
| reply on a thread | `glab api -X POST ".../discussions/<discussion_id>/notes" -F body=@<file>` | review thread: `gh api -X POST repos/<o>/<r>/pulls/<n>/comments/<databaseId>/replies -F body=@<file>`; PR-level comment: `gh pr comment <n> --body-file <file>` |
| resolve a thread | `glab api -X PUT ".../discussions/<discussion_id>" -f resolved=true` | `gh api graphql -f query='mutation { resolveReviewThread(input:{threadId:"<id>"}) { thread { isResolved } } }'` |
| CI on head | `glab api "projects/<project_id>/pipelines?ref=$BRANCH&order_by=updated_at&per_page=1"`, `head_pipeline.status` | `gh pr checks <n> --json name,state,bucket` (buckets `pass`, `fail`, `pending`, `skipping`, `cancel`) |
| head + merge state | `glab api "projects/<project_id>/merge_requests/<iid>"` → `sha`, `draft`, `blocking_discussions_resolved`, `has_conflicts`, `target_branch` | `gh pr view <n> --json headRefOid,isDraft,mergeable,mergeStateStatus,reviewDecision,body,reviews,baseRefName` (`mergeable` `CONFLICTING` = conflicts with the base; `UNKNOWN` while GitHub recomputes, so read it again) |
| Greptile summary | note carrying `<!-- greptile_summary -->` | the PR `body` (skio-org/frost) or an issue comment by the bot (RechargePayments repos); read both, same markers |
| Greptile author | `author.username == "greptile"` | `author.login == "greptile-apps"` (GraphQL), `user.login == "greptile-apps[bot]"` (REST) |
| re-review request | `greptile` skill review mode (`@greptile review`) | same skill (`@greptileai review`) |
| attention text, state file | `MR !<iid>`, `babysit-<iid>.json` | `PR #<n>`, `babysit-<n>.json` |
| repo has CI | `.gitlab-ci.yml` at root | `.github/workflows/` at root |

GitHub threads, one query:
```
gh api graphql -f query='{ repository(owner:"<o>", name:"<r>") { pullRequest(number:<n>) { reviewThreads(first:100) { nodes { id isResolved isOutdated comments(first:50) { nodes { databaseId author { login } body createdAt updatedAt path line url } } } } } } }'
```
`isResolved` is `resolved`; the node `id` is the `discussion_id` for the resolve mutation; the first comment's `databaseId` is the reply target. GitHub has no system notes. PR-level issue comments map to GitLab's `resolvable=false` notes: reply only, never resolve.

## Steps

1. **Resolve current branch and MR** —
   ```
   BRANCH="$(git branch --show-current)"
   glab mr list --source-branch="$BRANCH" -F json   # opened is the default state
   # GitHub: the "open MR for branch" row of ## Hosts
   ```
   - Zero results → `glab mr list --source-branch="$BRANCH" --merged -F json` (GitHub: the merged row). Merged MR found → on an `automerge 4/5 p2` repo, collect the PR's unresolved P2 Greptile threads (title + url) for the exit as follow-up candidates; run the `tasks-prune` skill with `--mr <iid> --auto`, run the post-merge steps the repo's CLAUDE.md sets (tag, release run, smoke), if any, run `wt_gc` (CLAUDE.md `## Branches and Worktrees`) so a Claude-made worktree on the branch goes unless a process sits in it or an open feature in it has tasks left, stop the loop (step 9 **Stop loop**), exit: `<repo>!<iid> merged, tasks <n> closed[, <n> P2 follow-ups]` with the follow-up threads one per line, plus the MR `web_url` on its own line. None → exit clean: `no open MR for branch <BRANCH>`
   - Multiple results → exit clean: `ambiguous: <n> MRs from this branch — manual triage needed`
   - One result → proceed. Capture `iid` (GitHub `number`), `project_id` (GitHub `<o/r>`), `web_url` (GitHub `url`). GitHub twin: resolve both; the PR drives steps 2-7 and 9 (state file, attention text, `tasks-prune --mr <pr url>`), the MR only feeds step 8 and the pipeline input of step 9.

2. **Fetch unresolved discussions**:
   ```
   glab api "projects/<project_id>/merge_requests/<iid>/discussions" --paginate
   # GitHub: the reviewThreads query in ## Hosts, plus the PR-level issue comments
   ```
   Keep a thread if `system=false` (GitHub: always) AND it still requests a change (`resolved=false`, or a `resolvable=false` MR-level note that asks for one) AND its last non-system note author is someone other than you. Skip a thread whose last note is yours — you are mid-conversation, leave it. Exception: Greptile edits its `<!-- greptile_outside_diff -->` note in place on each re-review, so keep a thread whose first note is by `greptile` and has `updated_at` later than the `created_at` of your last note in that thread. Never keep notes carrying `<!-- greptile_summary -->` or `<!-- greptile_auto_approval_sha:` — they restate the inline threads; step 9 reads them.

   **Deferred state** lives in `$(git rev-parse --git-dir)/babysit-<iid>.json`: `{discussion_id: {reason, plan, url}}`, plus reserved key `_greptile: {requested_sha, requested_at, rounds, cap}` (step 9; `cap` starts at 5 and grows by 5 each time the user asks for more). Skip any kept thread already in it unless the brief lists it as signed off. Zero kept threads → skip to step 9.

   **Never run the sign-off handshake through MR comments.** No `[babysit]` notes, no asking the user to reply on a thread. Deferrals go to the state file and to chat; the user signs off in chat.

3. **Classify each kept thread** before touching code. Read the thread context (file path + line if present). Bucket into:
   - `signed_off` — a deferred thread the brief lists as signed off, with any plan edits it carries. Implement the plan as approved. Highest priority, overrides the buckets below; drop its state-file entry once pushed.
   - `actionable_simple` — rename, typo, missing test case, obvious null check, dead code, lint-style nit. Safe to one-shot.
   - `actionable_complex` — design or refactor request. Split by how concrete the direction is:
     - **concrete direction** (reviewer named the target, e.g. "use request hooks for `internal_chat_api_bp`", "move to its own blueprint") → attempt it, scoped strictly to what was asked.
     - **ambiguous / open question** (e.g. "is this the right layer?", "should this live elsewhere?") → defer: state file + chat, with the open question and 1–3 options. No thread reply.
   - `informational` — "looks good", "nit just FYI", no requested change. Skip. On an `automerge 4/5 p2` repo a Greptile thread whose first note carries a P2 badge lands here too (step 9 Automerge repos).
   - `contradicts_design` — the ask runs counter to a design decision or known reason established in the brief's design decisions, the branch's commits, or the active feature's `decisions.md` / `design.md`. Do not implement. The thread still gets a one-line decline-with-reason reply (step 6.7). Only use this when a concrete established reason actually exists — never fabricate a rationale to dodge work; absent a real reason, fall back to `actionable_*`.

   Thread author `greptile` that you decline → also run the `greptile` skill's **rule** step; its proposal rides the state file + chat sign-off, never AskUserQuestion. After the final push, run its **sync** step once if the repo has `.greptile/`.

4. **Sync branch first** — once, before any edits:
   ```
   git fetch origin
   git pull --rebase --no-edit
   ```
   On conflict → abort rebase, report `rebase conflict — manual fixup needed` in chat, raise attention (step 7), exit clean.

   Then the target: when the MR conflicts with the branch it merges into (GitLab `has_conflicts` true; GitHub `mergeable` `CONFLICTING`, the "head + merge state" row), merge it in: `git fetch origin <target> && git merge --no-edit origin/<target>`. Merge, never rebase: the branch is pushed, and a rebase needs a force push. Resolve a conflicted hunk only when both sides added separate content the result keeps whole (two new entries in a list or a registry, two new sentences in one doc paragraph), and rebuild a generated file with the repo's own generator instead of merging its text. Any other hunk → `git merge --abort`, report `conflicts with <target>: <files>` in chat, raise attention (step 7), and step 9 is BLOCKED. After a merge, run the repo's gate (its CLAUDE.md typecheck and tests, scoped to the files the merge touched, plus any generator check) and push; a failing gate → `git reset --hard ORIG_HEAD` (the merge was this run's own, nothing pushed), BLOCKED with the failure. The pushed merge is a new head, so step 9's "greptile due" row asks Greptile again.

5. **Plan-gate** each concrete `actionable_complex` thread before editing (`actionable_simple` and `signed_off` skip the gate):
   1. Write a 2–4 step plan from the reviewer's stated direction.
   2. Classify the plan **CLEAN** vs **NEEDS-SIGN-OFF** (moderate bar). NEEDS-SIGN-OFF if the plan would:
      - change a public contract (response code, route, payload shape), **or**
      - alter request/response **precedence or ordering** — e.g. a `before_request` hook that runs ahead of an auth view decorator, middleware reordering, changing which check fires first, **or**
      - touch a repo **High-Risk File** (see the repo's CLAUDE.md High-Risk Files), **or**
      - be unverifiable by existing tests or a trivially-added one.
      CLEAN otherwise — including multi-file moves/renames the test suite already covers.
   3. **NEEDS-SIGN-OFF** → write the plan to the state file, list it in chat, leave the thread **unresolved** with no reply, and **do not touch code**. (The attention signal in step 7 fires at end of run.)

6. **Execute** each CLEAN thread (and every `actionable_simple`). `contradicts_design` threads are handled reply-only per 6.7.
   1. Build the edit, scoped to exactly what was asked — do not expand into adjacent refactors.
   2. Run `py-check` / `ts-check` skill on touched files.
   3. Commit using caveman-commit format. Subject prefix `review:` (e.g., `review: rename foo to bar`). If the repo's commit-msg hook needs a JIRA key, prefix it (derive from branch name or sibling commits). If push is then rejected **by the commit-msg / pre-push policy hook only** (not a non-fast-forward), retry once with `git push --no-verify` — py-check already ran in 6.2.
   4. Push: `git push`
   5. Reply on thread in Bryan's voice (`~/.claude/config/voice.md`; `voice_gate.py` blocks drift):
      - One short, plain sentence per item you actually addressed in this thread. Reviewer note bundles N findings → N bullets; single finding → one sentence, no bullet.
      - Style: `` `foo` handled in tests now ``, `` `_hello_world` guard added ``. One line per item, ~15 words. No preamble ("I have addressed…"), no restating the finding verbatim, no file/doc-path citations (`CLAUDE.md → …`), no justification the reviewer didn't ask for, no sha dump, no blanket paragraph.
      - **Omit** any item you didn't touch (out of scope, silently skipped) — never mention it.
      - For an item you deliberately did **not** do (contradicts a design decision / known reason from this session, or you're keeping as-is), add one bullet stating the decision + one reason, nothing more. Examples: `` `app.logger` is the repo standard, leaving as-is for now ``, `` email-in-logs intentional for rollout; TODO already flags it for revisit ``, `schema migration not needed: already handled`.

      Write the body (newline-separated bullets) to `<scratchpad>/reply-<discussion_id>.md`, then:
      ```
      glab api -X POST "projects/<project_id>/merge_requests/<iid>/discussions/<discussion_id>/notes" -F body=@<scratchpad>/reply-<discussion_id>.md
      # GitHub: gh api -X POST repos/<o>/<r>/pulls/<n>/comments/<databaseId>/replies -F body=@<file>; PR-level: gh pr comment <n> --body-file <file>
      ```
   6. Resolve thread if `resolvable=true`:
      ```
      glab api -X PUT "projects/<project_id>/merge_requests/<iid>/discussions/<discussion_id>" -f resolved=true
      # GitHub: the resolveReviewThread mutation in ## Hosts
      ```
      MR-level notes (`resolvable=false`; GitHub PR-level issue comments) can't be resolved via API — reply only.
   7. **`contradicts_design` threads** — no edit, no commit, no resolve. Skip 6.1–6.4 and 6.6. Post only the decline-with-reason bullet (6.5 decline branch) and leave the thread **unresolved**, so the human can accept or contest the rationale. A declined Greptile finding MUST also get a thumbs-down on the finding note the reply goes under, same run (`greptile` skill step 6 trains on it): `glab api -X POST "projects/<project_id>/merge_requests/<iid>/notes/<first_note_id>/award_emoji" -f name=thumbsdown` (GitHub: `gh api -X POST repos/<o>/<r>/pulls/comments/<databaseId>/reactions -f content=-1`).

7. **Raise or clear attention** — once, at end of every run. If anything is still left for you (NEEDS-SIGN-OFF threads still unresolved, including ones from earlier runs, `actionable_complex` ambiguous, push rejected, pipeline red, rebase conflict), raise it with the total pending count:
   ```
   python3 ~/.claude/hooks/request_attention.py "MR !<iid> (<branch>): <n> thread(s) need your sign-off"   # GitHub: "PR #<n> (<branch>): ..."
   ```
   Otherwise clear it:
   ```
   python3 ~/.claude/hooks/request_attention.py --clear
   ```
   Raise every full run while something is pending; an unchanged reason does not re-notify. Idle ticks skip this step: `claude_tmux_state.sh submit` leaves the flag alone on a `/babysit` prompt, so it holds until a full run clears it or you type in the session. Step 9 owns the READY and BLOCKED signals and runs after this.

8. **Pipeline check** — after final push, query:
   ```
   glab api "projects/<project_id>/pipelines?ref=$BRANCH&order_by=updated_at&per_page=1"
   # GitHub: gh pr checks <n> --json name,state,bucket   (red = any fail or cancel bucket)
   # github twin: run both when an MR exists; red on either side counts
   ```
   If pipeline newly red from this push, report `pipeline red after my fix — <job-url>` in chat, raise attention (step 7), and bail. If pipeline green or unrelated red, nothing to report.

9. **Gate** — every run ends here, including zero-thread runs. Decides whether this babysit instance is finished.

   **Greptile-aware** iff step 2's discussions include a note containing `<!-- greptile_summary -->` (GitHub: the PR `body` from step 1 or a bot issue comment from step 2 carries it; skio-org/frost has no config and is still reviewed), or the repo root has `.greptile/` or `greptile.json` (covers a new MR Greptile has not reached yet). Reviewed sha = the `/commit/<sha>` in that note's "Last reviewed commit" line. Read it from step 2's payload (GitHub: step 1's `body` or the step 2 comment), not a fresh fetch, so a review landing mid-run can't mark READY over threads this run never saw. Re-reviews are manual (`@greptile review`, GitHub `@greptileai review`), so every push leaves the review stale and blocks auto-approve.

   Inputs: MR head `sha` and `head_pipeline.status` (`glab api "projects/<project_id>/merge_requests/<iid>"`, fetched after the last push), threads still actionable this run, state file `_greptile`. Green = `success`, `manual`, `skipped`, or no pipeline in a repo without `.gitlab-ci.yml`. No pipeline with `.gitlab-ci.yml` = not created yet, so neither. Red = `failed`, `canceled`. GitHub: head `headRefOid` and `gh pr checks` buckets; green = every bucket `pass` or `skipping`, or no checks in a repo without `.github/workflows/`; red = any `fail` or `cancel`; else neither. GitHub twin with an MR: the GitLab `head_pipeline.status` and the GitHub buckets must both be green, and the MR `sha` must equal the PR head (a `git push github` that lags origin is "not yet").

   **Approval bar** (GitHub): the branch ruleset decides whether a PR needs an approval and `gh pr view` `reviewDecision` reports it (`REVIEW_REQUIRED`, `CHANGES_REQUESTED`, `APPROVED`, or empty when none is required). Where the ruleset requires 1 approval, Greptile's 5/5 `APPROVED` review satisfies it alone, so Greptile is the must-have approver with no repo-side key. Score = `<!-- greptile_confidence_score:N -->`. Approved = GitLab note `<!-- greptile_auto_approval_sha:<head> -->`; GitHub a review in `reviews` by `greptile-apps` with `state == "APPROVED"` on the head commit.

   **Babysit-merge repos** (repos.csv note `babysit-merge`; GitHub only): the `main` ruleset requires no approval and no thread resolution, only the CI checks, and ship-it arms no auto-merge, so babysit is the merge gate. Greptile reviews the opening push once. Address every Greptile finding like any reviewer's, whatever the score; every push after a review, babysit's own `review:` fixes included, makes "greptile due" request a fresh one. Merge only on a clean review of the head: Greptile reviewed the head sha itself, left no unresolved thread on the PR, and scored it 5/5, or 4/5 with only a nit or low finding behind the lost point. A 4/5 is no merge on its own. **Merge bar**: read what cost the point from that review, the line under the summary's `Confidence Score` heading (Greptile states it there, e.g. `Fix the parallel setup race before merging`) plus the badge and text of each inline finding. Nit or low = style, naming, wording, docs, a test nicety, or a finding the summary itself calls optional. Never nit or low, whatever the badge: anything the summary says to fix before merging, any P0/P1, any correctness, data-loss, security, or access finding. A 4/5 that misses the bar is work (the "greptile bar" row). A fix nobody re-reviewed never merges, so the summary on the merged PR always describes the merged code.

   **Automerge repos** (note `automerge` or `automerge 4/5 p2` beside `babysit-merge`): the repo's own automerge workflow merges and babysit never merges (where the `main` ruleset asks for a code owner's approval, the workflow is its bypass actor and `gh pr merge` without `--admin` is refused). Babysit handles review as above, but the workflow merges only at 5/5: any score below 5 is the "greptile bar" row, whatever cost the point. Note `automerge 4/5 p2` (in place of `automerge`) → the workflow also merges at 4/5 when every finding in Greptile's summary carries a P2 badge, and an open P2 Greptile thread holds no merge there: babysit leaves those threads unworked (a fix push could race the merge) and lists them in the merged exit as follow-up candidates. A score below 4, or a P0/P1 badge in the summary or on an open Greptile thread, is the "greptile bar" row.

   First match wins:

   | State | Condition | Action |
   |---|---|---|
   | BLOCKED | MR is Draft without `[babysit-ok]`, pipeline red on head, rebase conflict, a conflict with the target this run did not resolve (step 4), push rejected, the user chose stop at the Greptile cap, `requested_sha == head` and `requested_at` > 15 min ago with no review | raise attention (step 7) with the reason, **stop loop** |
   | working | actionable threads left past the 5-thread cap | continue |
   | sign-off | deferred state-file threads remain | continue, slow cadence |
   | greptile cap | the "greptile due" row below would fire and `_greptile.rounds >= _greptile.cap` (cap missing = 5) | brief says 5 more rounds → `cap += 5`, write the state file, continue with the "greptile due" row. Brief says stop → BLOCKED with reason `greptile cap <rounds>`. Otherwise end with tail `greptile cap <rounds>/<cap>`; the dispatcher asks the user and runs you again with the answer |
   | greptile due | greptile-aware, head != reviewed sha, head != `requested_sha`, and a summary note exists or the MR is 15+ min old | post via the `greptile` skill's **review** mode (babysit run = user authorization, no ask). Set `requested_sha=head`, `requested_at=now`, `rounds+=1`. Continue |
   | waiting | pipeline neither green nor red, `requested_sha == head` and not yet reviewed, or greptile-aware with no summary note on an MR under 15 min old (Greptile reviews on open) | continue |
   | greptile bar | `babysit-merge` repo, head == reviewed sha, score below 5, and what cost the point misses the Merge bar (an `automerge` repo: any score below 5; `automerge 4/5 p2`: below 4, or a P0/P1 finding) | fix the stated finding through steps 4-6 like a thread (a summary-only finding gets a `review:` commit with no reply or resolve), then next run's "greptile due" requests a fresh review; a finding babysit cannot fix is BLOCKED with the summary line as reason |
   | automerge | `automerge` repo, checks green on head, head == reviewed sha, that review scored 5/5 (`automerge 4/5 p2`: or 4/5 with only P2 findings), no unresolved thread on the PR (`automerge 4/5 p2`: open P2 Greptile threads excepted) | no `gh pr merge`: waiting until the PR merges, then the step 1 merged path; the head's commit status `automerge` at `failure` is BLOCKED with its description as the reason |
   | MERGE | `babysit-merge` repo, checks green on head, head == reviewed sha, that review scored 5/5, or 4/5 with what cost the point inside the Merge bar, no unresolved thread on the PR (declined ones included: those wait for the user) | run the pre-merge checks the repo's CLAUDE.md sets on head (a preview smoke), if any: not ready yet is waiting, a failure is BLOCKED with its output; then `gh pr merge <n> -R <o/r> --squash` (never `--admin`; a refusal is BLOCKED with the gh error), then the step 1 merged path (tasks-prune, post-merge steps, **stop loop**) and exit `MERGED` |
   | needs approval | GitHub, `reviewDecision` is `REVIEW_REQUIRED` or `CHANGES_REQUESTED`, head == reviewed sha, no actionable threads | raise attention `<repo>#<n> needs your approval: greptile <score>/5, no auto-approve` with the PR url on its own line last, **stop loop**; the user approves by hand or pushes more |
   | READY | pipeline green on head, head == reviewed sha (or not greptile-aware), GitHub `reviewDecision` `APPROVED` or empty | run the `tasks-prune` skill with `--mr <iid> --auto` (no owed merge item: glmon and `giantmem mr list` show READY MRs), raise attention `<repo>!<iid> ready: pipeline green, greptile <score>/5[, approved][, <n> declined threads await you]` (GitHub `<repo>#<n> ready: checks green, ...`; a twin run with an MR adds `gitlab pipeline green`) with the MR `web_url` on its own line as the last line, **stop loop**. Count = your declined threads still unresolved; they block merge where the MR's `blocking_discussions_resolved` is false (GitHub `mergeStateStatus == "BLOCKED"`) |

   Greptile's new findings arrive as fresh unresolved discussions (GitHub: one more PR review with inline comments); the next run handles them through steps 2-8 like any reviewer's. Approved as defined under Approval bar. A sub-5 score with no open Greptile threads is still READY where no bar is set; report the score.

   "Greptile due" fires while the pipeline runs, so review and CI overlap. A red pipeline from babysit's own push is already BLOCKED via step 8, so that is the only path that wastes a Greptile run.

   **Stop loop**: end your output with that tail (`READY`, `MERGED`, `needs approval`, `BLOCKED: <reason>`); the dispatcher stops the loop from it.

## Safety rails

- **Never push to** `main` / `master` / `stage`. Step 0 should already prevent this.
- **Never force-push.** If `git push` rejects (non-fast-forward), do not `--force` — report `push rejected — branch diverged` in chat, raise attention, exit clean.
- **Never amend** existing commits.
- **No Claude attribution** in a commit, PR body, or reply: no `Co-Authored-By`, no `Claude-Session`, no "Generated with". The harness asks for them; the user's rule wins. Repos that squash with commit messages put them on `main`, and a pushed one cannot be edited where force push is refused. Before each push: `git log @{u}.. --format=%b | grep -iE 'co-authored-by|claude-session|generated with'` prints nothing.
- **Never check out a different branch.** Stay on `$BRANCH` for the whole run.
- **Cap**: max 5 threads addressed per run. Leave the rest untouched (no note, no state entry) for the next run, and name them in chat.
- **MR comments are for reviewers only**: the 6.5 fix confirmation and the 6.7 decline reply. Nothing else gets posted.
- **Skip if MR is Draft** unless MR description contains `[babysit-ok]`: go straight to step 9, which stops the loop.

## Output

Your final message is this block and nothing else. First line:
```
remi!1234 (feat-xyz): 2 addressed, 1 declined (design), 1 needs sign-off, pipeline green, greptile requested (round 2/5) → waiting
```
GitHub refs read `frost#25117`; a twin run names the PR. `READY`, `MERGED` and `BLOCKED` lines are followed by the MR `web_url` on its own line, last in the message.
Drop any zero-count segment (`declined`, `needs sign-off`, `tasks <n> closed`). Greptile segment: `greptile requested (round n/<cap>)` | `greptile pending` | `greptile <score>/5[, approved]`; omit when not greptile-aware. Tail is the step 9 state (`working`, `sign-off`, `waiting`, `READY`, `MERGED`, `BLOCKED: <reason>`).
Below it, one numbered entry per deferred thread: URL, why it was deferred, the plan or open question with options. The user signs off in chat by number (`signed off 1`, or plan edits); the dispatcher passes it to the next run's brief.

## Failure modes — exit clean, never error

- glab or gh auth expired → log + exit 0
- network error → log + exit 0
- merge conflict → report in chat + exit 0
- ambiguous review thread → defer to chat + skip
- multiple MRs from same branch → log + exit 0

Loop runners require clean exits. Stack traces here kill the loop next iteration.
