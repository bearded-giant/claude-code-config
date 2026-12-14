const USER_CAP = 1800

export type MirrorRole = 'user' | 'assistant'

export function formatMirror(role: MirrorRole, text: string): string | null {
  const t = text.trim()
  if (!t) return null
  if (role === 'assistant') return t
  const body = t.length > USER_CAP ? `${t.slice(0, USER_CAP)}…` : t
  return `**terminal:**\n${body.split('\n').map(l => `> ${l}`).join('\n')}`
}
