import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

const original = readFileSync(new URL('../static/unified-import.js', import.meta.url), 'utf8');
// The browser module loader is the only replaced port; adapter ownership and
// binding checks run from the production script.
assert.equal(original.split("import('/workspace/assets/import-entry.js')").length, 2);
const source = original.replace("import('/workspace/assets/import-entry.js')", 'loadImportModule()');
const deferred = () => { let resolve; const promise = new Promise(done => { resolve = done; }); return { promise, resolve }; };
function harness(url = 'http://synthetic.test/?case_id=1', loader, ports = {}) {
  let context = { caseId: 1, generation: 1 }, replacement;
  const mounted = [], elements = [], requests = [], warnings = [], listeners = new Map();
  const window = { location: { href: url }, history: { replaceState(_a, _b, location) { replacement = String(location); } },
    FundsAppNavigation: { receiveImportFeedback: () => true, dataChanged: async () => {} },
    FundsImportWorkflow: { acquireExternal: async () => {}, releaseExternal: async () => {}, observeExternal: async () => {} },
    addEventListener(name, callback) { listeners.set(name, callback); } };
  const sandbox = { window, URL, AbortController, state: { cases: [{ id: 1, name: '合成案件' }] },
    document: { createElement: () => ({ remove() { this.removed = true; } }), body: { append(value) { elements.push(value); } } },
    loadImportModule: loader || (async () => ({ mountImport(element, options) { mounted.push({ element, options }); return { dispose() {}, settled() {} }; } })),
    caseContext: () => ({ ...context }), isCurrentCase: value => value.caseId === context.caseId && value.generation === context.generation,
    toast: value => warnings.push(value), fetch: async path => { requests.push(path); return ports.fetch ? ports.fetch(path) : { ok: true, json: async () => ({ case_id: '1', items: [] }) }; },
    setTimeout: (callback, delay) => { ports.delays?.push(delay); Promise.resolve().then(callback); return 0; },
    reconcileReread: binding => ports.refresh?.(binding), localStorage: ports.localStorage };
  vm.runInNewContext(source, sandbox);
  return { api: window.FundsUnifiedImport, state: sandbox.state, mounted, elements, requests, warnings, listeners, observe(value) { window.FundsImportWorkflow.observeExternal = value; },
    replacement: () => replacement, switchCase(value) { context = value; listeners.get('funds:feedback-binding')?.(); } };
}

test('the canvas consumes a deep link once and refuses a different case binding', async () => {
  const h = harness('http://synthetic.test/?case_id=2&import_id=0123456789ab');
  await h.api.restore(); await h.api.restore();
  assert.equal(h.requests.length, 0); assert.equal(h.mounted.length, 0);
  assert(!new URL(h.replacement()).searchParams.has('import_id')); assert.match(h.warnings[0], /当前案件不一致/);
});
test('a case change revokes the native mount and ignores a late module response', async () => {
  const gate = deferred(), h = harness(undefined, () => gate.promise); let mounts = 0;
  const pending = h.api.open();
  h.switchCase({ caseId: 2, generation: 2 });
  gate.resolve({ mountImport() { mounts++; } }); await pending;
  assert.equal(mounts, 0); assert(h.elements.every(element => element.removed));
});
test('the canvas refuses to mount without a case and aborts its owner on page exit', async () => {
  const h = harness(); h.switchCase({ caseId: null, generation: 2 }); await h.api.open();
  assert.equal(h.mounted.length, 0); assert.match(h.warnings[0], /先选择案件/);
  h.switchCase({ caseId: 1, generation: 3 }); await h.api.open();
  assert.equal(h.mounted.length, 1); assert.equal(h.mounted[0].options.signal.aborted, false);
  h.listeners.get('pagehide')(); assert.equal(h.mounted[0].options.signal.aborted, true);
});

