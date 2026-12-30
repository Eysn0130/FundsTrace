// Loaded after the shared workspace session fixture by test_first_screen_refresh.py.
const { cid, cases, before, after, reverted, edited } = wire;
function workbench(answer, projection = false, availableCases = cases) {
  const h = harness({ accountOperations: true }), c = h.context, phases = [], reads = [], paints = [];
  c.preferenceStorage.getItem = () => String(cid);
  c.resetTrialLedgerLookup = () => {};
  c.window.addEventListener('funds-trace:workbench', event => phases.push(event.detail));
  const nav = h.installNavigation();
  const renderRows = c.renderFlows;
  c.renderFlows = rows => { if (rows.length) paints.push(rows.map(row => row.id)); renderRows(rows); };
  const read = async (key, url) => {
    reads.push({ key, url });
    return plain(key === 'cases' ? availableCases : await answer(key, reads.filter(item => item.key === key).length));
  };
  const openingReads = [];
  c.caseRequest = c.api = (path, options) => {
    const key = path.split('?')[0].slice(5);
    if (options?.headers?.['X-FundsTrace-Opening'] === 'table-v1') openingReads.push(key);
    return read(key, new URL(path, 'http://synthetic.local'));
  };
  let displayed;
  if (projection) {
    c.AbortController = AbortController;
    c.document.getElementById = () => null;
    c.document.readyState = 'loading';
    c.jsonOpts = body => ({ body: JSON.stringify(body) });
    vm.runInContext(source('canvas-investigation'), c);
    c.fetch = async path => {
      // A late response can still arrive after cancellation.
      const result = await read(path.split('/').at(-1));
      return { ok: true, json: async () => result };
    };
    const render = c.renderGraph;
    c.renderGraph = (...args) => {
      render(...args);
      const view = c.window.FundsInvestigation;
      if (projection !== 'saved') h.state.presentation.timeWindow = { end: '2026-03-01T15:00:00', includeUndated: true };
      const full = view.displayGraph(h.state.lastGraph);
      if (projection === 'saved') { displayed = view.scopeGraph(full, full); return; }
      const subset = { nodes: full.nodes.filter(n => ['000101','000202'].includes(n.account)),
        edges: full.edges.filter(e => e.source === '000202' && e.target === '000101') };
      displayed = view.scopeGraph(subset.edges.length === full.edges.length ? full : subset, full);
    };
  }
  vm.runInContext(section(app, 'async function loadCases()', 'async function applyPendingFocusEdge()'), c);
  let start;
  c.window.addEventListener = (type, fn) => { if (type === 'DOMContentLoaded') start = fn; };
  Object.assign(c, { initWatermark(){}, bindUI(){}, bindTrialLedgerLookup(){}, installNeighborhood(){},
    installNodeFinder(){}, initGraph(){}, installAnnotationDialog(){} });
  vm.runInContext(section(app, "window.addEventListener('DOMContentLoaded', async () => {", 'async function refreshAll('), c);
  return { ...h, nav, start, reads, openingReads, phases, paints, visible: () => displayed };
}

function check(h, expected) {
  assert.deepEqual(h.phases, ['ready']);
  assert.equal(h.context.window.fundsWorkbenchReady, true);
  const { analysis_revision: revision, tracked_ids: tracked } = expected.graph;
  assert.equal(h.state.stats.analysis_revision, revision);
  assert.equal(h.state.lastGraph.analysis_revision, revision);
  assert.equal(h.state.lastGraph.funds.totals[0].upper, expected.graph.funds.totals[0].upper);
  assert.deepEqual([...h.state.tracked].sort(), [...tracked].sort());
  assert.deepEqual(h.rows().map(row => row.id), expected.flows.rows.map(row => row.id));
  for (const row of h.rows()) {
    const action = tracked.includes(row.id) ? '从当前画布移出' : '加入当前画布';
    assert.equal(h.element('membership-' + row.id).getAttribute('aria-label'), action + '，流水 ' + row.id);
  }
  if (h.visible()) {
    assert.equal(h.visible().analysis_revision, revision);
    const projection = !expected.time ? expected.graph : expected.time.edges.length === 1 ? expected.time : expected.view;
    assert.deepEqual(plain(h.visible().edges), projection.edges);
    assert.deepEqual(plain(h.visible().funds), projection.funds);
  }
}
function rejected(h) {
  assert.deepEqual(h.phases, ['failed']);
  assert.equal(h.element('flowTableScroll').getAttribute('aria-busy'), 'false');
  assert.doesNotMatch(h.element('resultInfo').textContent, /查询中|正在读取|正在刷新/);
  assert.equal(h.rows().length, 0);
  assert.equal(h.state.tracked.size, 0);
  assert.equal(h.state.lastGraph.edges.length, 0);
  assert.ok(!h.context.window.fundsWorkbenchReady);
}

// Only the opening announces a table. A subsequent refresh has no startup role.
{
  const h = workbench(key => before[key]);
  await h.start();
  check(h, before);
  assert.deepEqual(h.openingReads, ['cases', 'flows']);
  await h.context.refreshChangedScreen();
  check(h, before);
  assert.deepEqual(h.openingReads, ['cases', 'flows']);
}

// A P5 completion can overtake the first page or arrive after the host
// already received ready. A held old response cannot win either race.
for (const early of [true, false]) {
  let epoch = before;
  const held = deferred();
  const h = workbench(async (key, n) => {
    const result = epoch[key];
    if (early && key === 'flows' && n === 1) await held.promise;
    return result;
  });
  const start = h.start();
  if (early) await flush();
  else await start;
  assert.deepEqual(h.phases, early ? [] : ['ready']);
  epoch = after;
  await h.context.refreshChangedScreen();
  await start;
  check(h, after);
  held.resolve(); await flush();
  check(h, after);
  assert.equal(h.reads.filter(r => r.key === 'graph').length, 2);
}

// Two pages share the announcement, not their first committed snapshot.
// Neither page ever sees a pending status. An up-to-date page needs no
// second graph or table read, even if it is the one showing the notice.
for (const [terminal, old, fresh] of [['current', before, after], ['reverted', after, reverted]]) {
  const store = new Map(), first = deferred();
  let epoch = old;
  function page(status) {
    const h = workbench(key => epoch[key]);
    h.context.localStorage = { getItem: key => store.get(key), setItem: (key, value) => store.set(key, value) };
    h.context.fetch = async path => {
      assert.equal(path, '/api/v1/cases/' + cid + '/reread');
      await status;
      return { ok: true, json: async () => ({ case_id: String(cid), state: terminal, generation: 26,
        message: 'Synthetic reread', summary: { completed_at_utc: '2026-01-01T00:00:00Z' } }) };
    };
    vm.runInContext(source('unified-import'), h.context);
    return h;
  }
  const a = page(first.promise);
  await a.start(); check(a, old);
  a.input('fKw', 'unsubmitted');
  epoch = fresh;
  const b = page();
  await b.start(); await flush(); check(b, fresh);
  first.resolve(); await flush();
  check(a, fresh); check(b, fresh);
  assert.equal(a.notices.length, 0);
  assert.equal(b.notices.length, terminal === 'current' ? 1 : 0);
  assert.equal(a.reads.filter(r => r.key === 'flows').length, 2);
  assert.equal(b.reads.filter(r => r.key === 'flows').length, 1);
  assert.equal(b.reads.filter(r => r.key === 'graph').length, 1);
  assert.equal(a.element('fKw').value, 'unsubmitted');
  assert.ok(a.reads.filter(r => r.key === 'flows').every(r => !r.url.searchParams.has('kw')));
}

// A retired poll from the same numeric case must not announce or invalidate
// the replacement binding. The second opening owns a fresh check.
{
  const late = deferred(), current = deferred();
  const h = workbench(key => after[key]);
  let polls = 0;
  h.context.fetch = async path => {
    if (path !== '/api/v1/cases/' + cid + '/reread') return { ok: false };
    const reply = ++polls === 1 ? late : current;
    return { ok: true, json: () => reply.promise };
  };
  vm.runInContext(source('unified-import'), h.context);
  await h.start();
  h.context.selectCase(1);
  await h.openCase(cid);
  assert.equal(polls, 2);
  const terminal = { case_id: String(cid), state: 'current', generation: 26, message: 'Synthetic reread',
    summary: { completed_at_utc: '2026-01-01T00:00:00Z' } };
  late.resolve(terminal); await flush();
  assert.equal(h.notices.length, 0);
  current.resolve(terminal); await flush();
  assert.equal(h.notices.length, 1);
  check(h, after);
  assert.equal(h.reads.filter(r => r.key === 'flows').length, 2);
}

// Explicit queries, including a revert, keep the submitted parameters even
// when the draft changes before the mismatching response arrives.
for (const [old, fresh] of [[before, after], [after, reverted]]) {
  let epoch = old;
  const h = workbench(key => epoch[key], true);
  await h.start();
  h.context.window.FundsTableDrafts.restore([String(old.flows.rows[0].id)]);
  assert.equal(h.context.window.FundsTableDrafts.capture().length, 1);
  h.input('fName', 'submitted');
  epoch = fresh;
  const read = h.context.doSearch(1);
  h.input('fName', 'draft');
  assert.equal(await read, true);
  check(h, fresh);
  assert.equal(h.context.window.FundsTableDrafts.capture().length, 0);
  assert.deepEqual(h.reads.filter(r => r.key === 'flows').map(r => r.url.searchParams.get('name')),
    [null, 'submitted', 'submitted']);
  assert.equal(h.element('fName').value, 'draft');
  assert.equal(h.element('queryState').textContent, '待查询');
}

function savedWorkbench(answer, snapshot = () => wire.swap.saved) {
  const { cid, canvas, stats, canvases } = wire.swap;
  const h = workbench((key, count) => {
    if (key === 'stats') return stats;
    if (key === 'canvases') return canvases;
    if (key === 'canvases/' + canvas) return snapshot(count);
    return answer(key, count);
  }, 'saved');
  h.context.window.location.search = '?case_id=' + cid + '&canvas_id=' + canvas;
  return h;
}

test('an uncached investigation after opening sees the hidden same-amount replacement', async () => {
  const { old, fresh } = wire.swap;
  const gate = deferred();
  let epoch = old;
  const h = savedWorkbench(async (key, count) => {
    if (key === 'graph' && count > 1) await gate.promise;
    return key === 'time' && count === 2 ? fresh.full : epoch[key];
  });
  await h.start(); check(h, old);
  h.installCanvases();
  const c = h.context;
  c.document.getElementById = h.element;
  Object.assign(h.element('investigationDialog'), { showModal() { this.open = true; }, close() { this.open = false; } });
  let revoked = 0;
  c.exportWorkspace = { revoke() { revoked++; }, refresh() {} };
  epoch = fresh;
  await c.window.FundsInvestigation.execute('timeWindow');
  assert.ok(revoked > 0);
  assert.equal(h.state.tracked.size, 0);
  assert.deepEqual(h.rows(), []);
  gate.resolve(); await flush(); await flush();
  check(h, fresh);
  assert.deepEqual(plain(h.state.lastGraph.edges.map(e => [e.target, e.total]).sort()), [['SYN-B','100.00'],['SYN-D','20.00']]);
  assert.deepEqual(plain(h.visible().edges.map(e => [e.target, e.total])), [['SYN-B','100.00']]);
});

