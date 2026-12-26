import { spawn } from "node:child_process"
import { realpathSync } from "node:fs"
import { dirname, join } from "node:path"
import { fileURLToPath } from "node:url"

const HOOKS = dirname(realpathSync(fileURLToPath(import.meta.url)))
const ADAPTER = join(HOOKS, "opencode_adapter.py")
const SYNC = join(HOOKS, "..", "scripts", "sync-opencode.py")
const CHANGES = new Set(["shell", "edit", "write", "patch"])
const UNGUARDED = new Set([
  "read",
  "glob",
  "grep",
  "webfetch",
  "websearch",
  "question",
  "skill",
  "subagent",
  "execute",
  "generate_image",
  "list_mcp_resources",
  "read_mcp_resource",
])
const OUTPUT_LIMIT = 8000
const RECORD_LIMIT = 400

// the server's tmux pane is not the client's, so hooks must not see one
function hookEnv() {
  const env = { ...process.env }
  delete env.TMUX
  delete env.TMUX_PANE
  return env
}

function adapter(payload, timeout = 30000) {
  return new Promise((resolve) => {
    let out = ""
    const child = spawn("python3", [ADAPTER], {
      env: hookEnv(),
      stdio: ["pipe", "pipe", "ignore"],
      timeout,
    })
    child.stdout.on("data", (chunk) => (out += chunk))
    child.on("error", () => resolve({}))
    child.on("close", () => {
      try {
        resolve(JSON.parse(out))
      } catch {
        resolve({})
      }
    })
    child.stdin.on("error", () => {})
    child.stdin.end(JSON.stringify(payload))
  })
}

function plain(value) {
  if (value == null) return ""
  if (typeof value === "string") return value.slice(0, OUTPUT_LIMIT)
  const text = value.output ?? value.content ?? value.text ?? value.message
  return (typeof text === "string" ? text : JSON.stringify(value)).slice(0, OUTPUT_LIMIT)
}

function texts(node, found) {
  if (Array.isArray(node)) return node.forEach((item) => texts(item, found))
  if (!node || typeof node !== "object") return
  if (typeof node.type === "string" && node.type.includes("reasoning")) return
  for (const [key, value] of Object.entries(node)) {
    if (key === "text" && typeof value === "string") found.push(value)
    else texts(value, found)
  }
}

// a generated command opens with its own slash line; hooks match on that line alone
function typed(text) {
  const line = text.split("\n", 1)[0]
  return /^\/[\w:-]+/.test(line) && text.length > line.length ? line.trim() : text
}

export default {
  id: "claude-hooks",
  async setup(ctx) {
    const cwd = ctx.location.directory
    const sessions = new Map()
    let current

    spawn("python3", [SYNC, "--from-head", "--quiet"], {
      detached: true,
      stdio: "ignore",
    })
      .on("error", () => {})
      .unref()

    const payload = (event, sessionID, extra) => ({
      hook_event_name: event,
      session_id: sessionID,
      cwd,
      ...extra,
    })
    const context = (result) => result?.hookSpecificOutput?.additionalContext
    const inject = async (sessionID, key, value) => {
      try {
        if (value) await ctx.session.instructions.entry.put({ sessionID, key, value })
        else await ctx.session.instructions.entry.remove({ sessionID, key })
      } catch {}
    }
    const isChild = async (sessionID) => {
      try {
        const info = await ctx.session.get({ sessionID })
        return Boolean(info?.parentID ?? info?.parentSessionID ?? info?.parent)
      } catch {
        return false
      }
    }
    const lastReply = async (sessionID) => {
      try {
        const messages = await ctx.session.context({ sessionID })
        for (let index = messages.length - 1; index >= 0; index--) {
          const message = messages[index]
          if ((message.type ?? message.role) !== "assistant") continue
          const found = []
          texts(message, found)
          if (found.length) return found.join("\n")
        }
      } catch {}
      return ""
    }

    await ctx.session.hook("prompt", async (event) => {
      const sessionID = event.sessionID
      if (!sessionID || (await isChild(sessionID))) return
      current = sessionID
      let state = sessions.get(sessionID)
      if (!state) {
        state = { records: [], blocked: false, turn: false, calls: 0 }
        sessions.set(sessionID, state)
        const started = await adapter(payload("SessionStart", sessionID, { source: "startup" }))
        await inject(sessionID, "claude-session", context(started))
      }
      const prompt = typed(event.prompt?.text ?? "")
      state.records = [{ prompt, at: new Date().toISOString() }]
      state.turn = true
      const result = await adapter(payload("UserPromptSubmit", sessionID, { prompt }))
      await inject(sessionID, "claude-prompt", context(result))
    })

    await ctx.session.hook("context", (event) => {
      if (sessions.has(event.sessionID)) current = event.sessionID
    })

    await ctx.tool.hook("execute.before", async (event) => {
      const sessionID = event.sessionID ?? current
      const state = sessions.get(sessionID)
      if (state) state.pending = { tool: event.tool, input: event.input ?? {} }
      if (!sessionID || UNGUARDED.has(event.tool)) return
      const result = await adapter(
        payload("PreToolUse", sessionID, {
          tool_name: event.tool,
          tool_input: event.input ?? {},
        }),
      )
      const output = result.hookSpecificOutput ?? {}
      if (output.permissionDecision === "deny") {
        throw new Error(output.permissionDecisionReason || "Blocked by a Claude hook")
      }
      if (output.additionalContext) await inject(sessionID, "claude-tool", output.additionalContext)
    })

    await ctx.tool.hook("execute.after", async (event) => {
      const sessionID = event.sessionID ?? current
      const state = sessions.get(sessionID)
      const tool = event.tool ?? state?.pending?.tool
      const input = event.input ?? state?.pending?.input ?? {}
      const output = plain(event.status === "error" ? event.error : event.result)
      if (!sessionID || !tool) return
      if (state && state.records.length < RECORD_LIMIT) {
        state.records.push({ tool, input, output, id: state.calls++, at: new Date().toISOString() })
      }
      if (!CHANGES.has(tool)) return
      const result = await adapter(
        payload("PostToolUse", sessionID, {
          tool_name: tool,
          tool_input: input,
          tool_response: output,
        }),
      )
      if (context(result)) await inject(sessionID, "claude-tool", context(result))
    })

    const controller = new AbortController()
    void (async () => {
      try {
        const events = ctx.event.subscribe({
          types: ["session.idle", "session.execution.succeeded"],
          signal: controller.signal,
        })
        for await (const event of events) {
          const sessionID = event.data?.sessionID ?? event.durable?.aggregateID
          const state = sessions.get(sessionID)
          if (!state?.turn) continue
          state.turn = false
          const result = await adapter(
            payload("Stop", sessionID, {
              transcript: state.records,
              last_assistant_message: await lastReply(sessionID),
              stop_hook_active: state.blocked,
            }),
            60000,
          )
          if (result.decision !== "block" || state.blocked) {
            state.blocked = false
            continue
          }
          state.blocked = true
          state.turn = true
          try {
            await ctx.session.synthetic({ sessionID, text: result.reason })
          } catch {
            await ctx.session.prompt({ sessionID, text: result.reason }).catch(() => {})
          }
        }
      } catch {}
    })()
    return () => controller.abort()
  },
}
