import { spawnSync } from 'child_process'
import { paneForSession, restartSessions } from './restart.ts'

export type ThreadCommand =
  | { kind: 'restart'; force: boolean }
  | { kind: 'blocked'; name: string }
  | { kind: 'slash'; line: string }

const RETRY_MS = 5_000
const QUEUE_TTL_MS = 2 * 3600_000
// leaving the session from the thread strands it: the pane closes and nothing can relaunch it
const BLOCKED = new Set(['exit', 'quit'])

// `/name args` or `!name args`; a path like /Users/x is not a command because the name must end at whitespace
export function parseThreadCommand(text: string): ThreadCommand | null {
  const m = /^[/!]([a-z][\w:-]*)(?:\s+([\s\S]*))?$/i.exec(text.trim())
  if (!m) return null
  const name = m[1]!.toLowerCase()
  const args = (m[2] ?? '').replace(/\s*\n\s*/g, ' ').trim()
  if (name === 'restart') return { kind: 'restart', force: /(^|\s)--force(\s|$)/.test(args) }
  if (BLOCKED.has(name)) return { kind: 'blocked', name }
  return { kind: 'slash', line: `/${m[1]}${args ? ` ${args}` : ''}` }
}

function paneState(pane: string): string {
  const r = spawnSync('tmux', ['show-option', '-pqv', '-t', pane, '@claude_state'], { encoding: 'utf8', timeout: 5_000 })
  return r.status === 0 ? r.stdout.trim() : ''
}

function typeLine(pane: string, line: string): boolean {
  for (const keys of [['-l', line], ['Enter']]) {
    const r = spawnSync('tmux', ['send-keys', '-t', pane, ...keys], { timeout: 5_000 })
    if (r.status !== 0) return false
  }
  return true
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
      q.done(typeLine(pane, q.line) ? `\`${q.line}\` sent` : `\`${q.line}\`: typing into the pane failed`)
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
  const pane = paneForSession(sess.sessionId)
  if (!pane) return 'no running claude for this thread; DM `list` to see what is up'
  if (cmd.kind === 'restart') return restartSessions(sess.label, cmd.force)
  const state = paneState(pane)
  if (state === 'ask') return 'a question is waiting: answer it first (number or text), then send the command again'
  if (state === 'ready') return typeLine(pane, cmd.line) ? `\`${cmd.line}\` sent` : `\`${cmd.line}\`: typing into the pane failed`
  queue.push({ sessionId: sess.sessionId, line: cmd.line, since: Date.now(), done: later })
  timer ??= setInterval(drain, RETRY_MS)
  return `\`${cmd.line}\` queued: the session is busy, it goes in once the turn ends`
}