// A background graph read sees a same-size replacement outside the visible
// time window. Retire the stale tracked subset while its replacement waits.
{
  const { old, fresh } = wire.swap;
  const held = deferred();
  let epoch = old;
  const h = savedWorkbench(async (key, count) => {
    const value = epoch[key];
    if (key !== 'flows' || count === 1) return value;
    if (count === 3) await held.promise;
    const rows = value.rows.filter(row => epoch.graph.tracked_ids.includes(row.id));
    return { ...value, rows, total: rows.length };
  });
  await h.start();
  h.element('fTracked').checked = true;
  await h.context.doSearch(1);
  const shared = old.graph.tracked_ids.find(id => fresh.graph.tracked_ids.includes(id));
  h.box(shared).checked = true;
  h.input('fKw', 'draft');
  const revoked = [];
  h.context.exportWorkspace = { revoke: () => revoked.push('export') };
  const editor = h.context.window.FundsCanvasEditor;
  h.context.window.FundsCanvasEditor = { ...editor, revokeClear() { revoked.push('clear'); editor.revokeClear(); } };
  epoch = fresh;
  const loading = h.load();
  await flush();
  assert.deepEqual(revoked, ['clear', 'export']);
  assert.deepEqual(h.rows(), []);
  held.resolve(); await loading;
  const rows = fresh.flows.rows.filter(row => fresh.graph.tracked_ids.includes(row.id));
  check(h, { ...fresh, flows: { rows } });
  assert.ok(h.box(shared).checked);
  assert.equal(h.element('fKw').value, 'draft');
  assert.equal(h.element('queryState').textContent, '待查询');
  const queries = h.reads.filter(r => r.key === 'flows');
  assert.equal(queries.length, 3);
  assert.equal(queries[1].url.searchParams.get('tracked'), '1');
  assert.equal(queries[1].url.search, queries[2].url.search);
  await h.load();
  assert.equal(h.reads.filter(r => r.key === 'flows').length, 3);
}

for (const action of ['query', 'scroll', 'stable']) {
  const { old, fresh } = wire.swap;
  let epoch = old;
  const h = savedWorkbench(key => {
    const value = epoch[key];
    if (key !== 'flows') return value;
    const page = Number(h.reads.at(-1).url.searchParams.get('page'));
    return { ...value, size: 1, page, rows: [value.rows[page - 1]] };
  });
  h.state.search.size = 1;
  await h.start();
  if (action !== 'stable') epoch = fresh;
  if (action === 'query') await h.context.doSearch(1);
  else {
    const scroll = h.element('flowTableScroll');
    scroll.scrollHeight = scroll.clientHeight;
    scroll.dispatchEvent({ type: 'wheel', deltaX: 0, deltaY: 100 });
    await flush();
  }
  const stable = action === 'stable';
  check(h, { ...epoch, flows: { rows: epoch.flows.rows.slice(0, stable ? 2 : 1) } });
  assert.equal(h.visible().funds.totals[0].upper, '100.00');
  assert.equal(h.paints.some(rows => rows.length === 2), stable);
  assert.equal(h.reads.filter(r => r.key === 'graph').length, stable ? 1 : 2);
}

// Membership changes alone, even when the time window and the rows in
// the table do not. Only one response crosses the commit on the first read.
for (const cut of ['flows', 'time', 'none']) {
  const { canvas, old, fresh } = wire.swap;
  const h = savedWorkbench((key, count) => (cut === 'none' || count > 1 || key === cut ? fresh : old)[key]);
  await h.start();
  check(h, fresh);
  const queries = h.reads.filter(r => r.key === 'flows');
  assert.equal(queries.length, cut === 'none' ? 1 : 2);
  assert.ok(queries.every(r => r.url.searchParams.get('canvas_id') === String(canvas)
    && !r.url.searchParams.has('tracked')));
  assert.equal(h.state.canvasId, canvas);
  assert.equal(h.visible().funds.totals[0].upper, '100.00');
  assert.equal(h.reads.some(r => r.key === 'view'), false);
}

// A scroll during a pending saved window must not append page two from a
// replacement membership. Both orders cover a delayed transport.
for (const first of ['time', 'page', 'stable']) {
  const { old, fresh } = wire.swap;
  const time = deferred(), page = deferred();
  const h = savedWorkbench(async (key, count) => {
    if (key === 'time' && count === 1) await time.promise;
    const answer = (count === 1 || first === 'stable' ? old : fresh)[key];
    if (key !== 'flows') return answer;
    const number = Number(h.reads.at(-1).url.searchParams.get('page'));
    if (number === 2) await page.promise;
    return { ...answer, page: number, size: 1, rows: [answer.rows[number - 1]] };
  });
  h.state.search.size = 1;
  const opening = h.start();
  await flush();
  const scroll = h.element('flowTableScroll');
  scroll.scrollHeight = scroll.clientHeight;
  scroll.dispatchEvent({type: 'wheel', deltaX: 0, deltaY: 100});
  await flush();
  if (first === 'time') {
    time.resolve(); await flush();
    assert.deepEqual(h.phases, []);
  }
  page.resolve();
  if (first !== 'page') time.resolve();
  await opening;
  time.resolve(); await flush();
  const current = first === 'stable' ? old : fresh;
  check(h, { ...current, flows: { rows: current.flows.rows.slice(0, first === 'stable' ? 2 : 1) } });
  assert.equal(h.reads.filter(r => r.key === 'graph').length, first === 'stable' ? 1 : 2);
  assert.equal(h.paints.some(rows => rows.length === 2), first === 'stable');
}

// A response cannot drop its proof or borrow the same membership from
// another canvas. Continuing to receive such replies must fail closed.
for (const key of ['time', 'flows']) for (const missing of [true, false]) {
  const h = workbench(name => {
    const result = plain(after[name]);
    if (name === key) {
      if (missing) delete result.membership_digest;
      else result.canvas_id = wire.swap.canvas;
    }
    return result;
  }, true);
  await assert.rejects(h.start(), /持续变化/);
  rejected(h);
  assert.equal(h.reads.filter(r => r.key === key).length, 3);
}

for (const [old, fresh] of [[before, after], [after, reverted]]) {
  for (const cut of ['none', 'stats', 'graph', 'time', 'view']) {
    let epoch = cut === 'none' ? fresh : old;
    const h = workbench((key, count) => {
      if (count > 1 && key === 'stats') epoch = fresh;
      // Commit after stats/graph, or immediately before the projection
      // response. Keep the other concurrent first reads frozen.
      if (['time','view'].includes(cut)) return (key === cut ? fresh : epoch)[key];
      const response = epoch[key];
      if (key === cut) epoch = fresh;
      return response;
    }, ['time','view'].includes(cut));
    await h.start();
    check(h, fresh);
    assert.equal(h.reads.filter(r => r.key === 'graph').length, cut === 'none' ? 1 : 2);
    if (cut === 'stats' || cut === 'graph') assert.deepEqual(plain(h.paints), [fresh.flows.rows.map(row => row.id)]);
  }
}

// The visible edge is unchanged. An off-screen membership removal still
// invalidates the graph, and only that row should become available to add.
for (const key of ['time', 'view']) {
  let changed = false;
  const h = workbench(name => {
    if (name === key) changed = true;
    return (changed ? edited : reverted)[name];
  }, true);
  await h.start();
  check(h, edited);
}

// No read may invent a consistent result by combining permanent disagreement.
{
  const h = workbench(key => (key === 'flows' ? after : before)[key]);
  await assert.rejects(h.start(), /持续变化/);
  rejected(h);
  assert.deepEqual(h.paints, []);
  assert.equal(h.reads.filter(r => r.key === 'flows').length, 3);
}

// The default graph may already be drawn when a scoped reader is revoked.
{
  const h = workbench(key => {
    if (key === 'canvases') throw new Error('synthetic scope revoked');
    return after[key];
  });
  await assert.rejects(h.start(), /scope revoked/);
  rejected(h);
  assert.equal(h.reads.some(r => r.key === 'flows'), false);
}

// Run the timer separate from the held refresh transport. A failed startup
// retires both the original read and its background success/error callbacks.
for (const late of ['success', 'error', 'timer']) {
  const page = deferred(), refresh = deferred();
  const h = workbench(async (key, n) => {
    if (key === 'graph' && n === 1) return { ...after.graph, trace_stale: true };
    if (key === 'track/refresh') return refresh.promise;
    if (key === 'flows' && n === 1) { await page.promise; throw new Error('SYN 503'); }
    return after[key];
  });
  const timers = [];
  h.context.setTimeout = (run, delay) => { if (!delay) timers.push(run); return timers.length; };
  h.context.jsonOpts = body => ({ body });
  const startup = h.start(); await flush();
  const run = () => timers.splice(0).forEach(fn => fn());
  if (late !== 'timer') run();
  page.resolve(); await assert.rejects(startup);
  run();
  if (late === 'error') refresh.resolve(Promise.reject(new Error('SYN trace failed')));
  else refresh.resolve({ trace_stale: false });
  await flush();
  rejected(h);
  assert.equal(h.reads.filter(r => r.key === 'track/refresh').length, late === 'timer' ? 0 : 1);
  assert.equal(h.reads.filter(r => r.key === 'graph').length, 1);
  assert.equal(h.state.screenFailed, true);
  h.element('flowTableScroll').dispatchEvent({ type: 'keydown', key: 'ArrowUp',
    target: h.element('flowTableScroll'), preventDefault() {}, stopImmediatePropagation() {} });
  await flush();
  assert.deepEqual(h.phases, ['failed']);
  assert.equal(h.state.screenFailed, true);
  assert.equal(h.reads.filter(r => r.key === 'stats').length, 2);
  assert.equal(h.reads.filter(r => r.key === 'graph').length, 2);
  assert.equal(h.rows().length, after.flows.rows.length);
  assert.match(h.element('resultInfo').textContent, /只读/);
}

// A real timeout revokes publication, including a late transport success.
{
  const gate = deferred();
  const h = workbench(async key => {
    if (key === 'flows') await gate.promise;
    return after[key];
  });
  const opening = h.start();
  await flush(); h.drainTimers();
  await assert.rejects(opening, /超时/);
  gate.resolve(); await flush();
  rejected(h);
}

// The active query can change independently of the graph refresh. Neither a
// late superseded read nor a later field edit owns its submitted conditions.
{
  const gate = deferred(), mismatch = deferred();
  const h = workbench(async (key, n) => {
    if (key === 'flows' && n === 1) await gate.promise;
    if (key === 'flows' && n === 2) { await mismatch.promise; return before.flows; }
    return after[key];
  });
  const opening = h.start();
  await flush();
  h.input('fName', 'submitted');
  const replacement = h.context.doSearch(1);
  h.input('fName', 'draft');
  mismatch.resolve();
  assert.equal(await replacement, false);
  await opening;
  gate.resolve(); await flush();
  check(h, after);
  assert.deepEqual(h.reads.filter(r => r.key === 'flows').map(r => r.url.searchParams.get('name')), [null,'submitted','submitted']);
}

