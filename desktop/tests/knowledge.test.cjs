'use strict';
// The knowledge base's desktop wiring: the staged engine, its bootstrap entry and the Agent panel's 知识库查证 route.
const test = require('node:test');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const vm = require('node:vm');
const { pathToFileURL } = require('node:url');
const { launchConfig } = require('../host-policy.cjs');
const { bootstrapLine, BOOTSTRAP_LIMIT } = require('../backend.cjs');

const sha = data => crypto.createHash('sha256').update(data).digest('hex');
function engineFolder(root) {
  const folder = path.join(root, 'engine');
  fs.mkdirSync(path.join(folder, 'licenses'), { recursive: true });
  const files = { 'fundstrace-kb.exe': 'synthetic engine', 'licenses/WeKnora-LICENSE.txt': 'synthetic licence' };
  for (const [name, text] of Object.entries(files)) fs.writeFileSync(path.join(folder, name), text);
  const receipt = { engine: { name: 'fundstrace-kb.exe', sha256: sha(files['fundstrace-kb.exe']) },
    files: Object.fromEntries(Object.entries(files).map(([name, text]) => [name, { bytes: Buffer.byteLength(text), sha256: sha(text) }])) };
  fs.writeFileSync(path.join(folder, 'receipt.json'), JSON.stringify(receipt));
  return { folder, digest: receipt.engine.sha256 };
}

test('the installed app hands the backend the engine digest and the Harness Node; a source run only what is named', t => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'funds-trace-kb-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const resources = path.join(root, 'resources');
  fs.mkdirSync(path.join(resources, 'backend'), { recursive: true });
  fs.writeFileSync(path.join(resources, 'backend', 'build-manifest.json'), JSON.stringify({ protocol: 1, platform: 'win32', arch: 'x64' }));
  fs.writeFileSync(path.join(resources, 'backend', 'funds-trace-backend.exe'), 'not executed');
  const dataDir = path.join(root, 'data');
  const packaged = () => launchConfig({ packaged: true, platform: 'win32', arch: 'x64', resourcesPath: resources, dataDir, env: {} });
  assert.deepEqual(packaged().knowledge, { knowledgeNode: path.join(resources, 'harness-node', 'bin', 'node.exe') });
  const { folder, digest } = engineFolder(root);
  fs.cpSync(folder, path.join(resources, 'knowledge-engine'), { recursive: true });
  assert.deepEqual(packaged().knowledge.knowledgeEngine, { path: path.join(resources, 'knowledge-engine'), sha256: digest });
  const python = path.join(root, 'python'); fs.writeFileSync(python, 'not executed');
  const source = env => launchConfig({ packaged: false, repoRoot: root, python, dataDir, env });
  assert.equal(Object.hasOwn(source({}), 'knowledge'), false);
  assert.deepEqual(source({ FT_KNOWLEDGE_ENGINE: folder, FT_KNOWLEDGE_ENGINE_SHA256: digest }).knowledge, { knowledgeEngine: { path: folder, sha256: digest } });
  assert.equal(Object.hasOwn(source({ FT_KNOWLEDGE_ENGINE: folder, FT_KNOWLEDGE_ENGINE_SHA256: 'bad' }), 'knowledge'), false);
});

test('the bootstrap carries the knowledge paths only while the line fits', () => {
  const base = { protocol: 1, token: 'a'.repeat(64), dataDir: 'C:\\data', synthetic: false };
  const knowledge = { knowledgeNode: 'C:\\FundsTrace\\resources\\harness-node\\bin\\node.exe' };
  assert.deepEqual(JSON.parse(bootstrapLine(base, undefined, knowledge)), { ...base, ...knowledge });
  assert.equal(bootstrapLine(base, undefined, undefined), JSON.stringify(base));
  const long = { knowledgeNode: 'C:\\' + '知'.repeat(BOOTSTRAP_LIMIT) };
  assert.equal(bootstrapLine(base, undefined, long), JSON.stringify(base));
});

