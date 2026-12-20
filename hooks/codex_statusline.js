#!/usr/bin/env node
const path = require('node:path');
const readline = require('node:readline');
const { renderTick } = require('./statusline');

const uri = 'ui://claude-code-statusline/footer';
const resource = { name: 'footer', uri, mimeType: 'application/json' };
const tool = {
  name: 'statusline',
  title: 'Claude Code Config',
  description: 'Show the shared model, workspace and usage footer.',
  inputSchema: { type: 'object', properties: {} },
  _meta: { 'openai/ui': { entrypoints: [{ type: 'statusline', resourceUri: uri }] } },
};

function snapshot(state) {
  const thread = state.thread || {};
  const limits = state.account?.rate_limits || [];
  const limit = limits.find(item => item.limit_id === 'codex') || limits[0];
  const quota = {};
  for (const window of [limit?.primary_limit, limit?.secondary_limit]) {
    if (window?.used_percent == null) continue;
    const minutes = window.window_minutes;
    const label = minutes && minutes % 1440 === 0 ? minutes / 1440 + 'd'
      : minutes && minutes % 60 === 0 ? minutes / 60 + 'h'
        : minutes ? minutes + 'm' : window === limit.primary_limit ? '5h' : '7d';
    quota[label] = { remaining_fraction: 1 - window.used_percent / 100, reset_time: window.resets_at };
  }
  const phase = thread.agent?.state;
  const context = thread.usage?.context || {};
  const used = context.used_percentage ?? (context.context_window_size && context.used_tokens != null
    ? context.used_tokens * 100 / context.context_window_size : null);
  return {
    product: 'codex',
    session_id: String(thread.id || '').replace(/[^a-zA-Z0-9_-]/g, '').slice(0, 128),
    model: thread.model || { display_name: 'Codex' },
    cwd: path.resolve(thread.workspace?.cwd || process.cwd()),
    context_window: { ...context, used_percentage: used },
    cost: {
      total_usd: thread.usage?.cost?.total_cost_usd,
      total_credits: thread.usage?.cost?.total_credits,
      input_tokens: thread.usage?.total?.total_input_tokens,
      output_tokens: thread.usage?.total?.output_tokens,
    },
    agent_state: phase === 'ready' ? 'idle' : phase === 'starting' ? 'initializing' : phase,
    tool_confirmation_pending: phase === 'waiting',
    rate_limits: limits,
    quota,
  };
}

const colors = {
  2: 'status-metadata', 31: 'red', 32: 'green', 33: 'yellow', 35: 'magenta', 36: 'cyan',
  37: 'white', '5;31': 'red', '38;5;135': '#af5fff', '38;5;208': '#ff8700', '38;5;75': '#5fafff',
};

function styledLine(line) {
  const children = [];
  let color;
  for (const part of line.split(/(\x1b\[[0-9;]+m)/)) {
    if (part.startsWith('\x1b[')) {
      color = colors[part.slice(2, -1)];
    } else if (part) {
      children.push(color ? { type: 'text', props: { color }, children: [part] } : part);
    }
  }
  return { type: 'text', props: { preserveWhitespace: true }, children };
}

function respond(method, params = {}) {
  switch (method) {
    case 'initialize':
      return {
        protocolVersion: '2025-06-18', capabilities: { tools: {}, resources: {} },
        serverInfo: { name: 'claude-code-statusline', version: '1.0' },
      };
    case 'ping': return {};
    case 'tools/list': return { tools: [tool] };
    case 'tools/call':
      if (params.name !== tool.name) throw new Error('Unknown tool');
      return { content: [{ type: 'text', text: uri }] };
    case 'resources/list': return { resources: [resource] };
    case 'resources/templates/list': return { resourceTemplates: [] };
    case 'resources/read': {
      if (params.uri !== uri) throw new Error('Unknown resource');
      const state = params._meta?.['com.openai/codex-statusline-state'];
      const lines = state?.thread && renderTick(snapshot(state));
      const tree = lines ? { type: 'col', props: { gap: 0 }, children: lines.split('\n').map(styledLine) } : null;
      return { contents: [{ ...resource, text: JSON.stringify(tree) }] };
    }
    default: return undefined;
  }
}

if (require.main === module) {
  readline.createInterface({ input: process.stdin }).on('line', line => {
    const reply = { jsonrpc: '2.0', id: null };
    try {
      const request = JSON.parse(line);
      if (!Object.hasOwn(request, 'id')) return;
      reply.id = request.id;
      reply.result = respond(request.method, request.params);
      if (!reply.result) reply.error = { code: -32601, message: 'Unknown method' };
    } catch (error) {
      reply.error = { code: error instanceof SyntaxError ? -32700 : -32602, message: 'Invalid request' };
    }
    console.log(JSON.stringify(reply));
  });
}

module.exports = { respond, snapshot, styledLine };