for (const mode of ['late-old', 'early-old', 'failed', 'empty', 'cancel']) {
  const old = deferred(), next = deferred();
  let fresh = false;
  const h = workbench(async (key, count) => {
    if (key === 'flows') {
      if (count === 1) { await old.promise; return before.flows; }
      await next.promise;
      if (mode === 'failed') throw new Error('synthetic read failure');
      if (mode === 'empty') return { ...after.flows, total: 0, rows: [] };
    }
    return (fresh ? after : before)[key];
  });
  const opening = h.start();
  await flush();
  h.input('fKw', 'unsubmitted');
  fresh = true;
  const refreshing = h.nav.dataChanged();
  await flush();
  if (mode === 'early-old') { old.resolve(); await flush(); }
  assert.deepEqual(h.phases, []);
  if (mode === 'cancel') {
    h.switchCanvas(7); h.switchCanvas(0);
    await assert.rejects(opening);
  }
  next.resolve();
  await refreshing;
  if (mode === 'failed') await assert.rejects(opening);
  else if (mode !== 'cancel') await opening;
  old.resolve(); await flush();
  if (['failed','cancel'].includes(mode)) rejected(h);
  else check(h, mode === 'empty' ? { ...after, flows: { rows: [] } } : after);
  const queries = h.reads.filter(r => r.key === 'flows').map(r => r.url.search);
  assert.deepEqual(queries, [queries[0], queries[0]]);
  assert.ok(!queries[1].includes('unsubmitted'));
}

// A second completion supersedes a statistics read. Its late reply must
// neither update the header nor start another graph request after ready.
{
  const first = deferred(), second = deferred();
  const h = workbench(async (key, count) => {
    if (key === 'flows' && count === 1) { await first.promise; return before.flows; }
    if (key === 'stats' && count === 2) { await second.promise; return before.stats; }
    return (count === 1 ? before : after)[key];
  });
  const opening = h.start();
  await flush();
  const middle = h.nav.dataChanged();
  await flush();
  await h.nav.dataChanged();
  await opening;
  check(h, after);
  second.resolve(); first.resolve(); await middle; await flush();
  check(h, after);
  assert.equal(h.reads.filter(r => r.key === 'graph').length, 2);
}

for (const mode of ['refresh', 'graph', 'failed']) {
  const fail = mode === 'failed';
  const old = deferred(), next = deferred();
  const h = workbench(async (key, count) => {
    if (key === 'view') {
      await (count === 1 ? old : next).promise;
      if (fail && count === 2) throw new Error('subset unavailable');
    }
    return after[key];
  }, true);
  const opening = h.start();
  await flush();
  if (mode === 'graph') await h.load();
  else await h.nav.dataChanged();
  await flush();
  assert.deepEqual(h.phases, []);
  next.resolve();
  if (fail) { await assert.rejects(opening, /subset unavailable/); rejected(h); }
  else { await opening; check(h, after); }
  old.resolve(); await flush();
  assert.deepEqual(h.phases, [fail ? 'failed' : 'ready']);
}

// Both pages have already seen a terminal status. An apply can finish in
// the same generation. No other window can supply our revision or members.
{
  let epoch = after, terminal = 'current', channel, polls = 0;
  const h = workbench(key => epoch[key], true);
  h.context.window.BroadcastChannel = class { constructor() { channel = this; } };
  const fetchProjection = h.context.fetch;
  h.context.fetch = async (path, options) => {
    if (!path.endsWith('/reread')) return fetchProjection(path, options);
    assert.equal(path, '/api/v1/cases/' + cid + '/reread');
    polls++;
    return { ok: true, json: async () => ({ case_id: String(cid), state: terminal, generation: 26 }) };
  };
  vm.runInContext(source('unified-import'), h.context);
  await h.start(); await flush();
  h.input('fKw', 'draft');
  check(h, after);
  channel.onmessage({ data: { caseId: 'other' } });
  await flush(); assert.equal(polls, 1);
  for (const [status, expected] of [['reverted', reverted], ['current', after]]) {
    terminal = status; epoch = expected;
    channel.onmessage({ data: { caseId: String(cid) } });
    await flush(); check(h, expected);
    assert.equal(h.element('fKw').value, 'draft');
  }
  const reads = h.reads.filter(r => r.key === 'flows');
  assert.equal(reads.length, 3);
  assert.ok(reads.every(r => !r.url.searchParams.has('kw')));
}

// current+restoring remains in flight. Reconciliation needs the service
// revision even if the generation and the notice key never change.
for (const outcome of [after, before, reverted]) {
  let epoch = after, restoring = true, wake;
  const h = workbench(key => epoch[key]);
  h.context.setTimeout = (run, delay) => { if (delay === 2000) wake = run; };
  h.context.fetch = async () => ({ ok: true, json: async () => ({
    case_id: String(cid), state: epoch === reverted ? 'reverted' : 'current', generation: 26, restoring,
  }) });
  vm.runInContext(source('unified-import'), h.context);
  await h.start(); check(h, after);
  epoch = outcome; restoring = false; wake(); await flush();
  check(h, outcome);
  assert.equal(h.reads.filter(r => r.key === 'graph').length, outcome === after ? 1 : 2);
}

// Returning from the real navigation owner must not leave an old, editable
// graph under new statistics, even when the graph succeeded and rows failed.
for (const failed of ['graph', 'flows', 'after stats']) {
  let epoch = after, offline = false;
  const h = workbench((key, nth) => {
    if (failed === 'after stats' && key === 'stats' && nth === 2) return after.stats;
    if (offline && key === (failed === 'after stats' ? 'flows' : failed)) throw new Error('synthetic 503');
    return epoch[key];
  }, true);
  const timer = h.context.setTimeout;
  h.context.setTimeout = (run, delay) => delay === 1500 ? queueMicrotask(run) : timer(run, delay);
  await h.start(); check(h, after);
  h.input('fKw', 'retained draft');
  h.nav.show('cases'); epoch = reverted; offline = true;
  h.nav.show('home'); await flush();
  assert.equal(h.state.graphLoading, true);
  assert.deepEqual(h.rows(), []);
  assert.equal(h.state.tracked.size, 0);
  assert.equal(h.state.lastGraph.edges.length, 0);
  assert.match(h.element('resultInfo').textContent, /重试/);
  offline = false;
  // A graph-only follow-up (for example, a late account operation) is
  // not an authoritative retry of the withdrawn table and projection.
  await h.load();
  assert.equal(h.state.graphLoading, true);
  assert.equal(h.state.tracked.size, 0);
  await h.context.doSearch(1); check(h, reverted);
  assert.equal(h.element('fKw').value, 'retained draft');
  assert.ok(h.reads.filter(r => r.key === 'flows').every(r => !r.url.searchParams.has('kw')));
}

// The POST is case-scoped. A return to the same canvas ID has a new
// generation and must issue its own reads, never adopt the response as facts.
for (const outcome of ['ok', 'retry', 'other case']) {
  const completion = deferred(), timers = [];
  let epoch = after;
  const h = workbench(key => {
    if (key === 'track/refresh') return completion.promise;
    if (key === 'graph') return { ...epoch.graph, trace_stale: epoch === after };
    return epoch[key];
  });
  h.context.jsonOpts = body => ({ body });
  h.context.setTimeout = (run, delay) => { if (delay < 120000) timers.push({ run, delay }); };
  await h.start();
  timers.shift().run(); await flush();
  assert.equal(h.reads.filter(r => r.key === 'track/refresh').length, 1);
  if (outcome === 'other case') h.context.selectCase(1);
  else {
    h.switchCanvas(7); h.switchCanvas(0); await h.load();
    check(h, after);
    assert.equal(timers.length, 0);
  }
  const graphReads = h.reads.filter(r => r.key === 'graph').length;
  if (outcome === 'retry') completion.resolve(Promise.reject(new Error('synthetic network failure')));
  else {
    epoch = edited;
    completion.resolve({ trace_stale: false, trace_withdrawn: { steps: 1 } });
  }
  await flush();
  if (outcome === 'other case') {
    assert.equal(h.state.caseId, 1);
    assert.equal(h.reads.filter(r => r.key === 'graph').length, graphReads);
    assert.equal(h.notices.length, 0);
  } else {
    check(h, epoch);
    assert.deepEqual(timers.map(timer => timer.delay), outcome === 'retry' ? [10000] : []);
  }
  assert.equal(h.reads.filter(r => r.key === 'track/refresh').length, 1);
}

// A verified withdrawal retires the old home before the first GET, including
// when the failure happens before any replacement statistics can arrive.
for (const cut of ['stats', 'graph', 'flows', 'time', 'view']) {
  let epoch = after, offline = false;
  const h = workbench(key => {
    if (offline && key === cut) throw new Error('synthetic offline ' + cut);
    return epoch[key];
  }, true);
  const timer = h.context.setTimeout;
  h.context.setTimeout = (run, delay) => delay === 1500 ? queueMicrotask(run) : timer(run, delay);
  await h.start();
  h.input('fKw', 'draft');
  h.nav.show('cases'); epoch = reverted; offline = true;
  await h.nav.dataChanged();
  assert.equal(h.state.screenRefreshRequired, true);
  assert.deepEqual(h.rows(), []);
  assert.equal(h.state.lastGraph.edges.length, 0);
  h.nav.show('home'); await flush();
  assert.match(h.element('resultInfo').textContent, /重试/, cut);
  assert.equal(h.state.graphLoading, true);
  assert.deepEqual(h.rows(), []);
  offline = false;
  await h.context.doSearch(); check(h, reverted);
  assert.equal(h.element('fKw').value, 'draft');
  assert.ok(h.reads.filter(r => r.key === 'flows').every(r => !r.url.searchParams.has('kw')));
}

// The saved time cut excludes the other tracked transfer. Neither the
// default canvas nor an unfiltered graph of the right canvas is a retry.
for (const entry of ['link', 'selector']) {
  const { canvas, saved, fresh } = wire.swap;
  const h = savedWorkbench(key => fresh[key], count => {
    if (count === 1) throw new Error('snapshot unavailable');
    return saved;
  });
  if (entry === 'link') {
    await assert.rejects(h.start(), /snapshot unavailable/);
    rejected(h);
  } else {
    h.context.selectCase(wire.swap.cid);
    await h.context.refreshStats();
    await h.context.refreshCanvasList(null);
    h.installCanvases();
    const select = h.element('canvasSel');
    select.value = String(canvas);
    await select.onchange({ target: select });
  }
  assert.equal(h.state.canvasId, canvas);
  assert.equal(h.state.graphLoading, true);
  assert.deepEqual(h.rows(), []);
  const start = h.reads.length;
  h.input('fKw', 'not submitted');
  await h.context.doSearch();
  const retry = h.reads.slice(start);
  assert.equal(retry.filter(r => r.key === 'canvases/' + canvas).length, 1);
  for (const key of ['graph', 'flows']) {
    assert.deepEqual(retry.filter(r => r.key === key).map(r => r.url.searchParams.get('canvas_id')), [String(canvas)]);
  }
  assert.equal(h.element('canvasSel').value, String(canvas));
  assert.equal(h.element('fKw').value, 'not submitted');
  assert.equal(retry.find(r => r.key === 'flows').url.searchParams.has('kw'), false);
  assert.equal(h.state.presentation.timeWindow.end, '2026-03-01 10:30:00');
  assert.deepEqual(plain(h.visible().edges), fresh.time.edges);
  assert.deepEqual(plain(h.visible().funds), fresh.time.funds);
  assert.deepEqual(h.rows().map(row => row.id), fresh.flows.rows.map(row => row.id));
  assert.deepEqual(h.phases, entry === 'link' ? ['failed'] : []);
  assert.equal(h.state.screenFailed, true);
}

