import { ActionRowBuilder, ButtonBuilder, ButtonStyle, StringSelectMenuBuilder } from 'discord.js'
import type { MenuView } from './thread-commands.ts'

const BUTTONS: [string, string][] = [['Up', '↑'], ['Down', '↓'], ['Enter', 'enter'], ['Escape', 'esc']]

export function menuComponents(menu: MenuView | null, sessionId: string) {
  if (!menu) return []
  const seen = new Set<string>()
  const options = menu.items
    .filter(i => i.key && !seen.has(i.key) && seen.add(i.key))
    .slice(0, 25)
    .map(i => ({ label: i.label.slice(0, 100), value: i.key.slice(0, 100), default: i.key === menu.selected }))
  const rows: ActionRowBuilder<StringSelectMenuBuilder | ButtonBuilder>[] = []
  if (options.length) {
    rows.push(new ActionRowBuilder<StringSelectMenuBuilder>().addComponents(
      new StringSelectMenuBuilder().setCustomId(`menu:pick:${sessionId}`).setPlaceholder('pick a row').addOptions(options),
    ))
  }
  rows.push(new ActionRowBuilder<ButtonBuilder>().addComponents(
    ...BUTTONS.map(([key, label]) =>
      new ButtonBuilder().setCustomId(`menu:key:${sessionId}:${key}`).setLabel(label).setStyle(key === 'Enter' ? ButtonStyle.Primary : ButtonStyle.Secondary)),
    new ButtonBuilder().setCustomId(`menu:refresh:${sessionId}`).setLabel('refresh').setStyle(ButtonStyle.Secondary),
  ))
  return rows
}

export function parseMenuId(id: string): { kind: 'key' | 'pick' | 'refresh'; sessionId: string; arg: string } | null {
  const m = /^menu:(key|pick|refresh):([^:]+)(?::(\w+))?$/.exec(id)
  return m ? { kind: m[1] as 'key' | 'pick' | 'refresh', sessionId: m[2]!, arg: m[3] ?? '' } : null
}
