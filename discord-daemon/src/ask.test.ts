import { describe, expect, test } from 'bun:test'
import { answerKeys, canAutoAnswer, formatAsk, type Question } from './ask.ts'

const q: Question = {
  question: 'Pick a color?',
  header: 'Color',
  options: [{ label: 'Red', description: 'warm' }, { label: 'Green' }, { label: 'Blue' }],
}

describe('answerKeys', () => {
  test('an option number selects it', () => {
    expect(answerKeys(' 2 ', 3)).toEqual([['2']])
  })
  test('anything else goes in as free text', () => {
    expect(answerKeys('purple', 3)).toEqual([['4'], ['-l', 'purple'], ['Enter']])
    expect(answerKeys('7', 3)).toEqual([['4'], ['-l', '7'], ['Enter']])
    expect(answerKeys('0', 3)).toEqual([['4'], ['-l', '0'], ['Enter']])
  })
  test('newlines would submit early, so they fold to spaces', () => {
    expect(answerKeys('dark\n  purple', 3)).toEqual([['4'], ['-l', 'dark purple'], ['Enter']])
  })
})

describe('formatAsk', () => {
  test('one single-select question invites a reply', () => {
    const text = formatAsk([q])
    expect(text).toContain('**Color: Pick a color?**')
    expect(text).toContain('1. Red: warm')
    expect(text).toContain('3. Blue')
    expect(text).toContain('"4. Type something else"')
  })
  test('multi-select or several questions point to tmux', () => {
    expect(canAutoAnswer([{ ...q, multiSelect: true }])).toBe(false)
    expect(canAutoAnswer([q, q])).toBe(false)
    expect(formatAsk([q, q])).toContain('answer in tmux')
  })
})