// The same named target must survive even when no snapshot request was possible.
for (const cut of ['stats', 'canvases']) {
  const { cid, canvas, saved, fresh, stats, canvases } = wire.swap;
  const h = workbench((key, n) => {
    if (key === cut && n === 1) throw Object.assign(Error(cut), { status: 503 });
    if (key === 'canvases') return canvases;
    if (key === 'stats') return stats;
    if (key === 'canvases/' + canvas) return saved;
    return fresh[key];
  }, 'saved');
  h.context.window.location.search = '?case_id=' + cid + '&canvas_id=' + canvas;
  await assert.rejects(h.start(), new RegExp(cut));
  rejected(h);
  assert.equal(await h.context.doSearch(), true);
  assert.equal(h.element('canvasSel').value, String(canvas));
  for (const key of ['graph', 'flows']) {
    assert.deepEqual(h.reads.filter(r => r.key === key).map(r => r.url.searchParams.get('canvas_id')), [String(canvas)]);
  }
  assert.deepEqual(plain(h.visible().edges), fresh.time.edges);
  assert.equal(h.state.presentation.timeWindow.end, '2026-03-01 10:30:00');
  assert.deepEqual(h.phases, ['failed']);
  assert.equal(h.state.screenFailed, true);
}

// Evidence removed while this case is open. Only an explicit retirement
// can dismiss a settled screen. A late page cannot put its figures back.
for (const outcome of ['recovered', 'switched', 'unavailable', 'conflict']) {
  const held = deferred(), waits = [], paths = [];
  let epoch = before;
  const h = workbench(async (key, n) => {
    if (key === 'flows' && n === 2) { await held.promise; return before.flows; }
    if (key === 'flows' && n === 3) {
      const canvasError = outcome === 'conflict' ? 'revision' : 'statement-pending';
      throw Object.assign(Error('SYN'), { status: 409, canvasError });
    }
    return epoch[key];
  });
  const c = h.context;
  c.AbortController = AbortController;
  c.setTimeout = (run, delay) => { if (delay < 60000) waits.push({ run, delay }); };
  c.fetch = async path => {
    if (path.endsWith('/reread')) return { ok: true, json: async () => ({
      case_id: path.split('/').at(-2), state: 'none',
    }) };
    paths.push(path);
    if (paths.length === 1) return { ok: false, status: 409, headers: {
      get: name => name === 'X-FundsTrace-Canvas-Error' ?
        (outcome === 'unavailable' ? 'statement-unavailable' : 'statement-pending') : null,
    } };
    return { ok: true, json: async () => ({
      analysis_revision: after.graph.analysis_revision, ledgers_unread: null,
    }) };
  };
  vm.runInContext(source('unified-import'), c);
  await h.start(); check(h, before);
  waits.length = 0;
  const late = c.doSearch();
  assert.equal(await c.doSearch(), false);
  held.resolve();
  assert.equal(await late, false);
  if (outcome === 'conflict') {
    check(h, before);
    assert.equal(waits.length, 0);
    continue;
  }
  function retired() {
    assert.equal(h.state.screenRefreshRequired, true);
    assert.equal(h.state.tracked.size, 0);
    assert.equal(h.state.lastGraph.edges.length, 0);
    assert.equal(h.state.stats.analysis_revision, undefined);
    assert.deepEqual(h.rows(), []);
  }
  retired();
  assert.equal(waits.length, 1);
  await waits.shift().run(); await flush();
  assert.deepEqual(paths, ['/api/graph/ledgers-unread?case_id=' + cid]);
  retired();
  if (outcome === 'unavailable') {
    assert.equal(waits.length, 0);
    continue;
  }
  assert.equal(waits.length, 1);
  const reads = h.reads.length;
  if (outcome === 'switched') c.selectCase(1);
  epoch = after;
  await waits.shift().run(); await flush();
  if (outcome === 'switched') {
    assert.equal(h.reads.length, reads);
    assert.equal(paths.length, 1);
  } else {
    check(h, after);
    assert.equal(waits.length, 0);
  }
}

// A stale workbook must retire the screen even if its HTTP body cannot
// be read. An obsolete export job cannot retire a newer binding.
for (const current of [false, true]) {
  const h = workbench(key => before[key]), c = h.context;
  await h.start(); check(h, before);
  vm.runInContext(section(app, 'async function reconcileCanvasError(', 'function bindCanvases()'), c);
  vm.runInContext(section(app, 'async function exportResponse(', 'async function executeExportFormat('), c);
  let cancelled = 0, decoded = 0;
  const response = {
    ok: false, status: 409, body: { async cancel() { cancelled++; } },
    headers: { get: key => key === 'X-FundsTrace-Canvas-Error' ? 'statement-unavailable' : null },
    async text() { decoded++; throw Error('SYN body unavailable'); },
  };
  const binding = c.caseContext();
  const result = c.exportResponse(response, () => current, binding);
  if (current) {
    await assert.rejects(result, error => error.status === 409 && error.canvasError === 'statement-unavailable');
    assert.deepEqual(h.rows(), []);
    assert.equal(h.state.lastGraph.edges.length, 0);
    assert.equal(h.state.screenRefreshRequired, true);
    vm.runInContext(section(app, 'async function api(', 'const jsonOpts ='), c);
    c.fetch = async () => response;
    await assert.rejects(c.api('/api/flows'), error => error.status === 409 && error.canvasError === 'statement-unavailable');
  } else {
    assert.equal(await result, null);
    check(h, before);
  }
  assert.equal(cancelled, current ? 2 : 0);
  assert.equal(decoded, 0);
}

// A running status poll can itself be the first observer of the loss.
{
  const h = workbench(key => before[key]), c = h.context, timers = [];
  await h.start(); check(h, before);
  c.AbortController = AbortController;
  c.setTimeout = (run, delay) => { if (delay < 60000) timers.push(run); };
  c.fetch = async () => ({ ok: false, status: 409, headers: { get: () => 'statement-pending' } });
  vm.runInContext(source('unified-import'), c);
  c.window.FundsUnifiedImport.watchLedger(c.caseContext(), { ledgers_unread: 'pending' }, h.state.lastGraph);
  assert.equal(timers.length, 1);
  await timers.shift()(); await flush();
  assert.deepEqual(h.rows(), []);
  assert.equal(h.state.screenRefreshRequired, true);
  assert.equal(timers.length, 1);
}

// A denied replacement retires even an older successful response still in flight.
for (const status of [403, 404, 503]) {
  const held = deferred();
  const h = workbench(async (key, n) => {
    if (key === 'flows' && n === 2) await held.promise;
    if (key === 'flows' && n === 3) throw Object.assign(Error('query'), { status });
    return after[key];
  });
  await h.start();
  const late = h.context.doSearch();
  assert.equal(await h.context.doSearch(), false);
  held.resolve();
  assert.equal(await late, false);
  if (status === 503) check(h, after);
  else {
    assert.equal(h.state.screenFailed, true);
    assert.equal(h.state.tracked.size, 0);
    assert.equal(h.state.lastGraph.edges.length, 0);
    assert.deepEqual(h.rows(), []);
    assert.deepEqual(h.phases, ['ready']);
  }
}

// A failed initial read must not consume the saved display of a named canvas.
{
  const h = savedWorkbench((key, count) => {
    if (key === 'graph' && count <= 2) throw new Error('synthetic offline');
    return wire.swap.fresh[key];
  });
  const timer = h.context.setTimeout;
  h.context.setTimeout = (run, delay) => delay === 1500 ? queueMicrotask(run) : timer(run, delay);
  await assert.rejects(h.start(), /synthetic offline/); rejected(h);
  await h.context.doSearch();
  assert.equal(h.state.presentation.timeWindow.end, '2026-03-01 10:30:00');
  assert.equal(h.visible().edges.length, 1);
  assert.deepEqual(h.phases, ['failed']);
  assert.equal(h.state.screenFailed, true);
  assert.deepEqual(h.rows().map(row => row.id), wire.swap.fresh.flows.rows.map(row => row.id));
}

// A peer supplies no revision, membership or write permission. The reread
// service may be down while the case's current committed facts are readable.
for (const kind of ['data', 'reread']) {
  let epoch = after, channel, statusCalls = 0;
  const h = workbench(key => epoch[key]);
  const sent = [];
  h.context.window.BroadcastChannel = class {
    constructor() { channel = this; }
    postMessage(message) { sent.push(plain(message)); }
  };
  h.context.fetch = async () => {
    statusCalls++;
    return { ok: false };
  };
  vm.runInContext(source('unified-import'), h.context);
  await h.start(); check(h, after);
  h.input('fKw', 'draft');
  epoch = reverted;
  channel.onmessage({ data: { caseId: String(cid), kind, analysis_revision: after.stats.analysis_revision } });
  assert.deepEqual(h.rows(), []);
  assert.equal(h.state.tracked.size, 0);
  await flush(); check(h, reverted);
  assert.equal(h.element('fKw').value, 'draft');
  assert.deepEqual(sent, []);
  if (kind === 'reread') assert.ok(statusCalls >= 2);
  await h.nav.dataChanged();
  assert.deepEqual(sent, [{ caseId: String(cid), kind: 'data' }]);
}

// The old list may return after a peer's withdrawal. A failed replacement
// has a retry, never a cached action. A hidden tab reads only on entry.
for (const visible of [true, false]) {
  let channel, epoch = after, reads = 0;
  const h = workbench(key => epoch[key]), c = h.context, late = deferred();
  const retained = { id: 12, filename: 'keep.csv' }, stale = { id: 13, filename: 'removed.csv' };
  c.window.BroadcastChannel = class { constructor() { channel = this; } };
  c.fetch = async path => {
    if (path.endsWith('/reread')) return { ok: true, json: async () => ({ case_id: String(cid), state: 'none' }) };
    assert.equal(path, '/api/batches?case_id=' + cid);
    const n = ++reads;
    if (n === 2) await late.promise;
    if (n === 3) throw Error('list offline');
    return { ok: true, json: async () => n < 3 ? [stale, retained] : [retained] };
  };
  vm.runInContext(source('unified-import'), c);
  vm.runInContext(section(app, 'async function loadBatches()', '/* ---------------- 事件绑定'), c);
  await h.start();
  await c.switchTab('batches');
  const list = h.element('batchList');
  assert.match(list.innerHTML, /removed.csv/);
  const old = c.loadBatches();
  if (!visible) c.switchTab('search');
  channel.onmessage({ data: { caseId: 'other', kind: 'data' } });
  assert.match(list.innerHTML, /removed.csv/);
  epoch = reverted;
  channel.onmessage({ data: { caseId: String(cid), kind: 'data' } });
  assert.equal(list.innerHTML, '');
  assert.equal(h.element('batchCount').textContent, '');
  late.resolve(); await old; await flush();
  assert.equal(reads, visible ? 3 : 2);
  if (!visible) await c.switchTab('batches');
  assert.equal(list.innerHTML, '');
  assert.match(h.element('batchMessage').textContent, /list offline/);
  await h.element('batchRetry').onclick();
  assert.doesNotMatch(list.innerHTML, /removed.csv/);
  assert.match(list.innerHTML, /keep.csv/);
  check(h, reverted);
}