test('an import redone at start and still running at load is announced once, when it completes', async () => {
  const resumed = { case_id: '1', import_id: 'b'.repeat(32), surface: 'legacy', filename: '合成 中断.csv', stage: 'importing',
    resumed_after_restart: true };
  const store = new Map(), storage = { getItem: key => store.get(key) ?? null, setItem: (key, value) => store.set(key, value) };
  let checks = 0;
  const ports = { localStorage: storage, fetch: path => {
    const done = path.includes('import_id=') && ++checks >= 2;
    return { ok: true, json: async () => ({ case_id: '1', items: [{ ...resumed, stage: done ? 'done' : 'importing' }] }) };
  } };
  const settle = async () => { for (let turn = 0; turn < 20; turn++) await new Promise(done => setImmediate(done)); };
  const h = harness(undefined, undefined, ports);
  await h.api.restore(); await settle();
  // The dialog for the running task mounted meanwhile; the line still follows its completion.
  assert.equal(h.mounted.length, 1);
  const lines = h.warnings.filter(text => text.startsWith('该导入曾因程序关闭中断，重启后已用保存的原文件自动完成，未重复入账'));
  assert.deepEqual(lines, ['该导入曾因程序关闭中断，重启后已用保存的原文件自动完成，未重复入账：合成 中断.csv']);
  assert(h.requests.some(path => path.endsWith('/imports?import_id=' + resumed.import_id)));
  assert.deepEqual(JSON.parse(store.get('fundsTrace.resumedImportNotices.1')), [resumed.import_id]);
  const again = harness(undefined, undefined, { localStorage: storage,
    fetch: () => ({ ok: true, json: async () => ({ case_id: '1', items: [{ ...resumed, stage: 'done' }] }) }) });
  await again.api.restore(); await settle();
  assert.equal(again.warnings.length, 0);
});

test('an import redone after an update is announced with the line the service gives it', async () => {
  const updated = '该导入曾因程序关闭中断，重启后已按当前版本的读法用保存的原文件自动完成，未重复入账';
  const resumed = { case_id: '1', import_id: 'c'.repeat(32), surface: 'v1', filename: '合成 更新后.csv', stage: 'done',
    resumed_after_restart: true, resumed_notice: updated };
  const store = new Map(), storage = { getItem: key => store.get(key) ?? null, setItem: (key, value) => store.set(key, value) };
  const ports = { localStorage: storage, fetch: () => ({ ok: true, json: async () => ({ case_id: '1', items: [resumed] }) }) };
  const settle = async () => { for (let turn = 0; turn < 20; turn++) await new Promise(done => setImmediate(done)); };
  const h = harness(undefined, undefined, ports);
  await h.api.restore(); await settle();
  assert.deepEqual(h.warnings.filter(text => text.startsWith('该导入曾因')), [updated + '：合成 更新后.csv']);
});

test('a case an upgrade re-read is announced once per revision, after the re-read finishes', async () => {
  const message = '本次升级改了 1 笔：新增 1，移除 0，金额变化 0。';
  const done = { case_id: '1', generation: 1, state: 'current', progress: null, message, revert_available: true, revert_blocked: null,
    needs_review: [], summary: { completed_at_utc: '2026-12-04T00:00:00Z', total: 1 } };
  let reads = 0;
  const store = new Map(), storage = { getItem: key => store.get(key) ?? null, setItem: (key, value) => store.set(key, value) };
  const refreshed = [];
  const ports = { localStorage: storage, refresh: binding => refreshed.push(binding.generation), fetch: path => ({ ok: true, json: async () => path.endsWith('/reread')
    ? (++reads < 2 ? { ...done, state: 'running', message: null, summary: null, progress: { done: 0, total: 1 } } : done)
    : { case_id: '1', items: [] } }) };
  const settle = async () => { for (let turn = 0; turn < 30; turn++) await new Promise(next => setImmediate(next)); };
  const h = harness(undefined, undefined, ports);
  await h.api.restore(); await settle();
  assert.deepEqual(h.warnings, [message + ' 可在“案件与导入 → 导入记录”中查看明细或退回。']);
  assert(h.requests.includes('/api/v1/cases/1/reread'));
  const again = harness(undefined, undefined, ports);
  await again.api.restore(); await settle();
  assert.equal(again.warnings.length, 0);
  assert.deepEqual(refreshed, [1, 1]);
  // Another window has already announced the same revision. This one
  // observed the prior, pending state and still has to replace its graph.
  reads = 0;
  const watching = harness(undefined, undefined, ports);
  await watching.api.restore(); await settle();
  assert.equal(watching.warnings.length, 0);
  assert.deepEqual(refreshed, [1, 1, 1]);
  const other = harness(undefined, undefined, { localStorage: storage, fetch: path => ({ ok: true, json: async () => path.endsWith('/reread')
    ? { ...done, case_id: '2' } : { case_id: '1', items: [] } }) });
  await other.api.restore(); await settle();
  assert.equal(other.warnings.length, 0); // a status for another case is never shown
});

