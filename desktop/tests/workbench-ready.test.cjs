'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { setImmediate: flush } = require('node:timers/promises');

function workbench(loadAgent) {
  const listeners = new Map(), signals = [];
  const storage = { getItem: () => null, setItem() {} };
  const context = vm.createContext({
    window: { location: { href: 'http://127.0.0.1:54321/', search: '' }, history: { replaceState() {} },
      addEventListener: (name, listener) => listeners.set(name, listener),
      dispatchEvent: event => signals.push({ type: event.type, detail: event.detail }) },
    document: { querySelector: () => ({}), querySelectorAll: () => [] },
    localStorage: storage, FundsMoney: { count: String }, URL, URLSearchParams, clearTimeout, setTimeout,
    CustomEvent: class { constructor(type, options) { this.type = type; this.detail = options.detail; } },
  });
  const source = fs.readFileSync(path.join(__dirname, '../../static/app.js'), 'utf8');
  if (loadAgent) {
    context.window.FundsAgentWorkbench = {};
    context.loadAgent = loadAgent;
  }
  vm.runInContext(loadAgent ? source.replace("import('/__agent/loader.js')", 'loadAgent(window.FundsAppNavigation)') : source, context);
  for (const name of ['initWatermark', 'bindUI', 'installNeighborhood', 'installNodeFinder', 'initGraph', 'installAnnotationDialog',
    'refreshStats', 'loadGraph', 'applyPendingFocusEdge', 'refreshCanvasList']) {
    vm.runInContext(`${name} = async () => {}`, context);
  }
  vm.runInContext(`
    loadCases = async () => {
      state.caseId = 1; state.caseGeneration++; state.canvasGeneration++;
      return caseContext();
    };
    window.FundsTableDrafts = { openingCurrent: () => isCurrentCase(state.firstScreen.context)
      && state.firstScreen.graph === state.lastGraph && state.firstScreen.stats === state.stats };
    window.FundsInvestigation = { waitForOpeningProjection: () => projection.promise };
  `, context);
  return { context, listeners, signals, start: listeners.get('DOMContentLoaded') };
}

test('workbench readiness waits for the first query instead of DOM or backend health alone', async () => {
  const harness = workbench();
  const search = harness.context.search = Promise.withResolvers();
  const projection = harness.context.projection = Promise.withResolvers();
  vm.runInContext(`doSearch = () => state.firstScreen.follow(search.promise.then(() => {
    state.firstScreen.graph = state.lastGraph; state.firstScreen.stats = state.stats;
    return true;
  }))`, harness.context);
  const starting = harness.start();
  await new Promise(yes => setImmediate(yes));
  assert.deepEqual(harness.signals, []);
  search.resolve(); await new Promise(yes => setImmediate(yes));
  assert.deepEqual(harness.signals, []);
  projection.resolve(); await starting;
  assert.deepEqual(harness.signals, [{ type: 'funds-trace:workbench', detail: 'ready' }]);
});

function switchingWorkbench() {
  const h = workbench(), { context: c } = h;
  const gate = c.gate = Promise.withResolvers(), pages = c.pages = [];
  const select = { value: '0', selectedOptions: [{ textContent: 'Synthetic' }] };
  c.document.querySelector = selector => selector === '#canvasSel' ? select : { style: {} };
  c.document.addEventListener = () => {};
  c.window.FundsCanvasWorkspace = {
    createView: () => ({ attach() {} }),
    create: () => ({ status: () => ({}), blocked: () => false, sync() {} }),
  };
  vm.runInContext(`
    bindCanvases();
    hasNodeDrafts = () => false;
    selectCase = id => { state.caseId = id; state.caseGeneration++; state.canvasGeneration++; };
    activateCanvas = id => { state.canvasId = id; state.canvasGeneration++; };
    caseRequest = async () => ({ id: 7, snapshot: { nodes: [], edges: [] } });
    loadGraph = async () => { if (state.caseId === 1 && !state.canvasId) await gate.promise; };
    doSearch = () => {
      pages.push([state.caseId, state.canvasId].join('/'));
      state.firstScreen.graph = state.lastGraph; state.firstScreen.stats = state.stats;
      return state.firstScreen.follow(Promise.resolve(true));
    };
  `, c);
  c.projection = Promise.withResolvers();
  return { ...h, gate, pages, select };
}