// On returning to A the server may commit after reading the page but
// before delivering it. An observed pending reread calls for a final check.
{
  let epoch = before;
  const h = workbench((key, count) => {
    const result = epoch[key];
    if (key === 'flows' && count === 2) epoch = after;
    return result;
  });
  h.context.fetch = async () => ({ ok: true, json: async () => ({ case_id: String(cid), state: 'pending' }) });
  vm.runInContext(source('unified-import'), h.context);
  await h.start(); check(h, before);
  h.context.selectCase(1);
  h.paints.length = 0;
  await h.openCase(cid);
  check(h, after);
  assert.deepEqual(plain(h.paints), [after.flows.rows.map(row => row.id)]);
}

// A cold opener may never see pending. Keep reading committed revisions
// even if the status route alone is unavailable throughout the commit.
for (const recover of [false, true]) {
  let epoch = before;
  const h = workbench((key, count) => {
    if (!recover && key === 'stats' && count === 2) throw Error('statistics temporarily unavailable');
    return epoch[key];
  }), waits = [];
  h.context.setTimeout = (run, delay) => { if (delay < 120000) waits.push({ run, delay }); };
  const paths = [];
  h.context.fetch = async path => {
    paths.push(path);
    if (path === '/api/v1/cases/1/reread') return { ok: true, json: async () => ({ case_id: '1', state: 'none' }) };
    return paths.length > 3 && recover
      ? { ok: true, json: async () => ({ case_id: String(cid), state: 'current' }) }
      : { ok: false };
  };
  vm.runInContext(source('unified-import'), h.context);
  await h.start();
  for (const delay of [2000, 4000, 8000]) {
    check(h, before);
    assert.equal(waits[0]?.delay, delay);
    if (delay === 8000) epoch = after;
    waits.shift().run(); await flush();
  }
  check(h, after);
  assert.equal(h.reads.filter(r => r.key === 'graph').length, 2);
  assert.equal(waits.length, recover ? 0 : 1);
  h.context.selectCase(1);
  waits.shift()?.run(); await flush();
  assert.deepEqual(paths, [...Array(4).fill('/api/v1/cases/' + cid + '/reread'), '/api/v1/cases/1/reread']);
}

// The notice can precede the commit. Missing status responses cannot leave
// the first, still-current revision in place after that commit.
{
  let epoch = before, channel;
  const h = workbench(key => epoch[key]), timers = [];
  h.context.window.BroadcastChannel = class { constructor() { channel = this; } };
  const timer = h.context.setTimeout;
  h.context.setTimeout = (run, delay) => delay < 60000 ? timers.push(run) : timer(run, delay);
  let reads = 0;
  h.context.fetch = async () => (++reads === 1
    ? { ok: true, json: async () => ({ case_id: String(cid), state: 'none' }) }
    : { ok: false });
  vm.runInContext(source('unified-import'), h.context);
  await h.start();
  channel.onmessage({ data: { caseId: String(cid), kind: 'reread' } });
  await flush(); check(h, before);
  epoch = after;
  timers.shift()(); await flush();
  check(h, after);
  h.context.selectCase(1);
  const count = h.reads.length;
  timers.shift()(); await flush();
  assert.equal(h.reads.length, count);
}

async function hiddenExport(h, format, reply, files) {
  const c = h.context;
  const dialog = h.element('exportActions');
  Object.assign(dialog, { toggleAttribute() {}, showModal() { this.open = true; }, close() { this.open = false; } });
  const requests = [], fetch = c.fetch;
  Object.assign(c, { downloadBlob(blob, name) { files.push([blob, name]); }, jsonOpts: c.jsonOpts || JSON.stringify,
    graphImageExportLines: () => [], graphImageExportFlowIds: () => [], exportHiResPng: async () => 'data:image/png,synthetic',
    fetch: async (path, options) => {
      if (!path.startsWith('/api/export')) return fetch(path, options);
      requests.push(path); return { ok: true, blob: () => reply.promise };
    } });
  c.window.__collectSnapshot = async () => h.state.lastGraph;
  vm.runInContext(section(app, 'function installExportWorkspace(', 'function downloadBlob(')
    + section(app, '  async function exportResponse(', '  exportWorkspace = installExportWorkspace('), c);
  const output = c.exportWorkspace = c.installExportWorkspace({ getContext: c.caseContext, isCurrent: c.isCurrentCase,
    getLabels: () => ({}), getScope: () => ({ graphReady: true, graphAccounts: 2, trackedFlows: h.state.tracked.size }),
    execute: c.executeExportFormat });
  output.open();
  const writing = output.submit(format);
  await flush();
  assert.equal(requests.length, 1, format);
  if (format === 'xlsx') assert.ok(requests[0].includes('membership_digest=' + h.state.lastGraph.membership_digest));
  h.element('btnExportCancel').click();
  assert.equal(dialog.open, false);
  return { output, writing, requests };
}

// Generate against a named, time-filtered graph, then hold delivery after
// hiding the exporter. Exercise the actual unknown-delete reconciliation.
for (const format of ['xlsx', 'html', 'png', 'pdf']) for (const missing of [false, true]) test('hidden ' + format + ' delivery after canvas reconciliation, missing=' + missing, async () => {
  const { canvas, fresh, canvases, cid } = wire.swap;
  const h = savedWorkbench(key => fresh[key]), c = h.context, reply = deferred(), files = [], sent = [];
  await h.start();
  vm.runInContext(source('canvas-workspace'), c);
  c.window.FundsCanvasWorkspace = { ...c.window.FundsCanvasWorkspace,
    createView: () => ({ ask: async () => true, attach() {}, onState() {}, showStatus() {} }) };
  let gone = false, peerChannel;
  const peer = savedWorkbench(key => {
    if (gone && key === 'graph') throw Object.assign(Error('missing'), { status: 404 });
    return fresh[key];
  });
  await peer.start();
  peer.context.window.BroadcastChannel = class { constructor() { peerChannel = this; } };
  vm.runInContext(source('unified-import'), peer.context);
  c.window.BroadcastChannel = class {
    postMessage(data) { sent.push(plain(data)); peerChannel.onmessage({ data }); }
  };
  vm.runInContext(source('unified-import'), c);
  let deletes = 0, malformed = true;
  c.caseRequest = async (path, options) => {
    if (options?.method === 'DELETE') { deletes++; throw new Error('lost receipt'); }
    assert.equal(path, '/api/canvases?case_id=' + cid);
    if (malformed) return [{ name: 'invalid' }];
    gone = missing;
    return missing ? [] : canvases;
  };
  h.installCanvases();
  const actions = c.window.FundsCanvasActions;
  const { output, writing } = await hiddenExport(h, format, reply, files);
  await actions.run('delete');
  assert.equal(actions.status().unknown, true);
  assert.equal(await actions.reconcile(), null);
  assert.equal(actions.acknowledge(), false);
  check(h, fresh);
  assert.equal(output.status().pending, true);
  malformed = false;
  await actions.reconcile();
  assert.equal(actions.acknowledge(), true);
  reply.resolve('file'); await writing;
  assert.equal(deletes, 1);
  assert.equal(files.length, missing ? 0 : 1, format);
  assert.equal(output.status().phase, missing ? 'idle' : 'done');
  assert.equal(h.element('exportFeedback').textContent, missing ? '' : '已开始下载');
  assert.deepEqual(sent, missing ? [{ kind: 'canvas-deleted', caseId: String(cid), canvasId: String(canvas) }] : []);
  await flush();
  if (missing) {
    assert.equal(peer.state.tracked.size, 0); assert.deepEqual(peer.rows(), []);
    assert.equal(h.state.tracked.size, 0); assert.deepEqual(h.rows(), []);
    assert.equal(h.state.lastGraph.edges.length, 0);
    assert.equal(h.element('btnCanvasSave').disabled, true);
  } else { check(h, fresh); check(peer, fresh); }
});

// Ordinary reads can still return the prior commit. Only the matching
// withdrawal settlement releases this case, even across A -> B -> A.
for (const settle of ['receipt', 'retry']) test('queries remain blocked until source verification by ' + settle, async () => {
  let channel, epoch = after;
  const h = workbench(key => epoch[key]), c = h.context, sent = [];
  c.window.BroadcastChannel = class {
    constructor() { channel = this; }
    postMessage(data) { sent.push(plain(data)); }
  };
  c.fetch = async () => ({ ok: true, json: async () => ({ case_id: String(cid), state: 'none' }) });
  const checks = [];
  c.loadImportModule = async () => ({ checkSourceWithdrawal: async (...args) => {
    checks.push(args);
    return epoch === reverted ? 'withdrawn' : false;
  } });
  vm.runInContext(source('unified-import').replace("import('/workspace/assets/import-entry.js')", 'loadImportModule()'), c);
  await h.start(); check(h, after);
  const first = { id: 'source-one', sourceId: 'a'.repeat(16), batchId: '9007199254740994' };
  const second = { id: 'source-two', sourceId: 'b'.repeat(16), batchId: '17' };
  const receive = (kind, withdrawal, caseId = String(cid)) => channel.onmessage({ data: { caseId, kind, withdrawal } });
  const blocked = () => {
    assert.equal(h.state.graphLoading, true);
    assert.equal(h.state.screenRefreshRequired, true);
    assert.equal(h.state.tracked.size, 0); assert.deepEqual(h.rows(), []);
    assert.match(h.element('resultInfo').title, /待核对/);
  };
  receive('withdrawal-pending', first);
  await flush(); blocked();
  const paints = h.paints.length;
  await h.element('btnSearch').onclick(); blocked();
  assert.deepEqual(checks, [[String(cid), first.sourceId, first.batchId, first.id]]);
  receive('data'); receive('withdrawal-pending', second);
  receive('data', first); receive('data', second, 'another');
  receive('data', { ...second, batchId: '18' });
  await flush(); blocked();
  assert.equal(h.paints.length, paints);
  h.nav.show('cases'); h.nav.show('home'); await flush(); blocked();
  c.selectCase(1);
  assert.equal(h.state.screenRefreshRequired, undefined);
  await h.openCase(cid); blocked();
  epoch = reverted;
  if (settle === 'receipt') receive('data', second);
  else {
    await h.element('btnSearch').onclick();
    assert.deepEqual(checks.at(-1), [String(cid), second.sourceId, second.batchId, second.id]);
    assert.deepEqual(sent, [{ caseId: String(cid), kind: 'data', withdrawal: second }]);
  }
  await flush(); check(h, reverted);
  assert.ok(!h.state.screenFailed && !h.state.screenRefreshRequired);
});