test('a case marked for a re-read before the first screen is announced once the re-read finishes', async () => {
  const message = '本次升级改了 1 笔：新增 1，移除 0，内容变化 0。';
  const done = { case_id: '1', generation: 1, state: 'current', progress: null, message, revert_available: true, revert_blocked: null,
    needs_review: [], summary: { completed_at_utc: '2026-12-04T01:00:00Z', total: 1 } };
  const states = ['pending', 'pending', 'running', 'current'];
  let reads = 0;
  const store = new Map(), storage = { getItem: key => store.get(key) ?? null, setItem: (key, value) => store.set(key, value) };
  const ports = { localStorage: storage, fetch: path => ({ ok: true, json: async () => {
    if (!path.endsWith('/reread')) return { case_id: '1', items: [] };
    const state = states[Math.min(reads++, states.length - 1)];
    return state === 'current' ? done : { ...done, state, message: null, summary: null, progress: { done: 0, total: 1 } };
  } }) };
  const settle = async () => { for (let turn = 0; turn < 40; turn++) await new Promise(next => setImmediate(next)); };
  const h = harness(undefined, undefined, ports);
  await h.api.restore(); await settle();
  assert.equal(reads, 4);
  assert.deepEqual(h.warnings, [message + ' 可在“案件与导入 → 导入记录”中查看明细或退回。']);
});

test('a long re-read is followed to its end, backing off to a read a minute, never given up', async () => {
  const message = '本次升级改了 1 笔流水（按不同流水计）：新增 1，移除 0，内容变化 0。';
  const done = { case_id: '1', generation: 1, state: 'current', progress: null, message, revert_available: true, revert_blocked: null,
    needs_review: [], summary: { completed_at_utc: '2026-12-04T02:00:00Z', total: 1 } };
  let reads = 0;
  const delays = [];
  const store = new Map(), storage = { getItem: key => store.get(key) ?? null, setItem: (key, value) => store.set(key, value) };
  const ports = { localStorage: storage, delays, fetch: path => ({ ok: true, json: async () => {
    if (!path.endsWith('/reread')) return { case_id: '1', items: [] };
    // Longer than the former limit of 900 reads (30 minutes at 2 s).
    return ++reads <= 1000 ? { ...done, state: 'running', message: null, summary: null, progress: { done: 0, total: 1 } } : done;
  } }) };
  const h = harness(undefined, undefined, ports);
  await h.api.restore();
  for (let turn = 0; turn < 20000 && reads <= 1000; turn++) await new Promise(next => setImmediate(next));
  for (let turn = 0; turn < 40; turn++) await new Promise(next => setImmediate(next));
  assert.equal(reads, 1001);
  assert.deepEqual(h.warnings, [message + ' 可在“案件与导入 → 导入记录”中查看明细或退回。']);
  const waits = delays.filter(delay => delay !== undefined);
  assert.deepEqual(waits.slice(0, 7), [2000, 4000, 8000, 16000, 32000, 60000, 60000]);
  assert.equal(Math.max(...waits), 60000);
});

// Files a stop kept from being imported are announced whatever else the case reopens on.
const owedPorts = (sessions, owed) => ({ fetch: path => ({ ok: true, json: async () => path.endsWith('/imports/selections')
  ? { case_id: path.split('/')[4], items: owed(path.split('/')[4]) } : { case_id: path.split('/')[4], items: sessions } }) });
