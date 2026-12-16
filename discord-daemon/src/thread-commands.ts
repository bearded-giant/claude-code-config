import { spawnSync } from 'child_process'
import { readFileSync } from 'fs'
import { tmpdir } from 'os'
import { join } from 'path'
import { paneForSession, restartSessions } from './restart.ts'

export type ThreadCommand =
  | { kind: 'restart'; force: boolean }
  | { kind: 'usage' }
  | { kind: 'blocked'; name: string }
  | { kind: 'slash'; line: string }
  | { kind: 'keys'; keys: string[][] }
  | { kind: 'screen' }
  | { kind: 'callback'; url: string }
  | { kind: 'invalid'; reason: string }

const RETRY_MS = 5_000
const QUEUE_TTL_MS = 2 * 3600_000
const ECHO_MS = 1_500
const MAX_MSG = 2_000
const LINE_MAX = 400
// leaving the session from the thread strands it: the pane closes and nothing can relaunch it
const BLOCKED = new Set(['exit', 'quit'])
const KEYS: Record<string, string> = {
  up: 'Up', down: 'Down', left: 'Left', right: 'Right', enter: 'Enter', esc: 'Escape',
  tab: 'Tab', space: 'Space', bs: 'BSpace', pgup: 'PPage', pgdn: 'NPage',
}
const KEYS_HELP = `keys: ${Object.keys(KEYS).join(', ')}, digits, one letter, or "quoted text"`

