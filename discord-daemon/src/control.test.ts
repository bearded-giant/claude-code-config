import { afterAll, describe, expect, test } from 'bun:test'
import { mkdirSync, mkdtempSync, rmSync } from 'fs'
import { tmpdir } from 'os'
import { join } from 'path'
import { MessageType } from 'discord.js'

const stateDir = mkdtempSync(join(tmpdir(), 'control-test-state-'))
process.env.DISCORD_STATE_DIR = stateDir
const { formatList, handleControlDM, listProjectPaths, parseStartArgs, pickSession, sessionNameFor, tidyPlan } = await import('./control.ts')
const { registry } = await import('./registry.ts')
afterAll(() => rmSync(stateDir, { recursive: true, force: true }))

describe('parseStartArgs', () => {
  test('relpath plus validated flags', () => {
    expect(parseStartArgs(['dev/python/cc-wt/master', '--acct', 'ent', '--effort', 'xhigh'])).toEqual({
      relpath: 'dev/python/cc-wt/master',
      dclaudeArgs: ['--acct', 'ent', '--effort', 'xhigh'],
    })
  })
  test('inline flag values and no relpath', () => {
    expect(parseStartArgs(['--model=opus'])).toEqual({ relpath: '', dclaudeArgs: ['--model', 'opus'] })
  })
  test('rejects bad values, unknown flags, extra positionals', () => {
    expect(parseStartArgs(['--acct', 'root'])).toEqual({ error: '`--acct` takes one of team|ent' })
    expect(parseStartArgs(['--effort'])).toEqual({ error: '`--effort` takes one of low|medium|high|xhigh|max' })
    expect(parseStartArgs(['--shell', 'zsh'])).toEqual({ error: 'unknown flag `--shell`' })
    expect(parseStartArgs(['a', 'b'])).toEqual({ error: 'unexpected argument `b`' })
  })
})

describe('listProjectPaths', () => {
  test('finds .git repos and .bare worktrees to depth 3', () => {
    const root = mkdtempSync(join(tmpdir(), 'projects-'))
    for (const d of ['a/.git', 'b-wt/.bare', 'b-wt/main', 'b-wt/feat', 'deep/x/y/.git', 'deep/x/y/z/.git', 'too/deep/x/y/.git', 'plain']) {
      mkdirSync(join(root, d), { recursive: true })
    }
    try {
      expect(listProjectPaths(root)).toEqual(['a', 'b-wt/feat', 'b-wt/main', 'deep/x/y'])
    } finally {
      rmSync(root, { recursive: true, force: true })
    }
  })
})

describe('sessionNameFor', () => {
  test('worktree dirs carry the layout name', () => {
    expect(sessionNameFor('/Users/bryan/dev/python/cc-wt/master')).toBe('cc-wt-master')
    expect(sessionNameFor('/Users/bryan/dev/ai/kai')).toBe('kai')
    expect(sessionNameFor('/Users/bryan/sandbox')).toBe('sandbox')
  })
})

describe('formatList', () => {
  const now = 100_000_000
  const mk = (sessionId: string, label: string, state: 'active' | 'dormant', cwd: string, threadId: string) =>
    ({ sessionId, label, state, cwd, pid: 1, threadId, registeredAt: now - (2 * 60 + 3) * 60_000, lastHeartbeat: now - 12_000 })
  const branches: Record<string, string> = { '/w/a': 'main', '/w/b': 'feat/x_y' }
  const branchOf = (cwd: string) => branches[cwd] ?? ''

  test('thread mention, state, branch and age; no cwd, no id when labels are unique', () => {
    const out = formatList([
      mk('cwd-d285cc80-aaaa1111', 'a-wt-main', 'active', '/w/a', '111'),
      mk('cwd-11112222-bbbb2222', 'b-wt-feat', 'dormant', '/w/b', '222'),
      mk('cwd-33334444-cccc3333', 'sandbox', 'active', '/w/none', '333'),
    ], branchOf, now)
    expect(out).toBe([
      '**3 session(s):**',
      '• <#111> · active · `main` · up 2h3m, hb 12s ago',
      '• <#222> · dormant · `feat/x_y` · up 2h3m, hb 12s ago',
      '• <#333> · active · up 2h3m, hb 12s ago',
    ].join('\n'))
  })

  test('a short id appears only on entries that share a label', () => {
    const out = formatList([
      mk('cwd-d285cc80-aaaa1111', 'repo', 'active', '/w/a', '111'),
      mk('cwd-d285cc80-bbbb2222', 'repo', 'active', '/w/a', '222'),
      mk('cwd-11112222-cccc3333', 'solo', 'active', '/w/b', '333'),
    ], branchOf, now)
    expect(out).toContain('• <#111> · active · `aaaa1111` · `main` · ')
    expect(out).toContain('• <#222> · active · `bbbb2222` · `main` · ')
    expect(out).toContain('• <#333> · active · `feat/x_y` · ')
    expect(out).not.toContain('cccc3333')
  })

  test('empty registry', () => {
    expect(formatList([], branchOf, now)).toBe('no sessions')
  })
})