// Use actual API responses before and after the same batch withdrawal.
// A successful ordinary list read cannot stand in for the two locked stats.
test('both workbenches recover the remaining 31.00 and its batch after repeated read failures', async () => {
  const { cid, batchId, before, after, rollback, committed } = wire.batches;
  let epoch = before, stats = 0;
  const pages = [], channels = [];
  for (let n = 0; n < 2; n++) {
    const h = workbench(key => epoch[key]), c = h.context;
    c.window.location.search = '?case_id=' + cid;
    c.AbortSignal = AbortSignal;
    c.window.BroadcastChannel = class {
      constructor() { channels.push(this); }
      postMessage(data) { for (const peer of channels) if (peer !== this) peer.onmessage({ data: plain(data) }); }
    };
    c.fetch = async (path, options) => {
      assert.ok(!options?.method);
      if (path.endsWith('/reread')) return { ok: true, json: async () => ({ case_id: String(cid), state: 'none' }) };
      if (path === '/api/v1/cases/' + cid + '/stats') {
        if (++stats <= 2) throw Error('stats offline');
        return { ok: true, json: async () => epoch.confirmed };
      }
      for (const result of [rollback, committed]) {
        if (path === '/api/batches/' + batchId + '/withdrawal?case_id=' + cid + '&operation_id=' + result.operation_id) {
          return { ok: true, json: async () => result };
        }
      }
      assert.equal(path, '/api/batches?case_id=' + cid);
      return { ok: true, json: async () => epoch.batches };
    };
    vm.runInContext(source('unified-import'), c);
    vm.runInContext(section(app, 'async function loadBatches()', '/* ---------------- 事件绑定'), c);
    await h.start(); check(h, before);
    await c.switchTab('batches');
    pages.push(h);
  }
  const writer = pages[0], scope = writer.context.caseContext();
  stats = 2;
  writer.context.window.FundsUnifiedImport.notifyWithdrawal(scope, true, { id: rollback.operation_id, batchId });
  for (const h of pages) assert.deepEqual(h.rows(), []);
  await pages[1].element('batchRetry').onclick(); await flush();
  for (const h of pages) {
    check(h, before);
    assert.equal(h.element('batchRetry').hidden, true);
    assert.ok(h.notices.some(line => line.includes('撤回未生效')));
  }
  stats = 0;
  writer.context.window.FundsUnifiedImport.notifyWithdrawal(scope, true, { id: committed.operation_id, batchId });
  epoch = after;
  for (let attempt = 0; attempt < 2; attempt++) {
    await writer.element('batchRetry').onclick();
    for (const page of pages) {
      await page.context.loadBatches();
      assert.equal(page.element('batchRetry').hidden, false);
      assert.equal(page.element('batchList').innerHTML, '');
      assert.deepEqual(page.rows(), []);
    }
  }
  await writer.element('batchRetry').onclick(); await flush();
  assert.equal(stats, 4);
  for (const h of pages) {
    check(h, after);
    assert.equal(h.element('batchRetry').hidden, true);
    assert.match(h.element('batchList').innerHTML, new RegExp('data-batch-id="' + after.batches[0].id + '"'));
    assert.deepEqual(h.rows().map(row => row.amount), ['31.00']);
  }
});

for (const reason of ['404', 'other missing', 'other remains']) test('named deletion checks current canvas independently: ' + reason, async () => {
  const { canvas, fresh, canvases, cid } = wire.swap;
  const h = workbench(key => key === 'canvases/' + canvas ? wire.swap.saved : fresh[key] ?? wire.swap[key]), c = h.context, sent = [];
  c.window.location.search = '?case_id=' + cid + '&canvas_id=' + canvas;
  await h.start();
  vm.runInContext(source('canvas-workspace'), c);
  c.window.FundsCanvasWorkspace = { ...c.window.FundsCanvasWorkspace,
    createView: () => ({ ask: async () => true, attach() {}, onState() {}, showStatus() {} }) };
  c.window.FundsUnifiedImport = { notifyCanvasDeleted: context => sent.push(context.canvasId) };
  const other = canvas + 100;
  let writes = 0;
  c.caseRequest = async (path, options) => {
    if (options?.method === 'DELETE') {
      writes++;
      if (reason === '404') throw Object.assign(new Error('画布不存在'), { status: 404 });
      throw new Error('receipt lost');
    }
    assert.equal(path, '/api/canvases?case_id=' + cid);
    return reason === 'other remains' ? [...canvases, { id: other, name: 'Other' }] : canvases;
  };
  h.installCanvases();
  const actions = c.window.FundsCanvasActions;
  await actions.run('delete');
  if (reason !== '404') {
    assert.ok(actions.status().unknown);
    c.activateCanvas(other);
    await c.loadGraph(false, c.caseContext(), { tableQuery: 'caller' });
    assert.ok(h.state.tracked.size);
    await actions.reconcile();
    assert.ok(actions.acknowledge());
  }
  assert.equal(writes, 1);
  if (reason === 'other remains') {
    assert.deepEqual(sent, []); assert.ok(h.state.tracked.size);
  } else {
    assert.deepEqual(sent, [reason === '404' ? canvas : other]);
    assert.equal(h.state.tracked.size, 0);
    assert.deepEqual(h.rows(), []);
    assert.equal(h.element('btnCanvasSave').disabled, true);
  }
});

for (const swap of [true, false]) test('delete confirmation across a late window read, swap=' + swap, async () => {
  const { old, fresh, canvas, cid } = wire.swap;
  const gate = deferred(), deletes = [];
  let epoch = old;
  const h = savedWorkbench(async (key, count) => {
    if (key === 'time' && count === 2) { await gate.promise; return epoch.full; }
    return epoch[key];
  });
  await h.start(); check(h, old);
  const c = h.context;
  c.document.getElementById = h.element;
  for (const id of ['canvasActionForm', 'investigationDialog']) {
    Object.assign(h.element(id), { showModal() { this.open = true; }, close() { this.open = false; } });
  }
  vm.runInContext(source('canvas-workspace'), c);
  c.caseRequest = async (path, options) => {
    if (options?.method === 'DELETE') { deletes.push(path); return {}; }
    return [];
  };
  h.installCanvases();
  const pending = c.window.FundsInvestigation.execute('timeWindow');
  await flush();
  assert.equal(h.reads.filter(r => r.key === 'time').length, 2);
  h.element('investigationDialog').close();
  const remove = () => h.element('btnCanvasRemove').onclick();
  const dialog = h.element('canvasActionForm');
  const submit = () => h.element('canvasNameForm').dispatchEvent({ type:'submit', preventDefault() {} });
  const first = remove(); await flush();
  assert.equal(dialog.open, true);
  if (swap) epoch = fresh;
  gate.resolve(); await pending; await flush(); await flush();
  check(h, epoch);
  const open = dialog.open;
  submit(); await first;
  assert.deepEqual({ open, deletes:deletes.length }, { open:!swap, deletes:swap ? 0 : 1 });
  if (swap) {
    check(h, fresh);
    const retry = remove(); await flush();
    assert.equal(dialog.open, true);
    submit(); submit(); await retry;
  }
  assert.deepEqual(deletes, ['/api/canvases/' + canvas + '?case_id=' + cid
    + '&expected_revision=' + epoch.graph.analysis_revision + '&membership_digest=' + epoch.graph.membership_digest]);
});

// Only model an actual button on the requested row. A generic stub
// for every selector can neither take focus nor show that the row left.
function inspectRecord(h, id) {
  const body = h.element('ctxTbody'), close = h.element('ctxClose');
  let focused;
  const button = { dataset: { id }, isConnected: true, focus() { focused = this; } };
  body.dispatchEvent({ type: 'click', target: { closest: () => button } });
  return destination => {
    const query = body.querySelector, focus = close.focus;
    const replacement = { focus() { focused = this; } };
    button.isConnected = destination === 'original';
    close.focus = function () { focused = this; };
    body.querySelector = selector => selector === `.ctx-record[data-id="${id}"]`
      ? (destination === 'close' ? null : replacement) : query.call(body, selector);
    try {
      h.element('ctxDetailBack').onclick();
      assert.equal(focused, { original: button, row: replacement, close }[destination]);
    } finally {
      body.querySelector = query;
      close.focus = focus;
    }
  };
}

// Use real edge tickets, subsequent 409s, path results, graph and table
// responses. Only file delivery is held behind the second read.
for (const action of ['date', 'detail', 'failed refresh', 'missing canvas', 'path addition', 'path swap',
  'date cleared', 'detail back', 'single date', 'single detail', 'single opening',
  'date deleted', 'detail deleted', 'path deleted', 'date cleared success', 'detail back success', 'late load', 'late binding',
  'path unchanged', 'ticket expired', 'row missing', 'date offline', 'late ticket'])
