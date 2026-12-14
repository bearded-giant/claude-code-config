import { describe, expect, test } from 'bun:test'
import { formatMirror } from './mirror.ts'

describe('formatMirror', () => {
  test('quotes a terminal prompt line by line', () => {
    expect(formatMirror('user', 'fix the thing\nthen push')).toBe('**terminal:**\n> fix the thing\n> then push')
  })
  test('caps a long prompt', () => {
    const out = formatMirror('user', 'x'.repeat(5000))!
    expect(out.length).toBeLessThan(1900)
    expect(out.endsWith('…')).toBe(true)
  })
  test('passes the reply through and drops empty text', () => {
    expect(formatMirror('assistant', ' done \n')).toBe('done')
    expect(formatMirror('assistant', '  ')).toBeNull()
  })
})