const entry = (name, state = 'missing') => ({ entry_id: 'e'.repeat(32), group_id: 'f'.repeat(32), position: 0, name, directory: false, state, import_ids: [], files: [] });
const turns = async () => { for (let turn = 0; turn < 20; turn++) await new Promise(done => setImmediate(done)); };
test('files not reached before a stop open the import and are announced once', async () => {
  const h = harness(undefined, undefined, owedPorts([], () => [entry('b.csv'), entry('c.zip', 'partial'), entry('d.csv', 'working')]));
  await h.api.restore(); await turns();
  assert.deepEqual(h.warnings, ['上次有 2 项没有导完，请重新选择。']);
  assert.equal(h.mounted.length, 1);
  assert.equal(h.mounted[0].options.resume, undefined);
  await h.api.restore(); await turns();
  assert.equal(h.warnings.length, 1);
});
test('a file that could not be read stays listed without opening the import; beside one left unfinished the import opens', async () => {
  const unreadable = name => ({ ...entry(name), unreadable: true });
  const quiet = harness(undefined, undefined, owedPorts([], () => [unreadable('bad.csv'), entry('d.csv', 'working')]));
  await quiet.api.restore(); await turns();
  assert.deepEqual(quiet.warnings, []);
  assert.equal(quiet.mounted.length, 0);
  const mixed = harness(undefined, undefined, owedPorts([], () => [unreadable('bad.csv'), entry('b.csv')]));
  await mixed.api.restore(); await turns();
  assert.deepEqual(mixed.warnings, ['上次有 1 项没有导完，请重新选择。']);
  assert.equal(mixed.mounted.length, 1);
});
test('with nothing owed the import stays closed and nothing is said', async () => {
  const h = harness(undefined, undefined, owedPorts([], () => [entry('d.csv', 'working')]));
  await h.api.restore(); await turns();
  assert.deepEqual(h.warnings, []);
  assert.equal(h.mounted.length, 0);
});
for (const session of [{ stage: 'importing' }, { stage: 'error', error_code: 'import_interrupted' }]) {
  // A notice raised under the reopened import is held back by its dialog and can be cleared when the canvas binds,
  // so the files still owed are shown when that import is closed.
  test(`files still owed follow an import that reopens as ${session.stage}, once it is closed`, async () => {
    const row = { case_id: '1', import_id: 'c'.repeat(32), surface: 'v1', filename: 'a.csv', ...session };
    const h = harness(undefined, undefined, owedPorts([row], () => [entry('b.csv'), entry('c.csv')]));
    await h.api.restore(); await turns();
    assert.deepEqual(h.warnings, []);
    assert.equal(h.mounted.length, 1);
    assert.equal(h.mounted[0].options.resume.import_id, row.import_id);
    h.mounted[0].options.close(); await turns();
    assert.deepEqual(h.warnings, ['上次有 2 项没有导完，请重新选择。']);
    assert.equal(h.mounted.length, 2);
    assert.equal(h.mounted[1].options.resume, undefined);
    h.mounted[1].options.close(); await turns();
    assert.equal(h.mounted.length, 2);
  });
}
test('a list that cannot be read does not keep an interrupted import from reopening, and is read again when it closes', async () => {
  const row = { case_id: '1', import_id: 'c'.repeat(32), surface: 'v1', filename: 'a.csv', stage: 'importing' };
  let readable = false;
  const h = harness(undefined, undefined, { fetch: path => path.endsWith('/imports/selections')
    ? (readable ? { ok: true, json: async () => ({ case_id: '1', items: [entry('b.csv')] }) } : { ok: false })
    : { ok: true, json: async () => ({ case_id: '1', items: [row] }) } });
  await h.api.restore(); await turns();
  assert.equal(h.mounted.length, 1);
  h.mounted[0].options.close(); await turns();
  assert.deepEqual(h.warnings, ['导入清单暂时无法读取']);
  readable = true;
  h.switchCase({ caseId: 1, generation: 2 }); await turns();
  assert.deepEqual(h.warnings.slice(1), ['上次有 1 项没有导完，请重新选择。']);
  assert.equal(h.mounted.length, 2);
});
test('an import that reopened and was swept away by a case change still leaves its case to be shown on return', async () => {
  const row = { case_id: '1', import_id: 'c'.repeat(32), surface: 'v1', filename: 'a.csv', stage: 'error', error_code: 'import_interrupted' };
  const h = harness(undefined, undefined, owedPorts([row], id => id === '1' ? [entry('b.csv')] : []));
  await h.api.restore(); await turns();
  assert.equal(h.mounted.length, 1);
  h.switchCase({ caseId: 2, generation: 2 }); await turns();
  assert.deepEqual(h.warnings, []);
  h.switchCase({ caseId: 1, generation: 3 }); await turns();
  assert.deepEqual(h.warnings, ['上次有 1 项没有导完，请重新选择。']);
  assert.equal(h.mounted.length, 2);
  assert.equal(h.mounted[1].options.resume, undefined);
});
test('when the interrupted import cannot be followed, the files still owed are shown all the same', async () => {
  const row = { case_id: '1', import_id: 'c'.repeat(32), surface: 'v1', filename: 'a.csv', stage: 'importing' };
  const h = harness(undefined, undefined, owedPorts([row], () => [entry('b.csv')]));
  h.observe(async () => { throw new Error('合成占用失败'); });
  await h.api.restore(); await turns();
  assert.deepEqual(h.warnings, ['合成占用失败', '上次有 1 项没有导完，请重新选择。']);
  assert.equal(h.mounted.length, 1);
  assert.equal(h.mounted[0].options.resume, undefined);
});
test('a case entered later in the same window is checked once, and a case left meanwhile is not opened', async () => {
  const h = harness(undefined, undefined, owedPorts([], id => id === '2' ? [entry('b.csv')] : []));
  await h.api.restore(); await turns();
  assert.equal(h.mounted.length, 0);
  h.switchCase({ caseId: 2, generation: 2 }); await turns();
  assert.deepEqual(h.warnings, ['上次有 1 项没有导完，请重新选择。']);
  assert.equal(h.mounted.length, 1);
  h.switchCase({ caseId: 1, generation: 3 }); await turns();
  h.switchCase({ caseId: 2, generation: 4 }); await turns();
  assert.equal(h.warnings.length, 1);
});
for (const second of ['answers', 'fails']) {
  test(`two readings of one case begun together show its files once, when the later one ${second}`, async () => {
    const waiting = [];
    const h = harness(undefined, undefined, { fetch: path => path.endsWith('/imports/selections')
      ? new Promise(resolve => waiting.push(resolve)) : { ok: true, json: async () => ({ case_id: path.split('/')[4], items: [] }) } });
    const owed = { ok: true, json: async () => ({ case_id: '2', items: [entry('b.csv')] }) };
    const opened = h.api.restore(); await turns();
    waiting.shift()({ ok: true, json: async () => ({ case_id: '1', items: [] }) }); await opened; await turns();
    h.switchCase({ caseId: 2, generation: 2 }); h.listeners.get('funds:feedback-binding')(); await turns();
    assert.equal(waiting.length, 2);
    waiting.shift()(owed); await turns();
    waiting.shift()(second === 'answers' ? owed : { ok: false }); await turns();
    assert.deepEqual(h.warnings, ['上次有 1 项没有导完，请重新选择。']);
    assert.equal(h.mounted.length, 1);
    h.mounted[0].options.close(); await turns();
    while (waiting.length) { waiting.shift()(owed); await turns(); }
    assert.equal(h.mounted.length, 1);
    assert.equal(h.warnings.length, 1);
  });
}

