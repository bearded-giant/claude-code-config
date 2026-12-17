import { spawnSync } from 'child_process'
import { readFileSync } from 'fs'
import { homedir, tmpdir } from 'os'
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
  const bare = KEYS[name]
  if (bare && /^\d*$/.test(args)) return { kind: 'keys', keys: Array.from({ length: Math.min(Number(args) || 1, 20) }, () => [bare]) }
  if (name === 'keys' || name === 'key') {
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

const RULE = /^\s*[─━═▔▁]{10,}\s*$/
const MENU_FOOTER = /enter to (select|view|confirm|open)/i
const POINTER = /^\s*❯\s+\S/

export type Menu = { start: number; pointer: number; items: { line: number; label: string }[] }

// rows sharing the pointer's text column; headers there are not selectable, so picking steps and re-reads instead of counting
export function parseMenu(lines: string[]): Menu | null {
  let foot = lines.length - 1
  while (foot >= 0 && !MENU_FOOTER.test(lines[foot]!)) foot--
  if (foot < 0) return null
  let start = 0
  let pointer = -1
  for (let i = foot - 1; i >= 0; i--) {
    if (RULE.test(lines[i]!)) { start = i + 1; break }
    if (pointer < 0 && POINTER.test(lines[i]!)) pointer = i
  }
  if (pointer < 0) return null
  const pl = lines[pointer]!
  const mark = pl.indexOf('❯')
  const col = mark + 1 + pl.slice(mark + 1).search(/\S/)
  const items: Menu['items'] = []
  for (let i = start; i < foot; i++) {
    const l = lines[i]!
    if (i === pointer || (l.trim() && l.search(/\S/) === col)) items.push({ line: i, label: l.replace('❯', '').trim() })
  }
  return { start, pointer, items }
}

export function menuKey(label: string): string {
  return label.replace('❯', '').trim().split(/\s{2,}/)[0]!
    .replace(/^[^\p{L}\p{N}]+/u, '').replace(/^\d+[.)]\s*/, '').toLowerCase().replace(/[^a-z0-9:]/g, '')
}

const commonPrefix = (a: string, b: string) => { let i = 0; while (i < a.length && a[i] === b[i]) i++; return i }

// shared prefix, so `authorize` finds `Authenticate`; `plugin:kai:atlassian` also answers to `atlassian`
export function pickItem(labels: string[], query: string): number | string {
  const q = query.toLowerCase().replace(/[^a-z0-9:]/g, '')
  if (!q) return 'nothing to pick'
  const scores = labels.map(menuKey).map(k => (k === q ? Infinity : Math.max(commonPrefix(q, k), commonPrefix(q, k.split(':').at(-1)!))))
  const best = Math.max(...scores)
  if (best < Math.min(4, q.length)) return `no item like \`${query}\``
  const hits = scores.flatMap((sc, i) => (sc === best ? [i] : []))
  if (hits.length > 1) return `\`${query}\` matches ${hits.map(i => `\`${labels[i]}\``).join(', ')}`
  return hits[0]!
}

// the sign-in redirect goes to localhost on whatever device opened the link, but the listener is on the box
export function callbackPort(url: string): string {
  try {
    const redirect = new URL(url).searchParams.get('redirect_uri')
    const r = redirect ? new URL(redirect) : null
    return r && (r.hostname === 'localhost' || r.hostname === '127.0.0.1') ? r.port : ''
  } catch {
    return ''
  }
}

export function authHint(urls: string[]): string {
  for (const u of urls) {
    const port = callbackPort(u)
    if (port) return `after signing in, the browser lands on a failed \`localhost:${port}\` page: send \`!callback <that address>\`. On the laptop, run \`ssh -N -L ${port}:localhost:${port} devbox\` before opening the link and the redirect finishes by itself.`
  }
  return ''
}