for (const target of ['case', 'canvas']) test(`early ${target} selection follows the original workbench readiness exactly once`, async () => {
  const { context: c, gate, pages, signals, select, start } = switchingWorkbench();
  const opening = start();
  await flush();
  if (target === 'canvas') {
    gate.resolve();
    await flush();
    select.value = '7';
  }
  const change = target === 'case' ? c.openManagedCase(2, c.caseContext()) : select.onchange({ target: select });
  await flush();
  const pending = c.caseContext();
  gate.resolve();
  c.projection.resolve();
  await Promise.all([opening, change]);
  assert.equal(pending.caseId, 1);
  assert.equal(pending.canvasId, 0);
  assert.deepEqual(pages, ['1/0', target === 'case' ? '2/0' : '1/7']);
  assert.deepEqual(signals, [{ type: 'funds-trace:workbench', detail: 'ready' }]);
});

async function embeddedWorkbench() {
  const h = switchingWorkbench(), { context: c, listeners } = h;
  vm.runInContext("state.cases = [{ id: 1, name: 'A' }, { id: 2, name: 'B' }]", c);
  const results = [], pending = [], events = {};
  const frame = { contentDocument: {}, addEventListener(type, listener) { events[type] = listener; },
    contentWindow: { postMessage(message) {
      if (message.type === 'result') results.push([message.requestId, message.ok]);
      if (message.type === 'context') pending.push(message.navigationPending);
    } } };
  const query = c.document.querySelector;
  c.document.querySelector = selector => selector === '#casesFrame' ? frame : { ...query(selector), addEventListener() {}, classList: { toggle() {} } };
  c.location = new URL(c.window.location.href);
  c.window.FundsWorkspaceSession = { lastCanvas: () => 0, restore() {}, retainedCaseIds: () => [] };
  c.caseRequest = async () => [{ id: 1, name: 'A' }, { id: 2, name: 'B' }];
  c.window.FundsImportWorkflow = { restore() {}, canWrite: async () => true };
  c.history = c.window.history;
  c.requestAnimationFrame = () => {};
  c.toast = () => {};
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../../static/app-navigation.js'), 'utf8'), c);
  let instanceId = 'workspace-original';
  const send = data => listeners.get('message')({ origin: c.location.origin, source: frame.contentWindow,
    data: { channel: 'fundstrace:workspace', version: 1, instanceId, ...data } });
  const request = (requestId, action = 'select-case') => send({ type: 'request', requestId, action,
    caseId: '1', generation: 1, payload: action === 'select-case' ? { caseId: '2' } : { canvasId: '7' } });
  const replace = async () => {
    frame.contentDocument = {};
    events.load();
    instanceId = 'workspace-replacement';
    await send({ type: 'ready' });
  };
  const opening = h.start();
  await flush();
  await send({ type: 'ready' });
  return { ...h, opening, frame, send, request, replace, results, pending, load: events.load };
}