test('files whose copies were kept are not asked for again: the import opens and goes on', async () => {
  const kept = (name, position) => ({ ...entry(name), position, staged: true, interrupted: true });
  const h = harness(undefined, undefined, owedPorts([], () => [kept('b.csv', 1), kept('c.csv', 2)]));
  await h.api.restore(); await turns();
  assert.deepEqual(h.warnings, ['上次没有导完的 2 项正在接着导入。']);
  assert.equal(h.mounted.length, 1);
});

test('behind a file that must be chosen again the kept ones of its selection are asked for too', async () => {
  const kept = (name, position, group = 'f'.repeat(32)) => ({ ...entry(name), position, staged: true, interrupted: true, group_id: group });
  const h = harness(undefined, undefined, owedPorts([], () => [{ ...entry('b.csv'), position: 1 }, kept('c.csv', 2), kept('x.csv', 0, 'a'.repeat(32))]));
  await h.api.restore(); await turns();
  assert.deepEqual(h.warnings, ['上次有 3 项没有导完，请重新选择。']);
});

test('files another window of this process listed are not gone on with from here', async () => {
  const h = harness(undefined, undefined, owedPorts([], () => [{ ...entry('b.csv'), staged: true, interrupted: false }]));
  await h.api.restore(); await turns();
  assert.deepEqual(h.warnings, ['上次有 1 项没有导完，请重新选择。']);
});

