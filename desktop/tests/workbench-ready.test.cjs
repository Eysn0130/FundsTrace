'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { setImmediate: flush } = require('node:timers/promises');

function workbench() {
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
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../../static/app.js'), 'utf8'), context);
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

for (const scenario of ['current', 'frame replaced', 'canvas rebound during list read']) test(
  `embedded case selection during startup, ${scenario}`, async () => {
    const { context: c, listeners, gate, pages, signals, start } = switchingWorkbench();
    const results = [], frame = { contentDocument: {}, addEventListener() {},
      contentWindow: { postMessage(message) { if (message.type === 'result') results.push(message.ok); } } };
    const query = c.document.querySelector;
    c.document.querySelector = selector => selector === '#casesFrame' ? frame : { ...query(selector), addEventListener() {} };
    c.location = new URL(c.window.location.href);
    c.window.FundsWorkspaceSession = { lastCanvas: () => 0, restore() {} };
    c.refreshManagedCases = async () => {
      if (scenario === 'canvas rebound during list read') { c.activateCanvas(7); c.activateCanvas(0); }
      return [{ id: 2 }];
    };
    vm.runInContext(fs.readFileSync(path.join(__dirname, '../../static/app-navigation.js'), 'utf8'), c);
    const opening = start();
    await flush();
    const change = listeners.get('message')({ origin: c.location.origin, source: frame.contentWindow, data: {
      channel: 'fundstrace:workspace', version: 1, type: 'request', action: 'select-case', requestId: 'early',
      caseId: '1', generation: 1, payload: { caseId: '2' },
    } });
    if (scenario === 'frame replaced') frame.contentDocument = {};
    gate.resolve();
    c.projection.resolve();
    await Promise.all([opening, change]);
    assert.deepEqual(results, [scenario === 'current']);
    assert.deepEqual(pages, scenario === 'current' ? ['1/0', '2/0'] : ['1/0']);
    assert.deepEqual(signals, [{ type: 'funds-trace:workbench', detail: 'ready' }]);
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