for (const phase of ['current', 'startup', 'list', 'permission', 'file', 'instance', 'document', 'window', 'canvas ABA']) test(
  `embedded case selection keeps its initiating document and binding through ${phase}`, async () => {
    const { context: c, gate, pages, signals, opening, request, replace, results, frame, send } = await embeddedWorkbench();
    const held = Promise.withResolvers();
    const read = c.caseRequest;
    if (phase === 'permission') c.window.FundsImportWorkflow.canWrite = () => held.promise;
    else if (phase === 'file') c.window.FundsAgentOutputs = { confirmFileClose: () => held.promise };
    else c.caseRequest = async () => { await held.promise; return read(); };
    const change = request('early');
    if (phase === 'startup') await replace();
    gate.resolve(); c.projection.resolve();
    await opening; await flush();
    if (phase === 'canvas ABA') { c.activateCanvas(7); c.activateCanvas(0); }
    if (phase === 'document') frame.contentDocument = {};
    if (phase === 'instance') await send({ type: 'ready', instanceId: 'another-instance' });
    if (phase === 'window') frame.contentWindow = { ...frame.contentWindow };
    if (['list', 'permission', 'file'].includes(phase)) await replace();
    held.resolve(true);
    await change;
    assert.deepEqual(results, phase === 'current' ? [['early', true]] : phase === 'canvas ABA' ? [['early', false]] : []);
    assert.deepEqual(pages, phase === 'current' ? ['1/0', '2/0'] : ['1/0']);
    assert.equal(c.caseContext().caseId, phase === 'current' ? 2 : 1);
    assert.deepEqual(signals, [{ type: 'funds-trace:workbench', detail: 'ready' }]);
  });

for (const action of ['select-case', 'open-canvas']) test(
  `the initiating document can finish loading during ${action}`, async () => {
    const h = await embeddedWorkbench(), c = h.context;
    const held = Promise.withResolvers();
    const read = c.caseRequest;
    c.caseRequest = async () => { await held.promise; return read(); };
    c.api = async () => { await held.promise; return { id: 7 }; };
    const change = h.request('original', action);
    h.gate.resolve(); c.projection.resolve(); await h.opening; await flush();
    assert.equal(h.pending.at(-1), true);
    h.load();
    await h.send({ type: 'ready' });
    assert.equal(h.pending.at(-1), true);
    held.resolve();
    await change;
    assert.deepEqual(h.results, [['original', true]]);
    assert.deepEqual(h.pages, ['1/0', action === 'select-case' ? '2/0' : '1/7']);
    assert.deepEqual(h.signals, [{ type: 'funds-trace:workbench', detail: 'ready' }]);
  });

test('a retired list cannot publish or release the next document’s selection', async () => {
  const h = await embeddedWorkbench(), c = h.context;
  const old = Promise.withResolvers(), next = Promise.withResolvers();
  h.gate.resolve(); c.projection.resolve(); await h.opening;
  c.caseRequest = () => old.promise;
  const first = h.request('old');
  await h.replace();
  assert.equal(h.pending.at(-1), false);
  await h.send({ type: 'request', action: 'select-case', requestId: 'old-instance', instanceId: 'workspace-original',
    caseId: '1', generation: 1, payload: { caseId: '2' } });
  assert.equal(h.pending.at(-1), false);
  c.caseRequest = () => next.promise;
  const second = h.request('new');
  old.resolve([{ id: 2, name: 'old' }]); await first;
  assert.equal(h.pending.at(-1), true);
  assert.deepEqual(h.results, []);
  assert.equal(c.caseContext().caseId, 1);
  assert.equal(vm.runInContext('state.cases[1].name', c), 'B');
  next.resolve([{ id: 2, name: 'new' }]); await second;
  assert.deepEqual(h.results, [['new', true]]);
  assert.deepEqual(h.pages, ['1/0', '2/0']);
  assert.equal(h.pending.at(-1), false);
});

