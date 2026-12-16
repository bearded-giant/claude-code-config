import { describe, expect, test } from 'bun:test'
import { parentArgv, startedAsChannel } from './channel.ts'

describe('startedAsChannel', () => {
  test('dclaude loads the server as a channel', () => {
    expect(startedAsChannel(['claude', '--dangerously-load-development-channels', 'server:discord', '--resume', 'x'])).toBe(true)
  })

  test('mcp list, a plain run, and a lookalike token do not', () => {
    expect(startedAsChannel(['claude', 'mcp', 'list'])).toBe(false)
    expect(startedAsChannel(['claude', '--model', 'opus'])).toBe(false)
    expect(startedAsChannel(['claude', 'server:discord-old'])).toBe(false)
  })

  test('parentArgv reads a real process and comes back empty for a gone one', () => {
    expect(parentArgv(process.pid).join(' ')).toContain('bun')
    expect(parentArgv(2 ** 22 + 12345)).toEqual([])
  })
})
