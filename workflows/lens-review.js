export const meta = {
  name: 'lens-review',
  description: 'Branch review: one finder per lens over git diff base...HEAD, each finding attacked by independent skeptics, survivors returned',
  whenToUse: 'Before shipping a feature branch: catch real defects in a diff and drop plausible-but-wrong ones. Read-only.',
  phases: [
    { title: 'Find', detail: 'one finder agent per lens' },
    { title: 'Verify', detail: 'skeptics try to refute each finding' },
  ],
}

// args: { worktree, base?, context?, spec?, plan?, knownGaps?, lenses?, extraLenses?, skeptics?, commands?, scratch? }
if (!args || !args.worktree) throw new Error('lens-review: args.worktree (path of the checkout to review) is required')

const WT = args.worktree
const BASE = args.base || 'origin/main'
const SKEPTICS = Math.max(1, Math.min(args.skeptics || 2, 5))

const DEFAULT_LENSES = [
  { key: 'correctness', prompt: 'Lens: correctness. Logic, edge cases (null, empty, zero, boundaries, time zones), wrong branches, error paths, and data shapes against what each caller passes and expects.' },
  { key: 'data-concurrency', prompt: 'Lens: data and concurrency. Transactions, locks and lock order, races between concurrent writers, idempotency, version or stale checks, and migrations (safe while the previous release still serves, rollback path, constraints).' },
  { key: 'contracts', prompt: 'Lens: contracts. Every changed signature, route, tool or API input and output shape, event payload and shared export: grep for every caller and consumer, generated files kept in sync, and consumers in other modules or repos.' },
  { key: 'ui', prompt: 'Lens: pages and components. State handling (stale async results, aborts, loading and error display), redirects and guards, design-system rules the repo sets, and accessibility of new controls. Return an empty list when the diff touches no UI.' },
  { key: 'access-security', prompt: 'Lens: access and security. Who may call each new or changed entry point, surface or role gating, information that leaks to a caller who may not see it, injection (SQL, shell, templates), secrets and personal data.' },
  { key: 'spec-tests', prompt: 'Lens: spec and tests. Map every requirement and scenario of the spec (when one is given) to the test that proves it, run the cheap ones, and report scenarios no test proves, tests that pass without asserting their scenario, and new branches with no test.' },
]
const LENSES = [...(args.lenses || DEFAULT_LENSES), ...(args.extraLenses || [])]

const CONTEXT = [
  `Review the branch checked out at ${WT}: run git -C ${WT} diff ${BASE}...HEAD (and --stat first; grep it and read large files with offsets). Follow that repo's CLAUDE.md or AGENTS.md.`,
  args.spec ? `Contract: ${args.spec}.` : '',
  args.plan ? `Plan and decisions that bind the code: ${args.plan}. Do not report a choice the plan records as decided.` : '',
  args.context ? `Context: ${args.context}` : '',
  args.knownGaps && args.knownGaps.length ? `Known gaps already queued for a fix, do not report them: ${args.knownGaps.map((g, i) => `(${i + 1}) ${g}`).join('; ')}.` : '',
  `Rules: read-only. No edits, no git writes, no pushes, never call production or any remote service. ${args.commands ? `Tests you may run: ${args.commands}.` : 'You may run single tests with the commands the repo documents; no full suites, builds or e2e.'} ${args.scratch ? `Probe scripts only under ${args.scratch}.` : 'Write no files.'}`,
  'Report only real defects with a concrete scenario (inputs or state, then the wrong output or broken invariant), each new in this branch or exposed by it. No style nits, no comment wording, no feature requests beyond the contract. Empty list if none.',
].filter(Boolean).join('\n')

const FINDINGS = {
  type: 'object',
  properties: {
    findings: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          file: { type: 'string' },
          line: { type: 'integer' },
          claim: { type: 'string' },
          scenario: { type: 'string' },
          severity: { type: 'string', enum: ['high', 'medium', 'low'] },
        },
        required: ['file', 'line', 'claim', 'scenario', 'severity'],
      },
    },
  },
  required: ['findings'],
}
const VERDICT = { type: 'object', properties: { refuted: { type: 'boolean' }, reason: { type: 'string' } }, required: ['refuted', 'reason'] }

const refute = (f, i) =>
  `${CONTEXT}\n\nA reviewer claims a defect. Try to REFUTE it by reading the code and, where cheap, running a test or a probe. Default to refuted=true if the scenario cannot happen, the code already handles it, it is a known gap listed above, or the plan records it as the intended design; refuted=false only if you confirm the wrong output. Say whether it is new in this branch.\nSkeptic #${i + 1}.\nFile: ${f.file}:${f.line}\nClaim: ${f.claim}\nScenario: ${f.scenario}`

const results = await pipeline(
  LENSES,
  (l) => agent(`${CONTEXT}\n\n${l.prompt}`, { label: `find:${l.key}`, phase: 'Find', schema: FINDINGS }),
  (r, l) =>
    parallel(
      (r?.findings ?? []).map((f) => () =>
        parallel(Array.from({ length: SKEPTICS }, (_, i) => () => agent(refute(f, i), { label: `verify:${l.key}:${f.line}#${i + 1}`, phase: 'Verify', schema: VERDICT }))).then((vs) => {
          const v = vs.filter(Boolean)
          const confirmed = v.filter((x) => !x.refuted).length
          return { ...f, lens: l.key, votes: v, survives: confirmed >= 1 && confirmed >= v.length - confirmed }
        }),
      ),
    ),
)

const all = results.flat().filter(Boolean)
const line = (f) => `${f.lens} | ${f.file}:${f.line} | ${f.severity} | ${f.claim} | scenario: ${f.scenario} | votes: ${f.votes.map((v) => (v.refuted ? 'refuted: ' : 'confirmed: ') + v.reason.slice(0, 500)).join(' || ')}`
const kept = all.filter((f) => f.survives)
log(`${all.length} findings from ${LENSES.length} lenses, ${kept.length} survive`)
return {
  counts: { lenses: LENSES.length, findings: all.length, kept: kept.length },
  kept: kept.map(line),
  dropped: all.filter((f) => !f.survives).map((f) => `${f.lens} | ${f.file}:${f.line} | ${f.claim}`),
}
