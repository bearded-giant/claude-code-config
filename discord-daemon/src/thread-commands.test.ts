import { describe, expect, test } from 'bun:test'
import { authHint, callbackPort, configuredServers, countSignIns, extractUrls, signInFailures, formatScreen, formatUsage, menuKey, menuRefusal, parseMenu, parseThreadCommand, pickItem, runThreadCommand } from './thread-commands.ts'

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

describe('keys', () => {
  test('named keys map to tmux names', () => {
    expect(parseThreadCommand('!keys up Down enter esc tab space bs pgup PgDn left right')).toEqual({
      kind: 'keys',
      keys: [['Up'], ['Down'], ['Enter'], ['Escape'], ['Tab'], ['Space'], ['BSpace'], ['PPage'], ['NPage'], ['Left'], ['Right']],
    })
  })

  test('quoted text, digits and single letters are typed literally', () => {
    expect(parseThreadCommand('/keys "some text" enter')).toEqual({ kind: 'keys', keys: [['-l', '--', 'some text'], ['Enter']] })
    expect(parseThreadCommand('!keys 12 y Y')).toEqual({ kind: 'keys', keys: [['-l', '--', '12'], ['-l', '--', 'y'], ['-l', '--', 'Y']] })
  })

  test('phone curly quotes count as quotes', () => {
    expect(parseThreadCommand('!keys “-x http://a b” enter')).toEqual({ kind: 'keys', keys: [['-l', '--', '-x http://a b'], ['Enter']] })
  })

  test('unknown tokens are refused with the valid list', () => {
    const cmd = parseThreadCommand('!keys down escape')
    expect(cmd?.kind).toBe('invalid')
    const reason = cmd?.kind === 'invalid' ? cmd.reason : ''
    expect(reason).toContain('unknown key `escape`')
    expect(reason).toContain('up, down, left, right, enter, esc, tab, space, bs, pgup, pgdn')
    expect(parseThreadCommand('!keys ab')?.kind).toBe('invalid')
    expect(parseThreadCommand('!keys "unclosed')?.kind).toBe('invalid')
  })

  test('no tokens is refused', () => {
    const cmd = parseThreadCommand('!keys')
    expect(cmd?.kind === 'invalid' && cmd.reason).toContain('nothing to send')
  })
})

describe('screen and callback', () => {
  test('screen takes either prefix', () => {
    expect(parseThreadCommand('!screen')).toEqual({ kind: 'screen' })
    expect(parseThreadCommand('/Screen')).toEqual({ kind: 'screen' })
  })

  test('callback accepts loopback with a port', () => {
    expect(parseThreadCommand('!callback http://localhost:54321/callback?code=abc&state=xyz')).toEqual({
      kind: 'callback',
      url: 'http://localhost:54321/callback?code=abc&state=xyz',
    })
    expect(parseThreadCommand('/callback http://127.0.0.1:3118/callback?code=a')).toEqual({ kind: 'callback', url: 'http://127.0.0.1:3118/callback?code=a' })
    expect(parseThreadCommand('!callback <http://localhost:9/callback?code=a>')).toEqual({ kind: 'callback', url: 'http://localhost:9/callback?code=a' })
  })

  test('callback refuses anything else', () => {
    for (const url of [
      'https://localhost:5/callback',
      'http://localhost/callback',
      'http://example.com:8080/callback',
      'http://localhost:80@evil.com:9/callback',
      'http://user:pw@localhost:9/callback',
      'http://127.0.0.2:5/callback',
      'http://localhost.evil.com:5/callback',
      'file:///etc/passwd',
      'not a url',
      '',
    ]) {
      expect(parseThreadCommand(`!callback ${url}`)?.kind).toBe('invalid')
    }
  })

  test('invalid and blocked replies never reach tmux', () => {
    const sess = { sessionId: 'none', label: 'none' }
    expect(runThreadCommand({ kind: 'invalid', reason: 'nope' }, sess, () => {})).toBe('nope')
    expect(runThreadCommand({ kind: 'blocked', name: 'exit' }, sess, () => {})).toContain('tmux-only')
  })
})

describe('extractUrls', () => {
  test('finds urls inside dialog borders and drops trailing punctuation', () => {
    expect(extractUrls(['│ Open https://auth.example.com/authorize?a=1. │', 'see (https://x.dev/p)'])).toEqual([
      'https://auth.example.com/authorize?a=1',
      'https://x.dev/p',
    ])
  })

  test('rejoins a url the app wrapped across lines', () => {
    expect(extractUrls([
      '│ https://auth.example.com/authorize?client_id=abc │',
      '│ def&state=xyz                                     │',
      '│ Press Enter to continue                           │',
    ])).toEqual(['https://auth.example.com/authorize?client_id=abcdef&state=xyz'])
  })

  test('a url mid-line or a new url on the next line stays separate', () => {
    expect(extractUrls(['go to https://a.dev/x now', 'tail', 'https://b.dev/1', 'https://b.dev/2'])).toEqual([
      'https://a.dev/x',
      'https://b.dev/1',
      'https://b.dev/2',
    ])
  })

  test('dedupes', () => {
    expect(extractUrls(['https://a.dev', 'x https://a.dev y'])).toEqual(['https://a.dev'])
  })
})