test('going on waits for the case to be editable, and a case left meanwhile is gone on with when it is entered again', async () => {
  const kept = (name, position) => ({ ...entry(name), position, staged: true, interrupted: true });
  const h = harness(undefined, undefined, owedPorts([], id => id === '1' ? [kept('b.csv', 1)] : []));
  h.state.cases.push({ id: 2, name: '合成案件二' });
  h.state.graphLoading = true;
  void h.api.restore(); await turns();
  assert.equal(h.mounted.length, 0);
  assert.deepEqual(h.warnings, []);
  h.switchCase({ caseId: 2, generation: 2 }); await turns();
  h.state.graphLoading = false;
  h.switchCase({ caseId: 1, generation: 3 }); await turns(); await turns();
  assert.deepEqual(h.warnings, ['上次没有导完的 1 项正在接着导入。']);
  assert.equal(h.mounted.length, 1);
});


function ledgerCanvas() {
  let binding = { caseId: 1, canvasId: 2, generation: 3, canvasGeneration: 4 };
  const listeners = new Map(), queue = new Map(), reads = [], refreshes = [], notice = { textContent: '' };
  const window = {
    location: { href: 'https://synthetic.test/' },
    addEventListener: (name, callback) => listeners.set(name, callback),
  };
  const state = { cases: [], stats: {}, lastGraph: {} };
  const sandbox = { state, window, URL, AbortController, caseContext: () => ({ ...binding }),
    isCurrentCase: (context, canvas = true) => context.caseId === binding.caseId && context.generation === binding.generation &&
      (!canvas || (context.canvasId === binding.canvasId && context.canvasGeneration === binding.canvasGeneration)),
    document: { getElementById(id) { assert.equal(id, 'graphLedgerStatus'); return notice; } },
    setTimeout(callback, delay) { queue.set(callback, delay); return callback; },
    clearTimeout(callback) { queue.delete(callback); },
    fetch(path, { signal } = {}) {
      if (path.includes('/imports/selections')) return { ok: true, json: async () => ({ case_id: String(binding.caseId), items: [] }) };
      assert.equal(path, '/api/graph/ledgers-unread?case_id=1');
      const wait = deferred(); reads.push({ ...wait, signal }); return wait.promise;
    },
    refreshChangedScreen: async ({ retry }) => {
      assert.equal(retry, true); refreshes.push({ ...binding });
      show(null);
    },
  };
  vm.runInNewContext(source, sandbox);
  function show(reason, next = reason, questions = 0) {
    state.stats = { ledgers_unread: reason, analysis_revision: 'r1', undecided_groups: questions ? [{ count: questions }] : [] };
    state.lastGraph = { ledgers_unread: next, analysis_revision: 'r1' };
    window.FundsUnifiedImport.watchLedger({ ...binding }, state.stats, state.lastGraph);
  }
  return { state, reads, refreshes, show, notice, queue, listeners,
    switchCanvas(value) { binding = { ...binding, ...value }; listeners.get('funds:feedback-binding')(); },
    tick(ms) {
      assert.equal(queue.size, 1);
      const [[callback, delay]] = queue;
      assert.equal(delay, ms);
      queue.delete(callback);
      return callback();
    } };
}