// phones type curly quotes
function parseKeys(args: string): string[][] | string {
  const out: string[][] = []
  for (const m of args.matchAll(/["“”]([^"“”]*)["“”]|(\S+)/g)) {
    if (m[1] !== undefined) {
      if (m[1]) out.push(['-l', '--', m[1]])
      continue
    }
    const t = m[2]!
    const key = KEYS[t.toLowerCase()]
    if (key) out.push([key])
    else if (/^(\d+|[a-z])$/i.test(t)) out.push(['-l', '--', t])
    else return `unknown key \`${t}\`; ${KEYS_HELP}`
  }
  return out.length ? out : `nothing to send; ${KEYS_HELP}`
}

function parseCallbackUrl(arg: string): string | null {
  let u: URL
  try {
    u = new URL(arg.replace(/^<|>$/g, ''))
  } catch {
    return null
  }
  const loopback = u.hostname === 'localhost' || u.hostname === '127.0.0.1'
  return u.protocol === 'http:' && loopback && u.port && !u.username && !u.password ? u.href : null
}

// `/name args` or `!name args`; a path like /Users/x is not a command because the name must end at whitespace
export function parseThreadCommand(text: string): ThreadCommand | null {
  const m = /^[/!]([a-z][\w:-]*)(?:\s+([\s\S]*))?$/i.exec(text.trim())
  if (!m) return null
  const name = m[1]!.toLowerCase()
  const args = (m[2] ?? '').replace(/\s*\n\s*/g, ' ').trim()
  if (name === 'restart') return { kind: 'restart', force: /(^|\s)--force(\s|$)/.test(args) }
  // claude's own /usage is a dialog the thread cannot see; the statusline snapshot can
  if (name === 'usage') return { kind: 'usage' }
  if (BLOCKED.has(name)) return { kind: 'blocked', name }
  if (name === 'screen') return { kind: 'screen' }
  if (name === 'keys') {
    const keys = parseKeys(args)
    return typeof keys === 'string' ? { kind: 'invalid', reason: keys } : { kind: 'keys', keys }
  }
  if (name === 'callback') {
    const url = parseCallbackUrl(args)
    return url ? { kind: 'callback', url } : { kind: 'invalid', reason: 'only `http://localhost:<port>/...` or `http://127.0.0.1:<port>/...`: the address of the failed sign-in page' }
  }
  return { kind: 'slash', line: `/${m[1]}${args ? ` ${args}` : ''}` }
}

const stripAnsi = (s: string) => s.replace(/\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]/g, '')
const URL_RE = /https?:\/\/[^\s<>"'`│]+/g
const BORDER = /^[\s│┃|]+|[\s│┃|]+$/g

// shortcut: a url the app hard-wrapped continues on lines holding one bare token, so a lone word right after a url gets glued on
export function extractUrls(lines: string[]): string[] {
  const content = lines.map(l => l.replace(BORDER, ''))
  const out = new Set<string>()
  content.forEach((line, i) => {
    for (const m of line.matchAll(URL_RE)) {
      let url = m[0]
      if (m.index + url.length === line.length) {
        for (let j = i + 1; j < content.length && /^[^\s<>"'`]+$/.test(content[j]!) && !/^https?:\/\//.test(content[j]!); j++) url += content[j]
      }
      out.add(url.replace(/[.,;:!?)\]]+$/, ''))
    }
  })
  return [...out]
}

export function formatScreen(raw: string, header = ''): string {
  const lines = stripAnsi(raw).split('\n').map(l => l.trimEnd()).filter((l, i, a) => l || (i > 0 && a[i - 1]))
  while (lines.length && !lines[0]) lines.shift()
  while (lines.length && !lines.at(-1)) lines.pop()
  const head = [header, ...extractUrls(lines).map(u => `<${u}>`)].filter(Boolean).join('\n').slice(0, MAX_MSG)
  let room = MAX_MSG - head.length - (head ? 1 : 0) - '```\n\n```'.length
  const kept: string[] = []
  for (let i = lines.length - 1; i >= 0; i--) {
    const l = lines[i]!.replaceAll('```', "'''").slice(0, LINE_MAX)
    if (l.length + 1 > room) break
    room -= l.length + 1
    kept.unshift(l)
  }
  if (!kept.length) return head || '(the pane is blank)'
  return `${head ? `${head}\n` : ''}\`\`\`\n${kept.join('\n')}\n\`\`\``
}

function paneState(pane: string): string {
  return paneOption(pane, '@claude_state')
}

export type Snapshot = {
  ts: number
  lines: string[]
  rate_limits?: Record<string, { used_percentage?: number; resets_at?: number }> | null
  context_window?: { used_percentage?: number; context_window_size?: number } | null
  cost?: { total_cost_usd?: number } | null
}

const SNAPSHOT_STALE_S = 120
const tokens = (n: number) => (n >= 1_000_000 ? `${+(n / 1_000_000).toFixed(1)}M` : `${Math.round(n / 1000)}k`)

export function formatUsage(snap: Snapshot | null, now = Date.now() / 1000): string {
  if (!snap) return 'no statusline snapshot for this session yet; it writes one every 30 s while the session runs'
  const age = Math.max(0, Math.round(now - snap.ts))
  const out = [`**usage** (${age < SNAPSHOT_STALE_S ? `${age}s ago` : `stale: ${Math.round(age / 60)} min old`})`, '```', ...snap.lines, '```']
  const extra: string[] = []
  const cw = snap.context_window
  if (cw?.used_percentage != null) extra.push(`context ${cw.used_percentage}%${cw.context_window_size ? ` of ${tokens(cw.context_window_size)}` : ''}`)
  if (snap.cost?.total_cost_usd != null) extra.push(`session $${snap.cost.total_cost_usd.toFixed(2)}`)
  for (const [w, label] of [['five_hour', '5h'], ['seven_day', '7d']] as const) {
    const r = snap.rate_limits?.[w]
    if (r?.used_percentage != null) extra.push(`${label} ${Math.round(r.used_percentage)}%`)
  }
  if (extra.length) out.push(extra.join(' · '))
  return out.join('\n')
}

function paneOption(pane: string, name: string): string {
  const r = spawnSync('tmux', ['show-option', '-pqv', '-t', pane, name], { encoding: 'utf8', timeout: 5_000 })
  return r.status === 0 ? r.stdout.trim() : ''
}

function readSnapshot(pane: string): Snapshot | null {
  const id = paneOption(pane, '@claude_session_id')
  if (!/^[\w-]+$/.test(id)) return null
  try {
    return JSON.parse(readFileSync(join(tmpdir(), 'claude-statusline', `snapshot-${id}.json`), 'utf8')) as Snapshot
  } catch {
    return null
  }
}

function sendKeys(pane: string, keys: string[][]): boolean {
  for (const k of keys) {
    const r = spawnSync('tmux', ['send-keys', '-t', pane, ...k], { timeout: 5_000 })
    if (r.status !== 0) return false
  }
  return true
}

function typeLine(pane: string, line: string): boolean {
  return sendKeys(pane, [['-l', line], ['Enter']])
}

function capturePane(pane: string): string | null {
  const r = spawnSync('tmux', ['capture-pane', '-p', '-J', '-t', pane], { encoding: 'utf8', timeout: 5_000 })
  return r.status === 0 ? r.stdout : null
}

function screen(pane: string, header = ''): string {
  const raw = capturePane(pane)
  return raw === null ? `${header ? `${header}\n` : ''}reading the pane failed` : formatScreen(raw, header)
}

function echoScreen(pane: string, later: (msg: string) => void, header = ''): void {
  setTimeout(() => later(screen(pane, header)), ECHO_MS)
}

// the listener may sit on either loopback family
async function getCallback(url: string): Promise<string> {
  let err = ''
  for (const host of new Set([new URL(url).hostname, '127.0.0.1', '[::1]'])) {
    const u = new URL(url)
    u.hostname = host
    try {
      return `callback answered ${(await fetch(u, { redirect: 'manual', signal: AbortSignal.timeout(10_000) })).status}`
    } catch (e) {
      err = e instanceof Error ? e.message : String(e)
    }
  }
  return `callback failed: ${err}`
}

function sendLine(pane: string, line: string, later: (msg: string) => void): string {
  if (!typeLine(pane, line)) return `\`${line}\`: typing into the pane failed`
  echoScreen(pane, later)
  return `\`${line}\` sent`
}

type Queued = { sessionId: string; line: string; since: number; done: (msg: string) => void }
const queue: Queued[] = []
let timer: ReturnType<typeof setInterval> | null = null

function drain(): void {
  for (let i = queue.length - 1; i >= 0; i--) {
    const q = queue[i]!
    const pane = paneForSession(q.sessionId)
    const state = pane ? paneState(pane) : ''
    if (!pane || Date.now() - q.since > QUEUE_TTL_MS) {
      queue.splice(i, 1)
      q.done(`\`${q.line}\` dropped: ${pane ? 'waited too long' : 'session no longer running'}`)
    } else if (state === 'ready') {
      queue.splice(i, 1)
      q.done(sendLine(pane, q.line, q.done))
    }
  }
  if (queue.length === 0 && timer) { clearInterval(timer); timer = null }
}

export function runThreadCommand(
  cmd: ThreadCommand,
  sess: { sessionId: string; label: string },
  later: (msg: string) => void,
): string {
  if (cmd.kind === 'blocked') return `\`/${cmd.name}\` is tmux-only: from the thread nothing could start the session again`
  if (cmd.kind === 'invalid') return cmd.reason
  const pane = paneForSession(sess.sessionId)
  if (!pane) return 'no running claude for this thread; DM `list` to see what is up'
  if (cmd.kind === 'restart') return restartSessions(sess.label, cmd.force)
  if (cmd.kind === 'usage') return formatUsage(readSnapshot(pane))
  if (cmd.kind === 'screen') return screen(pane)
  // a menu can be open under any @claude_state, so keys and callback skip the state gate
  if (cmd.kind === 'keys') {
    if (!sendKeys(pane, cmd.keys)) return 'sending keys to the pane failed'
    echoScreen(pane, later)
    return ''
  }
  if (cmd.kind === 'callback') {
    void getCallback(cmd.url).then(status => echoScreen(pane, later, status))
    return ''
  }
  const state = paneState(pane)
  if (state === 'ask') return 'a question is waiting: answer it first (number or text), then send the command again'
  if (state === 'ready') return sendLine(pane, cmd.line, later)
  queue.push({ sessionId: sess.sessionId, line: cmd.line, since: Date.now(), done: later })
  timer ??= setInterval(drain, RETRY_MS)
  return `\`${cmd.line}\` queued: the session is busy, it goes in once the turn ends`
}
