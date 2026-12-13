import { describe, expect, test } from 'bun:test'
import { parseThreadCommand } from './thread-commands.ts'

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