export function formatScreen(raw: string, header = ''): string {
  const all = stripAnsi(raw).split('\n').map(l => l.trimEnd()).filter((l, i, a) => l || (i > 0 && a[i - 1]))
  const menu = parseMenu(all)
  const lines = menu ? all.slice(menu.start) : all
  while (lines.length && !lines[0]) lines.shift()
  while (lines.length && !lines.at(-1)) lines.pop()
  const urls = extractUrls(lines)
  const head = [header, authHint(urls), ...urls.map(u => `<${u}>`)].filter(Boolean).join('\n').slice(0, MAX_MSG)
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

const STEP_MS = 250
const MAX_STEPS = 40
const sleep = (ms: number) => new Promise(r => setTimeout(r, ms))

function readMenu(pane: string): { lines: string[]; menu: Menu } | null {
  const raw = capturePane(pane)
  if (raw === null) return null
  const lines = stripAnsi(raw).split('\n').map(l => l.trimEnd())
  const menu = parseMenu(lines)
  return menu ? { lines, menu } : null
}

async function stepTo(pane: string, target: string, down: boolean): Promise<string> {
  let last = ''
  let stuck = 0
  for (let i = 0; i < MAX_STEPS; i++) {
    const m = readMenu(pane)
    if (!m) return 'the menu closed before it got there'
    const now = menuKey(m.lines[m.menu.pointer]!)
    if (now === target) return sendKeys(pane, [['Enter']]) ? '' : 'pressing enter failed'
    stuck = now === last ? stuck + 1 : 0
    if (stuck >= 3) return `the pointer stopped on \`${m.lines[m.menu.pointer]!.replace('❯', '').trim()}\``
    last = now
    if (!sendKeys(pane, [[down ? 'Down' : 'Up']])) return 'sending keys failed'
    await sleep(STEP_MS)
  }
  return `not reached in ${MAX_STEPS} steps`
}

// the dialog itself says which server or picker is open; the rows alone do not
export function menuRefusal(lines: string[], line: string, reason: string): string {
  return formatScreen(lines.join('\n'), `a menu is open, so \`${line}\` was not typed: ${reason}. Pick a row by name (\`!reconnect\`), \`!back\`, or \`!esc\`.`)
}

// a slash line typed into an open menu would be eaten by it, and enter would pick whatever is highlighted
export function pickFromMenu(pane: string, line: string, later: (msg: string) => void): string | null {
  const open = readMenu(pane)
  if (!open) return null
  const labels = open.menu.items.map(i => i.label)
  const r = pickItem(labels, line.slice(1))
  const show = (l: string) => `\`${l.replace(/\s{2,}/g, ' · ')}\``
  if (typeof r === 'string') return menuRefusal(open.lines, line, r)
  const target = open.menu.items[r]!
  void stepTo(pane, menuKey(target.label), target.line > open.menu.pointer)
    .then(err => echoScreen(pane, later, err ? `${show(target.label)}: ${err}` : `picked ${show(target.label)}`))
  return ''
}

export type MenuView = { items: { key: string; label: string }[]; selected: string }

export function currentMenu(sessionId: string): MenuView | null {
  const pane = paneForSession(sessionId)
  const m = pane ? readMenu(pane) : null
  if (!m) return null
  return {
    items: m.menu.items.map(i => ({ key: menuKey(i.label), label: i.label.replace(/\s{2,}/g, ' · ') })),
    selected: menuKey(m.lines[m.menu.pointer]!),
  }
}

export const MENU_KEYS = new Set(['Up', 'Down', 'Enter', 'Escape'])
const KEY_MS = 700
export type MenuAction = { key: string } | { pick: string } | { refresh: true }

export async function menuActionOnPane(pane: string, action: MenuAction): Promise<string> {
  let header = ''
  if ('key' in action) {
    if (!MENU_KEYS.has(action.key) || !sendKeys(pane, [[action.key]])) return 'sending keys to the pane failed'
    await sleep(KEY_MS)
  } else if ('pick' in action) {
    const m = readMenu(pane)
    const target = m?.menu.items.find(i => menuKey(i.label) === action.pick)
    if (!m || !target) {
      header = m ? 'that row is not in the open menu any more' : 'no menu is open any more'
    } else {
      const label = `\`${target.label.replace(/\s{2,}/g, ' · ')}\``
      const err = await stepTo(pane, action.pick, target.line > m.menu.pointer)
      header = err ? `${label}: ${err}` : `picked ${label}`
      await sleep(KEY_MS)
    }
  }
  return screen(pane, header)
}

// buttons and the dropdown act on the pane, then hand back the screen so the message refreshes in place
export async function menuAction(sessionId: string, action: MenuAction): Promise<string> {
  const pane = paneForSession(sessionId)
  return pane ? menuActionOnPane(pane, action) : 'no running claude for this thread'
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
  const picked = pickFromMenu(pane, cmd.line, later)
  if (picked !== null) return picked
  if (state === 'ready') return sendLine(pane, cmd.line, later)
  queue.push({ sessionId: sess.sessionId, line: cmd.line, since: Date.now(), done: later })
  timer ??= setInterval(drain, RETRY_MS)
  return `\`${cmd.line}\` queued: the session is busy, it goes in once the turn ends`
}

export function countSignIns(raw: string, server: string): number {
  const q = server.toLowerCase()
  return stripAnsi(raw).split('\n').filter(l => /signed in|authenticated and connected/i.test(l) && l.toLowerCase().includes(q)).length
}

// result lines only (the dialog's ✘ status, a ⎿ command result): the session's own transcript mentions sign-in failures too
export function signInFailures(raw: string): string[] {
  return stripAnsi(raw).split('\n').map(l => l.trim()).filter(l => /^(✘|⎿)/.test(l) && /(authentication|sign-in|oauth|authoriz)/i.test(l) && /(fail|error|denied)/i.test(l))
}

const MCP_DIALOG = /MCP servers?\b|Manage MCP/

// esc on a dialog this does not recognise (an org or trust prompt) can exit claude, so only mcp dialogs get closed
async function openMcpList(pane: string): Promise<string> {
  for (let i = 0; i < 4; i++) {
    const m = readMenu(pane)
    if (!m) break
    const dialog = m.lines.slice(m.menu.start).join('\n')
    if (!MCP_DIALOG.test(dialog)) return 'another dialog is open in the session; close it first'
    if (/\b\d+ servers?\b/.test(dialog)) return ''
    sendKeys(pane, [['Escape']])
    await sleep(KEY_MS)
  }
  if (readMenu(pane)) return 'could not get back to the /mcp list'
  if (paneState(pane) !== 'ready') return 'the session is busy; wait for its turn to end'
  if (!typeLine(pane, '/mcp')) return 'typing /mcp into the pane failed'
  for (let i = 0; i < 10; i++) {
    await sleep(500)
    const m = readMenu(pane)
    if (m && /\b\d+ servers?\b/.test(m.lines.slice(m.menu.start).join('\n'))) return ''
  }
  return '/mcp did not open its server list'
}

function readClaudeJson(): string {
  try {
    return readFileSync(join(homedir(), '.claude.json'), 'utf8')
  } catch {
    return '{}'
  }
}

export function configuredServers(raw: string): string[] {
  try {
    const cj = JSON.parse(raw) as { mcpServers?: Record<string, unknown>; projects?: Record<string, { mcpServers?: Record<string, unknown> }> }
    return [...new Set([...Object.keys(cj.mcpServers ?? {}), ...Object.values(cj.projects ?? {}).flatMap(p => Object.keys(p.mcpServers ?? {}))])]
  } catch {
    return []
  }
}

export type McpAuthStart = { url?: string; port?: string; server?: string; baseline: number; failBaseline: number; error?: string; screen: string }

export async function startMcpAuth(pane: string, query: string): Promise<McpAuthStart> {
  const before = capturePane(pane) ?? ''
  const baseline = countSignIns(before, query)
  const failBaseline = signInFailures(before).length
  const fail = (error: string): McpAuthStart => ({ error, baseline, failBaseline, screen: screen(pane) })
  const opened = await openMcpList(pane)
  if (opened) return fail(opened)
  const list = readMenu(pane)!
  const r = pickItem(list.menu.items.map(i => i.label), query)
  if (typeof r === 'string') {
    const configured = configuredServers(readClaudeJson()).find(n => n.toLowerCase().includes(query.toLowerCase()))
    return fail(configured ? `${configured} is configured on the box but this session started before it was added; restart the session (\`!restart\` in its thread) and run this again` : r)
  }
  const target = list.menu.items[r]!
  const server = target.label.split(/\s{2,}/)[0]!.replace(/^[^\p{L}\p{N}]+/u, '')
  const toServer = await stepTo(pane, menuKey(target.label), target.line > list.menu.pointer)
  if (toServer) return fail(toServer)
  await sleep(KEY_MS)
  const detail = readMenu(pane)
  const keys = detail?.menu.items.map(i => menuKey(i.label)) ?? []
  const want = ['authenticate', 'reauthenticate'].find(k => keys.includes(k))
  if (!detail || !want) return fail(`${server} has no sign-in entry; it may not use OAuth`)
  const row = detail.menu.items[keys.indexOf(want)]!
  const toAuth = await stepTo(pane, want, row.line > detail.menu.pointer)
  if (toAuth) return fail(toAuth)
  for (let i = 0; i < 15; i++) {
    await sleep(1000)
    const raw = capturePane(pane) ?? ''
    const url = extractUrls(stripAnsi(raw).split('\n')).find(u => callbackPort(u))
    if (url) return { url, port: callbackPort(url), server, baseline, failBaseline, screen: formatScreen(raw) }
  }
  return fail(`no sign-in link appeared for ${server}`)
}

export function mcpAuthState(pane: string, query: string): { signIns: number; failures: number; lastFailure: string } {
  const raw = capturePane(pane) ?? ''
  const failures = signInFailures(raw)
  return { signIns: countSignIns(raw, query), failures: failures.length, lastFailure: failures.at(-1) ?? '' }
}