function threadBot(fail = false) {
  const deleted: string[] = []
  const deletedMessages: string[] = []
  const bot = {
    deleteSessionThread: async (threadId: string) => { deleted.push(threadId); return !fail },
    deleteSessionsMessage: async (id: string) => { deletedMessages.push(id); return true },
    scanSessionsChannel: async () => ({
      botId: 'bot',
      threads: [{ id: 't-live', ownerId: 'bot' }, { id: 't-orphan', ownerId: 'bot' }, { id: 't-human', ownerId: 'u9' }],
      messages: [
        { id: 'm-notice', type: MessageType.ThreadCreated, authorId: 'bot' },
        { id: 'm-online', type: MessageType.Default, authorId: 'bot' },
        { id: 'm-human', type: MessageType.ThreadCreated, authorId: 'u9' },
      ],
    }),
  }
  return { bot, deleted, deletedMessages }
}

describe('prune and kill delete threads', () => {
  test('prune deletes the threads of the dormant entries it drops, nothing else', async () => {
    registry.register({ sessionId: 'p1', label: 'gone', cwd: '/x/gone', pid: 1, threadId: 'tp1' })
    registry.register({ sessionId: 'p2', label: 'live', cwd: '/x/live', pid: 1, threadId: 'tp2' })
    registry.markDormant('p1')
    const { bot, deleted } = threadBot()
    expect(await handleControlDM('prune', 'u', bot as never)).toBe('removed 1 dormant + their threads: `gone` p1')
    expect(deleted).toEqual(['tp1'])
    expect(registry.get('p1')).toBeNull()
    expect(registry.get('p2')?.state).toBe('active')
    registry.delete('p2')
  })

  test('kill drops the entry and deletes its thread, and says so when Discord refuses', async () => {
    registry.register({ sessionId: 'k1', label: 'doomed', cwd: '/x/doomed', pid: 1, threadId: 'tk1' })
    const { bot, deleted } = threadBot(true)
    const out = await handleControlDM('kill doomed', 'u', bot as never)
    expect(out).toContain('deleted `doomed` (k1) + its thread')
    expect(out).toContain('1 could not be deleted')
    expect(deleted).toEqual(['tk1'])
    expect(registry.get('k1')).toBeNull()
  })
})

describe('tidy', () => {
  test('tidyPlan picks bot threads no entry owns and bot thread notices only', () => {
    const { threads, notices } = tidyPlan(
      [{ id: 't-live', ownerId: 'bot' }, { id: 't-orphan', ownerId: 'bot' }, { id: 't-human', ownerId: 'u9' }],
      [
        { id: 'm-notice', type: MessageType.ThreadCreated, authorId: 'bot' },
        { id: 'm-online', type: MessageType.Default, authorId: 'bot' },
        { id: 'm-human', type: MessageType.ThreadCreated, authorId: 'u9' },
      ],
      [{ sessionId: 's', label: 'l', cwd: '/x', pid: 1, threadId: 't-live', registeredAt: 0, lastHeartbeat: 0, state: 'dormant' }],
      'bot',
    )
    expect(threads.map(t => t.id)).toEqual(['t-orphan'])
    expect(notices.map(m => m.id)).toEqual(['m-notice'])
  })

  test('tidy lists, tidy --yes deletes', async () => {
    registry.register({ sessionId: 'ty1', label: 'live', cwd: '/x/live', pid: 1, threadId: 't-live' })
    const { bot, deleted, deletedMessages } = threadBot()
    const dry = await handleControlDM('tidy', 'u', bot as never)
    expect(dry).toContain('tidy would delete 1 thread(s) no session owns and 1 "started a thread" notice(s)')
    expect(dry).toContain('• <#t-orphan>')
    expect(dry).not.toContain('t-live')
    expect(deleted).toEqual([])
    expect(await handleControlDM('tidy --yes', 'u', bot as never)).toBe('deleted 1 thread(s) and 1 notice(s)')
    expect(deleted).toEqual(['t-orphan'])
    expect(deletedMessages).toEqual(['m-notice'])
    registry.delete('ty1')
  })
})