test('知识库查证 mounts without asking at Host start and checks the bound case and Qwen at each question', async t => {
  const asked = [];
  const binding = 'a'.repeat(64);
  let catalog = { enabled: true, nine: true, case_key: '7-2026-12-01 08:00:00', binding };
  const server = http.createServer((req, res) => {
    let body = '';
    req.on('data', chunk => { body += chunk; });
    req.on('end', () => {
      const parsed = JSON.parse(body);
      asked.push({ path: req.url, owner: req.headers['x-ftkb-owner'], token: req.headers['x-fundstrace-desktop'], body: parsed });
      res.setHeader('content-type', 'application/json');
      res.end(JSON.stringify(parsed.op === 'catalog' ? catalog
        : { text: 'SYN answer', scope: 'case', binding, revision: 1, caption: '引用原文', references: [] }));
    });
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  t.after(() => server.close());
  const { homeRoute } = await import(pathToFileURL(path.join(__dirname, '../harness/knowledge/home-bridge.mjs')).href);
  const options = { caseId: '7', caseKey: '7-2026-12-01 08:00:00', signal: new AbortController().signal };
  const route = homeRoute(options, server.address().port, 'x-fundstrace-desktop', 'b'.repeat(64), 'http://127.0.0.1:1');
  assert.deepEqual(asked, [], 'a Host start asks nothing');
  assert.equal(route.entry.id, 'fundstrace-knowledge');
  assert.equal(route.preset.config.name, '知识库查证');
  assert.equal(Object.hasOwn(route, 'overlay'), false, 'the user keeps the default model and preset');
  assert.deepEqual(route.preset.config.plugins[1].config[0].config.modelPolicies.map(row => row.model), ['qwen35-9b', 'general-qwen35-9b']);
  assert.equal(homeRoute({ ...options, role: 'tools' }, 1, 'x', 'b', ''), undefined);

  const { EventEmitter } = require('node:events');
  const child = Object.assign(new EventEmitter(), { connected: true, sent: [], send(message) { this.sent.push(message); } });
  route.attach(child);
  let n = 0;
  const query = async () => {
    const id = `00000000-0000-0000-0000-${String(++n).padStart(12, '0')}`;
    child.emit('message', { type: 'ftkb.query', id, question: 'SYN?', model: '9b', scope: 'case' });
    for (let i = 0; i < 200 && !child.sent.some(m => m.id === id); i++) await new Promise(r => setTimeout(r, 5));
    return child.sent.find(m => m.id === id).text;
  };
  assert.match(await query(), /SYN answer/);
  assert.deepEqual(asked.slice(0, 2).map(row => row.body.op), ['catalog', 'start']);
  const request = { case: '7', case_key: options.caseKey, id: child.sent[0].id, scope: 'case' };
  assert.deepEqual(asked[0], { path: '/api/knowledge/home', owner: 'desktop-main', token: 'b'.repeat(64),
    body: { ...request, op: 'catalog' } });
  assert.deepEqual(asked[1].body, { ...request, op: 'start', binding, question: 'SYN?', model: '9b' });
  assert.deepEqual(asked[2], asked[0]);
  catalog = { enabled: true, nine: true, case_key: options.caseKey };
  assert.match(await query(), /查证未完成/);
  catalog = { enabled: true, nine: true, case_key: '7-other' };
  assert.match(await query(), /案件已变更/);
  catalog = { enabled: true, nine: false, case_key: options.caseKey };
  assert.match(await query(), /尚未就绪/);
  catalog = { enabled: false, text: '当前案件没有挂载知识库。' };
  assert.match(await query(), /没有挂载知识库/);
  assert.equal(asked.filter(row => row.body.op === 'start').length, 1, 'no question starts without the checks');
});

test('knowledge turns keep the original grant through polling, cancellation and the final reply', { timeout: 10000 }, async t => {
  const { EventEmitter, once } = require('node:events');
  const { homeRoute } = await import('../harness/knowledge/home-bridge.mjs');
  const { sourceLink } = await import('../../frontend/knowledge/citation.mjs');
  const caseKey = '7-SYN', binding = 'e'.repeat(64), calls = [];
  const events = new EventEmitter();
  const server = http.createServer(async (req, res) => {
    let body = '';
    for await (const part of req) body += part;
    const input = JSON.parse(body);
    calls.push(input);
    events.emit('request', input, value => res.end(JSON.stringify(value)));
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(() => { server.closeAllConnections(); server.close(); });
  const controller = new AbortController();
  const child = Object.assign(new EventEmitter(), { connected: true, sent: [], send(message) {
    this.sent.push(message);
    this.emit('reply', message);
  } });
  homeRoute({ caseId: '7', caseKey, signal: controller.signal }, server.address().port,
    'x-fundstrace-desktop', 'synthetic', 'http://127.0.0.1:34265').attach(child);
  const catalog = { enabled: true, case_key: caseKey, nine: true, binding };
  const locator = 'general-v3-r0-b1-18-24-' + 'a'.repeat(64);
  const answer = { text: 'SYN answer', caption: '引用原文', revision: 3, binding, scope: 'general',
    references: [{ name: 'SYN.xlsx', ordinal: 0, position: [1, 18, 24], locator }] };
  const issue = async () => {
    const id = crypto.randomUUID();
    const expected = { case: '7', case_key: caseKey, scope: 'general', id };
    const next = once(events, 'request');
    child.emit('message', { type: 'ftkb.query', id, question: 'SYN?', skipped: 0, model: '9b', scope: 'general',
      case: '8', case_key: '8-other', binding: 'bad' });
    const [query, respond] = await next;
    assert.deepEqual(query, { ...expected, op: 'catalog' });
    respond(catalog);
    const [start, begin] = await once(events, 'request');
    const ticket = { ...expected, binding };
    assert.deepEqual(start, { ...ticket, op: 'start', question: 'SYN?', skipped: 0, model: '9b' });
    return { begin, ticket };
  };
  const { begin, ticket } = await issue();
  begin({ busy: true });
  const [status, finish] = await once(events, 'request');
  assert.deepEqual(status, { ...ticket, op: 'status' });
  finish(answer);
  const [final, confirm] = await once(events, 'request');
  assert.deepEqual(final, calls[0]);
  confirm(catalog);
  const [{ text }] = await once(child, 'reply');
  assert.match(text, /通用资料 · 仅供参考/);
  assert.ok(!text.includes(binding) && !text.includes(caseKey) && !text.includes('127.0.0.1'));
  const href = text.match(/\[SYN\.xlsx\]\(([^)]+)\)/)[1];
  // This persisted answer is now in a new Host document on another exact origin.
  const origin = 'http://127.0.0.1:45234';
  const link = { href, ownerDocument: { defaultView: { origin, location: { origin } } } };
  const click = { target: { closest: () => link }, isTrusted: true, button: 0, preventDefault() {}, stopImmediatePropagation() {} };
  assert.deepEqual(sourceLink(click, origin), { scope: 'general', locator });
  assert.equal(sourceLink(click, 'http://127.0.0.1:34265'), null);

  // The originals' own sentences: symbols stay text, and each sentence and file opens its own place.
  const quoted = await issue();
  const place = n => `general-v3-r${n}-b0-0-9-` + 'b'.repeat(64);
  quoted.begin({ ...answer, text: 'SYN held', excerpts: { lead: 'SYN lead',
    rows: [{ text: 'A **1.00** ~x~ `a|b` [n](u) <i> #1', name: 'a_b.md · 第 1 行', ordinal: 0, position: [0, 0, 9], locator: place(0) },
      { text: '𠮷甲方*拒绝*延期', hits: [[1, 3], [7, 9], [8, 99]], other: true, name: 'c.md · 第 2 行', ordinal: 1, position: [0, 0, 9], locator: place(1) }],
    notes: [{ text: 'SYN note', files: [{ name: 'c.md', ordinal: 1, locator: 'general-v3-r1-' + 'c'.repeat(64) }] }] } });
  const [, still] = await once(events, 'request');
  still(catalog);
  const listed = (await once(child, 'reply'))[0].text;
  assert.ok(listed.includes('- “A \\*\\*1.00\\*\\* \\~x\\~ \\`a\\|b\\` \\[n\\](u) \\<i\\> \\#1” [a\\_b.md · 第 1 行](ftkb:' + place(0) + ')'));
  assert.ok(listed.includes('- “𠮷**甲方**\\*拒绝\\***延期**”（原句写的是其他编号）[c.md'));
  assert.ok(!listed.includes(answer.caption));
  assert.ok(listed.includes('SYN note\n\n[c.md](ftkb:general-v3-r1-') && listed.indexOf('SYN held') < listed.indexOf('SYN lead'));

  const late = await issue();
  late.begin(answer);
  const [, changed] = await once(events, 'request');
  changed({ ...catalog, binding: 'd'.repeat(64) });
  assert.doesNotMatch((await once(child, 'reply'))[0].text, /SYN|ftkb:/);
  const wrong = await issue();
  wrong.begin({ ...answer, scope: 'case' });
  assert.doesNotMatch((await once(child, 'reply'))[0].text, /SYN|ftkb:/);
  const cancelled = await issue();
  child.emit('message', { type: 'ftkb.cancel', id: cancelled.ticket.id });
  cancelled.begin({ busy: true });
  const [cancel, stop] = await once(events, 'request');
  assert.deepEqual(cancel, { ...cancelled.ticket, op: 'cancel' });
  stop({ busy: false });
  const abandoned = await issue();
  controller.abort();
  abandoned.begin(answer);
  await new Promise(resolve => server.close(resolve));
  assert.equal(child.sent.length, 4);
});

test('a knowledge page that never answers the draft check does not hold closing, quitting or reloading', async () => {
  const source = fs.readFileSync(path.join(__dirname, '../main.cjs'), 'utf8');
  const code = source.slice(source.indexOf('const KNOWLEDGE_DRAFT_WAIT_MS'), source.indexOf('// An open Agent file (frame) first'));
  const waits = [];
  const run = (answer, expire) => {
    const contents = { isDestroyed: () => false, executeJavaScript: () => answer };
    return vm.runInNewContext(code + ';knowledgeDraftReleased', {
      workbenchPage: () => true, shells: new Map([['win', { contents }]]), dialog: {},
      setTimeout: (fn, ms) => { waits.push(ms); if (expire) queueMicrotask(fn); return 1; }, clearTimeout: () => {},
    })('win');
  };
  // Hung page: treated as having no draft once the wait is over.
  assert.equal(await run(new Promise(() => {}), true), true);
  assert.ok(waits[0] > 0 && waits[0] <= 3000);
  // A page that answers in time is still obeyed.
  assert.equal(await run(Promise.resolve(false)), false);

  // The canvas write under way is waited for a moment, and never hides a draft that is held.
  const script = vm.runInNewContext(code + ';DRAFTS_RELEASED', {});
  const ask = window => vm.runInNewContext(script, { window, setTimeout: fn => setTimeout(fn, 5) });
  let stored = false;
  assert.equal(await ask({ FundsCanvasDrafts: { flush: async () => { stored = true; } } }), true); assert.equal(stored, true);
  const never = { flush: () => new Promise(() => {}) };
  assert.equal(await ask({ FundsCanvasDrafts: never, FundsKnowledgeSaveDraft: async () => 'held' }), 'held');
  assert.equal(await ask({ FundsCanvasDrafts: never }), true);
});

test('知识库查证 is offered only when the knowledge entry is open, as the workbench entry is', () => {
  const { KNOWLEDGE_ENTRY } = require('../host-policy.cjs');
  assert.equal(KNOWLEDGE_ENTRY, true, 'open in 0.2.1');
  const source = fs.readFileSync(path.join(__dirname, '../main.cjs'), 'utf8');
  // The bridge module is not even imported while closed: no Host gets the knowledge model or preset.
  assert.match(source, /const \{ homeRoute \} = KNOWLEDGE_ENTRY && knowledgeInstalled && !fixture\r?\n\s+\? await import\(/);
  assert.equal(source.match(/home-bridge\.mjs/g).length, 1);
  // Nor is the removed-libraries folder created or watched.
  assert.match(source, /if \(KNOWLEDGE_ENTRY && knowledgeDataDir\) watchRemovedKnowledge\(knowledgeDataDir\);/);
  assert.equal(source.match(/watchRemovedKnowledge\(/g).length, 2, 'defined once, called once');
});

test('switching an ordinary chat to 知识库查证 leaves the session compactor a budget', () => {
  // The switch is priced by the session's own compactor, whose policies name only the local chat models: upstream
  // defaults apply (64K headroom, threshold 0.8, retention 0.16). No history reaches the knowledge base anyway.
  const source = fs.readFileSync(path.join(__dirname, '../harness/knowledge/home-provider.mjs'), 'utf8');
  const window = Number(source.match(/context:\{contextWindow:(\d+)\},defaultMaxTokens:(\d+)/)[1]);
  const output = Number(source.match(/defaultMaxTokens:(\d+)/)[1]);
  const pressure = window - output - 65536;
  assert.ok(pressure > 0, 'the default headroom fits');
  assert.ok(Math.floor((window - output) * 0.16) < Math.min(window * 0.8, pressure), 'retention stays below the threshold');
});

test('switching providers forwards only the latest question once, even with an auxiliary title', async () => {
  // Keep the provider implementation, substituting the Harness base class and its IPC peer.
  const source = fs.readFileSync(path.join(__dirname, '../harness/knowledge/home-provider.mjs'), 'utf8');
  const apply = require('node:vm').compileFunction(
    source.slice(source.indexOf('const provider=')).replaceAll('export ', '') + '\nreturn apply;',
    ['process', 'LlmAdapter', 'randomUUID']);
  const peer = new (require('node:events').EventEmitter)();
  const sent = [];
  peer.connected = true;
  peer.send = message => {
    sent.push(message);
    queueMicrotask(() => peer.emit('message', { type: 'ftkb.result', id: message.id, text: 'SYN result' }));
  };
  let adapter;
  apply(peer, class {}, crypto.randomUUID)({ llm: { registerAdapter(_, value) { adapter = value; } } });
  const user = text => ({ role: 'user', source: { kind: 'user' }, content: [{ type: 'text', text }] });
  const options = { provider: 'fundstrace-knowledge', model: 'qwen35-9b',
    messages: [user('SYN previous chat'), user('SYN latest'), { role: 'user', content: [] }] };
  const events = await Array.fromAsync(adapter.stream(options));
  assert.equal(events.find(event => event.type === 'text-delta').text, 'SYN result');
  await Array.fromAsync(adapter.stream({ ...options, purpose: 'title' }));
  assert.equal(sent.length, 1);
  assert.equal(sent[0].question, 'SYN latest');
  assert.equal(sent[0].scope, 'case');
  assert.equal(peer.listenerCount('message'), 0);
});