// Three cases on the real host scripts; each case's first graph read can be held open.
async function threeCases() {
  const h = await embeddedWorkbench(), c = h.context, held = new Map(), sent = [], contexts = [];
  h.gate.resolve(); c.projection.resolve(); await h.opening; await flush();
  c.held = held;
  const cases = [{ id: 1, name: 'A' }, { id: 2, name: 'B' }, { id: 3, name: 'C' }];
  vm.runInContext(`state.cases = ${JSON.stringify(cases)};
    loadGraph = async () => { const id = state.caseId; await held.get(id)?.promise; if (state.caseId === id) state.graphLoading = false; };`, c);
  c.caseRequest = async path => path === '/api/cases' ? cases : { id: 7, snapshot: { nodes: [], edges: [] } };
  const deliver = h.frame.contentWindow.postMessage;
  h.frame.contentWindow.postMessage = message => {
    if (message.type === 'result') sent.push(message);
    if (message.type === 'context') contexts.push([message.caseId, message.name]);
    deliver(message);
  };
  const from = c.caseContext();
  const choose = (requestId, caseId, context = c.caseContext()) => h.send({ type: 'request', action: 'select-case', requestId,
    caseId: String(context.caseId), generation: context.generation, payload: { caseId } });
  return { ...h, c, held, sent, contexts, from, choose, hold: id => { held.set(id, Promise.withResolvers()); return held.get(id); } };
}

test('a case chosen while the one before it is still loading opens at once, and nothing of the earlier one follows', async () => {
  const h = await threeCases(), slow = h.hold(2);
  const first = h.choose('b', '2'); await flush();
  assert.equal(h.c.caseContext().caseId, 2);
  await h.choose('c', '3');
  assert.equal(h.c.caseContext().caseId, 3);
  assert.deepEqual(h.sent.map(item => [item.requestId, item.ok]), [['c', true]]);
  const settled = [...h.pages];
  slow.resolve(); await first; await flush();
  assert.equal(h.c.caseContext().caseId, 3);
  assert.deepEqual(h.pages, settled);
  assert.equal(h.pages.some(page => page.startsWith('2/')), false);
  assert.deepEqual(h.contexts.at(-1), ['3', 'C']);
  assert.equal(h.pending.at(-1), false);
});

test('of several choices waiting on the case list only the last opens, and the others are not reported as failures', async () => {
  const h = await threeCases(), list = Promise.withResolvers(), read = h.c.caseRequest;
  h.c.caseRequest = async path => { await list.promise; return read(path); };
  const all = [h.choose('b', '2'), h.choose('c', '3'), h.choose('b-again', '2'), h.choose('c-last', '3')];
  await flush(); list.resolve(); await Promise.all(all);
  assert.equal(h.c.caseContext().caseId, 3);
  assert.equal(h.c.caseContext().generation, h.from.generation + 1);
  assert.deepEqual(h.sent.filter(item => item.requestId !== 'c-last').map(item => [item.ok, item.superseded]), [[false, true], [false, true], [false, true]]);
  assert.equal(h.sent.find(item => item.requestId === 'c-last').ok, true);
});

test('choosing the case still shown calls off a switch that has not happened yet', async () => {
  const h = await threeCases(), list = Promise.withResolvers(), read = h.c.caseRequest;
  h.c.caseRequest = async path => { await list.promise; return read(path); };
  const all = [h.choose('b', '2'), h.choose('back', '1')];
  await flush(); list.resolve(); await Promise.all(all);
  assert.deepEqual({ ...h.c.caseContext() }, { ...h.from });
  assert.equal(h.sent.find(item => item.requestId === 'back').ok, true);
});

test('a choice sent before the page heard of its own switch counts, one from any other old binding does not', async () => {
  const h = await threeCases(), slow = h.hold(2);
  const first = h.choose('b', '2'); await flush();
  await h.choose('c', '3', h.from);
  assert.equal(h.c.caseContext().caseId, 3);
  slow.resolve(); await first;
  await h.choose('old', '2', h.from);
  assert.equal(h.c.caseContext().caseId, 3);
  assert.equal(h.sent.find(item => item.requestId === 'old').ok, false);
});