test('hidden Excel before ' + action, async () => {
  const data = action === 'path addition' ? wire.added : wire.swap;
  const { old, fresh, opened, errors, path, edge } = data;
  const deleted = action.endsWith(' deleted'), single = action.startsWith('single');
  const changed = deleted || single || ['date', 'detail', 'date cleared', 'detail back',
    'failed refresh', 'missing canvas', 'path addition', 'path swap'].includes(action);
  let epoch = action === 'path unchanged' ? fresh : old;
  const read = key => epoch[key];
  const h = data === wire.added ? workbench(read, 'saved') : savedWorkbench(read);
  const c = h.context, reply = deferred(), files = [], late = deferred(), calls = [];
  c.window.location.search = '?case_id=' + data.cid + '&canvas_id=' + (data.canvas || 0);
  await h.start();
  const mutations = [];
  if (deleted) {
    c.document.getElementById = h.element;
    vm.runInContext(source('canvas-workspace'), c);
    c.caseRequest = async (url, opts) => { mutations.push(opts?.method); return {}; };
  }
  h.installCanvases();
  c.document.getElementById = h.element;
  const fetch = c.fetch;
  c.fetch = async (url, options) => {
    if (url.startsWith('/api/context/review?')) return { ok:true };
    if (url === '/api/canvas/investigation/paths') {
      calls.push(JSON.parse(options.body));
      if (deleted) return { ok:false, status:404, json:async () => ({ detail:data.deleted.path }) };
      return { ok:true, json:async () => plain(path) };
    }
    return fetch(url, options);
  };
  const { output, writing, requests } = await hiddenExport(h, 'xlsx', reply, files);
  if (action.startsWith('path')) {
    // Each hop prints its amount with the page's own formatter; without it the result never renders.
    vm.runInContext(section(app, 'const fmtMoney =', 'function toast('), c);
    c.FundsGraphRelations = c.window.FundsGraphRelations;
    Object.assign(h.element('investigationDialog'), { showModal() { this.open = true; }, close() { this.open = false; } });
    h.element('pathResults').replaceChildren = function () { this.innerHTML = ''; };
    epoch = fresh;
    await c.window.FundsInvestigation.execute('findGraphPaths');
    const target = data === wire.added ? 'SYN-C' : 'SYN-B';
    for (const [id, value] of Object.entries({ Source:'SYN-A', Target:target, Hops:'4', Mode:'topological', Scope:'all', Currency:'all' })) {
      h.element('path' + id).value = value;
    }
    h.element('pathSearch').dispatchEvent({ type:'click' });
    await flush();
    assert.equal(calls[0]?.end_account, target);
    assert.equal(calls[0].scope, 'all');
  } else {
    c.bindTableHorizontalScroll = () => ({ sync() {} });
    vm.runInContext(section(app, 'const fmtMoney =', 'function toast(')
      + section(app, 'let contextTableScroll = null;', 'async function loadBatches()') + '\nbindContextUI();', c);
    h.element('ctxAnchor .context-links').isConnected = true;
    const api = c.api;
    const id = edge.forward_ids[0], detail = action.includes('detail') || action === 'row missing';
    const fromEdge = action === 'single detail';
    const method = detail ? 'detail' : 'date';
    c.api = async (url, options) => {
      if (action === 'failed refresh' && epoch === fresh && url.startsWith('/api/stats?')) {
        throw Object.assign(new Error('temporary'), { status:503 });
      }
      if (url === '/api/context/edge') {
        assert.deepEqual(JSON.parse(options.body), edge);
        return plain(opened);
      }
      if (!url.startsWith('/api/context/')) return api(url, options);
      if (url.startsWith('/api/context/' + id + '?')) {
        assert.equal(new URL(url, 'http://synthetic.local').searchParams.get('canvas_id'), String(data.canvas));
        return plain(epoch === fresh ? data.updated : data.single);
      }
      const token = options.headers['X-FundsTrace-Review'];
      if (fromEdge && token === opened.review.token) return plain(data.original);
      calls.push({ url, token, body:options.body && JSON.parse(options.body) });
      if (action.includes('cleared') || action.includes('back') || action.startsWith('late ')) await late.promise;
      if (action.endsWith('success')) return detail ? plain(data.original) : { stale:true };
      if (deleted) throw Object.assign(new Error(data.deleted[method]), { status:404 });
      if (single) {
        const { status, body } = data.replies[method];
        if (status === 200) return plain(body);
        throw Object.assign(new Error(body.detail), { status });
      }
      const [status, message] = ({
        'ticket expired':[409, '核对窗口已失效，请重新打开核对'], 'date offline':[503, 'offline'], 'row missing':[404, '流水不存在'],
        'missing canvas':[409, '核对画布已失效，请重新打开核对'],
      })[action] || [409, errors[action] || errors.date];
      throw Object.assign(new Error(message), { status });
    };
    const open = () => c.openContext(null, { ...edge, view:h.state.graphView, revision:h.state.graphView.revision });
    let back;
    const inspect = () => { back = inspectRecord(h, id); };
    const date = value => { h.element('ctxStart').value = value; h.element('ctxStart').onchange(); };
    if (action === 'single opening') epoch = fresh;
    if (!single || fromEdge) await open();
    else await c.openContext(id);
    if (fromEdge) {
      inspect(); await flush();
      await h.element('ctxTraceThis').onclick();
      assert.equal(h.state.ctx.data.review.token, data.single.review.token);
    }
    if (changed) epoch = fresh;
    if (action !== 'single opening') {
      if (detail) inspect(); else date('2026-03-01T09:59');
      if (action.includes('cleared')) date('');
      if (action.includes('back')) back(action.endsWith('success') ? 'row' : 'original');
      if (action === 'late ticket') { c.closeContext(); await open(); }
      if (action === 'late load') await c.loadContext();
      if (action === 'late binding') {
        const generation = h.state.canvasGeneration;
        c.activateCanvas(data.canvas);
        assert.notEqual(h.state.canvasGeneration, generation);
        await c.loadGraph(false);
        await open();
      }
      late.resolve(); await flush();
      assert.equal(calls.length, 1);
      assert.equal(calls[0].url.split('?')[0], detail ? '/api/context/' + (single ? id : '0') + '/record/' + id : '/api/context/summary');
      assert.equal(calls[0].token, (single ? data.single : opened).review.token);
      if (!detail) assert.deepEqual(calls[0].body.flow_ids, data.date_ids);
      if (action === 'date cleared success') assert.equal(h.state.ctx.lineFunds.stale, undefined);
      if (action === 'detail back success') assert.equal(h.element('ctxDetailContent').innerHTML, '');
    }
  }
  reply.resolve('file'); await writing; await flush();
  const published = action.startsWith('path') ? h.element('pathResults').innerHTML.includes('pathDownload') : !h.state.ctx.closed;
  if (action === 'late binding') {
    assert.deepEqual([files.length, h.element('exportFeedback').textContent, published], [0, '', true]);
    assert.equal(h.state.ctx.phase, 'ready');
    assert.deepEqual([...h.state.tracked], old.graph.tracked_ids);
    output.open(); await output.submit('xlsx');
    assert.equal(files.length, 1);
    assert.equal(h.element('exportFeedback').textContent, '已开始下载');
    return;
  }
  assert.deepEqual([files.length, h.element('exportFeedback').textContent, published], changed ? [0, '', false] : [1, '已开始下载', true]);
  if (deleted || action === 'failed refresh' || action === 'missing canvas') {
    if (deleted) {
      assert.equal(h.state.screenFailed, true);
      assert.equal(h.element('btnCanvasSave').disabled, true);
      assert.equal(await h.element('btnCanvasRemove').onclick(), false);
      assert.deepEqual(mutations, []);
    }
    assert.deepEqual(h.rows(), []);
    assert.equal(h.state.tracked.size, 0);
    assert.equal(h.state.lastGraph.edges.length, 0);
    assert.equal(h.state.screenRefreshRequired, true);
    assert.equal(output.status().phase, 'idle');
    return;
  }
  check(h, epoch);
  if (changed) {
    assert.deepEqual(plain(h.state.lastGraph.edges.map(e => [e.target, e.total]).sort()), data === wire.added
      ? [['SYN-B','10.00'],['SYN-C','90.00']] : [['SYN-B','100.00'],['SYN-D','20.00']]);
    output.open(); await output.submit('xlsx');
    assert.equal(files.length, 1);
    assert.ok(requests[1].includes('membership_digest=' + fresh.graph.membership_digest));
  }
});

for (const action of ['members', 'members back', 'deleted', 'deleted back', 'expired', 'offline', 'reopened'])
test('hidden Excel during original column check: ' + action, async () => {
  const data = wire.field, { cid, canvas, card, body, old, fresh } = data;
  const reason = action.split(' ')[0], changed = ['members', 'deleted'].includes(reason);
  const id = card.anchor.id, path = '/api/context/' + id;
  const reply = deferred(), verify = deferred(), files = [], calls = [];
  let epoch = old;
  const h = workbench(key => key === 'canvases/' + canvas ? data.saved : epoch[key] ?? data[key], 'saved', data.cases);
  const c = h.context;
  c.window.location.search = '?case_id=' + cid + '&canvas_id=' + canvas;
  await h.start();
  c.document.getElementById = h.element;
  vm.runInContext(source('canvas-workspace'), c);
  h.installCanvases();
  c.bindTableHorizontalScroll = () => ({ sync() {} });
  vm.runInContext(section(app, 'const fmtMoney =', 'function toast(')
    + section(app, 'let contextTableScroll = null;', 'async function loadBatches()') + '\nbindContextUI();', c);
  const api = c.api, fetch = c.fetch;
  c.fetch = (url, options) => url.startsWith('/api/context/review?') ? Promise.resolve({ok:true}) : fetch(url, options);
  c.api = async (url, options) => {
    if (url.startsWith(path + '?')) return plain(card);
    if (url.startsWith(path + '/record/' + id + '?')) return plain(data.record);
    if (!url.endsWith('/verify')) return api(url, options);
    calls.push([url, options.method, options.headers['X-FundsTrace-Review'], JSON.parse(options.body)]);
    await verify.promise;
    const [status, message] = reason === 'offline' ? [503, 'offline'] : reason === 'expired'
      ? [409, '核对窗口已失效，请重新打开核对'] : data[reason] || data.members;
    throw Object.assign(new Error(message), { status });
  };
  const { writing } = await hiddenExport(h, 'xlsx', reply, files);
  await c.openContext(id);
  const back = inspectRecord(h, id);
  await flush();
  assert.match(h.element('ctxDetailContent').innerHTML, /核证所引原列/);
  h.element('ctxFieldCandidate').value = 'account';
  h.element('ctxFieldColumn').value = '3';
  h.element('ctxFieldColumn').onchange();
  h.element('ctxVerifyField').isConnected = h.element('ctxFieldStatus').isConnected = true;
  const pending = h.element('ctxVerifyField').onclick();
  if (action.endsWith(' back')) back(reason === 'deleted' ? 'close' : 'row');
  if (reason === 'reopened') { c.closeContext(); await c.openContext(id); }
  if (changed) epoch = fresh;
  verify.resolve(); await pending;
  reply.resolve('file'); await writing; await flush();
  assert.deepEqual(calls, [[path + '/record/' + id + '/verify', 'POST', card.review.token, body]]);
  assert.deepEqual([files.length, h.element('exportFeedback').textContent, h.state.ctx.closed],
    changed ? [0, '', true] : [1, '已开始下载', false]);
  assert.deepEqual([...h.state.tracked], epoch.graph.tracked_ids);
  if (reason === 'deleted') {
    assert.equal(h.state.screenFailed, true);
    assert.equal(h.element('btnCanvasSave').disabled, true);
    assert.deepEqual(h.rows(), []);
  } else assert.deepEqual(h.rows().map(r => r.amount), ['4.05']);
  if (changed || reason === 'reopened') assert.equal(h.element('ctxDetailContent').innerHTML, '');
});

for (const action of ['changed', 'unchanged', 'new graph', 'rebound'])
test('superseded Q1 and held Excel: ' + action, async () => {
  const { old, fresh, canvas } = wire.swap;
  const q1 = deferred(), q2 = deferred(), reply = deferred(), files = [];
  let epoch = old;
  const h = savedWorkbench(async (key, n) => {
    if (key !== 'flows' || n === 1) return epoch[key];
    const kw = h.reads.at(-1).url.searchParams.get('kw');
    const page = n === 2 && action !== 'unchanged' ? fresh.flows : epoch.flows;
    if (n === 2) await q1.promise;
    if (n === 3) await q2.promise;
    const rows = page.rows.filter(row => row.trade_no === kw);
    return { ...page, rows, total:rows.length };
  });
  await h.start();
  h.installCanvases();
  const submit = name => { h.input('fKw', name); return h.element('btnSearch').onclick(); };
  const first = submit('SYN-C');
  if (action === 'rebound') h.switchCanvas(canvas);
  if (action === 'new graph' || action === 'rebound') await h.context.loadGraph(false, h.context.caseContext(), { tableQuery:'caller' });
  const second = submit('SYN-B');
  const { writing } = await hiddenExport(h, 'xlsx', reply, files);
  if (action === 'changed') epoch = fresh;
  q1.resolve(); await flush();
  reply.resolve('held'); await writing;
  assert.deepEqual([files.length, h.element('exportFeedback').textContent],
    action === 'changed' ? [0, ''] : [1, '已开始下载']);
  q2.resolve(); await Promise.all([first, second]); await flush();
  assert.equal(h.element('fKw').value, 'SYN-B');
  assert.equal(h.element('queryState').textContent, '已应用');
  assert.equal(h.reads.filter(r => r.key === 'flows').at(-1).url.searchParams.get('kw'), 'SYN-B');
  assert.deepEqual(h.rows().map(row => row.trade_no), ['SYN-B']);
  assert.deepEqual([...h.state.tracked], epoch.graph.tracked_ids);
});

