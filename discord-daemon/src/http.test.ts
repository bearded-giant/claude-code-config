import { afterAll, beforeEach, describe, expect, test } from 'bun:test'
import { mkdtempSync, rmSync } from 'fs'
import { tmpdir } from 'os'
import { join } from 'path'

const stateDir = mkdtempSync(join(tmpdir(), 'http-test-state-'))
process.env.DISCORD_STATE_DIR = stateDir
const { claimThread } = await import('./http.ts')
const { registry } = await import('./registry.ts')
afterAll(() => rmSync(stateDir, { recursive: true, force: true }))

beforeEach(() => {
  for (const s of registry.list()) registry.delete(s.sessionId)
})

function stubBot(gone = new Set<string>()) {
  const created: { label: string; second: boolean }[] = []
  const reopened: { threadId: string; announce: boolean }[] = []
  const deleted: string[] = []
  let n = 0
  const bot = {
    createSessionThread: async (label: string, _cwd: string, second = false) => {
      created.push({ label, second })
      return { threadId: `new-${++n}` }
    },
    reopenSessionThread: async (threadId: string, _label: string, announce: boolean) => {
      reopened.push({ threadId, announce })
      return !gone.has(threadId)
    },
    deleteSessionThread: async (threadId: string) => {
      deleted.push(threadId)
      return true
    },
  }
  return { bot, created, reopened, deleted }
}

const seed = (sessionId: string, threadId: string, cwd = '/w/repo') =>
  registry.register({ sessionId, label: 'repo', cwd, pid: 1, threadId })
const fresh = (sessionId: string, cwd = '/w/repo') => ({ sessionId, label: 'repo', cwd, pid: 2 })
const alive = () => true
const dead = () => false

describe('claimThread', () => {
  test('a new session in the same cwd takes over the dormant entry and its thread', async () => {
    seed('cwd-1-old', 't-old')
    registry.markDormant('cwd-1-old')
    const { bot, created, reopened } = stubBot()
    const s = await claimThread(fresh('cwd-1-new'), bot, alive)
    expect(s.threadId).toBe('t-old')
    expect(s.state).toBe('active')
    expect(registry.get('cwd-1-old')).toBeNull()
    expect(registry.getByThread('t-old')?.sessionId).toBe('cwd-1-new')
    expect(reopened).toEqual([{ threadId: 't-old', announce: true }])
    expect(created).toEqual([])
  })

  test('a second live session in the same cwd gets its own suffixed thread', async () => {
    seed('cwd-1-first', 't-first')
    const { bot, created } = stubBot()
    const s = await claimThread(fresh('cwd-1-second'), bot, alive)
    expect(created).toEqual([{ label: 'repo', second: true }])
    expect(s.threadId).toBe('new-1')
    expect(registry.get('cwd-1-first')?.threadId).toBe('t-first')
  })

  test('the first session in a cwd gets a thread named after the label alone', async () => {
    seed('cwd-2-other', 't-other', '/w/other')
    const { bot, created } = stubBot()
    await claimThread(fresh('cwd-1-new'), bot, alive)
    expect(created).toEqual([{ label: 'repo', second: false }])
  })

  test('an active entry whose process is gone counts as idle', async () => {
    seed('cwd-1-crashed', 't-crashed')
    const { bot, created } = stubBot()
    const s = await claimThread(fresh('cwd-1-new'), bot, dead)
    expect(s.threadId).toBe('t-crashed')
    expect(registry.get('cwd-1-crashed')).toBeNull()
    expect(created).toEqual([])
  })

  test('CLAUDE_SESSION_ID reattach keeps its own thread, quietly, and leaves other entries alone', async () => {
    seed('cwd-1-a', 't-a')
    seed('cwd-1-b', 't-b')
    registry.markDormant('cwd-1-a')
    registry.markDormant('cwd-1-b')
    const { bot, reopened, deleted } = stubBot()
    const s = await claimThread(fresh('cwd-1-a'), bot, alive)
    expect(s.threadId).toBe('t-a')
    expect(reopened).toEqual([{ threadId: 't-a', announce: false }])
    expect(registry.get('cwd-1-b')?.state).toBe('dormant')
    expect(deleted).toEqual([])
  })

  test('an inherited thread deleted in Discord is replaced, and its old mapping dropped', async () => {
    seed('cwd-1-old', 't-gone')
    registry.markDormant('cwd-1-old')
    const { bot, created } = stubBot(new Set(['t-gone']))
    const s = await claimThread(fresh('cwd-1-new'), bot, alive)
    expect(created).toEqual([{ label: 'repo', second: false }])
    expect(s.threadId).toBe('new-1')
    expect(registry.getByThread('t-gone')).toBeNull()
    expect(registry.getByThread('new-1')?.sessionId).toBe('cwd-1-new')
  })

  test('older idle entries in the cwd retire and their threads are deleted', async () => {
    seed('cwd-1-older', 't-older')
    await Bun.sleep(3)
    seed('cwd-1-newer', 't-newer')
    registry.markDormant('cwd-1-older')
    registry.markDormant('cwd-1-newer')
    const { bot, deleted } = stubBot()
    const s = await claimThread(fresh('cwd-1-new'), bot, alive)
    expect(s.threadId).toBe('t-newer')
    expect(registry.list().map(x => x.sessionId)).toEqual(['cwd-1-new'])
    expect(deleted).toEqual(['t-older'])
  })
})
