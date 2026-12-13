import { describe, expect, test } from 'bun:test'
import { formatUsage, parseThreadCommand } from './thread-commands.ts'

describe('parseThreadCommand', () => {
  test('slash command with args becomes one line', () => {
    expect(parseThreadCommand('/wrap I have to drop\nback in an hour')).toEqual({ kind: 'slash', line: '/wrap I have to drop back in an hour' })
  })

  test('bang prefix works when discord eats the slash', () => {
    expect(parseThreadCommand('!compact next: tests')).toEqual({ kind: 'slash', line: '/compact next: tests' })
  })

  test('plugin-scoped names pass through', () => {
    expect(parseThreadCommand('/caveman:caveman')).toEqual({ kind: 'slash', line: '/caveman:caveman' })
  })

  test('restart is the daemon, with --force', () => {
    expect(parseThreadCommand('/restart')).toEqual({ kind: 'restart', force: false })
    expect(parseThreadCommand('!Restart --force')).toEqual({ kind: 'restart', force: true })
  })

  test('exit and quit are refused', () => {
    expect(parseThreadCommand('/exit')).toEqual({ kind: 'blocked', name: 'exit' })
    expect(parseThreadCommand('/quit now')).toEqual({ kind: 'blocked', name: 'quit' })
  })

  test('paths and plain text are messages', () => {
    expect(parseThreadCommand('/Users/bryan/dev/x is broken')).toBeNull()
    expect(parseThreadCommand('restart please')).toBeNull()
    expect(parseThreadCommand('1')).toBeNull()
    expect(parseThreadCommand('/ wrap')).toBeNull()
  })
})

describe('usage', () => {
  test('/usage is answered by the daemon, not typed into claude', () => {
    expect(parseThreadCommand('/usage')).toEqual({ kind: 'usage' })
    expect(parseThreadCommand('!usage')).toEqual({ kind: 'usage' })
  })

  test('formats the statusline lines plus context, cost and limits', () => {
    const out = formatUsage({
      ts: 1000,
      lines: ['[E] │ opus │ ◑ 62%', '5h ◔ 31% │ 7d ◑ 48%'],
      context_window: { used_percentage: 23, context_window_size: 1_000_000 },
      cost: { total_cost_usd: 15.996 },
      rate_limits: { five_hour: { used_percentage: 31.4 } },
    }, 1012)
    expect(out).toContain('(12s ago)')
    expect(out).toContain('5h ◔ 31% │ 7d ◑ 48%')
    expect(out).toContain('context 23% of 1M · session $16.00 · 5h 31%')
  })

  test('old snapshot says stale, missing one says why', () => {
    expect(formatUsage({ ts: 0, lines: ['x'] }, 600)).toContain('stale: 10 min old')
    expect(formatUsage(null)).toContain('no statusline snapshot')
  })
})
