import { spawn, spawnSync } from 'child_process'

export const AUTH_RESOURCE = process.env.TWINGATE_AUTH_RESOURCE ?? 'prod'
const CHECK_MS = parseInt(process.env.TWINGATE_CHECK_MS ?? '300000', 10)
const RENOTIFY_MS = 6 * 3_600_000

export type TwingateState = { state: string; url: string | null; locked: boolean }

// `twingate status` glues its first word to the notice after it ("onlineA resource you attempted ...");
// the watched resource reads blank after a client restart and Pending once tried, both locked
export function parseStatus(status: string, resources: string, resource = AUTH_RESOURCE): TwingateState {
  const locked = resources.split('\n').some(line => {
    const cols = line.split('\t').map(c => c.trim())
    return cols[0] === resource && !cols.at(-1)?.startsWith('Auth expires')
  })
  return {
    state: status.match(/^[a-z-]+/)?.[0] ?? 'unknown',
    url: status.match(/https:\/\/\S+/)?.[0] ?? null,
    locked,
  }
}

export function shouldNotify(url: string | null, lastUrl: string | null, lastSent: number, now: number): boolean {
  return !!url && url !== lastUrl && now - lastSent >= RENOTIFY_MS
}

export function describeTwingate(s: TwingateState | null): string {
  if (!s) return 'twingate is not installed on the box'
  if (s.url) {
    const what = s.state === 'online' ? `resource \`${AUTH_RESOURCE}\`` : 'session login'
    return `Twingate on the box needs a sign-in (${what}). Open <${s.url}> in any browser, or run \`scripts/devbox-auth.sh twingate\` on the laptop. The link lives a few minutes; if it reports a session error, DM \`twingate\` for a fresh one.`
  }
  if (s.locked) return `twingate: ${s.state}, \`${AUTH_RESOURCE}\` locked; no sign-in link yet, ask again in a few seconds`
  return `twingate: ${s.state}`
}

function twingate(args: string[]): string | null {
  const r = spawnSync('twingate', args, { encoding: 'utf8', timeout: 10_000 })
  return r.error ? null : (r.stdout ?? '')
}

function read(): TwingateState | null {
  const status = twingate(['status'])
  if (status === null) return null
  return parseStatus(status, status.startsWith('online') ? (twingate(['resources']) ?? '') : '')
}

// a locked resource shows no link until `twingate auth` asks for one; the CLI only waits, so it can be cut off
export async function checkTwingate(): Promise<TwingateState | null> {
  const s = read()
  if (!s || s.url || !s.locked || s.state !== 'online') return s
  spawn('timeout', ['30', 'twingate', 'auth', AUTH_RESOURCE], { detached: true, stdio: 'ignore' }).unref()
  await Bun.sleep(3_000)
  return read()
}

export function startTwingateWatch(notify: (text: string) => Promise<void>): void {
  if (!CHECK_MS) return
  let lastUrl: string | null = null
  let lastSent = 0
  setInterval(async () => {
    const s = await checkTwingate()
    if (!s?.url) { lastUrl = null; return }
    if (!shouldNotify(s.url, lastUrl, lastSent, Date.now())) return
    try {
      await notify(describeTwingate(s))
      lastUrl = s.url
      lastSent = Date.now()
    } catch (err) {
      process.stderr.write(`daemon: twingate sign-in DM failed: ${err}\n`)
    }
  }, CHECK_MS).unref()
}

if (import.meta.main) console.log(JSON.stringify(await checkTwingate()))
