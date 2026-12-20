const test = require('node:test');
const assert = require('node:assert/strict');
const { spawnSync } = require('node:child_process');
const { respond, snapshot, styledLine } = require('./codex_statusline');
const { contextGauge, agyQuotaGauges, agyTmuxState } = require('./statusline');

test('Codex uses actual context, reasoning, quotas and waiting state', () => {
  const data = snapshot({
    thread: {
      id: 'sample', agent: { state: 'waiting' }, model: { reasoning_level: 'high' },
      usage: { context: { used_tokens: 200, context_window_size: 1000 } },
    },
    account: { rate_limits: [{ primary_limit: { window_minutes: 300, used_percent: 35 } }] },
  });
  assert.match(contextGauge(data), /80%/);
  assert.match(agyQuotaGauges(data.quota, false)[0], /5h .*35%/);
  assert.equal(agyTmuxState(data).state, 'ask');
  assert.equal(styledLine('\x1b[37m[CODEX]\x1b[0m').children[0].props.color, 'white');
});

test('stdio provider advertises and renders the same statusline resource', () => {
  const entry = respond('tools/list').tools[0]._meta['openai/ui'].entrypoints[0];
  assert.equal(entry.type, 'statusline');
  const state = { thread: {
    model: { id: 'gpt-6', display_name: 'GPT-6', reasoning_level: 'high' },
    workspace: { cwd: '/' }, usage: { context: { used_percentage: 32 } },
  } };
  const requests = [
    { id: 1, method: 'initialize' },
    { method: 'notifications/initialized' },
    { id: 2, method: 'resources/read', params: {
      uri: entry.resourceUri, _meta: { 'com.openai/codex-statusline-state': state },
    } },
  ];
  const result = spawnSync(process.execPath, [require.resolve('./codex_statusline')], {
    input: requests.map(request => JSON.stringify(request)).join('\n') + '\n',
    encoding: 'utf8', env: { ...process.env, TMUX_PANE: '' },
  });
  assert.equal(result.status, 0);
  const replies = result.stdout.trim().split('\n').map(line => JSON.parse(line));
  assert.deepEqual(replies.map(reply => reply.id), [1, 2]);
  const tree = replies[1].result.contents[0].text;
  assert.equal(JSON.parse(tree).type, 'col');
  for (const label of ['[CODEX]', 'gpt-6', 'high', '68%']) assert.ok(tree.includes(label));
  assert.ok(!tree.includes('\\u001b'));
});
