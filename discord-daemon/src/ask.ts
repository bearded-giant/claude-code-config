import { spawnSync } from 'child_process'

export type Question = {
  question: string
  header?: string
  multiSelect?: boolean
  options: { label: string; description?: string }[]
}

type Pending = { pane: string; options: number }

const pending = new Map<string, Pending>()

export function canAutoAnswer(qs: Question[]): boolean {
  return qs.length === 1 && !qs[0]!.multiSelect && qs[0]!.options.length > 0
}

export function formatAsk(qs: Question[]): string {
  const lines: string[] = ['**question waiting in the session**']
  for (const q of qs) {
    lines.push('', `**${q.header ? `${q.header}: ` : ''}${q.question}**`)
    q.options.forEach((o, i) => lines.push(`${i + 1}. ${o.label}${o.description ? `: ${o.description}` : ''}`))
  }
  lines.push(
    '',
    canAutoAnswer(qs)
      ? `reply with a number, or any other text to answer as "${qs[0]!.options.length + 1}. Type something else"`
      : 'several questions or multi-select: answer in tmux (`cvps`)',
  )
  return lines.join('\n')
}

// the dialog takes an option's number as select-and-submit; the slot after the options opens free text
export function answerKeys(text: string, options: number): string[][] {
  const t = text.trim()
  const n = Number(t)
  if (/^\d+$/.test(t) && n >= 1 && n <= options) return [[t]]
  return [[String(options + 1)], ['-l', t.replace(/\s*\n\s*/g, ' ')], ['Enter']]
}

export function registerAsk(sessionId: string, pane: string, qs: Question[]): void {
  if (canAutoAnswer(qs)) pending.set(sessionId, { pane, options: qs[0]!.options.length })
  else pending.delete(sessionId)
}

function paneState(pane: string): string {
  const r = spawnSync('tmux', ['show-option', '-pqv', '-t', pane, '@claude_state'], { encoding: 'utf8', timeout: 5_000 })
  return r.status === 0 ? r.stdout.trim() : ''
}

export function answerAsk(sessionId: string, text: string): boolean {
  const p = pending.get(sessionId)
  if (!p || !text.trim()) return false
  pending.delete(sessionId)
  // answered in tmux meanwhile: the reply is an ordinary message
  if (paneState(p.pane) !== 'ask') return false
  for (const keys of answerKeys(text, p.options)) {
    const r = spawnSync('tmux', ['send-keys', '-t', p.pane, ...keys], { timeout: 5_000 })
    if (r.status !== 0) return false
  }
  process.stderr.write(`daemon: answered question in ${p.pane} for ${sessionId}\n`)
  return true
}