const ledgerReply = (ledgers_unread, analysis_revision = 'r1') => ({
  ok: true, json: async () => ({ ledgers_unread, analysis_revision }),
});

test('one ledger read settles a canvas once even without a revision change', async () => {
  for (const [reason, stamp] of [[null, 'r1'], ['failed', 'r1'], ['memory', 'r1'], ['pending', 'r2']]) {
    const h = ledgerCanvas();
    h.show('pending');
    h.show('pending');
    assert.match(h.notice.textContent, /正在核对.*可能包含重复记录/);
    h.state.firstScreen = {};
    await h.tick(1000);
    assert.equal(h.reads.length, 0);
    delete h.state.firstScreen;
    const read = h.tick(2000);
    h.show('pending', null);
    assert.equal(h.queue.size, 0);
    h.reads[0].resolve(ledgerReply('pending')); await read;
    assert.equal(h.refreshes.length, 0);
    const final = h.tick(2000);
    h.reads[1].resolve(ledgerReply(reason, stamp)); await final;
    assert.equal(h.reads.length, 2);
    assert.equal(h.refreshes.length, 1);
    assert.equal(h.notice.textContent, '');
    assert.equal(h.queue.size, 0);
  }
});

test('a late ledger answer may not refresh a different binding even after a return', async () => {
  const h = ledgerCanvas();
  h.show(null, 'pending');
  const previous = h.tick(1000);
  h.switchCanvas({ canvasId: 7, canvasGeneration: 5 });
  assert.equal(h.reads[0].signal.aborted, true);
  assert.equal(h.notice.textContent, '');
  h.switchCanvas({ canvasId: 2, canvasGeneration: 6 });
  h.show('failed');
  h.reads[0].resolve(ledgerReply(null, 'r2')); await previous;
  assert.equal(h.refreshes.length, 0);
  assert.match(h.notice.textContent, /未完成/);
  h.show('memory');
  assert.match(h.notice.textContent, /内存不足/);
  h.show(null, null, 44);
  assert.match(h.notice.textContent, /待认定/);
  assert.equal(h.queue.size, 0);
});

test('incomplete answers keep the warning, wait to retry and stop on leaving', async () => {
  const h = ledgerCanvas();
  h.show('pending');
  const read = h.tick(1000);
  h.reads[0].resolve(ledgerReply(undefined)); await read;
  assert.match(h.notice.textContent, /稍后重试/);
  const late = h.tick(5000);
  h.listeners.get('pagehide')();
  assert.equal(h.reads[1].signal.aborted, true);
  h.reads[1].resolve(ledgerReply(null, 'r2')); await late;
  assert.equal(h.refreshes.length, 0);
  assert.equal(h.queue.size, 0);
  h.listeners.get('pageshow')({ persisted: true });
  const retry = h.tick(1000);
  h.reads[2].resolve(ledgerReply(null)); await retry;
  assert.equal(h.refreshes.length, 1);
});


test('a denied status read keeps the warning without retrying or granting access', async () => {
  const h = ledgerCanvas();
  h.show('pending');
  const read = h.tick(1000);
  h.reads[0].resolve({ status: 403, ok: false });
  await read;
  h.show('pending');
  assert.equal(h.queue.size, 0);
  assert.match(h.notice.textContent, /无法读取.*可能包含重复记录/);
  assert.equal(h.refreshes.length, 0);
  h.switchCanvas({ caseId: 2, generation: 4 });
  assert.equal(h.notice.textContent, '');
});

test('completed or failed checks do not leave another canvas a warning', () => {
  for (const status of ['memory', 'failed', null]) {
    const h = ledgerCanvas();
    h.show(status, status, 44);
    assert.match(h.notice.textContent, /可能包含重复记录/);
    h.switchCanvas({});
    assert.match(h.notice.textContent, /可能包含重复记录/);
    h.switchCanvas({ canvasId: 7, canvasGeneration: 5 });
    assert.equal(h.notice.textContent, '');
    assert.equal(h.queue.size, 0);
  }
});
