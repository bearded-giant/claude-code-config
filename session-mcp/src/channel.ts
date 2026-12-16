import { spawnSync } from 'child_process'
import { readFileSync } from 'fs'

export function parentArgv(ppid = process.ppid): string[] {
  try {
    return readFileSync(`/proc/${ppid}/cmdline`, 'utf8').split('\0').filter(Boolean)
  } catch {
    const r = spawnSync('ps', ['-o', 'args=', '-p', String(ppid)], { encoding: 'utf8' })
    return r.status === 0 ? r.stdout.trim().split(/\s+/) : []
  }
}

export const startedAsChannel = (argv: string[]) => argv.includes('server:discord')