test('several choices sent before the page heard of its own switch: always the last one opens', async () => {
  const cases = ['1', '2', '3'];
  for (const x of cases) for (const y of cases) for (const z of cases) {
    const h = await threeCases(), slow = h.hold(2), list = Promise.withResolvers(), read = h.c.caseRequest;
    const first = h.choose('b', '2'); await flush();
    h.c.caseRequest = async path => { await list.promise; return read(path); };
    const all = [h.choose('x', x, h.from), h.choose('y', y, h.from), h.choose('z', z, h.from)];
    await flush(); list.resolve(); slow.resolve(); await Promise.all([first, ...all]);
    assert.equal(String(h.c.caseContext().caseId), z, [x, y, z].join());
    assert.equal(h.sent.find(item => item.requestId === 'z').ok, true);
    assert.equal(h.sent.filter(item => ['x', 'y'].includes(item.requestId)).every(item => item.superseded), true);
    assert.equal(h.pending.at(-1), false);
  }
});

test('a case chosen while the earlier one settles on its last canvas still opens', async () => {
  const h = await threeCases(), slow = h.hold(2), list = Promise.withResolvers(), read = h.c.caseRequest;
  const first = h.choose('b', '2'); await flush();
  h.c.caseRequest = async path => { await list.promise; return read(path); };
  const second = h.choose('c', '3'); await flush();
  h.c.activateCanvas(7); vm.runInContext('state.firstScreen.context = caseContext()', h.c);
  list.resolve(); await second;
  assert.equal(h.c.caseContext().caseId, 3);
  slow.resolve(); await first;
  assert.equal(h.c.caseContext().caseId, 3);
});

test('the last choice wins between the list and the selector at the top', async () => {
  for (const last of ['selector', 'list']) {
    const h = await threeCases(), permission = Promise.withResolvers();
    h.c.window.FundsImportWorkflow.canWrite = () => permission.promise;
    const list = () => h.choose('list', '3'), selector = () => h.c.openManagedCase(2, h.c.caseContext());
    const all = last === 'selector' ? [list(), selector()] : [selector(), list()];
    await flush(); permission.resolve(true); await Promise.all(all);
    assert.equal(h.c.caseContext().caseId, last === 'selector' ? 2 : 3, last);
  }
});

test('an unfinished import keeps the case, and the refusal of the last choice is answered', async () => {
  const h = await threeCases();
  h.c.window.FundsImportWorkflow.canWrite = async () => false;
  await Promise.all([h.choose('b', '2'), h.choose('c', '3')]);
  assert.deepEqual({ ...h.c.caseContext() }, { ...h.from });
  const last = h.sent.find(item => item.requestId === 'c');
  assert.equal(last.ok, false); assert.equal(last.superseded, undefined);
  assert.equal(h.pending.at(-1), false);
});

for (const phase of ['current', 'permission', 'snapshot', 'other activation']) test(`embedded open-canvas ownership at ${phase}`, async () => {
  const h = await embeddedWorkbench(), c = h.context, gate = Promise.withResolvers();
  h.gate.resolve(); c.projection.resolve(); await h.opening;
  const reads = [];
  if (phase === 'permission') c.window.FundsImportWorkflow.canWrite = () => gate.promise;
  c.api = async path => { reads.push(path); await gate.promise; return { id: 7 }; };
  const change = h.request('jump', 'open-canvas');
  await flush();
  if (phase === 'other activation') c.activateCanvas(7);
  else if (phase !== 'current') await h.replace();
  gate.resolve(true); await change;
  assert.deepEqual(reads, phase === 'permission' ? [] : ['/api/canvases/7?case_id=1']);
  assert.equal(c.caseContext().canvasGeneration, ['current', 'other activation'].includes(phase) ? 2 : 1);
  assert.deepEqual(h.results, ['current', 'other activation'].includes(phase) ? [['jump', phase === 'current']] : []);
  assert.deepEqual(h.pages, phase === 'current' ? ['1/0', '1/7'] : ['1/0']);
});