describe('send', () => {
  test('posts into the thread and hands the text to the session', async () => {
    registry.register({ sessionId: 's2', label: 'kai', cwd: '/x/kai', pid: 1, threadId: 't2' })
    const posted: string[] = []
    const bot = { sendToThread: async (_t: string, text: string) => { posted.push(text); return { ids: ['m1'] } } }
    expect(await handleControlDM('send kai run the\ntests', 'u1', bot as never, 'bryan')).toBe('→ `kai`')
    expect(posted).toEqual(['run the\ntests'])
    expect(registry.recent('s2', 5)).toEqual([
      expect.objectContaining({ kind: 'message', message_id: 'm1', chat_id: 't2', user: 'bryan', user_id: 'u1', content: 'run the\ntests' }),
    ])
    registry.markDormant('s2')
    expect(await handleControlDM('send kai hello', 'u1', bot as never, 'bryan')).toContain('dormant')
    registry.delete('s2')
  })
  test('no text is a usage error, nothing posted', async () => {
    registry.register({ sessionId: 's3', label: 'kai', cwd: '/x/kai', pid: 1, threadId: 't3' })
    const posted: string[] = []
    const bot = { sendToThread: async (_t: string, text: string) => { posted.push(text); return { ids: ['m1'] } } }
    expect(await handleControlDM('send kai', 'u1', bot as never)).toContain('usage:')
    expect(posted).toEqual([])
    registry.delete('s3')
  })
})

describe('pickSession', () => {
  const mk = (sessionId: string, label: string, state: 'active' | 'dormant') =>
    ({ sessionId, label, state, cwd: '/x', pid: 1, threadId: 't', registeredAt: 0, lastHeartbeat: 0 })
  const old = mk('cwd-d285cc80-aaaa1111', 'claude-code-config', 'dormant')
  const live = mk('cwd-d285cc80-bbbb2222', 'claude-code-config', 'active')

  test('shared label resolves to the one active session', () => {
    expect(pickSession([old, live], 'claude-code-config')).toBe(live)
  })

  test('short id (the random tail) picks the dormant one explicitly', () => {
    expect(pickSession([old, live], 'aaaa1111')).toBe(old)
    expect(pickSession([old, live], 'aaaa')).toBe(old)
  })

  test('the shared cwd prefix is ambiguous, not a match', () => {
    expect(pickSession([old, live], 'cwd-d285cc80')).toContain('matches 2 sessions')
  })

  test('two active sessions under one label refuse and list ids', () => {
    const live2 = mk('cwd-d285cc80-cccc3333', 'claude-code-config', 'active')
    const r = pickSession([old, live, live2], 'claude-code-config')
    expect(typeof r).toBe('string')
    expect(r as string).toContain('`bbbb2222`')
    expect(r as string).toContain('`cccc3333`')
    expect(r as string).not.toContain('aaaa1111')
  })

  test('only dormant duplicates still refuse', () => {
    const old2 = mk('cwd-d285cc80-dddd4444', 'claude-code-config', 'dormant')
    expect(pickSession([old, old2], 'claude-code-config')).toContain('matches 2 sessions')
  })

  test('unknown key and too-short prefix', () => {
    expect(pickSession([old, live], 'nope')).toBe('no session matching `nope`')
    expect(pickSession([old, live], 'aaa')).toBe('no session matching `aaa`')
  })
})
