const test = require('node:test');
const assert = require('node:assert/strict');
const { spawnSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { createHash } = require('node:crypto');
const { respond, snapshot, styledLine } = require('./codex_statusline');
const { contextGauge, agyQuotaGauges, agyTmuxState } = require('./statusline');

function footer(t, usage, limits = [], width = 120) {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'codex-footer-'));
  t.after(() => fs.rmSync(tmp, { recursive: true, force: true }));
  const cache = path.join(tmp, 'claude-statusline');
  fs.mkdirSync(cache);
  const key = createHash('md5').update('/').digest('hex').slice(0, 8);
  fs.writeFileSync(path.join(cache, 'giantmem-status-' + key + '.json'), '{}');
  const uri = respond('resources/list').resources[0].uri;
  const state = {
    thread: { id: 'fixture', model: { display_name: 'GPT-6', reasoning_level: 'high' }, workspace: { cwd: '/' }, usage },
    account: { rate_limits: limits },
  };
  return checks => {
    fs.writeFileSync(path.join(cache, 'preflight.json'), JSON.stringify(checks));
    const result = spawnSync(process.execPath, [require.resolve('./codex_statusline')], {
      input: JSON.stringify({ id: 1, method: 'resources/read', params: {
        uri, _meta: { 'com.openai/codex-statusline-state': state },
      } }) + '\n',
      encoding: 'utf8', env: { ...process.env, TMPDIR: tmp, COLUMNS: String(width), TMUX_PANE: '' },
    });
    assert.equal(result.status, 0, result.stderr);
    const tree = JSON.parse(JSON.parse(result.stdout).result.contents[0].text);
    const flatten = node => typeof node === 'string' ? node : node.children.map(flatten).join('');
    return tree.children.map(flatten);
  };
}

test('API key footer keeps re-auth and context above cumulative usage', t => {
  const render = footer(t, {
    context: { used_tokens: 218000, context_window_size: 872000 },
    total: { total_input_tokens: 1250000, output_tokens: 3500 },
    cost: { total_cost_usd: 1.25, total_credits: 10 },
  });
  const [top, detail] = render({ gcloud: { ok: false }, adc: { ok: true }, vault: { ok: null } });
  assert.match(top, /\[CODEX\].*gpt-6·high/);
  assert.match(top, /✗gcloud ~vault/);
  assert.match(top, /75%.*218k\/872k/);
  assert.doesNotMatch(top, /adc|5h|7d/);
  assert.match(detail, /in:1.25m out:3.5k/);
  assert.match(detail, /\$1.25/);
  assert.match(detail, /10 credits/);
  assert.doesNotMatch(render({ gcloud: { ok: true } }).join(' '), /gcloud|vault/);
});

test('a new thread shows the window without inventing usage or retaining old alerts', t => {
  const render = footer(t, { context: { context_window_size: 872000 } });
  assert.match(render({ glab: { ok: false } })[0], /✗glab/);
  const clean = render({ glab: { ok: true } });
  assert.equal(clean.length, 1);
  assert.match(clean[0], /ctx:872k/);
  assert.doesNotMatch(clean[0], /glab|%|5h|7d|in:|out:|credits/);
});

test('quota footer keeps both windows and auth when the pane is narrow', t => {
  const render = footer(t, { context: { used_percentage: 12 } }, [{
    limit_id: 'codex',
    primary_limit: { window_minutes: 300, used_percent: 40 },
    secondary_limit: { window_minutes: 10080, used_percent: 5 },
  }], 54);
  const lines = render({ adc: { ok: false }, gh: { ok: false } });
  assert.match(lines[0], /✗adc ✗gh/);
  assert.match(lines.join(' '), /5h .*40%.*7d .*5%/);
  assert.doesNotMatch(lines.join(' '), /in:|out:|credits/);
  assert.doesNotMatch(render({ adc: { ok: true }, gh: { ok: true } }).join(' '), /✗/);
});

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
