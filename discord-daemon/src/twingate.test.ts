import { describe, expect, test } from 'bun:test'
import { describeTwingate, parseStatus, shouldNotify } from './twingate.ts'

const LINK = 'https://recharge.okta.com/oauth2/v1/authorize?client_id=x&redirect_uri=https%3A%2F%2Foauth.twingate.com%2Fcallback&state=abc'
const LOCKED_STATUS = `onlineA resource you attempted to access requires additional authentication.\nOpen the following URL to authorize access to the resource:\n\n${LINK}`
const RESOURCES = [
  'RESOURCE NAME                                    \tADDRESS        \tALIAS\tAUTH STATUS',
  'prod                                             \t10.1.0.0/16    \t-    \tPending',
  'prod-2                                           \t10.2.0.0/16    \t-    \t',
  'kibana-prod                                      \t*-prod.kb      \t-    \tAuth expires in 4 days',
].join('\n')

describe('parseStatus', () => {
  test('resource sign-in glued to the state word', () => {
    expect(parseStatus(LOCKED_STATUS, RESOURCES, 'prod')).toEqual({ state: 'online', url: LINK, locked: true })
  })
  test('signed-in, blank after a restart, missing, and plain states', () => {
    expect(parseStatus('online', RESOURCES.replace('Pending', 'Auth expires in 4 days'), 'prod').locked).toBe(false)
    expect(parseStatus('online', RESOURCES.replace('Pending', ''), 'prod').locked).toBe(true)
    expect(parseStatus('online', RESOURCES, 'absent').locked).toBe(false)
    expect(parseStatus('not-running', '', 'prod')).toEqual({ state: 'not-running', url: null, locked: false })
  })
  test('session login', () => {
    expect(parseStatus(`authenticating\n${LINK}\n`, '', 'prod')).toEqual({ state: 'authenticating', url: LINK, locked: false })
  })
})

describe('shouldNotify', () => {
  test('a new link once, then not again within six hours', () => {
    const t = Date.now()
    expect(shouldNotify(LINK, null, 0, t)).toBe(true)
    expect(shouldNotify(LINK, LINK, 0, t)).toBe(false)
    expect(shouldNotify(`${LINK}2`, LINK, t, t + 3_600_000)).toBe(false)
    expect(shouldNotify(`${LINK}2`, LINK, t, t + 6 * 3_600_000)).toBe(true)
    expect(shouldNotify(null, LINK, 0, t)).toBe(false)
  })
})

describe('describeTwingate', () => {
  test('link wrapped so Discord shows no preview, kind named', () => {
    expect(describeTwingate({ state: 'online', url: LINK, locked: true })).toContain(`<${LINK}>`)
    expect(describeTwingate({ state: 'online', url: LINK, locked: true })).toContain('resource `prod`')
    expect(describeTwingate({ state: 'authenticating', url: LINK, locked: false })).toContain('session login')
    expect(describeTwingate({ state: 'online', url: null, locked: false })).toBe('twingate: online')
    expect(describeTwingate(null)).toBe('twingate is not installed on the box')
  })
})