describe('formatScreen', () => {
  test('strips ansi, trims and collapses blank lines, fences the screen', () => {
    expect(formatScreen('\n\n\x1b[1mMCP servers\x1b[0m\n\n\n\n❯ 1. github   \n\n\n')).toBe('```\nMCP servers\n\n❯ 1. github\n```')
  })

  test('keeps the last lines under the discord cap', () => {
    const raw = Array.from({ length: 200 }, (_, i) => `line ${i} ${'x'.repeat(40)}`).join('\n')
    const out = formatScreen(raw, 'callback answered 200')
    expect(out.length).toBeLessThanOrEqual(2000)
    expect(out.startsWith('callback answered 200\n```\n')).toBe(true)
    expect(out).toContain('line 199 ')
    expect(out).not.toContain('line 0 ')
  })

  test('a url survives even when its line is trimmed off the top', () => {
    const url = `https://auth.example.com/authorize?state=${'s'.repeat(300)}`
    const raw = [url, ...Array.from({ length: 200 }, (_, i) => `row ${i} ${'y'.repeat(40)}`)].join('\n')
    const out = formatScreen(raw)
    expect(out.length).toBeLessThanOrEqual(2000)
    expect(out.startsWith(`<${url}>\n\`\`\`\n`)).toBe(true)
    expect(out.split('```')[1]).not.toContain(url)
  })

  test('a fence inside the pane cannot close the block, a long line cannot blank it', () => {
    expect(formatScreen('a ``` b')).toBe("```\na ''' b\n```")
    const out = formatScreen(`top\n${'z'.repeat(5000)}`)
    expect(out.length).toBeLessThanOrEqual(2000)
    expect(out).toContain('top')
  })

  test('blank pane says so', () => {
    expect(formatScreen('\n\n  \n')).toBe('(the pane is blank)')
  })
})

const MCP_LIST = `  some transcript line above
────────────────────────────────────────────────────────────
  7 servers
    User MCPs (/home/u/.claude.json)
  ❯ ✔ discord                    5 tools
    ✔ doit                       29 tools
    Plugin MCPs (/plugin to manage)
    ✔ easel                      1 tool
    ⚠ plugin:kai:atlassian       needs sign-in
    … plugin:kai:dba-mcp-prod    reconnecting (3/3)…
  Learn more: https://code.claude.com/docs/en/mcp
  ↑/↓ to navigate · enter to view · esc to close`

const MCP_DETAIL = `▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔
  neon
  MCP server
  Status:        △ needs authentication
  Capabilities:  none
  ❯ Authenticate
    Clear authentication
    Reconnect
    Back
  ↑/↓ to navigate · enter to select · esc to go back`

