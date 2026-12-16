import { afterAll, describe, expect, test } from 'bun:test'
import { mkdtempSync, rmSync } from 'fs'
import { tmpdir } from 'os'
import { join } from 'path'

const stateDir = mkdtempSync(join(tmpdir(), 'registry-test-state-'))
process.env.DISCORD_STATE_DIR = stateDir
const { registry } = await import('./registry.ts')
const { DORMANT_PRUNE_MS } = await import('./config.ts')
afterAll(() => rmSync(stateDir, { recursive: true, force: true }))

const reg = (id: string) => registry.register({ sessionId: id, label: 'repo', cwd: '/x', pid: 1, threadId: `t-${id}` })

describe('pruneDormant', () => {
  test('drops dormant entries past the window, keeps active and fresh dormant ones', () => {
    reg('cwd-aaaa0000-old11111')
    reg('cwd-aaaa0000-live2222')
    registry.markDormant('cwd-aaaa0000-old11111')
    expect(registry.pruneDormant(Date.now()).map(s => s.sessionId)).toEqual([])
    const later = Date.now() + DORMANT_PRUNE_MS + 1000
    expect(registry.pruneDormant(later).map(s => s.sessionId)).toEqual(['cwd-aaaa0000-old11111'])
    expect(registry.get('cwd-aaaa0000-old11111')).toBeNull()
    expect(registry.get('cwd-aaaa0000-live2222')?.state).toBe('active')
  })

  test('a zero max age drops every dormant entry at once', () => {
    reg('cwd-bbbb0000-dorm1111')
    reg('cwd-bbbb0000-dorm2222')
    reg('cwd-bbbb0000-live3333')
    registry.markDormant('cwd-bbbb0000-dorm1111')
    registry.markDormant('cwd-bbbb0000-dorm2222')
    expect(registry.pruneDormant(Date.now(), 0).map(s => s.sessionId).sort()).toEqual(['cwd-bbbb0000-dorm1111', 'cwd-bbbb0000-dorm2222'])
    expect(registry.get('cwd-bbbb0000-live3333')?.state).toBe('active')
  })
})
