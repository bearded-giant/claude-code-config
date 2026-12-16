import { describe, expect, test } from 'bun:test'
import { menuComponents, parseMenuId } from './menu-ui.ts'

const view = {
  items: [
    { key: 'viewtools', label: 'View tools' },
    { key: 'reconnect', label: 'Reconnect' },
    { key: 'reconnect', label: 'Reconnect' },
    { key: '', label: '⎯⎯' },
    { key: 'back', label: 'Back' },
  ],
  selected: 'reconnect',
}

describe('menuComponents', () => {
  test('no menu, no controls', () => {
    expect(menuComponents(null, 's1')).toEqual([])
  })

  test('a dropdown of unique rows with the pointer row preselected, then the key buttons', () => {
    const [select, buttons] = menuComponents(view, 'cwd-abc-123').map(r => r.toJSON()) as any[]
    const menu = select.components[0]
    expect(menu.custom_id).toBe('menu:pick:cwd-abc-123')
    expect(menu.options.map((o: any) => o.value)).toEqual(['viewtools', 'reconnect', 'back'])
    expect(menu.options.find((o: any) => o.default)?.value).toBe('reconnect')
    expect(buttons.components.map((b: any) => b.custom_id)).toEqual([
      'menu:key:cwd-abc-123:Up', 'menu:key:cwd-abc-123:Down', 'menu:key:cwd-abc-123:Enter', 'menu:key:cwd-abc-123:Escape', 'menu:refresh:cwd-abc-123',
    ])
  })

  test('discord caps a dropdown at 25 options', () => {
    const many = { items: Array.from({ length: 40 }, (_, i) => ({ key: `k${i}`, label: `row ${i}` })), selected: 'k0' }
    const [select] = menuComponents(many, 's').map(r => r.toJSON()) as any[]
    expect(select.components[0].options).toHaveLength(25)
  })

  test('custom ids parse back, and foreign ids do not', () => {
    expect(parseMenuId('menu:key:cwd-abc-123:Down')).toEqual({ kind: 'key', sessionId: 'cwd-abc-123', arg: 'Down' })
    expect(parseMenuId('menu:pick:cwd-abc-123')).toEqual({ kind: 'pick', sessionId: 'cwd-abc-123', arg: '' })
    expect(parseMenuId('perm:allow:xyz')).toBeNull()
  })
})