describe('menus', () => {
  test('!key is an alias for !keys', () => {
    expect(parseThreadCommand('!key down')).toEqual({ kind: 'keys', keys: [['Down']] })
  })

  test('bare key names send that key, with an optional count', () => {
    expect(parseThreadCommand('!down')).toEqual({ kind: 'keys', keys: [['Down']] })
    expect(parseThreadCommand('!up 3')).toEqual({ kind: 'keys', keys: [['Up'], ['Up'], ['Up']] })
    expect(parseThreadCommand('!esc')).toEqual({ kind: 'keys', keys: [['Escape']] })
    expect(parseThreadCommand('!down here')).toEqual({ kind: 'slash', line: '/down here' })
  })

  test('parseMenu finds the pointer and the rows in its column, not the details above', () => {
    const lines = MCP_DETAIL.split('\n')
    const m = parseMenu(lines)!
    expect(m.start).toBe(1)
    expect(lines[m.pointer]).toContain('Authenticate')
    expect(m.items.map(i => i.label)).toEqual(['Authenticate', 'Clear authentication', 'Reconnect', 'Back'])
  })

  test('parseMenu keeps headers in the column; picking steps past them', () => {
    const m = parseMenu(MCP_LIST.split('\n'))!
    expect(m.items.map(i => menuKey(i.label))).toEqual(['usermcpshomeuclaudejson', 'discord', 'doit', 'pluginmcpsplugintomanage', 'easel', 'plugin:kai:atlassian', 'plugin:kai:dbamcpprod'])
  })

  test('no footer or no pointer means no menu', () => {
    expect(parseMenu(['❯ typed prompt text', 'bypass permissions on'])).toBeNull()
    expect(parseMenu(['  Status: ok', '  enter to select'])).toBeNull()
  })

  test('pickItem matches names, shared prefixes, and the last plugin segment', () => {
    const detail = ['Authenticate', 'Clear authentication', 'Reconnect', 'Back']
    expect(pickItem(detail, 'reconnect')).toBe(2)
    expect(pickItem(detail, 'authorize')).toBe(0)
    expect(pickItem(detail, 'back')).toBe(3)
    const list = parseMenu(MCP_LIST.split('\n'))!.items.map(i => i.label)
    expect(list[pickItem(list, 'atlassian') as number]).toContain('plugin:kai:atlassian')
    expect(list[pickItem(list, 'doit') as number]).toContain('doit')
  })

  test('pickItem refuses unknown and ambiguous names', () => {
    expect(pickItem(['Reconnect', 'Re-authenticate'], 're')).toContain('matches')
    expect(pickItem(['View tools', 'Reconnect'], 'compact')).toContain('no item like')
  })

  test('a refusal shows which menu is open', () => {
    const out = menuRefusal(MCP_DETAIL.split('\n'), '/mcp', 'no item like `mcp`')
    expect(out.startsWith('a menu is open, so `/mcp` was not typed: no item like `mcp`.')).toBe(true)
    expect(out).toContain('  neon\n  MCP server')
    expect(out).toContain('❯ Authenticate')
    expect(out.length).toBeLessThanOrEqual(2000)
  })

  test('the screen echo shows only the dialog while a menu is open', () => {
    const out = formatScreen(MCP_LIST)
    expect(out).not.toContain('some transcript line above')
    expect(out).toContain('❯ ✔ discord')
  })
})

describe('authHint', () => {
  const link = 'https://auth.example.test/authorize?client_id=x&redirect_uri=http%3A%2F%2Flocalhost%3A50970%2Fcallback&state=s'

  test('a sign-in link with a localhost redirect gets the callback hint', () => {
    const hint = authHint([link])
    expect(hint).toContain('`localhost:50970`')
    expect(hint).toContain('`!callback <that address>`')
    expect(hint).toContain('`ssh -N -L 50970:localhost:50970 devbox`')
  })

  test('other links get none', () => {
    expect(authHint(['https://code.claude.com/docs/en/mcp', 'not a url'])).toBe('')
  })

  test('the screen echo carries it above the link', () => {
    const out = formatScreen(`  Opening the sign-in page:\n  ${link}\n  Waiting for the browser...`)
    expect(out.indexOf('!callback')).toBeLessThan(out.indexOf(`<${link}>`))
  })
})

describe('mcp sign-in helpers', () => {
  const link = 'https://auth.example.test/authorize?client_id=x&redirect_uri=http%3A%2F%2Flocalhost%3A50970%2Fcallback&state=s'

  test('callbackPort reads a localhost redirect and nothing else', () => {
    expect(callbackPort(link)).toBe('50970')
    expect(callbackPort('https://auth.example.test/authorize?redirect_uri=https%3A%2F%2Fapp.test%2Fcb')).toBe('')
    expect(callbackPort('not a url')).toBe('')
  })

  test('countSignIns counts only that server, so an old line on screen is a baseline', () => {
    const raw = '❯ /mcp\n  ⎿  Signed in and connected to plugin:kai:watchtower.\n  ⎿  Signed in and connected to reportslayer.\n'
    expect(countSignIns(raw, 'watchtower')).toBe(1)
    expect(countSignIns(raw, 'atlassian')).toBe(0)
    expect(countSignIns(raw + '  ⎿  Signed in and connected to plugin:kai:watchtower.\n', 'watchtower')).toBe(2)
  })

  test('signInFailures counts result lines, not transcript text', () => {
    expect(signInFailures('  ⎿  Authentication failed: invalid_grant')).toEqual(['⎿  Authentication failed: invalid_grant'])
    expect(signInFailures('  ✘ Client authentication failed')).toEqual(['✘ Client authentication failed'])
    expect(signInFailures('  the browser lands on a failed localhost page after sign-in')).toEqual([])
    expect(signInFailures('  ⎿  Signed in and connected to x.')).toEqual([])
  })
})

describe('configuredServers', () => {
  test('user and project servers, deduped; bad json is empty', () => {
    const raw = JSON.stringify({ mcpServers: { 'slayer-staff': {}, doit: {} }, projects: { '/a': { mcpServers: { vercel: {}, doit: {} } }, '/b': {} } })
    expect(configuredServers(raw).sort()).toEqual(['doit', 'slayer-staff', 'vercel'])
    expect(configuredServers('not json')).toEqual([])
  })
})
