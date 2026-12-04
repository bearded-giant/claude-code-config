# Concise-kai MR format

Wired default for the GitLab org path in `ship-it` Step 3. Keeps kai's exact
section headers; enforces THIS density instead of the kai default template's
paragraph-per-section verbosity. `--full`/`standard` opts back into the verbose
kai template when a high-risk MR genuinely needs it.

## Rule

Use kai's exact section headers (below). Do NOT expand into the kai default
template's paragraph-per-section verbosity. Every section = minimum signal.
Write plain prose: short, complete sentences with their articles, active voice,
no filler or hedging. Brevity comes from cutting sentences, never from cutting
grammar out of the ones that stay. An outside reviewer reads it once, cold.

- `## Description`: open with the problem and the change in one or two sentences, defining any internal term on first use. Then the change as short bullets, each naming the mechanism (key/header/flag/field). Include the one non-obvious WHY (e.g. why header not body). Add a one-line pointer to the file(s) where the risk sits when the diff spans more than a few files.
- `## Impacted Areas`: functional area(s), 1-2 bullets. Not file lists.
- `## Related Issues`: ticket or `N/A`.
- `## Post Deploy Monitoring`: 1 concrete check (metric or MCP/query call). Skip dashboards prose.
- `## How to QA`: 1 bullet, the actual steps inline. No numbered walkthrough.
- `## Post Deploy Action`: `None` or the single action.
- `## Risk Assessment`: `:green_circle: LOW - <one clause>` + kill switch. (yellow/red as warranted.)

Cut: restated context, per-file change lists, multi-step QA numbering, monitoring
prose, "this ensures/allows" filler. Keep: mechanism names, flags, keys, kill switch,
the one WHY that isn't obvious from the diff.

Preserve code identifiers exactly (keys, headers, env vars, paths).

## Scope gate (MUST run before ship-it Step 4)

MR desc is reviewer-facing: WHAT changed, WHY correct, risk. NOT the investigation story.
FAIL + cut if any line carries workspace/investigation narrative:
- how-we-figured-it-out saga ("phantom handoff", "turned out", "no infra gap", "root cause was")
- internal decisions/agreements ("agreed", "decided to", "reuse-X = agreed")
- doit/feature/session references

Adjacent work the change deliberately leaves out gets one `Not included:` line, so a
reviewer doesn't flag it as missing. Paths tried and dropped stay out.

Keep only: the change, the mechanism, the one WHY a reviewer needs, verification, risk.
Workspace context belongs in .giantmem/, never the MR.

## Density gate (MUST run before ship-it Step 4)

After writing `mr-description.md`, re-read it as an outside reviewer who has never
seen the branch. FAIL if any line:
- drops articles or verbs so it reads as a fragment chain ("chat Remi ran agent in became that agent's chat")
- carries filler (this ensures / allows / in order to / we now)
- restates diff context or lists per-file changes
- needs a second read to parse

Rewrite every failure as a short, complete sentence; cut a sentence that adds no
information rather than compressing it. Only then open the MR.

## Section template

```text
## Description
<problem and change in 1-2 sentences>. <tight bullets naming the mechanism>

## Impacted Areas in Application
- <functional area>

## Related Issues
<ticket or N/A>

## Post Deploy Monitoring
- <one concrete check>

## How to QA
- <steps inline, one bullet>

## Post Deploy Action
<None or single action>

## Risk Assessment
:green_circle: LOW - <one clause>. Kill switch <FLAG=0>.
```

## Exemplar (target density)

```text
## Description
The analytics agent saw only the query the orchestrator reconstructed, never the merchant's raw question, so there was no way to trace a merchant's intent to the SQL the agent ran.

Each `analyze_merchant_data` call now carries the raw merchant turn in two places:

- **Audit/MCP:** the `audit:outbound` record holds `user_message` (raw, redacted) next to `sent_prompt.query` (the reconstruction). One record shows the raw question, the reconstruction, and the response, and MCP `get_downstream_prompt` returns it.
- **Wire header:** `POST /api/v2/analyze` sends `X-User-Message` (raw, percent-encoded, capped at 1024 chars). It goes in a header, not the body, because free text can carry unicode, newlines, and CRLF injection. Flag `LG_ANALYTICS_SEND_USER_MESSAGE` controls it (default on).

Only the analytics path changes; Clay and `tool_summary` are untouched.

## Impacted Areas in Application
- Analytics tool outbound path and audit stream (orchestrator)

## Related Issues
N/A

## Post Deploy Monitoring
- MCP `get_downstream_prompt` on a fresh analytics turn shows `user_message` and `sent_prompt.query`.

## How to QA
- Run an open-ended analytics turn. The audit record has the raw `user_message`, and the `X-User-Message` header is present and `unquote`s to the raw text. With the flag at `0` the header disappears and the audit field stays.

## Post Deploy Action
None. The data team wires `X-User-Message` into their GCS separately.

## Risk Assessment
:green_circle: LOW - an additive audit field and an additive header that the agent ignores until it is wired. The query, body, and response are unchanged. Kill switch `LG_ANALYTICS_SEND_USER_MESSAGE=0`.
```
