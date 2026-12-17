import { mcpAuthState, startMcpAuth } from './thread-commands.ts'

const [cmd, pane, server] = process.argv.slice(2)
if (!pane || !server || (cmd !== 'start' && cmd !== 'state')) {
  console.error('usage: bun run src/mcp-auth.ts start|state <tmux-target> <server>')
  process.exit(2)
}
console.log(JSON.stringify(cmd === 'start' ? await startMcpAuth(pane, server) : mcpAuthState(pane, server)))