test('a real canvas rebind during startup rejects the opening and the waiting case switch', async () => {
  const { context: c, gate, pages, signals, start } = switchingWorkbench();
  const opening = start();
  await flush();
  const change = c.openManagedCase(2, c.caseContext());
  c.activateCanvas(7); c.activateCanvas(0);
  gate.resolve();
  c.projection.resolve();
  await assert.rejects(opening, /启动期间案件或画布已切换/);
  assert.equal(await change, false);
  assert.equal(c.caseContext().caseId, 1);
  assert.deepEqual(pages, []);
  assert.deepEqual(signals, [{ type: 'funds-trace:workbench', detail: 'failed' }]);
});

test('initialization failure signals failure and never publishes a ready workbench', async () => {
  const harness = workbench();
  vm.runInContext('loadCases = async () => { throw new Error("synthetic unavailable cases"); }', harness.context);
  await assert.rejects(harness.start(), /synthetic unavailable/);
  assert.deepEqual(harness.signals, [{ type: 'funds-trace:workbench', detail: 'failed' }]);
});

test('business preload forwards only fixed readiness states and no event data', () => {
  const listeners = new Map(), calls = [];
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../preload.cjs'), 'utf8'), {
    window: { addEventListener: (name, callback) => listeners.set(name, callback) },
    require: name => {
      assert.equal(name, 'electron');
      return { contextBridge: { exposeInMainWorld() {} }, ipcRenderer: { on() {}, send: (...args) => calls.push(args) } };
    },
  });
  const notify = listeners.get('funds-trace:workbench');
  for (const detail of [undefined, 'arbitrary', { ready: true }, ['ready']]) notify({ detail });
  assert.deepEqual(calls, []);
  notify({ detail: 'ready' }); notify({ detail: 'failed' });
  assert.deepEqual(calls, [['funds-trace:workbench', 'ready'], ['funds-trace:workbench', 'failed']]);
});

test('business preload publishes its fixed shell offset and updates page zoom on resize', () => {
  const listeners = new Map(), css = new Map();
  let zoom = 1;
  const root = { dataset: {}, style: { setProperty: (name, value) => css.set(name, value) } };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../preload.cjs'), 'utf8'), {
    process: { argv: ['--funds-trace-content-offset=44'], isMainFrame: true },
    document: { documentElement: root },
    window: { addEventListener: (name, callback) => listeners.set(name, callback) },
    require: name => {
      assert.equal(name, 'electron');
      return { contextBridge: { exposeInMainWorld() {} }, ipcRenderer: { on() {} },
        webFrame: { getZoomFactor: () => zoom } };
    },
  });
  listeners.get('DOMContentLoaded')();
  assert.equal(css.get('--funds-window-content-offset'), '44px');
  assert.equal(css.get('--funds-window-page-zoom'), '1');
  zoom = 1.44;
  listeners.get('resize')();
  assert.equal(css.get('--funds-window-content-offset'), '44px');
  assert.equal(css.get('--funds-window-page-zoom'), '1.44');
});

test('a cached workbench cannot register its files page before navigation has loaded', async () => {
  const starts = [];
  const harness = workbench(navigation => starts.push(navigation));
  assert.deepEqual(starts, []);
  // index.html registers navigation after app.js. It can hide the browser
  // caption, leaving a narrow dock without a visible reopen control.
  const navigation = harness.context.window.FundsAppNavigation = { registerPage() {}, sync() {} };
  harness.context.projection = Promise.withResolvers();
  harness.context.projection.resolve();
  vm.runInContext(`doSearch = () => state.firstScreen.follow(Promise.resolve().then(() => {
    state.firstScreen.graph = state.lastGraph;
    state.firstScreen.stats = state.stats;
    return true;
  }))`, harness.context);
  await harness.start();
  assert.deepEqual(harness.signals, [{ type: 'funds-trace:workbench', detail: 'ready' }]);
  assert.deepEqual(starts, [navigation]);
});
