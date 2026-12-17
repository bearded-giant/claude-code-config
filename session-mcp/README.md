# session-mcp

Claude-side MCP server that proxies Discord tool calls to a remote `discord-daemon`. Drop-in replacement for the bundled `discord` plugin's stdio MCP, but every call goes over HTTP/SSE to a daemon that owns the gateway.

## Tools (same names as bundled plugin)

- `reply` — post to this session's thread
- `react` — emoji on a message
- `edit_message` — bot-authored edit
- `download_attachment` — pull message attachments to inbox
- `fetch_messages` — recent thread history

## Env

| Var | Required | Notes |
|---|---|---|
| `DISCORD_DAEMON_URL` | ✓ | `http://127.0.0.1:7777` (the daemon binds loopback) |
| `DISCORD_DAEMON_TOKEN` | ✓ | matches daemon's `DAEMON_TOKEN` |
| `CLAUDE_SESSION_ID` | optional | persist across restarts to re-use thread |
| `CLAUDE_SESSION_LABEL` | optional | default = `basename(cwd)` |

The server registers with the daemon, and so opens a thread, only when the claude that started it runs with `--dangerously-load-development-channels server:discord`, which is how `dclaude` starts it. Any other claude (`claude mcp list`, a plain run) gets the tools but no thread, since it would never receive the thread's messages.

## settings.json

```json
{
  "mcpServers": {
    "discord": {
      "command": "bun",
      "args": ["run", "/path/to/session-mcp/src/server.ts"],
      "env": {
        "DISCORD_DAEMON_URL": "http://127.0.0.1:7777",
        "DISCORD_DAEMON_TOKEN": "..."
      }
    }
  }
}
```

## Lifecycle

1. On boot → `POST /sessions` to daemon. Daemon hands back the thread for the session's directory, creating one when none exists.
2. Opens SSE on `/sessions/:id/inbox`. Reconnects on drop with exponential backoff.
3. Heartbeat every 30s.
4. On stdin close / SIGTERM → `DELETE /sessions/:id`. Daemon archives thread.

Inbound messages arrive via SSE and are re-emitted as `notifications/claude/channel` events, preserving the existing channel UX in Claude Code.