for (const reason of ['revision', 'revision Q2 first', 'case', 'canvas', 'row', 'offline', 'rebound'])
for (const scroll of [false, true])
test('retired page evidence: ' + reason + (scroll ? ' continuation' : ' query'), async () => {
  const q1 = deferred(), q2 = deferred(), file = deferred(), files = [];
  const revised = reason.startsWith('revision'), latestFirst = reason.endsWith('Q2 first');
  const missing = reason === 'case' || reason === 'canvas';
  let epoch = revised ? before : wire.swap.old;
  const h = (revised ? workbench : savedWorkbench)(async (key, n) => {
    if (key !== 'flows') return epoch[key];
    const page = Number(h.reads.at(-1).url.searchParams.get('page'));
    const data = epoch.flows;
    if (n === 2) {
      await q1.promise;
      const message = { case:wire.swap.deleted.flows, canvas:wire.swap.errors.canvas,
        row:'流水不存在', offline:'offline', rebound:wire.swap.deleted.flows }[reason];
      if (message) throw Object.assign(new Error(message), { status:reason === 'offline' ? 503 : 404 });
    }
    if (n === 3) await q2.promise;
    return { ...data, page, size:1, rows:data.rows.slice(page - 1, page) };
  });
  h.state.search.size = 1;
  await h.start();
  h.context.document.getElementById = h.element;
  vm.runInContext(source('canvas-workspace'), h.context);
  h.installCanvases();
  // Generate against the old graph before either query starts. For a
  // rebound, protect the replacement binding's newly generated file.
  const exportFile = () => hiddenExport(h, 'xlsx', file, files);
  let pending = reason === 'rebound' ? null : await exportFile();
  if (revised) epoch = after;
  const submit = name => { h.input('fKw', name); return h.element('btnSearch').onclick(); };
  if (scroll) {
    const viewport = h.element('flowTableScroll');
    viewport.scrollHeight = viewport.clientHeight;
    viewport.dispatchEvent({ type:'wheel', deltaX:0, deltaY:100 });
  } else submit('Q1');
  await flush();
  if (reason === 'rebound') {
    h.switchCanvas(wire.swap.canvas);
    await h.context.loadGraph(false, h.context.caseContext(), { tableQuery:'caller' });
    pending = await exportFile();
  }
  const current = submit('Q2');
  const queries = () => h.reads.filter(r => r.key === 'flows').map(r => r.url.searchParams.get('kw'));
  assert.deepEqual(queries(), [null, scroll ? null : 'Q1', 'Q2']);
  const { writing, output, requests } = pending;
  (latestFirst ? q2 : q1).resolve(); await flush();
  file.resolve('old'); await writing;
  assert.deepEqual([files.length, h.element('exportFeedback').textContent],
    revised || missing ? [0, ''] : [1, '已开始下载']);
  (latestFirst ? q1 : q2).resolve(); await current; await flush();
  assert.equal(requests.length, 1);
  if (missing) {
    assert.equal(h.state.screenFailed, true);
    assert.equal(h.element('btnCanvasSave').disabled, true);
    assert.deepEqual(h.rows(), []);
    assert.equal(h.state.tracked.size, 0);
  } else {
    assert.deepEqual([...h.state.tracked], epoch.graph.tracked_ids);
    assert.equal(h.element('queryState').textContent, '已应用');
    if (revised) {
      assert.equal(h.state.lastGraph.analysis_revision, after.graph.analysis_revision);
      output.open(); await output.submit('xlsx');
      assert.equal(files.length, 1);
      assert.ok(requests[1].includes('expected_revision=' + after.graph.analysis_revision));
    }
  }
  assert.deepEqual(queries().slice(3), revised ? ['Q2'] : []);
});

test('a case reopens on the canvas it last showed, unless a link names one or that canvas is gone', async () => {
  const { cid: owner, canvas, old } = wire.swap;
  const opened = async (h, search, last) => {
    const kept = [];
    h.context.window.FundsCanvasMemory = { last: id => last[id] || 0, remember: (...pair) => kept.push(pair) };
    h.context.window.location.search = search;
    await h.start();
    assert.deepEqual(h.phases, ['ready']);
    return kept;
  };
  // Nothing but the case is named: the remembered canvas opens with its own graph, table and saved view.
  let h = savedWorkbench(key => old[key]), kept = await opened(h, '?case_id=' + owner, { [owner]: canvas });
  assert.equal(h.state.canvasId, canvas);
  assert.equal(h.element('canvasSel').value, String(canvas));
  for (const key of ['graph', 'flows']) assert.deepEqual([...new Set(h.reads.filter(r => r.key === key).map(r => r.url.searchParams.get('canvas_id')))], [String(canvas)]);
  assert.equal(h.state.presentation.timeWindow.end, '2026-03-01 10:30:00');
  assert.deepEqual(kept.at(-1), [owner, canvas]);
  // The remembered canvas was deleted: the default canvas opens as usual, with no failure, and the memory is dropped.
  h = workbench(key => key === 'canvases' ? [] : before[key]); kept = await opened(h, '?case_id=' + cid, { [cid]: 987654 });
  check(h, before);
  assert.equal(h.state.canvasId, 0);
  assert.equal(h.element('canvasSel').value, '0');
  assert.deepEqual(kept[0], [cid, 0]);
  // It is still listed but cannot be read or restored: one attempt, then the default canvas, ready, with nothing remembered
  // until the opening completes. The next start does not try it again.
  for (const broken of [() => { throw Object.assign(Error('Synthetic'), { status: 500 }); }, () => null, () => [], () => ({ id: 987654, name: 'Synthetic', snapshot: { nodes: 7, edges: [] } })]) {
    h = workbench(key => key === 'canvases' ? [{ id: 987654, name: 'Synthetic' }] : key === 'canvases/987654' ? broken() : before[key]);
    kept = await opened(h, '?case_id=' + cid, { [cid]: 987654 });
    check(h, before);
    assert.equal(h.state.canvasId, 0);
    assert.equal(h.element('canvasSel').value, '0');
    assert.equal(h.state.screenFailed, undefined);
    assert.deepEqual(kept[0], [cid, 0], 'forgotten before the attempt');
    assert.ok(kept.every(pair => pair[1] === 0), 'a canvas that failed is never written back');
    assert.equal(h.reads.filter(r => r.key === 'canvases/987654').length, 1);
  }
  // Statistics fail before the canvas is resolved: the failed opening keeps the default canvas, not the remembered one,
  // and its retry reads the default canvas.
  h = workbench((key, n) => { if (key === 'stats' && n === 1) throw Object.assign(Error('stats'), { status: 503 }); return key === 'canvases' ? [] : before[key]; });
  h.context.window.FundsCanvasMemory = { last: () => 987654, remember() {} };
  h.context.window.location.search = '?case_id=' + cid;
  await assert.rejects(h.start(), /stats/);
  assert.equal(h.state.canvasId, 0);
  assert.equal(await h.context.doSearch(), true);
  assert.ok(h.reads.filter(r => r.key === 'flows' || r.key === 'graph').every(r => (r.url.searchParams.get('canvas_id') || '0') === '0'));
  // Once the workbench is open, a canvas chosen while an earlier screen is still loading is recorded like any other;
  // only the opening of the workbench itself waits for its end.
  h = workbench(key => key === 'canvases' ? [] : before[key]); kept = await opened(h, '?case_id=' + cid, {});
  for (const [screen, recorded] of [[{ context: h.context.caseContext(), dirty: false }, true], [{ context: h.context.caseContext(), dirty: false, startup: Promise.resolve(true) }, false]]) {
    kept.length = 0; h.state.firstScreen = screen;
    h.context.activateCanvas(31); h.context.activateCanvas(0);
    assert.deepEqual(kept, recorded ? [[cid, 31], [cid, 0]] : []);
    delete h.state.firstScreen;
  }
  // A link to the default canvas is a link: the memory does not overrule it, and the default canvas becomes the last shown.
  let asked = 0;
  h = workbench(key => key === 'canvases' ? [{ id: 987654, name: 'Synthetic' }] : before[key]);
  h.context.window.FundsCanvasMemory = { last() { asked++; return 987654; }, remember: (...pair) => kept.push(pair) };
  h.context.window.location.search = '?case_id=' + cid + '&canvas_id=0';
  kept = []; await h.start(); check(h, before);
  assert.equal(h.state.canvasId, 0);
  assert.ok(h.reads.every(r => r.key !== 'canvases/987654'));
  assert.deepEqual(kept.at(-1), [cid, 0]);
});

test('the canvas memory keeps valid pairs only, the latest sixteen cases, and forgets a case sent back to its default canvas', () => {
  const store = new Map(), c = vm.createContext({ window: {}, preferenceStorage: { getItem: key => store.get(key) ?? null,
    setItem: (key, value) => store.set(key, value), removeItem: key => store.delete(key) } });
  vm.runInContext(section(app, 'const CANVAS_MEMORY', 'let linkedCanvas'), c);
  const memory = c.window.FundsCanvasMemory, text = () => store.get('fund_last_canvas');
  memory.remember(3, 12); memory.remember(2, 7); memory.remember(3, 14);
  assert.equal(text(), '2:7,3:14');
  assert.deepEqual([memory.last(3), memory.last('2'), memory.last(9)], [14, 7, 0]);
  memory.remember(2, 0); assert.equal(text(), '3:14');
  memory.remember(3, 0); assert.equal(store.has('fund_last_canvas'), false);
  for (const bad of [[0, 4], ['x', 4], [null, 4]]) memory.remember(...bad);
  assert.equal(store.has('fund_last_canvas'), false);
  for (const stale of ['3', '3:0', '{"3":12}', '3:12,']) { store.set('fund_last_canvas', stale); assert.equal(memory.last(3), 0); }
  for (let owner = 1; owner <= 20; owner++) memory.remember(owner, owner + 100);
  assert.equal(text().split(',').length, 16);
  assert.deepEqual([memory.last(4), memory.last(5), memory.last(20)], [0, 105, 120]);
  assert.match(text(), /^[1-9]\d{0,18}:[1-9]\d{0,18}(?:,[1-9]\d{0,18}:[1-9]\d{0,18}){0,15}$/);
});
