import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { harness } from './legacy_navigation_harness.mjs';

const source = name => readFileSync(new URL(`../static/${name}`, import.meta.url), 'utf8');
const flush = () => new Promise(resolve => setImmediate(resolve));
const response = (value, status = 200) => ({ ok: status === 200, status,
  headers: { get: () => 'application/json' }, json: async () => value, text: async () => JSON.stringify(value) });
function deferred() { let resolve; const promise = new Promise(done => { resolve = done; }); return { promise, resolve }; }

function editor({ relationships = [], navigation = false, sharedTracked } = {}) {
  const h = harness('app.js'), env = h.run('globalThis'), state = h.run('state');
  h.element('#bulkDir').value = 'target'; h.element('#bulkX').value = '5';
  const events = new Map(), elementEvents = new Map(), messages = [], searches = [], boxes = [1, 2].map(id => ({ dataset: { id: String(id) }, checked: true }));
  env.setTimeout = (callback, delay = 0) => setTimeout(callback, delay === 1500 ? 0 : delay); env.clearTimeout = clearTimeout;
  env.performance = { now: () => 0 };
  env.CustomEvent = class { constructor(type, options) { this.type = type; this.detail = options.detail; } };
  env.window.addEventListener = (name, fn) => { if (!events.has(name)) events.set(name, new Set()); events.get(name).add(fn); };
  env.window.removeEventListener = (name, fn) => events.get(name)?.delete(fn);
  env.window.dispatchEvent = event => { for (const fn of [...events.get(event.type) || []]) fn(event); };
  const labels = ['money', 'time', 'summary', 'currency'].map(em => Object.assign(h.element(`#label-${em}`), { dataset: { em }, checked: em === 'money' }));
  let displayPortaled = false;
  env.document.querySelectorAll = selector => {
    if (selector === '#flowTbody .flow-ck') return boxes;
    if (selector.includes('.modal') || selector.includes('.act-track')) return [];
    return [...new Set(selector.split(',').flatMap(value => {
      const part = value.trim();
      if (part === '#edgeLabelGroup .edge-ck') return displayPortaled ? labels.slice(0, 2) : labels;
      if (part === '#toolbarDisplayExtra .edge-ck') return labels.slice(2);
      return /^#[\w-]+$/.test(part) ? [h.element(part)] : [];
    }))];
  };
  const container = h.element('#graphContainer');
  container.contains = node => node === container;
  container.addEventListener = (type, fn) => { if (!elementEvents.has(type)) elementEvents.set(type, []); elementEvents.get(type).push(fn); };
  h.run('globalThis.savedLoadGraph = loadGraph; globalThis.savedDoSearch = doSearch;');
  h.bindApp(); env.loadGraph = env.savedLoadGraph; env.doSearch = env.savedDoSearch;
  env.toast = (message, type) => messages.push({ message, type });
  // The table-workspace renderer owns stable anchor selection. The editor must
  // not replace its result with a checkbox snapshot captured before a request.
  env.renderFlows = () => {};
  let matrix = [1, 0, 0, 0, 1, 0, 12, 15, 1], models = [], edgeItems = [];
  const group = { getMatrix: () => matrix, setMatrix: value => { matrix = [...value]; } };
  state.graph = { getNodes: () => models.map(model => ({ getModel: () => model })), getEdges: () => edgeItems,
    get: name => name === 'group' ? group : null, paint() {}, setItemState() {}, clear() { models = []; edgeItems = []; } };
  env.renderGraph = () => {
    models = state.lastGraph.nodes.filter(node => !state.graphView.visibleIds || state.graphView.visibleIds.has(node.account))
      .map(node => ({ id: node.account, x: state.positions[node.account]?.x || 0, y: state.positions[node.account]?.y || 0,
        data: { amount: '9999999999999999.99', photo: 'SYNTHETIC-PHOTO' } }));
    edgeItems = state.lastGraph.edges.map(edge => {
      const model = { ...edge, type: env.graphEdgeType(edge) }, shapes = { get: () => [] };
      return { getModel: () => model, getContainer: () => shapes, getKeyShape: () => ({ attr: () => null }) };
    });
    state.graphView.edgeItems = new Map(edgeItems.map(item => [env.edgeKey(item.getModel()), item]));
    state.graphInited = true;
  };
  for (const name of ['scheduleGraphViewport', 'scheduleGraphLabels', 'updateGraphViewStatus', 'updateHeader']) env[name] = () => {};
  state.caseId = 1; state.graphLoading = false; state.graphInited = true;
  // Match production: module and command callbacks share the window realm.
  h.run(source('feedback-core.mjs').replace('export function createFeedbackStore', 'function createFeedbackStore'));
  const feedback = h.run('createFeedbackStore()'); feedback.bind(h.run('caseContext()'));
  env.window.FundsFeedback = feedback;
  state.positions = { 'SYN-A': { x: 3, y: 4 }, 'SYN-B': { x: 5, y: 6 } };
  const tracked = sharedTracked ?? new Map([['1:0', [1]], ['2:0', [90]], ['1:7', [70]]]);
  const graph = ids => ({ tracked_ids: [...ids], nodes: ids.length ? [{ account: 'SYN-A' }, { account: 'SYN-B' }] : [],
    edges: ids.length ? relationships.map(edge => ({ ...edge })) : [], main_accounts: [], focus_nodes: [] });
  state.lastGraph = graph([1]); state.tracked = new Set([1]); env.renderGraph();
  let intercept = null, conflict = false;
  h.network(async (path, options) => {
    if (intercept) { const result = intercept(path, options); if (result) return result; }
    const body = options.body ? JSON.parse(options.body) : {};
    // The real legacy endpoints decode these List[int] fields before their CAS
    // checks. Preserve that service boundary when new row members arrive as strings.
    for (const key of ['flow_ids', 'expected_ids', 'desired_ids']) if (Array.isArray(body[key])) {
      body[key] = body[key].map(value => {
        assert.match(String(value), /^\d+$/);
        const decoded = Number(value); assert.equal(Number.isSafeInteger(decoded) && decoded > 0, true);
        return decoded;
      });
    }
    const query = new URL(path, 'http://synthetic.local').searchParams;
    const key = `${body.case_id ?? query.get('case_id')}:${body.canvas_id ?? query.get('canvas_id') ?? 0}`;
    if (path === '/api/track/state') {
      if (conflict || JSON.stringify([...(tracked.get(key) || [])].sort()) !== JSON.stringify([...body.expected_ids].sort())) return response({ detail: 'synthetic conflict' }, 409);
      tracked.set(key, [...body.desired_ids]); return response({ ok: true, tracked_ids: body.desired_ids });
    }
    if (path === '/api/track' || path === '/api/track/bulk') {
      if (body.expected_ids && JSON.stringify([...(tracked.get(key) || [])].sort()) !== JSON.stringify([...body.expected_ids].sort())) return response({ detail: 'synthetic bulk conflict' }, 409);
      const ids = new Set(tracked.get(key) || []);
      // Match the legacy API's integer request model for this harness's small
      // fixture IDs. The exact-ID/offscreen regression has its own response.
      for (const raw of body.flow_ids) {
        const id = Number(raw); assert.ok(Number.isSafeInteger(id));
        options.method === 'DELETE' ? ids.delete(id) : ids.add(id);
      }
      tracked.set(key, [...ids].sort()); return response({ ok: true, tracked: ids.size, tracked_ids: [...ids].sort() });
    }
    if (path.startsWith('/api/graph')) {
      if (options.method === 'DELETE') tracked.set(key, []);
      return response(graph(tracked.get(key) || []));
    }
    if (path.startsWith('/api/flows?')) { searches.push(path); return response({ page: Number(query.get('page')), size: 50, total: 2, rows: [] }); }
    return response({});
  });
  h.run(source('canvas-history.js'));
  let snapshot;
  const create = env.window.FundsCanvasHistory.create;
  env.window.FundsCanvasHistory = { create(options) { snapshot = options.capture; return create(options); } };
  h.run(source('canvas-editor.js'));
  for (const fn of [...events.get('DOMContentLoaded') || []]) fn();
  const nav = new Map();
  if (navigation) {
    for (const page of ['home', 'cases', 'accounts', 'analysis']) {
      const node = h.element(`#nav-${page}`); node.dataset.navPage = page; nav.set(page, node);
    }
    const queryAll = env.document.querySelectorAll, classes = new Set(), page = h.element('#graphPage');
    page.classList = { toggle(name, on) { on ? classes.add(name) : classes.delete(name); }, contains: name => classes.has(name) };
    env.document.querySelectorAll = selector => selector === '[data-nav-page]' ? [...nav.values()] : queryAll(selector);
    env.location = env.window.location; env.history = env.window.history;
    env.refreshAll = async () => {};
    env.window.FundsWorkspaceSession = { capture() {}, retainedCaseIds: () => ['1'] };
    const ready = new Set(events.get('DOMContentLoaded'));
    h.run(source('app-navigation.js'));
    for (const fn of events.get('DOMContentLoaded')) if (!ready.has(fn)) fn();
  }
  return { h, env, state, boxes, labels, searches, messages, feedback, tracked, snapshot: () => snapshot(), history: env.window.FundsCanvasEditor.history,
    nav,
    portalDisplay(value = true) { displayPortaled = value; },
    membership: env.window.FundsCanvasEditor.membership,
    get models() { return models; }, get matrix() { return matrix; }, set matrix(value) { matrix = value; },
    conflict(value) { conflict = value; }, intercept(fn) { intercept = fn; },
    event(type, event = {}) { for (const fn of [...events.get(type) || []]) fn(event); },
    gesture(type, event = {}) { for (const fn of elementEvents.get(type) || []) fn({ preventDefault() {}, stopImmediatePropagation() {}, ...event }); } };
}

test('portaled display checkboxes retain change history, busy locking and restored selection state', async () => {
  const f = editor(), summary = f.labels.find(node => node.dataset.em === 'summary');
  f.portalDisplay();
  summary.checked = true;
  await summary.onchange({ target: summary });
  assert.equal(f.state.edgeLabels.has('summary'), true);
  assert.equal(f.history.status().count, 1);
  await f.h.element('#btnUndo').onclick();
  assert.equal(f.state.edgeLabels.has('summary'), false);
  assert.equal(summary.checked, false, 'undo synchronizes controls outside their original label group');

  const wait = deferred();
  const pending = f.env.window.FundsCanvasEditor.command('synthetic pending display command', () => wait.promise);
  await flush();
  assert.equal(f.history.status().busy, true);
  assert.ok(f.labels.every(node => node.disabled), 'both portaled and inline display controls honor the same command lock');
  wait.resolve(); await pending;
  assert.ok(f.labels.every(node => !node.disabled));
});

function cameraChrome(f, { left = 560, top = 180, bounds } = {}) {
  f.h.run(source('workspace-camera.js'));
  const box = { left, top, width: 1440 - left, height: 900 - top };
  const group = f.state.graph.get('group');
  f.state.graph.get = name => name === 'group' ? group : box[name];
  f.state.graph.changeSize = () => {};
  f.state.graph.translate = (x, y) => {
    const next = [...f.matrix]; next[6] += x; next[7] += y; f.matrix = next;
  };
  const container = { get clientWidth() { return box.width; }, get clientHeight() { return box.height; }, getBoundingClientRect: () => box };
  f.state.graphCamera = f.env.window.FundsWorkspaceCamera.create({ graph: f.state.graph, container,
    getContentBounds: () => bounds, canCompose: () => !f.history.status().busy });
  return {
    move(nextLeft, nextTop = box.top, sample = true) {
      box.width += box.left - nextLeft; box.height += box.top - nextTop;
      box.left = nextLeft; box.top = nextTop;
      if (sample) f.state.graphCamera.resize();
    },
    screen(model = f.models[0]) { return { x: box.left + model.x * f.matrix[0] + f.matrix[6],
      y: box.top + model.y * f.matrix[4] + f.matrix[7] }; },
  };
}

function minimapChrome(f) {
  const ids = ['graphMinimapPanel', 'graphMinimapPopover', 'btnMinimapToggle', 'btnMinimap', 'graphMinimap',
    'minimapZoomValue', 'btnMinimapZoomOut', 'btnMinimapZoomIn', 'btnMinimapFit', 'minimapStatus', 'minimapEmpty', 'minimapRecovery'];
  for (const id of ids) {
    const node = f.h.element(`#${id}`), attributes = new Map(), listeners = new Map();
    node.setAttribute = (name, value) => attributes.set(name, String(value));
    node.getAttribute = name => attributes.get(name) ?? null;
    node.addEventListener = (type, callback) => {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type).add(callback);
    };
    node.removeEventListener = (type, callback) => listeners.get(type)?.delete(callback);
    node.click = () => {
      if (node.disabled) return;
      for (const callback of [...listeners.get('click') || []]) callback({ target: node });
      node.onclick?.();
    };
  }
  // Only the renderer is synthetic: retain the real history/editor observer,
  // minimap controller, app binding and graph-metric synchronization path.
  const render = f.env.renderGraph;
  f.env.renderGraph = () => {
    render();
    f.state.graphView.nodeItems = new Map(f.state.graph.getNodes().map(item => [item.getModel().id, item]));
    f.h.run('graphMetric("paint")');
  };
  let enabled = false;
  f.state.graph.getZoom = () => f.matrix[0];
  f.state.minimap = { setEnabled(value) { enabled = value; }, cancelNavigation() {}, clear() {},
    getStatus: () => ({ state: f.state.graphView.nodeItems.size ? 'viewport' : 'empty' }) };
  f.h.storage.set('fund_minimap_expanded', '1');
  f.h.run(source('minimap-navigation.js'));
  f.env.renderGraph();
  f.h.run('bindMinimapNavigation()');
  return {
    camera(available, busy) {
      assert.equal(f.h.element('#graphMinimapPanel').getAttribute('aria-busy'), String(busy));
      for (const id of ['btnMinimapZoomOut', 'btnMinimapZoomIn', 'minimapZoomValue', 'btnMinimapFit', 'minimapRecovery']) {
        assert.equal(f.h.element(`#${id}`).disabled, !available, `${id} follows current history and graph availability`);
      }
      assert.equal(f.h.element('#graphMinimap').getAttribute('aria-disabled'), String(!available));
      assert.equal(f.h.element('#graphMinimap').tabIndex, available ? 0 : -1);
      assert.equal(f.h.element('#btnMinimapToggle').disabled, false, 'disclosure stays available');
      if (f.state.graphView.nodeItems.size) assert.equal(enabled, f.h.run('graphCameraInteractionAllowed()'));
    },
  };
}

test('undo measures the finished canvas before its accounts start to travel', async () => {
  const f = editor(), log = [];
  await f.h.run('trackFlows([2])');
  f.env.window.FundsGraphMotion = { capture: () => new Map([['SYN-A', { x: 0, y: 0, scale: 1 }]]), play: () => log.push('play'), finish() {}, moving: () => false };
  f.env.applyGraphViewport = () => log.push('measure');
  const render = f.env.renderGraph; f.env.renderGraph = (...args) => { render(...args); f.state.graphView.clipIndex = {}; };
  await f.history.undo();
  assert.deepEqual(log, ['measure', 'play']);
});

test('history completion automatically restores minimap camera controls after tracking, undo, redo and failure', async () => {
  const f = editor(), minimap = minimapChrome(f);
  minimap.camera(true, false);
  for (const operation of [() => f.h.run('trackFlows([2])'), () => f.history.undo(), () => f.history.redo()]) {
    const read = deferred(), started = deferred();
    f.intercept(path => {
      if (!path.startsWith('/api/graph')) return null;
      started.resolve(); return read.promise;
    });
    const pending = operation(); await started.promise;
    assert.equal(f.history.status().busy, true);
    assert.equal(f.h.run('graphCameraInteractionAllowed()'), false);
    minimap.camera(false, true);
    f.intercept(null);
    read.resolve(response({ tracked_ids: f.tracked.get('1:0'), nodes: [{ account: 'SYN-A' }, { account: 'SYN-B' }], edges: [] }));
    assert.equal(await pending, true);
    assert.equal(f.history.status().busy, false);
    assert.equal(f.h.run('graphCameraInteractionAllowed()'), true);
    minimap.camera(true, false);
  }
  const gate = deferred(), started = deferred(), count = f.history.status().count;
  const failed = f.history.run('synthetic failed display command', async () => {
    f.env.renderGraph(); started.resolve(); await gate.promise;
    throw new Error('synthetic display failure');
  });
  await started.promise; minimap.camera(false, true);
  gate.resolve(); await assert.rejects(failed, /synthetic display failure/);
  assert.equal(f.history.status().busy, false); assert.equal(f.history.status().count, count);
  assert.equal(f.h.run('graphCameraInteractionAllowed()'), true);
  minimap.camera(true, false);
});

test('history completion releases an already open account finder after tracking and failure', async () => {
  const f = editor(), search = f.h.element('#btnGraphFindSearch');
  const refresh = () => { search.disabled = !!f.h.run('graphLocationBlocker()'); };
  f.env.window.FundsNodeFinderActions = { update: refresh };
  for (const fails of [false, true]) {
    const gate = deferred(), started = deferred();
    const pending = f.history.run('synthetic tracked view update', async () => {
      started.resolve(); await gate.promise;
      if (fails) throw new Error('synthetic tracked view failure');
    });
    await started.promise;
    // The user opens the finder while the tracking operation owns the graph.
    refresh(); assert.equal(search.disabled, true);
    gate.resolve();
    if (fails) await assert.rejects(pending, /synthetic tracked view failure/);
    else await pending;
    assert.equal(f.h.run('graphLocationBlocker()'), '');
    assert.equal(search.disabled, false, 'existing finder must recover without retyping or reopening');
  }
});

test('history completion retains minimap loading, layout commit, export and empty graph gates', async () => {
  for (const [name, block, busy] of [
    ['loading', 'state.graphLoading = true', true],
    ['layout commit', 'layoutJob = { requestId: 7, phase: "committing" }', true],
    ['export', 'state.graphView.exportDepth = 1', true],
    ['empty graph', 'state.lastGraph = { nodes: [], edges: [], tracked_ids: [] }; state.tracked = new Set()', false],
  ]) {
    const f = editor(), minimap = minimapChrome(f), gate = deferred(), started = deferred();
    const pending = f.history.run(`synthetic ${name} transition`, async () => {
      f.env.renderGraph(); started.resolve(); await gate.promise;
      f.h.run(block); f.env.renderGraph();
    });
    await started.promise; minimap.camera(false, true);
    gate.resolve(); assert.equal(await pending, true);
    assert.equal(f.history.status().busy, false);
    assert.equal(f.h.run('graphCameraInteractionAllowed()'), !busy, name);
    minimap.camera(false, busy);
    if (name === 'empty graph') {
      const toggle = f.h.element('#btnMinimapToggle');
      toggle.click(); assert.equal(toggle.getAttribute('aria-expanded'), 'false');
      toggle.click(); assert.equal(toggle.getAttribute('aria-expanded'), 'true');
      minimap.camera(false, false);
    }
  }
});

test('late A-B-A history completion cannot release the replacement binding minimap camera lock', async () => {
  const f = editor(), minimap = minimapChrome(f), oldGate = deferred(), oldStarted = deferred();
  const old = f.history.run('synthetic old binding', async () => {
    f.env.renderGraph(); oldStarted.resolve(); await oldGate.promise;
  });
  await oldStarted.promise; minimap.camera(false, true);
  f.h.run('selectCase(2); selectCase(1); state.graphLoading = false; state.lastGraph = { nodes: [{ account: "SYN-A" }, { account: "SYN-B" }], edges: [], tracked_ids: [1] }; state.tracked = new Set([1]);');
  f.env.renderGraph(); minimap.camera(true, false);
  const newGate = deferred(), newStarted = deferred();
  const current = f.history.run('synthetic current binding', async () => {
    f.env.renderGraph(); newStarted.resolve(); await newGate.promise; f.state.showIds = !f.state.showIds;
  });
  await newStarted.promise; minimap.camera(false, true);
  oldGate.resolve(); assert.equal(await old, false);
  assert.equal(f.history.status().busy, true); assert.equal(f.history.status().count, 0);
  assert.equal(f.h.run('graphCameraInteractionAllowed()'), false);
  minimap.camera(false, true);
  newGate.resolve(); assert.equal(await current, true);
  assert.equal(f.history.status().busy, false); assert.equal(f.history.status().count, 1);
  assert.equal(f.h.run('graphCameraInteractionAllowed()'), true);
  minimap.camera(true, false);
});

test('canvas editor snapshots include only IDs, geometry and display choices', () => {
  const f = editor();
  f.state.edgeSnapshotLabels = { 'SYN-A=>SYN-B': { lx: 1, ly: 2, bw: 3, bh: 4, label: 'PRIVATE-SYNTHETIC', amount: '12.34' } };
  f.models[0].x = 44;
  const snapshot = f.snapshot(), text = JSON.stringify(snapshot);
  assert.equal(snapshot.positions['SYN-A'].x, 44);
  assert.doesNotMatch(text, /PRIVATE|"(?:amount|photo|total|amount_totals)"|999999/);
  assert.deepEqual(Object.keys(snapshot).sort(), ['autoRoutes','edgeTypes','camera','cameraOffset','cameraTransform','edgeBendPos','edgeLabelPos','edgeLabels','edgeSnapshotLabels','edgeType','graphView','layout','layoutDirection', 'positions','showIds','showPhotos','trackedIds','presentation','resolutionRevision'].sort());
});

test('display history omits reconstructible defaults and retains manual positions and routes', () => {
  const f = editor();
  const route = {source:{x:1,y:2},target:{x:30,y:20},controlPoints:[{x:7,y:9}]};
  f.state.graphView.edgeItems.set('A=>B', { getModel: () => ({curvePolicy:'compact-arc'}) });
  f.state.graphView.autoRoutes = {
    'A=>B':{...route,curvePolicy:'compact-arc'}, 'B=>C':{...route,curvePolicy:'obstacle-aware'},
  };
  f.state.edgeSnapshotLabels = {
    'A=>B':{lx:10,ly:11,manual:false}, 'B=>C':{lx:19,ly:30,manual:true}, 'C=>A':{lx:12,ly:15},
  };
  const h = f.snapshot(), display = f.env.window.FundsCanvasEditor.captureDisplay();
  assert.deepEqual(Object.keys(h.autoRoutes), ['B=>C']);
  assert.deepEqual(Object.keys(h.edgeSnapshotLabels), ['B=>C','C=>A']);
  assert.deepEqual(Object.keys(display.autoRoutes), ['A=>B','B=>C']);
  assert.deepEqual(Object.keys(display.edgeSnapshotLabels), ['A=>B','B=>C','C=>A']);
});

test('canvas editor snapshots sanitize automatic route geometry and reject nonfinite routes', () => {
  const f = editor();
  f.state.graphView.autoRoutes = {
    'SYN-A=>SYN-B': {
      source: { x: 3, y: 4, extra: 'PRIVATE-SYNTHETIC' }, target: { x: 5, y: 6, photo: 'PRIVATE-PHOTO' },
      controlPoints: [{ x: 17, y: 18, extra: 'PRIVATE-CONTROL' }], curvePolicy: 'obstacle-aware',
      disallowedbusiness: { amount: 'PRIVATE-AMOUNT', photo: 'PRIVATE-PHOTO' },
    },
    'invalid-source': { source: { x: NaN, y: 4 }, target: { x: 5, y: 6 }, controlPoints: [{ x: 7, y: 8 }] },
    'invalid-target': { source: { x: 3, y: 4 }, target: { x: 5, y: Infinity }, controlPoints: [{ x: 7, y: 8 }] },
    'invalid-control': { source: { x: 3, y: 4 }, target: { x: 5, y: 6 }, controlPoints: [{ x: Infinity, y: 8 }] },
  };
  const original = f.state.graphView.autoRoutes['SYN-A=>SYN-B'];
  const snapshot = f.snapshot(), routes = JSON.parse(JSON.stringify(snapshot.autoRoutes));
  assert.deepEqual(routes, { 'SYN-A=>SYN-B': {
    source: { x: 3, y: 4 }, target: { x: 5, y: 6 }, controlPoints: [{ x: 17, y: 18 }], curvePolicy: 'obstacle-aware',
  } });
  assert.doesNotMatch(JSON.stringify(snapshot), /PRIVATE|disallowedbusiness|"(?:extra|amount|photo|total|amount_totals)"|999999/);
  assert.equal(original.source.extra, 'PRIVATE-SYNTHETIC', 'capture must not mutate the live route cache');
  original.controlPoints[0].x = 99;
  assert.equal(snapshot.autoRoutes['SYN-A=>SYN-B'].controlPoints[0].x, 17, 'history must own its geometry copy');
});

test('tracking, undo and redo preserve checked rows, filters, page and camera', async () => {
  const f = editor(); f.state.search.page = 3; f.h.element('#fAccount').value = 'SYN-FILTER';
  f.boxes[1].checked = false;
  await f.h.run('trackFlows([2])');
  assert.ok(f.messages.some(item => item.message === '已上图 1 条记录'));
  assert.deepEqual(f.tracked.get('1:0'), [1, 2]); assert.equal(f.history.status().count, 1);
  assert.equal(f.boxes[0].checked, true); assert.equal(f.boxes[1].checked, false);
  f.matrix = [2, 0, 0, 0, 2, 0, 80, 90, 1];
  await f.h.element('#btnUndo').onclick();
  assert.deepEqual(f.tracked.get('1:0'), [1]); assert.deepEqual(f.matrix, [1, 0, 0, 0, 1, 0, 12, 15, 1]);
  await f.h.element('#btnRedo').onclick(); assert.deepEqual(f.tracked.get('1:0'), [1, 2]);
  assert.equal(f.boxes[0].checked, true); assert.equal(f.boxes[1].checked, false);
  assert.equal(f.state.search.page, 3); assert.ok(f.searches.length > 0);
  assert.ok(f.searches.every(path => {
    const parameters = new URL(path, 'http://synthetic.local').searchParams;
    return parameters.get('entity') === 'SYN-FILTER' && !parameters.has('account') && parameters.get('page') === '3';
  }));
});

test('undo and redo preserve zoom, selection and screen camera across sidebar and toolbar transitions', async () => {
  const f = editor(), chrome = cameraChrome(f);
  f.matrix = [2.5, 0, 0, 0, 2.5, 0, 20, -40, 1];
  const selected = new Set(['SYN-A']);
  const selection = { ids: selected, rebind(ids) { selected.clear(); for (const id of ids) selected.add(id); },
    refresh() {}, clear() { selected.clear(); }, destroy() { selected.clear(); } };
  f.state.graphSelection = selection;
  const render = f.env.renderGraph;
  f.env.renderGraph = () => { render(); f.state.graphSelection = selection; };
  const before = chrome.screen();
  f.event('funds:selection-drag-start'); f.models[0].x = 83; f.models[0].y = 44;
  f.event('funds:selection-drag-end');
  const after = chrome.screen();
  assert.equal(f.history.status().count, 1);
  for (const left of [420.5, 180.25, 0]) chrome.move(left, 90);
  assert.deepEqual(chrome.screen(), after);
  assert.equal(f.history.status().count, 1, 'shell transitions never add geometry history');
  assert.equal(await f.h.element('#btnUndo').onclick(), true);
  assert.deepEqual(chrome.screen(), before); assert.deepEqual([...selected], ['SYN-A']);
  assert.equal(f.models[0].x, 3); assert.equal(f.models[0].y, 4); assert.equal(f.matrix[0], 2.5);
  assert.equal(await f.h.element('#btnRedo').onclick(), true);
  assert.deepEqual(chrome.screen(), after); assert.deepEqual([...selected], ['SYN-A']);
  chrome.move(560, 180);
  assert.deepEqual(chrome.screen(), after);
  assert.equal(await f.h.element('#btnUndo').onclick(), true);
  assert.deepEqual(chrome.screen(), before);
  assert.equal(f.state.positions['SYN-A'].x, 3); assert.equal(f.state.positions['SYN-A'].y, 4);
});

test('a membership response cannot undo shell expansion performed while its graph read was pending', async () => {
  const f = editor(), chrome = cameraChrome(f), read = deferred(), started = deferred();
  f.matrix = [1.75, 0, 0, 0, 1.75, 0, -60, 70, 1];
  const before = chrome.screen();
  f.intercept(path => { if (path.startsWith('/api/graph')) { started.resolve(); return read.promise; } return null; });
  const operation = f.membership.set([2], true); await started.promise;
  chrome.move(0); assert.deepEqual(chrome.screen(), before);
  read.resolve(response({ tracked_ids: [1, 2], nodes: [{ account: 'SYN-A' }, { account: 'SYN-B' }], edges: [] }));
  assert.equal((await operation).status, 'confirmed');
  assert.deepEqual(chrome.screen(), before); assert.equal(f.matrix[0], 1.75);
  assert.deepEqual(f.tracked.get('1:0'), [1, 2]);
});

test('a canvas command that takes long says that it is running, and a quick one shows nothing', async () => {
  const f = editor(), read = deferred(), status = f.h.element('#canvasCommandStatus'); status.hidden = true;
  f.intercept(path => path.startsWith('/api/graph') ? read.promise : null);
  const operation = f.env.trackFlows([2]);
  await new Promise(resolve => setTimeout(resolve, 300)); assert.equal(status.hidden, true);
  await new Promise(resolve => setTimeout(resolve, 700));
  assert.equal(status.hidden, false); assert.equal(status.textContent, '正在处理：流水上图…');
  read.resolve(response({ tracked_ids: [1, 2], nodes: [{ account: 'SYN-A' }, { account: 'SYN-B' }], edges: [] }));
  await operation; assert.equal(status.hidden, true); assert.equal(status.textContent, '');
});

test('rollback after a failed graph publication restores geometry without undoing pending shell compensation', async () => {
  const f = editor(), chrome = cameraChrome(f), read = deferred(), started = deferred(), render = f.env.renderGraph;
  f.matrix = [0.65, 0, 0, 0, 0.65, 0, 160, 90, 1];
  const before = chrome.screen();
  f.intercept(path => { if (path.startsWith('/api/graph')) { started.resolve(); return read.promise; } return null; });
  f.env.renderGraph = () => { if (f.state.tracked.has(2)) throw new Error('synthetic publication failure'); render(); };
  const operation = f.membership.set([2], true); await started.promise;
  chrome.move(0, 90);
  read.resolve(response({ tracked_ids: [1, 2], nodes: [{ account: 'SYN-A' }, { account: 'SYN-B' }], edges: [] }));
  assert.equal((await operation).status, 'failed');
  assert.deepEqual(chrome.screen(), before); assert.equal(f.matrix[0], 0.65);
  assert.deepEqual(f.tracked.get('1:0'), [1]); assert.equal(f.history.status().count, 0);
});

test('history snapshots without camera offset remain restorable after shell movement', async () => {
  const f = editor(), chrome = cameraChrome(f), before = f.snapshot();
  f.models[0].x = 80;
  const after = f.snapshot(); delete before.cameraOffset; delete after.cameraOffset; delete before.cameraTransform; delete after.cameraTransform;
  assert.equal(f.history.record('合成旧格式几何', before, after), true);
  const target = chrome.screen({ x: 3, y: 4 });
  chrome.move(0);
  assert.equal(await f.h.element('#btnUndo').onclick(), true);
  assert.deepEqual(chrome.screen(), target);
});

test('history capture consumes shell movement that preceded its ResizeObserver delivery', () => {
  const f = editor(), chrome = cameraChrome(f), before = chrome.screen();
  chrome.move(200, 100, false);
  const snapshot = f.snapshot();
  assert.deepEqual(chrome.screen(), before);
  assert.deepEqual({ ...snapshot.cameraOffset }, { x: 360, y: 80 });
  assert.equal(snapshot.camera[6], 372); assert.equal(snapshot.camera[7], 95);
  assert.equal(f.history.status().count, 0);
});

test('geometry undo and redo retain automatic sidebar zoom without recording a shell history entry', async () => {
  const f = editor(), chrome = cameraChrome(f, { bounds: { minX: 0, minY: 0, maxX: 200, maxY: 100 } });
  f.matrix = [2, 0, 0, 0, 2, 0, 200, 100, 1];
  const original = [...f.matrix];
  f.gesture('mousedown', { button: 0 }); f.models[0].x = 83; f.event('mouseup'); await flush();
  f.state.graphCamera.beginSidebar({ collapsed: true }); chrome.move(0); f.state.graphCamera.endSidebar();
  const composed = [...f.matrix];
  assert.ok(composed[0] > original[0]); assert.equal(f.history.status().count, 1);
  assert.equal(await f.h.element('#btnUndo').onclick(), true);
  assert.equal(f.models[0].x, 3);
  for (const i of [0, 4, 6, 7]) assert.ok(Math.abs(f.matrix[i] - composed[i]) < 1e-8);
  assert.equal(await f.h.element('#btnRedo').onclick(), true); assert.equal(f.models[0].x, 83);
  for (const i of [0, 4, 6, 7]) assert.ok(Math.abs(f.matrix[i] - composed[i]) < 1e-8);
});

test('a geometry edit captured while composed restores through its inverse affine after an uninterrupted expansion', async () => {
  const f = editor(), chrome = cameraChrome(f, { bounds: { minX: 0, minY: 0, maxX: 200, maxY: 100 } });
  f.matrix = [2, 0, 0, 0, 2, 0, 200, 100, 1];
  const original = [...f.matrix];
  f.state.graphCamera.beginSidebar({ collapsed: true }); chrome.move(0); f.state.graphCamera.endSidebar();
  f.gesture('mousedown', { button: 0 }); f.models[0].x = 83; f.event('mouseup'); await flush();
  f.state.graphCamera.beginSidebar({ collapsed: false }); chrome.move(560); f.state.graphCamera.endSidebar();
  assert.equal(f.history.status().count, 1);
  assert.equal(await f.h.element('#btnUndo').onclick(), true); assert.equal(f.models[0].x, 3);
  for (const i of [0, 4, 6, 7]) assert.ok(Math.abs(f.matrix[i] - original[i]) < 1e-8);
});

test('write refresh leaves the table renderer latest anchor selection intact', async () => {
  const f = editor(); f.boxes[0].checked = true; f.boxes[1].checked = false;
  f.env.renderFlows = () => { f.boxes[0].checked = false; f.boxes[1].checked = true; };
  await f.h.run('trackFlows([2])');
  assert.equal(f.boxes[0].checked, false); assert.equal(f.boxes[1].checked, true);
});

test('an unsettled or failed screen cannot remove a row even after the graph has loaded', async () => {
  const f = editor(), writes = [];
  f.intercept((path, opts) => { if (opts.method === 'PUT') writes.push(path); });
  f.state.firstScreen = { context: f.h.run('caseContext()') };
  for (const failed of [false, true]) {
    if (failed) { delete f.state.firstScreen; f.state.screenFailed = true; }
    f.membership.syncAvailability();
    assert.equal(f.membership.snapshot().available, false);
    assert.equal((await f.membership.set(['1'], false)).status, 'unavailable');
    assert.equal(await f.h.run('untrackFlows([1])'), false);
    assert.deepEqual(f.tracked.get('1:0'), [1]);
    assert.deepEqual(writes, []);
  }
  const reopened = editor();
  assert.equal(await reopened.h.run('untrackFlows([1])'), true);
  assert.deepEqual(reopened.tracked.get('1:0'), []);
});

test('membership batch accepts string IDs, retains existing geometry and camera, and is one undo step', async () => {
  const f = editor(), render = f.env.renderGraph, before = f.snapshot();
  f.models[0].x = 44;
  f.env.renderGraph = () => {
    assert.equal(f.state.forceFit, false); assert.equal(f.state.justAdded, null);
    render(); f.matrix = [3, 0, 0, 0, 3, 0, 77, 88, 1];
  };
  const result = await f.membership.set(['2', 3, '2'], true);
  assert.equal(result.status, 'confirmed'); assert.equal(result.ok, true);
  assert.deepEqual(f.tracked.get('1:0'), [1, 2, 3]);
  assert.equal(f.models[0].x, 44); assert.deepEqual(f.matrix, [...before.camera]);
  assert.equal(f.history.status().count, 1); assert.equal(f.history.status().undoLabel, '更新流水上图状态');
  await f.h.element('#btnUndo').onclick(); assert.deepEqual(f.tracked.get('1:0'), [1]);
  await f.h.element('#btnRedo').onclick(); assert.deepEqual(f.tracked.get('1:0'), [1, 2, 3]);
});

test('membership latest unsent intent coalesces without a write or history entry', async () => {
  const f = editor(), first = f.membership.set(['2'], true), last = f.membership.set([2], false);
  assert.equal((await first).status, 'superseded'); assert.equal((await last).status, 'confirmed');
  assert.deepEqual(f.tracked.get('1:0'), [1]); assert.equal(f.history.status().count, 0);
  assert.equal(f.h.requests.filter(item => item.path === '/api/track/state').length, 0);
  assert.deepEqual([...f.membership.snapshot().pendingIds], []);
});

for (const offscreen of [false, true]) {
  test(`membership addition keeps the camera even when endpoints are ${offscreen ? 'outside' : 'inside'} the current view`, async () => {
    const f = editor(); let fits = 0;
    f.matrix = [1,0,0,0,1,0,offscreen ? -2000 : 100,100,1];
    const before = [...f.matrix];
    f.state.graph.findById = id => f.state.graph.getNodes().find(node => node.getModel().id === id);
    f.state.graph.getCanvasByPoint = (x,y) => ({x:x*f.matrix[0]+f.matrix[6],y:y*f.matrix[4]+f.matrix[7]});
    f.state.graph.getZoom = () => f.matrix[0];
    f.env.fitGraph = () => { fits++; f.matrix = [1,0,0,0,1,0,450,300,1]; };
    f.intercept(path => path.startsWith('/api/graph') ? response({
      tracked_ids:[...f.tracked.get('1:0')], nodes:[{account:'SYN-A'},{account:'SYN-B'}],
      edges:f.tracked.get('1:0').includes(2) ? [{source:'SYN-A',target:'SYN-B',ids:[2]}] : [],
    }) : null);
    assert.equal((await f.membership.set([2], true)).status, 'confirmed');
    assert.equal(fits, 0, 'adding tracked flows never requests a global fit or shrinks the camera');
    const after = [...f.matrix];
    assert.deepEqual(after, before, 'incremental publication retains both the existing zoom and camera center');
    await f.h.element('#btnUndo').onclick(); assert.deepEqual(f.matrix, before);
    await f.h.element('#btnRedo').onclick(); assert.deepEqual(f.matrix, after);
    assert.equal((await f.membership.set([2], false)).status, 'confirmed');
    assert.equal(fits, 0, 'removing membership never fits the camera');
  });
}

test('membership additions reveal endpoints in a neighborhood and undo restores its display scope', async () => {
  const f = editor();
  f.state.graphView.visibleIds = new Set(['SYN-A']); f.state.graphView.root = 'SYN-A';
  f.env.renderGraph();
  const camera = [...f.matrix];
  f.intercept(path => path.startsWith('/api/graph') ? response({
    tracked_ids: [...f.tracked.get('1:0')],
    nodes: [{account:'SYN-A'}, {account:'SYN-B'}, ...(f.tracked.get('1:0').includes(2) ? [{account:'SYN-C'}] : [])],
    edges: f.tracked.get('1:0').includes(2) ? [{source:'SYN-A',target:'SYN-C',ids:[2]}] : [],
  }) : null);
  assert.equal((await f.membership.set(['2'], true)).status, 'confirmed');
  assert.deepEqual(f.models.map(node => node.id), ['SYN-A', 'SYN-C']);
  assert.deepEqual(f.matrix, camera);
  await f.h.element('#btnUndo').onclick();
  assert.deepEqual([...f.state.graphView.visibleIds], ['SYN-A']);
  await f.h.element('#btnRedo').onclick();
  assert.deepEqual([...f.state.graphView.visibleIds], ['SYN-A', 'SYN-C']);
});

test('failed graph publication rolls back the neighborhood along with tracked membership', async () => {
  const f = editor();
  f.state.graphView.visibleIds = new Set(['SYN-A']); f.state.graphView.root = 'SYN-A';
  f.env.renderGraph();
  f.intercept(path => path.startsWith('/api/graph') ? response({tracked_ids:[1,2],
    nodes:[{account:'SYN-A'},{account:'SYN-B'},{account:'SYN-C'}],
    edges:[{source:'SYN-A',target:'SYN-C',ids:[2]}]}) : null);
  const render = f.env.renderGraph; let fail = true;
  f.env.renderGraph = () => {
    if (fail) { fail = false; assert.ok(f.state.graphView.visibleIds.has('SYN-C')); throw new Error('synthetic drawing failure'); }
    render();
  };
  assert.equal((await f.membership.set([2], true)).status, 'failed');
  assert.deepEqual(f.tracked.get('1:0'), [1]);
  assert.deepEqual([...f.state.graphView.visibleIds], ['SYN-A']);
  assert.deepEqual(f.models.map(node => node.id), ['SYN-A']);
  assert.equal(f.history.status().count, 0);
});

test('tracking waits for a superseding same-canvas read before confirming or compensating', async () => {
  const f = editor(), first = deferred(), latest = deferred(), started = deferred(); let reads = 0;
  f.intercept(path => {
    if (!path.startsWith('/api/graph')) return null;
    if (++reads === 1) { started.resolve(); return first.promise; }
    return latest.promise;
  });
  const track = f.h.run('trackFlows([2])'); await started.promise;
  const refresh = f.h.run('loadGraph()');
  first.resolve(response({tracked_ids:[1,2],nodes:[{account:'SYN-A'},{account:'SYN-B'}],edges:[]}));
  await flush(); await flush();
  assert.equal(f.h.requests.filter(item => item.path === '/api/track/state').length, 1, 'an obsolete read is not a failed mutation');
  latest.resolve(response({tracked_ids:[1,2],nodes:[{account:'SYN-A'},{account:'SYN-B'}],edges:[]}));
  await Promise.all([track, refresh]);
  assert.deepEqual(f.tracked.get('1:0'), [1,2]); assert.deepEqual([...f.state.tracked], [1,2]);
  assert.equal(f.history.status().count, 1);
});

test('undo adopts what a returned anchor draws on the changed ledger without an unknown state', async () => {
  const f = editor();
  await f.h.run('trackFlows([2])');
  assert.equal(f.history.status().count, 1);
  // The server decides the step of the returned anchor again: it draws record 3 as well.
  f.intercept(path => {
    if (path !== '/api/track/state') return null;
    f.tracked.set('1:0', [1, 3]); return response({ ok: true, tracked_ids: [1, 3] });
  });
  await f.h.element('#btnUndo').onclick();
  assert.deepEqual([...f.state.tracked].sort(), [1, 3]);
  assert.equal(f.history.status().count, 0);
  assert.equal(f.feedback.snapshot().tasks.some(item => item.status === 'unknown'), false);
});

test('undo revokes older graph reads so they cannot restore the removed membership', async () => {
  const f = editor(); await f.h.run('trackFlows([2])');
  const old = deferred(), started = deferred(); let reads = 0;
  f.intercept(path => {
    if (!path.startsWith('/api/graph') || ++reads > 1) return null;
    started.resolve(); return old.promise;
  });
  const refresh = f.h.run('loadGraph()'); await started.promise;
  await f.h.element('#btnUndo').onclick();
  assert.deepEqual(f.tracked.get('1:0'), [1]);
  old.resolve(response({tracked_ids:[1,2],nodes:[{account:'SYN-A'},{account:'SYN-B'}],edges:[]}));
  await refresh;
  assert.deepEqual([...f.state.tracked], [1]);
  assert.equal(f.history.status().canUndo, false); assert.equal(f.history.status().canRedo, true);
});

test('a superseding read with a drawing failure cannot confirm an unrendered tracking command', async () => {
  const f = editor(), first = deferred(), latest = deferred(), started = deferred(); let reads = 0;
  f.intercept(path => {
    if (!path.startsWith('/api/graph')) return null;
    if (++reads === 1) { started.resolve(); return first.promise; }
    return latest.promise;
  });
  const render = f.env.renderGraph;
  f.env.renderGraph = () => {
    if (f.state.tracked.has(2)) throw new Error('synthetic drawing failure');
    render();
  };
  const track = f.h.run('trackFlows([2])'); await started.promise;
  const refresh = f.h.run('loadGraph()').then(() => null, error => error.message);
  first.resolve(response({tracked_ids:[1,2],nodes:[{account:'SYN-A'},{account:'SYN-B'}],edges:[]}));
  latest.resolve(response({tracked_ids:[1,2],nodes:[{account:'SYN-A'},{account:'SYN-B'}],edges:[]}));
  await Promise.all([track, refresh]);
  assert.deepEqual(f.tracked.get('1:0'), [1]); assert.deepEqual([...f.state.tracked], [1]);
  assert.equal(f.history.status().count, 0);
  assert.ok(f.messages.some(value => /synthetic drawing failure/.test(value.message)));
});

test('membership rapid in-flight reversals serialize latest intent and retain other pending rows', async () => {
  const f = editor(), started = deferred(), gate = deferred(), flights = [];
  f.intercept((path, options) => {
    if (path !== '/api/track/state') return null;
    const body = JSON.parse(options.body); flights.push(body);
    if (flights.length === 1) {
      started.resolve(); return gate.promise.then(() => {
        f.tracked.set('1:0', body.desired_ids); return response({ ok: true, tracked_ids: body.desired_ids });
      });
    }
    return null;
  });
  const first = f.membership.set(['2'], true); await started.promise;
  const reverse = f.membership.set([2], false), other = f.membership.set(['3'], true);
  const snapshot = f.membership.snapshot();
  assert.deepEqual([...snapshot.confirmedIds], ['1']); assert.deepEqual([...snapshot.desiredIds], ['1', '3']);
  assert.deepEqual([...snapshot.pendingIds], ['2', '3']); assert.equal(snapshot.busy, true);
  assert.equal((await first).status, 'superseded'); assert.equal(flights.length, 1);
  gate.resolve();
  assert.equal((await reverse).status, 'confirmed'); assert.equal((await other).status, 'confirmed');
  assert.deepEqual(f.tracked.get('1:0'), [1, 3]); assert.equal(flights.length, 2);
  assert.deepEqual(flights[1].expected_ids, [1, 2]); assert.deepEqual(flights[1].desired_ids, [1, 3]);
  assert.equal(f.history.status().count, 2); assert.equal(f.membership.snapshot().busy, false);
});

test('membership waits behind another history command rather than dropping a click while busy', async () => {
  const f = editor(), gate = deferred();
  const previous = f.history.run('合成显示操作', () => gate.promise);
  const pending = f.membership.set([2], true); await flush();
  assert.equal(f.history.status().busy, true);
  assert.equal(f.h.requests.filter(item => item.path === '/api/track/state').length, 0);
  gate.resolve(); await previous;
  assert.equal((await pending).status, 'confirmed'); assert.deepEqual(f.tracked.get('1:0'), [1, 2]);
});

test('row clicks during a layout wait for it and go out as one write, one history step and one message', async () => {
  const f = editor(), gate = deferred();
  const previous = f.history.run('合成布局', () => gate.promise);
  const clicks = [2, 3, 4].map(id => f.membership.set([id], true, { announce: true })), again = f.membership.set([3], true, { announce: true });
  await flush();
  assert.equal(f.membership.snapshot().available, true); assert.deepEqual([...f.membership.snapshot().pendingIds], ['2', '3', '4']);
  gate.resolve(); await previous;
  for (const click of [...clicks, again]) assert.equal((await click).status, 'confirmed');
  const writes = f.h.requests.filter(item => item.path === '/api/track/state');
  assert.equal(writes.length, 1); assert.deepEqual(f.tracked.get('1:0'), [1, 2, 3, 4]);
  assert.equal(f.history.status().count, 1);
  assert.deepEqual(f.messages.map(item => item.message), ['已上图 3 条记录']);
});

test('a row the server leaves out ends its wait instead of staying in progress', async () => {
  const f = editor();
  f.intercept(path => path !== '/api/track/state' ? null
    : (f.tracked.set('1:0', [1, 3]), response({ ok: true, tracked_ids: [1, 3], undrawable: { count: 1, reason: 'no_displayable_account' } })));
  const left = f.membership.set([2], true, { announce: true }), drawn = f.membership.set([3], true, { announce: true });
  assert.equal((await left).status, 'omitted'); assert.equal((await drawn).status, 'confirmed');
  assert.deepEqual([...f.membership.snapshot().pendingIds], []);
  assert.deepEqual(f.messages.map(item => item.message), ['已上图 1 条记录；1 条两端都没有可显示的账号，未上图（原始流水仍在明细中）']);
});

test('row clicks still waiting when the canvas is left are not written anywhere and are named', async () => {
  const f = editor(), started = deferred(), gate = deferred();
  f.intercept(path => { if (path !== '/api/track/state') return null; started.resolve(); return gate.promise; });
  const sent = f.membership.set([2], true, { announce: true }); await started.promise;
  const waiting = [3, 4].map(id => f.membership.set([id], true, { announce: true }));
  f.env.activateCanvas(7);
  for (const click of [sent, ...waiting]) assert.equal((await click).status, 'stale');
  assert.deepEqual(f.messages.map(item => item.message), ['2 条流水的上图操作未执行']);
  gate.resolve(response({ ok: true, tracked_ids: [1, 2] })); await flush();
  assert.equal(f.h.requests.filter(item => item.path === '/api/track/state').length, 1);
});

test('row clicks wait for a view being read, and are final only when the view shows them', async () => {
  const f = editor(); let ready = false, pending = true;
  f.env.window.FundsInvestigation = { projectionReady: () => ready, projectionPending: () => pending };
  const waits = () => new Promise(resolve => setTimeout(resolve, 120)), writes = () => f.h.requests.filter(item => item.path === '/api/track/state').length;
  f.intercept(path => { if (path === '/api/track/state') ready = false; return null; });
  const click = f.membership.set([2], true, { announce: true }); await waits();
  assert.equal(writes(), 0); assert.equal(f.membership.snapshot().available, true);
  ready = true; await waits();
  assert.equal(writes(), 1); assert.equal(ready, false); assert.deepEqual(f.tracked.get('1:0'), [1, 2]);
  assert.deepEqual([...f.membership.snapshot().pendingIds], ['2']); assert.deepEqual(f.messages, []); assert.equal(f.history.status().busy, false);
  ready = true; assert.equal((await click).status, 'confirmed');
  assert.deepEqual(f.messages.map(item => item.message), ['已上图 1 条记录']);
  ready = false; pending = false; assert.equal(f.membership.snapshot().available, false, 'a view that failed to load is not waited for');
  ready = true; f.state.screenRefreshRequired = true; assert.equal(f.membership.snapshot().available, false);
});

test('a row click refused because the canvas changed elsewhere says so after the canvas is read again', async () => {
  const f = editor();
  f.intercept(path => {
    if (path !== '/api/track/state') return null;
    f.membership.withdraw(); return Promise.resolve(response({ detail: '画布追踪已变更，请刷新后重试' }, 409));
  });
  assert.equal((await f.membership.set([2], true, { announce: true })).status, 'stale');
  await flush(); assert.deepEqual(f.messages.map(item => item.message), ['画布追踪已变更，请刷新后重试']);
});

test('a failure ends once another command has put the row on the canvas', async () => {
  const f = editor(); let reject = true;
  f.intercept(path => path === '/api/track/state' && reject ? Promise.resolve(response({ detail: 'synthetic row rejection' }, 500)) : null);
  await f.membership.set([2], true, { announce: true }); assert.ok(f.membership.snapshot().failures['2']);
  reject = false; await f.env.trackFlows([2]);
  assert.deepEqual(f.tracked.get('1:0'), [1, 2]); assert.equal(f.membership.snapshot().failures['2'], undefined);
  await f.h.element('#btnUndo').onclick();
  assert.deepEqual(f.tracked.get('1:0'), [1]); assert.equal(f.membership.snapshot().failures['2'], undefined, 'an undo does not bring it back');
});

for (const [name, then, expected] of [
  ['undone', async f => { await f.h.element('#btnUndo').onclick(); f.view.ready = true; }, []],
  ['kept while the view fails', async f => { f.view.pending = false; }, ['已上图 1 条记录']],
  ['its canvas is left', async f => { f.env.activateCanvas(7); }, []],
  ['undone, then its canvas is left', async f => { await f.h.element('#btnUndo').onclick(); f.env.activateCanvas(7); }, []]]) {
  test('a written row click is reported as it stands: ' + name, async () => {
    const f = editor(), pause = () => new Promise(resolve => setTimeout(resolve, 120)); f.view = { ready: true, pending: true };
    f.env.window.FundsInvestigation = { projectionReady: () => f.view.ready, projectionPending: () => f.view.pending };
    f.intercept(path => { if (path === '/api/track/state') f.view.ready = false; return null; });
    const click = f.membership.set([2], true, { announce: true }); await pause();
    assert.deepEqual(f.tracked.get('1:0'), [1, 2]); assert.deepEqual(f.messages, []);
    await then(f); await pause(); await click;
    assert.deepEqual(f.messages.map(item => item.message).filter(text => /上图/.test(text)), expected);
  });
}

test('a write shared with the overview counts only the clicked rows in its message', async () => {
  const f = editor(), gate = deferred();
  f.intercept(path => path !== '/api/track/state' ? null
    : (f.tracked.set('1:0', [1, 4]), response({ ok: true, tracked_ids: [1, 4], undrawable: { count: 2, reason: 'no_displayable_account' } })));
  const previous = f.history.run('合成布局', () => gate.promise);
  const ticks = f.membership.set([2, 3], true), click = f.membership.set([4], true, { announce: true });
  gate.resolve(); await previous; await Promise.all([ticks, click]);
  assert.deepEqual(f.messages.map(item => item.message), ['已上图 1 条记录']);
});

test('a failed row click says so and the next click sends it again', async () => {
  const f = editor(); let reject = true;
  f.intercept(path => path === '/api/track/state' && reject ? Promise.resolve(response({ detail: 'synthetic row rejection' }, 500)) : null);
  assert.equal((await f.membership.set([2], true, { announce: true })).status, 'failed');
  assert.deepEqual(f.messages.map(item => item.type), ['err']); assert.match(f.membership.snapshot().failures['2'], /synthetic row rejection/);
  reject = false;
  assert.equal((await f.membership.set([2], true, { announce: true })).status, 'confirmed');
  assert.deepEqual(f.tracked.get('1:0'), [1, 2]); assert.equal(f.membership.snapshot().failures['2'], undefined);
});

test('membership explicit failure rolls back that row, reports failure, and continues unrelated intent', async () => {
  const f = editor(), started = deferred(), gate = deferred(); let first = true;
  f.intercept(path => {
    if (path !== '/api/track/state' || !first) return null;
    first = false; started.resolve(); return gate.promise;
  });
  const failed = f.membership.set([2], true); await started.promise;
  const success = f.membership.set([3], true);
  gate.resolve(response({ detail: 'synthetic row rejection' }, 500));
  const failedResult = await failed;
  assert.equal(failedResult.status, 'failed'); assert.equal(failedResult.ok, false);
  assert.match(failedResult.error, /synthetic row rejection/);
  assert.equal((await success).status, 'confirmed'); assert.deepEqual(f.tracked.get('1:0'), [1, 3]);
  const snapshot = f.membership.snapshot();
  assert.deepEqual([...snapshot.desiredIds], ['1', '3']); assert.match(snapshot.failures['2'], /synthetic row rejection/);
  assert.equal(snapshot.failures['3'], undefined); assert.equal(f.history.status().count, 1);
  assert.equal((await f.membership.set(['2'], true)).status, 'confirmed');
  assert.equal(f.membership.snapshot().failures['2'], undefined); assert.deepEqual(f.tracked.get('1:0'), [1, 2, 3]);
});

test('membership graph failure compensates only its batch and retains earlier success for undo', async () => {
  const f = editor(); assert.equal((await f.membership.set([2], true)).status, 'confirmed');
  f.intercept(path => path.startsWith('/api/graph?') ? response({ detail: 'synthetic graph rejection' }, 500) : null);
  const result = await f.membership.set([3], true);
  assert.equal(result.status, 'failed'); assert.deepEqual(f.tracked.get('1:0'), [1, 2]);
  assert.deepEqual([...f.membership.snapshot().confirmedIds], ['1', '2']);
  assert.equal(f.history.status().count, 1); assert.match(f.membership.snapshot().failures['3'], /synthetic graph rejection/);
  f.intercept(() => null); await f.h.element('#btnUndo').onclick(); assert.deepEqual(f.tracked.get('1:0'), [1]);
});

test('membership lost write receipt revokes its binding instead of confirming a checkbox', async () => {
  const f = editor(), initial = f.membership.snapshot();
  f.intercept(path => {
    if (path !== '/api/track/state') return null;
    f.tracked.set('1:0', [1, 2]); return Promise.reject(new TypeError('synthetic receipt lost'));
  });
  const result = await f.membership.set([2], true), snapshot = f.membership.snapshot();
  assert.equal(result.ok, false); assert.equal(result.status, 'stale');
  assert.notEqual(snapshot.token, initial.token); assert.equal(snapshot.available, false);
  assert.deepEqual([...snapshot.confirmedIds], []); assert.deepEqual([...snapshot.pendingIds], []);
  assert.equal(f.history.status().count, 0); assert.deepEqual(f.tracked.get('1:0'), [1, 2]);
});

test('membership subscribers can close without cancelling sent or unsent accepted work', async () => {
  const f = editor(), started = deferred(), gate = deferred(), snapshots = [];
  const unsubscribe = f.membership.subscribe(value => snapshots.push(value)); let first = true;
  f.intercept((path, options) => {
    if (path !== '/api/track/state' || !first) return null;
    first = false; const body = JSON.parse(options.body); started.resolve();
    return gate.promise.then(() => { f.tracked.set('1:0', body.desired_ids); return response({ ok: true, tracked_ids: body.desired_ids }); });
  });
  const sent = f.membership.set([2], true); await started.promise;
  const queued = f.membership.set([3], true); unsubscribe(); const count = snapshots.length;
  gate.resolve(); assert.equal((await sent).status, 'confirmed'); assert.equal((await queued).status, 'confirmed');
  assert.equal(snapshots.length, count); assert.deepEqual(f.tracked.get('1:0'), [1, 2, 3]);
  const json = JSON.stringify(snapshots);
  assert.doesNotMatch(json, /SYN-A|SYN-B|amount|photo|999999/);
  assert.ok(snapshots.some(value => value.pendingIds.includes('2')));
  assert.equal(Object.isFrozen(snapshots[0].confirmedIds), true);
});

for (const navigation of ['selectCase(2); selectCase(1);', 'activateCanvas(7); activateCanvas(0);']) {
  test(`membership ${navigation} revokes queued intent and awaits the old sent write before its new graph read`, async () => {
    const f = editor(), started = deferred(), gate = deferred(); let first = true;
    f.intercept((path, options) => {
      if (path !== '/api/track/state' || !first) return null;
      first = false; const body = JSON.parse(options.body); started.resolve();
      return gate.promise.then(() => { f.tracked.set('1:0', body.desired_ids); return response({ ok: true, tracked_ids: body.desired_ids }); });
    });
    const sent = f.membership.set([2], true); await started.promise;
    const queued = f.membership.set([3], true), previous = f.membership.snapshot().token;
    f.h.run(navigation); const reloaded = f.h.run('loadGraph(false, caseContext())'); await flush();
    assert.equal((await sent).status, 'stale'); assert.equal((await queued).status, 'stale');
    assert.notEqual(f.membership.snapshot().token, previous);
    assert.equal(f.h.requests.filter(item => item.path.startsWith('/api/graph?')).length, 0);
    gate.resolve(); await reloaded; await flush();
    assert.deepEqual([...f.membership.snapshot().confirmedIds], ['1', '2']);
    assert.deepEqual([...f.membership.snapshot().pendingIds], []); assert.equal(f.history.status().count, 0);
    assert.equal(f.h.requests.filter(item => item.path === '/api/track/state').length, 1);
    assert.equal(f.h.requests.filter(item => item.path.startsWith('/api/graph?')).length, 1);
  });
}

test('membership publishes external graph and history changes and rejects malformed IDs without requests', async () => {
  const f = editor(), snapshots = [], unsubscribe = f.membership.subscribe(value => snapshots.push(value));
  const count = f.h.requests.length;
  for (const ids of [['bad'], ['9007199254740993'], [0], [null], Array(1)]) {
    const result = await f.membership.set(ids, true); assert.equal(result.status, 'failed'); assert.equal(result.ok, false);
  }
  assert.equal(f.h.requests.length, count);
  f.tracked.set('1:0', [1, 2]); await f.h.run('loadGraph(false, caseContext())');
  assert.deepEqual([...snapshots.at(-1).confirmedIds], ['1', '2']);
  await f.membership.set([3], true); const beforeUndo = snapshots.length;
  await f.h.element('#btnUndo').onclick();
  assert.ok(snapshots.length > beforeUndo); assert.deepEqual([...snapshots.at(-1).confirmedIds], ['1', '2']);
  unsubscribe();
});

for (const change of ['replacement', 'rebind', 'return']) test('clear confirmation retires on ' + change, async () => {
  const f = editor(), gate = deferred();
  f.env.confirm = () => gate.promise;
  const old = f.h.element('#btnClearGraph').onclick();
  if (change === 'replacement') await f.membership.set([2], true);
  else {
    if (change === 'return') f.env.selectCase(2);
    f.env.selectCase(1);
    await f.env.loadGraph();
  }
  const before = [...f.tracked.get('1:0')], size = f.h.requests.length;
  gate.resolve(true);
  assert.equal(await old, false);
  assert.deepEqual(f.tracked.get('1:0'), before);
  assert.equal(f.h.requests.slice(size).some(r => r.options?.method === 'PUT'), false);
});

test('bulk tracking and clear are reversible; cancel clear creates no history', async () => {
  const f = editor(); f.h.element('#bulkDir').value = 'source'; f.h.element('#bulkX').value = '5';
  await f.h.element('#btnBulkTrack').onclick(); assert.deepEqual(f.tracked.get('1:0'), [1, 2]);
  await f.h.element('#btnClearGraph').onclick(); assert.deepEqual(f.tracked.get('1:0'), []);
  await f.h.element('#btnUndo').onclick(); assert.deepEqual(f.tracked.get('1:0'), [1, 2]);
  await f.h.element('#btnUndo').onclick(); assert.deepEqual(f.tracked.get('1:0'), [1]);
  const count = f.history.status().count; f.env.confirm = () => false;
  await f.h.element('#btnClearGraph').onclick(); assert.equal(f.history.status().count, count); assert.equal(f.history.status().canRedo, true);
});

test('bulk success feedback retains anchors, direction, skipped accounts and zero expansion details', async () => {
  for (const [direction, label, party] of [['source', '来源', '付款'], ['target', '去向', '收款']]) {
    const f = editor(); f.h.element('#bulkDir').value = direction;
    f.intercept(path => {
      if (path !== '/api/track/bulk') return null;
      f.tracked.set('1:0', [1, 2]);
      return response({ ok: true, anchors: 2, tracked: 2, tracked_ids: [1, 2], skipped_not_main: [{ id: 1 }],
        detail: [{ is_main: true, picked: 0 }, { is_main: false, picked: 0 }] });
    });
    assert.equal(await f.h.element('#btnBulkTrack').onclick(), true);
    assert.ok(f.messages.some(item => item.message === `${label}追踪完成：已处理 2 条原始锚点记录`
      + `；1 项锚点的${party}方不是主账号，保留锚点但未延伸`
      + `；1 项锚点在本方账单中无${label}候选`));
  }
});

test('bulk feedback names ordering doubts only where no rule answered, and the undrawable count', async () => {
  const f = editor(); f.h.element('#bulkDir').value = 'target';
  f.intercept(path => {
    if (path !== '/api/track/bulk') return null;
    f.tracked.set('1:0', [1, 2]);
    const cut = { status: 'partial', reasons: ['neighbor_boundary_order_unknown'] };
    return response({ ok: true, anchors: 3, tracked: 2, tracked_ids: [1, 2], skipped_not_main: [], undrawable: { count: 1, reason: 'no_displayable_account' },
      detail: [{ is_main: true, picked: 1, ordering: cut, decision: { status: 'proven', rule: 'exact_sum' } },
        { is_main: true, picked: 1, ordering: cut, decision: { status: 'judged', rule: 'user_judgment' } },
        { is_main: true, picked: 0, reason: 'undetermined', ordering: cut, decision: { status: 'none', rule: null } }] });
  });
  assert.equal(await f.h.element('#btnBulkTrack').onclick(), true);
  assert.ok(f.messages.some(item => item.message === '去向追踪完成：已处理 3 条原始锚点记录；1 条两端都没有可显示的账号，未追踪'
    + '；1 项锚点存在先后依据不足的记录，未按导入顺序选取'), JSON.stringify(f.messages));
});

test('bulk tracking uses retained offscreen anchors and sends their exact IDs', async () => {
  const f = editor(), exact = '9007199254740993999';
  f.env.window.FundsTableDrafts = { selectedIds: () => ['1', exact] };
  f.boxes.forEach(box => { box.checked = false; });
  let sent;
  f.intercept((path, options) => {
    if (path !== '/api/track/bulk') return null;
    sent = JSON.parse(options.body);
    f.tracked.set('1:0', [1, exact]);
    return response({ ok: true, anchors: 2, tracked: 2, tracked_ids: [1, exact] });
  });
  assert.equal(await f.h.element('#btnBulkTrack').onclick(), true);
  assert.deepEqual(sent.flow_ids, ['1', exact]);
  assert.equal(sent.case_id, 1);
  assert.equal(sent.canvas_id, 0);
});

test('restore conflict keeps the stack and current display unchanged', async () => {
  const f = editor(); await f.h.run('trackFlows([2])');
  f.conflict(true); const before = JSON.stringify(f.snapshot());
  assert.equal(await f.h.element('#btnUndo').onclick(), false);
  assert.equal(f.history.status().canUndo, true); assert.equal(f.history.status().canRedo, false);
  assert.equal(JSON.stringify(f.snapshot()), before); assert.deepEqual(f.tracked.get('1:0'), [1, 2]);
});

test('failed graph fetch compensates the restored tracked set without moving history', async () => {
  const f = editor(); await f.h.run('trackFlows([2])');
  const before = JSON.stringify(f.snapshot());
  f.intercept(path => path.startsWith('/api/graph?') ? response({ detail: 'synthetic graph read failure' }, 500) : null);
  assert.equal(await f.h.element('#btnUndo').onclick(), false);
  assert.deepEqual(f.tracked.get('1:0'), [1, 2]); assert.equal(f.history.status().canUndo, true);
  assert.equal(JSON.stringify(f.snapshot()), before);
});

test('a lost restore write receipt invalidates history and revokes the unconfirmed graph', async () => {
  const f = editor(); await f.h.run('trackFlows([2])');
  f.intercept((path, options) => {
    if (path !== '/api/track/state') return null;
    f.tracked.set('1:0', JSON.parse(options.body).desired_ids);
    return Promise.reject(new TypeError('synthetic restore receipt lost'));
  });
  assert.equal(await f.h.element('#btnUndo').onclick(), false);
  assert.deepEqual(f.tracked.get('1:0'), [1]); assert.equal(f.history.status().count, 0);
  assert.equal(f.state.graphLoading, true); assert.equal(f.state.tracked.size, 0); assert.equal(f.models.length, 0);
  assert.ok(f.feedback.snapshot().tasks.some(item => item.status === 'unknown' && item.title === '追踪结果待核对'));
});

test('a concurrent write between restore CAS and graph read invalidates history without compensating it away', async () => {
  const f = editor(); await f.h.run('trackFlows([2])');
  const writes = f.h.requests.filter(item => item.path === '/api/track/state').length;
  f.intercept(path => {
    if (path.startsWith('/api/graph?')) f.tracked.set('1:0', [1, 99]);
    return null;
  });
  assert.equal(await f.h.element('#btnUndo').onclick(), false);
  assert.deepEqual(f.tracked.get('1:0'), [1, 99]);
  assert.equal(f.h.requests.filter(item => item.path === '/api/track/state').length, writes + 1);
  assert.equal(f.history.status().count, 0); assert.equal(f.state.graphLoading, true);
  assert.equal(f.state.tracked.size, 0); assert.equal(f.models.length, 0);
  assert.ok(f.feedback.snapshot().tasks.some(item => item.status === 'unknown' && item.title === '追踪结果待核对'));
});

test('restore render failure revokes partial facts and history without another tracked-set write', async () => {
  const f = editor(); await f.h.run('trackFlows([2])');
  const writes = f.h.requests.filter(item => item.path === '/api/track/state').length;
  f.env.renderGraph = () => { throw new Error('synthetic render failure'); };
  assert.equal(await f.h.element('#btnUndo').onclick(), false);
  assert.deepEqual(f.tracked.get('1:0'), [1]);
  assert.equal(f.h.requests.filter(item => item.path === '/api/track/state').length, writes + 1);
  assert.equal(f.history.status().count, 0); assert.equal(f.history.status().canUndo, false); assert.equal(f.history.status().canRedo, false);
  assert.equal(f.state.graphLoading, true); assert.equal(f.state.tracked.size, 0);
  assert.equal(f.state.lastGraph.nodes.length, 0); assert.equal(f.models.length, 0);
  assert.ok(f.feedback.snapshot().tasks.some(item => item.status === 'unknown' && item.actions.some(action => action.label === '重新读取画布')));
  const requests = f.h.requests.length;
  assert.equal(await f.h.element('#btnUndo').onclick(), false); assert.equal(f.h.requests.length, requests);
});

for (const operation of ['track', 'untrack', 'bulk', 'clear']) {
  test(`${operation} compensates a committed write after both graph refresh attempts fail`, async () => {
    const f = editor(); f.h.element('#showPhotoCk').checked = false;
    await f.h.element('#showPhotoCk').onchange({ target: f.h.element('#showPhotoCk') });
    f.state.edgeTypes = { 'SYN-A=>SYN-B': 'polyline' };
    f.state.edgeBendPos = { 'SYN-A=>SYN-B': [{ x: 7, y: 8 }] };
    const before = JSON.stringify(f.snapshot()), historyCount = f.history.status().count;
    let reads = 0;
    f.intercept(path => {
      if (path.startsWith('/api/graph?')) { reads += 1; return response({ detail: 'synthetic graph failure' }, 500); }
      return null;
    });
    const result = operation === 'track' ? await f.h.run('trackFlows([2])')
      : operation === 'untrack' ? await f.h.run('untrackFlows([1])')
      : await f.h.element(operation === 'bulk' ? '#btnBulkTrack' : '#btnClearGraph').onclick();
    assert.equal(result, false); assert.equal(reads, 2);
    assert.deepEqual(f.tracked.get('1:0'), [1]); assert.equal(JSON.stringify(f.snapshot()), before);
    assert.equal(f.state.edgeTypes['SYN-A=>SYN-B'], 'polyline');
    assert.equal(f.history.status().count, historyCount); assert.equal(f.history.status().busy, false);
    assert.equal(f.state.graphLoading, false);
    const writes = f.h.requests.filter(request => request.path === '/api/track/state').map(request => JSON.parse(request.options.body));
    const rollback = writes.at(-1);
    assert.deepEqual(rollback.desired_ids, [1]);
    assert.deepEqual(rollback.expected_ids, operation === 'untrack' || operation === 'clear' ? [] : [1, 2]);
  });
}

test('compensation conflict preserves concurrent tracking and revokes unconfirmed facts and history', async () => {
  const f = editor(); f.h.element('#showPhotoCk').checked = false;
  await f.h.element('#showPhotoCk').onchange({ target: f.h.element('#showPhotoCk') });
  f.intercept(path => {
    if (path.startsWith('/api/graph?')) {
      f.tracked.set('1:0', [1, 2, 99]);
      return response({ detail: 'synthetic graph failure' }, 500);
    }
    return null;
  });
  assert.equal(await f.h.run('trackFlows([2])'), false);
  assert.deepEqual(f.tracked.get('1:0'), [1, 2, 99]);
  assert.equal(f.history.status().count, 0); assert.equal(f.state.tracked.size, 0);
  assert.equal(f.state.lastGraph.nodes.length, 0); assert.equal(f.models.length, 0); assert.equal(f.state.graphLoading, true);
  assert.ok(f.feedback.snapshot().tasks.some(item => item.status === 'unknown' && item.actions.some(action => action.label === '重新读取画布')));
});

test('bulk write-time conflict preserves history and never overwrites pre-existing concurrent tracking', async () => {
  const f = editor(); f.h.element('#showPhotoCk').checked = false;
  await f.h.element('#showPhotoCk').onchange({ target: f.h.element('#showPhotoCk') });
  const before = JSON.stringify(f.snapshot()), count = f.history.status().count;
  f.tracked.set('1:0', [1, 99]);
  assert.equal(await f.h.element('#btnBulkTrack').onclick(), false);
  const request = f.h.requests.findLast(item => item.path === '/api/track/bulk');
  assert.deepEqual(JSON.parse(request.options.body).expected_ids, [1]);
  assert.deepEqual(f.tracked.get('1:0'), [1, 99]); assert.equal(JSON.stringify(f.snapshot()), before);
  assert.equal(f.history.status().count, count); assert.equal(f.history.status().busy, false);
  assert.equal(f.h.requests.filter(item => item.path === '/api/track/state').length, 0);
});

test('a lost write receipt revokes the old graph instead of presenting its state as confirmed', async () => {
  const f = editor(); f.h.element('#showPhotoCk').checked = false;
  await f.h.element('#showPhotoCk').onchange({ target: f.h.element('#showPhotoCk') });
  f.intercept(path => {
    if (path !== '/api/track/state') return null;
    f.tracked.set('1:0', [1, 2]); return Promise.reject(new TypeError('synthetic fetch receipt lost'));
  });
  assert.equal(await f.h.run('trackFlows([2])'), false);
  assert.deepEqual(f.tracked.get('1:0'), [1, 2]); assert.equal(f.state.tracked.size, 0);
  assert.equal(f.state.graphLoading, true); assert.equal(f.history.status().count, 0);
  assert.ok(f.feedback.snapshot().tasks.some(item => item.status === 'unknown' && item.title === '追踪结果待核对'));
});

test('late compensation completion cannot restore old facts or geometry into a new binding', async () => {
  const f = editor(), started = deferred(), gate = deferred();
  let writes = 0;
  f.intercept((path, options) => {
    if (path.startsWith('/api/graph?') && path.includes('case_id=1')) return response({ detail: 'synthetic graph failure' }, 500);
    if (path === '/api/track/state' && ++writes === 2) {
      assert.deepEqual(JSON.parse(options.body).expected_ids, [1, 2]); started.resolve(); return gate.promise;
    }
    return null;
  });
  const pending = f.h.run('trackFlows([2])'); await started.promise;
  f.h.run('selectCase(2); state.graphLoading = false;'); await f.h.run('loadGraph(false, caseContext())');
  const before = JSON.stringify(f.snapshot());
  f.tracked.set('1:0', [1]); gate.resolve(response({ ok: true, tracked_ids: [1] })); await pending;
  assert.equal(JSON.stringify(f.snapshot()), before); assert.equal(f.state.caseId, 2);
  assert.deepEqual([...f.state.tracked], [90]); assert.equal(f.history.status().count, 0);
});

test('the first graph of the default canvas is drawn as it was left, and a later read is an ordinary one', async () => {
  const f = editor(), drawn = [], draw = f.env.renderGraph; let kept = true, fits = 0;
  f.env.window.FundsCanvasDrafts = { schedule() {}, apply: graph => { assert.ok(graph.nodes.length); const was = kept; kept = false; return was; } };
  f.env.renderGraph = (...args) => { drawn.push(!!args[2]?.restoringCanvas); return draw(...args); };
  f.env.scheduleCanvasOpeningFit = () => { fits++; };
  await f.h.run('loadGraph(false)'); await f.h.run('loadGraph(false)');
  assert.deepEqual([drawn, fits], [[true, false], 1]);
});

test('a concurrent tracked-set change observed by graph refresh is never admitted as this command', async () => {
  const f = editor();
  f.intercept(path => {
    if (path.startsWith('/api/graph?')) f.tracked.set('1:0', [1, 2, 99]);
    return null;
  });
  assert.equal(await f.h.run('trackFlows([2])'), false);
  assert.deepEqual(f.tracked.get('1:0'), [1, 2, 99]);
  assert.equal(f.h.requests.filter(r => r.options.method === 'PUT').length, 1);
  assert.equal(f.history.status().count, 0); assert.equal(f.state.graphLoading, true); assert.equal(f.state.tracked.size, 0);
});

test('a layout timeout after graph publication compensates tracking and redraws the original geometry', async () => {
  const f = editor(), render = f.env.renderGraph;
  let first = true;
  f.h.run('globalThis.syntheticNow = 0; Date.now = () => syntheticNow;');
  f.env.renderGraph = () => {
    render();
    if (first) { first = false; f.models[0].x = 777; f.h.run('layoutJob = { requestId: 9 }'); }
  };
  const before = JSON.stringify(f.snapshot());
  const pending = f.h.run('trackFlows([2])'); await flush();
  assert.equal(f.history.status().busy, true);
  f.h.run('syntheticNow = 30001; graphMetric("layout")');
  assert.equal(await pending, false);
  assert.deepEqual(f.tracked.get('1:0'), [1]); assert.equal(JSON.stringify(f.snapshot()), before);
  assert.equal(f.models[0].x, 3); assert.equal(f.history.status().count, 0); assert.equal(f.state.graphLoading, false);
});

for (const phase of ['before', 'during']) {
  test(`a graph read started ${phase} compensation cannot republish reverted membership`, async () => {
    const f = editor(), render = f.env.renderGraph, late = deferred(), readStarted = deferred();
    const rollback = deferred(), rollbackStarted = deferred(); let writes = 0, reads = 0, first = true;
    f.h.run('globalThis.syntheticNow = 0; Date.now = () => syntheticNow;');
    f.env.renderGraph = () => {
      render(); if (first) { first = false; f.h.run('layoutJob = {requestId:9}'); }
    };
    f.intercept((path, options) => {
      if (path === '/api/track/state' && ++writes === 2 && phase === 'during') {
        rollbackStarted.resolve(); return rollback.promise.then(() => {
          f.tracked.set('1:0', [1]); return response({tracked_ids:[1]});
        });
      }
      if (path.startsWith('/api/graph') && ++reads > 1) { readStarted.resolve(); return late.promise; }
      return null;
    });
    const pending = f.h.run('trackFlows([2])'); await flush();
    let refresh;
    if (phase === 'before') { refresh = f.h.run('loadGraph()'); await readStarted.promise; }
    f.h.run('syntheticNow = 30001; graphMetric("layout")');
    if (phase === 'during') {
      await rollbackStarted.promise; refresh = f.h.run('loadGraph()'); await readStarted.promise; rollback.resolve();
    }
    assert.equal(await pending, false);
    late.resolve(response({tracked_ids:[1,2],nodes:[{account:'SYN-A'},{account:'SYN-B'}],edges:[]}));
    await refresh;
    assert.deepEqual(f.tracked.get('1:0'), [1]); assert.deepEqual([...f.state.tracked], [1]);
    assert.equal(f.history.status().count, 0);
  });
}

test('late tracking responses cannot load or record into another case or same-case generation', async () => {
  const f = editor(), gate = deferred();
  f.intercept(path => path === '/api/track/state' ? gate.promise : null);
  const pending = f.h.run('trackFlows([2])'); await flush();
  f.h.run('selectCase(2); selectCase(1); state.graphLoading = false;');
  const requests = f.h.requests.length; gate.resolve(response({ ok: true })); await pending;
  assert.equal(f.h.requests.length, requests); assert.equal(f.history.status().count, 0); assert.equal(f.state.tracked.size, 0);
  f.h.run('activateCanvas(7)'); assert.equal(f.history.status().count, 0);
});

for (const layout of ['dagre', 'auto', 'partition']) test(`layout ${layout} remains busy until the existing worker job completes and survives undo and redo`, async () => {
  const f = editor();
  const initialLayout = f.state.layout;
  f.env.relayout = () => { f.h.run('layoutJob = { requestId: 1 }'); return Promise.resolve(); };
  f.h.element('#layoutSel').value = layout;
  const change = f.h.element('#layoutSel').onchange({ target: f.h.element('#layoutSel') }); await flush();
  assert.equal(f.history.status().busy, true); assert.equal(f.history.status().count, 0);
  f.models[0].x = 100; f.state.positions['SYN-A'].x = 100;
  f.h.run('layoutJob = null; graphMetric("layout")'); await change;
  assert.equal(f.history.status().busy, false); assert.equal(f.history.status().count, 1);
  await f.h.element('#btnUndo').onclick(); assert.equal(f.models[0].x, 3); assert.equal(f.state.layout, initialLayout);
  await f.h.element('#btnRedo').onclick(); assert.equal(f.models[0].x, 100); assert.equal(f.state.layout, layout);
  assert.equal(f.h.element('#layoutSel').value, layout, 'redo synchronizes the existing layout control');
});

test('display handlers restore original choices and command failures do not add history', async () => {
  const f = editor({ relationships: [{ source: 'SYN-A', target: 'SYN-B' }] }); f.h.element('#showPhotoCk').checked = false;
  const draw = f.env.renderGraph;
  // The production renderer synchronizes the type control during the busy
  // command. Its completion must synchronize it again before another edit.
  f.env.renderGraph = () => { draw(); f.h.run('syncEdgeTypeControl()'); };
  await f.h.element('#showPhotoCk').onchange({ target: f.h.element('#showPhotoCk') });
  assert.equal(f.state.showPhotos, false); await f.h.element('#btnUndo').onclick(); assert.equal(f.state.showPhotos, true);
  const defaultType = f.state.edgeType;
  f.h.run('selectItem(state.graph.getEdges()[0])');
  f.h.element('#edgeTypeSel').value = 'line'; await f.h.element('#edgeTypeSel').onchange({ target: f.h.element('#edgeTypeSel') });
  assert.equal(f.state.edgeTypes['SYN-A=>SYN-B'], 'line'); assert.equal(f.state.edgeType, defaultType);
  assert.equal(f.history.status().count, 1); assert.equal(f.history.status().undoLabel, '修改所选关系线型');
  assert.equal(f.history.status().canRedo, false);
  assert.equal(f.h.element('#edgeTypeSel').disabled, false);
  f.h.element('#edgeTypeSel').value = 'polyline'; await f.h.element('#edgeTypeSel').onchange({ target: f.h.element('#edgeTypeSel') });
  assert.equal(f.state.edgeTypes['SYN-A=>SYN-B'], 'polyline'); assert.equal(f.state.edgeType, defaultType);
  assert.equal(f.history.status().count, 2); assert.equal(f.h.element('#edgeTypeSel').disabled, false);
  const count = f.history.status().count;
  f.intercept(path => path === '/api/track/state' ? response({ detail: 'synthetic failure' }, 500) : null);
  await f.h.run('trackFlows([2])'); assert.equal(f.history.status().count, count); assert.equal(f.history.status().busy, false);
});

test('mouse gestures record geometry, exclude camera-only movement and capture double-click bend removal', async () => {
  const f = editor(); f.gesture('mousedown', { button: 0 });
  f.matrix = [1, 0, 0, 0, 1, 0, 100, 100, 1]; f.event('mouseup'); await flush();
  assert.equal(f.history.status().count, 0);
  f.gesture('mousedown', { button: 0 }); f.models[0].x = 80; f.event('mouseup'); await flush();
  assert.equal(f.history.status().count, 1); await f.h.element('#btnUndo').onclick(); assert.equal(f.models[0].x, 3);
  f.state.edgeBendPos = { 'SYN-A=>SYN-B': [{ x: 7, y: 8 }] };
  f.gesture('dblclick'); delete f.state.edgeBendPos['SYN-A=>SYN-B']; await flush();
  assert.equal(f.history.status().undoLabel, '调整连线折点');
  await f.h.element('#btnUndo').onclick(); assert.equal(f.state.edgeBendPos['SYN-A=>SYN-B'][0].x, 7);
});

test('one edge edit has bounded undo even with a large unchanged graph', async () => {
  const edge = {source:'SYN-A',target:'SYN-B',ids:[1]};
  const f = editor({relationships:[edge]}), key = 'SYN-A=>SYN-B';
  f.state.graphSelection = { ids:new Set(), status: () => ({ dragging: false }), rebind() {}, clear() {}, refresh() {}, destroy() {} };
  const bend = [{x:11.125,y:27.375}];
  f.state.edgeBendPos[key] = bend;
  f.state.edgeLabelPos[key] = .61;
  for(let i=0;i<20000;i++) f.state.edgeSnapshotLabels['other-' + i] = {lx:i,ly:i/3,manual:false};
  f.event('funds:edge-drag-start',{detail:{key}});
  delete f.state.edgeBendPos[key];
  f.event('funds:edge-drag-end',{detail:{committed:true,removed:true}});
  assert.equal(f.history.status().count,1);
  assert.ok(f.history.status().bytes<4096);
  assert.equal(await f.h.element('#btnUndo').onclick(),true,JSON.stringify(f.messages));
  assert.deepEqual(JSON.parse(JSON.stringify(f.state.edgeBendPos[key])),bend);
  assert.equal(f.state.edgeLabelPos[key],.61);
  assert.equal(await f.h.element('#btnRedo').onclick(),true);
  assert.equal(f.state.edgeBendPos[key],undefined);
  assert.equal(f.state.edgeLabelPos[key],.61);
});

test('group preview commits after mouseup and records exactly one geometry undo', async () => {
  const f = editor(); let dragging = true;
  f.state.graphSelection = { status: () => ({ dragging }) };
  f.event('funds:selection-drag-start');
  f.event('mouseup'); await flush();
  assert.equal(f.history.status().count, 0, 'preview has not committed its geometry yet');
  f.models[0].x += 40; f.models[1].x += 40;
  dragging = false; f.event('funds:selection-drag-end');
  assert.equal(f.history.status().count, 1);
  assert.equal(f.history.status().undoLabel, '移动选中节点');
  f.event('mouseup'); await flush();
  assert.equal(f.history.status().count, 1, 'the later native event cannot add another history entry');
});

test('selection capture blocks history and commit gestures while computing preserves native camera starts', async () => {
  const f = editor(); f.state.graphSelection = { status: () => ({ dragging: false }) };
  const gate = deferred(), busy = f.history.run('合成等待', () => gate.promise);
  let prevented = 0, stopped = 0;
  const attempt = () => f.gesture('mousedown', { type: 'mousedown', button: 0,
    preventDefault() { prevented += 1; }, stopImmediatePropagation() { stopped += 1; } });
  attempt();
  assert.equal(prevented, 1); assert.equal(stopped, 1);
  gate.resolve(); await busy;
  f.h.run('layoutJob = { requestId: 1, phase: "committing" }'); attempt();
  assert.equal(prevented, 2); assert.equal(stopped, 2);
  f.h.run('layoutJob = { requestId: 1, phase: "computing" }'); attempt();
  assert.equal(prevented, 2, 'the capture listener must let native canvas pan reach G6 while a worker computes');
  assert.equal(stopped, 2);
  for (const type of ['funds:selection-drag-start', 'funds:edge-drag-start']) {
    let cancelled = false;
    f.event(type, { type, preventDefault() { cancelled = true; }, stopImmediatePropagation() {} });
    assert.equal(cancelled, true, 'geometry ownership remains locked during computation');
  }
  f.h.run('layoutJob = null'); attempt();
  assert.equal(prevented, 2, 'an idle selection click bypasses the geometry snapshot');
});

test('a pending layout command separates computing camera permission from atomic commit and edit history', async () => {
  const f = editor(), before = f.snapshot(), minimap = minimapChrome(f);
  f.state.graphSelection = { ids: new Set(), status: () => ({ dragging: false }), rebind() {}, refresh() {}, clear() {}, destroy() {} };
  f.env.relayout = () => { f.h.run('layoutJob = { requestId: 7, phase: "computing" }; graphMetric("layout-phase")'); return Promise.resolve(); };
  const pending = f.h.element('#btnRelayout').onclick(); await flush();
  assert.equal(f.history.status().busy, true); assert.equal(f.history.status().count, 0);
  assert.equal(f.h.element('#graphContainer').style.pointerEvents, '', 'the old complete canvas receives camera events during calculation');
  assert.equal(f.h.run('graphCameraInteractionAllowed()'), true);
  minimap.camera(true, false);
  let prevented = 0;
  f.gesture('mousedown', { type: 'mousedown', button: 0, preventDefault() { prevented++; }, stopImmediatePropagation() {} });
  assert.equal(prevented, 0, 'native camera gestures bypass geometry history capture during calculation');
  assert.equal(await f.h.element('#btnUndo').onclick(), false, 'history cannot travel through an unfinished layout transaction');
  assert.equal(f.h.element('#btnBulkTrack').disabled, true, 'membership controls cannot change layout input while its transaction owns the graph');
  assert.deepEqual(f.tracked.get('1:0'), [1]); assert.equal(f.history.status().count, 0);
  f.h.run('layoutJob.phase = "committing"; graphMetric("layout-phase")');
  assert.equal(f.h.run('graphCameraInteractionAllowed()'), false);
  minimap.camera(false, true);
  assert.equal(f.h.element('#graphContainer').style.pointerEvents, 'none');
  f.gesture('mousedown', { type: 'mousedown', button: 0, preventDefault() { prevented++; }, stopImmediatePropagation() {} });
  assert.equal(prevented, 1, 'the short atomic commit cannot receive native geometry or camera gestures');
  f.models[0].x = 120; f.state.positions['SYN-A'].x = 120;
  f.h.run('layoutJob = null; graphMetric("layout")'); await pending;
  assert.equal(f.history.status().busy, false); assert.equal(f.history.status().count, 1);
  assert.equal(f.h.element('#graphContainer').style.pointerEvents, '');
  minimap.camera(true, false);
  const undone=await f.h.element('#btnUndo').onclick();assert.notEqual(undone,false,JSON.stringify(f.messages));
  assert.deepEqual(f.snapshot().positions, before.positions);
  await f.h.element('#btnRedo').onclick(); assert.equal(f.models[0].x, 120);
});

test('custom graph gesture cancellation receives the original event during a busy command', async () => {
  const f = editor(), gate = deferred(), busy = f.history.run('合成等待', () => gate.promise);
  for (const type of ['funds:selection-drag-start', 'funds:edge-drag-start']) {
    let cancelled = false;
    assert.doesNotThrow(() => f.event(type, { type, preventDefault() { cancelled = true; }, stopImmediatePropagation() {} }));
    assert.equal(cancelled, true);
  }
  gate.resolve(); await busy;
});

for (const key of ['Delete','Backspace']) test(`canvas Delete command (${key}) removes selected relationships once and supports keyboard undo`, async () => {
  const f=editor({relationships:[{source:'SYN-A',target:'SYN-B',ids:[1,2]},{source:'SYN-A',target:'SYN-HIDDEN',ids:[2,3]},
    {source:'SYN-C',target:'SYN-D',ids:[4]}]});
  await f.h.run('trackFlows([2,3,4])');
  const ids=new Set(['SYN-A','SYN-B']),selection={ids,rebind(next){ids.clear();for(const id of next)ids.add(id)},refresh(){},clear(){ids.clear()},destroy(){}};
  f.state.graphSelection=selection;
  const render=f.env.renderGraph;f.env.renderGraph=()=>{render();f.state.graphSelection=selection};
  const settled=async()=>{
    const deadline=Date.now()+2000;
    do { await flush(); assert.ok(Date.now()<deadline,'canvas history command must settle'); }
    while(f.history.status().busy);
  };
  const count=f.history.status().count;let prevented=0;
  f.event('keydown',{key,target:f.h.element('#graphContainer'),preventDefault(){prevented++}});
  await settled();
  assert.equal(prevented,1);assert.deepEqual(f.tracked.get('1:0'),[4]);
  assert.equal(f.history.status().count,count+1,'multi-selection and duplicate members form one undoable removal');
  f.event('keydown',{key:'z',ctrlKey:key==='Delete',metaKey:key==='Backspace',target:f.h.element('#graphContainer'),preventDefault(){}});
  await settled();
  assert.deepEqual(f.tracked.get('1:0'),[1,2,3,4]);
  assert.equal(f.h.requests.some(r=>/^\/api\/(flows|imports|cases)/.test(r.path)&&r.options?.method==='DELETE'),false,
    'the canvas shortcut never calls source-data deletion endpoints');
});

test('canvas Delete is limited to the active canvas and ignores editing, composition, held keys and dialogs', async () => {
  const f=editor({relationships:[{source:'SYN-A',target:'SYN-B',ids:[1]}]});
  f.state.graphSelection={ids:new Set(['SYN-A']),status:()=>({}),clear(){},destroy(){}};
  const canvas=f.h.element('#graphContainer');let prevented=0;
  const send=event=>f.event('keydown',{key:'Delete',target:canvas,preventDefault(){prevented++},...event});
  for(const event of [{target:{closest:()=>null}},{target:{closest:()=>({})}},
    {isComposing:true},{keyCode:229},{repeat:true},{altKey:true},{ctrlKey:true},{metaKey:true},{shiftKey:true},{defaultPrevented:true}]) send(event);
  const queryAll=f.env.document.querySelectorAll;
  f.env.document.querySelectorAll=selector=>selector.includes('.modal')?[{open:true}]:queryAll(selector);
  send({});f.env.document.querySelectorAll=queryAll;
  await flush();assert.equal(prevented,0);assert.deepEqual(f.tracked.get('1:0'),[1]);assert.equal(f.history.status().count,0);
});

test('canvas Delete handles an edge selection through the same reversible membership command', async () => {
  const f=editor({relationships:[{source:'SYN-A',target:'SYN-B',ids:[1]}]});
  f.state.graphView.selectedEdge='SYN-A=>SYN-B';
  f.event('keydown',{key:'Delete',target:f.h.element('#graphContainer'),preventDefault(){}});
  // The edge command settles after a few turns (about 6 ms on a fast machine): wait for it, not for a fixed 10 ms
  // that a busy Windows runner overruns.
  for(const deadline=Date.now()+2000;f.history.status().count<1&&Date.now()<deadline;)await new Promise(resolve=>setTimeout(resolve,5));
  assert.deepEqual(f.tracked.get('1:0'),[]);assert.equal(f.history.status().count,1);
  await f.h.element('#btnUndo').onclick();assert.deepEqual(f.tracked.get('1:0'),[1]);
});

test('keyboard shortcuts skip native edit controls and active dialogs', async () => {
  const f = editor(); await f.h.run('trackFlows([2])');
  let prevented = 0;
  for(const flags of [{isComposing:true},{keyCode:229},{repeat:true}]) {
    f.event('keydown',{ctrlKey:true,key:'z',target:{closest:()=>null},preventDefault(){prevented++},...flags});
  }
  for(const control of ['.flow-column-resize','#btnFlowColumnsReset']) {
    f.event('keydown',{ctrlKey:true,key:'z',target:{closest:selector=>selector.includes(control)?{}:null},preventDefault(){prevented++}});
  }
  f.event('keydown', { ctrlKey: true, key: 'z', target: { closest: () => ({}) }, preventDefault() { prevented += 1; } });
  await flush(); assert.equal(prevented, 0); assert.equal(f.history.status().canUndo, true);
  const queryAll = f.env.document.querySelectorAll;
  f.env.document.querySelectorAll = selector => selector.includes('.modal')
    ? [{ open: false, hidden: false, style: { display: 'flex' }, getClientRects: () => [1] }] : queryAll(selector);
  f.event('keydown', { ctrlKey: true, key: 'z', target: { closest: () => null }, preventDefault() { prevented += 1; } });
  await flush(); assert.equal(prevented, 0); assert.equal(f.history.status().canUndo, true);
  f.env.document.querySelectorAll = queryAll;
  f.event('keydown', { metaKey: true, key: 'z', target: { closest: () => null }, preventDefault() { prevented += 1; } });
  await new Promise(resolve => setTimeout(resolve, 5));
  assert.equal(prevented, 1); assert.equal(f.history.status().canRedo, true);
  f.event('keydown', { ctrlKey: true, key: 'y', target: { closest: () => null }, preventDefault() { prevented += 1; } });
  await new Promise(resolve => setTimeout(resolve, 5)); assert.equal(f.history.status().canUndo, true);
});

test('keyboard undo does not require the graph container to hold focus', async () => {
  const f = editor(); await f.h.run('trackFlows([2])');
  // 选择控制器存在，但焦点在图谱之外（刚点过功能区／侧栏后的情形）。
  f.state.graphSelection = { ids: new Set(), status: () => ({ dragging: false }), rebind() {}, refresh() {}, clear() {}, destroy() {} };
  f.env.document.activeElement = { tagName: 'BUTTON' };
  let prevented = 0;
  f.event('keydown', { ctrlKey: true, key: 'z', target: { closest: () => null }, preventDefault() { prevented += 1; } });
  await new Promise(resolve => setTimeout(resolve, 5));
  assert.equal(prevented, 1, 'Ctrl+Z must still undo when focus left the graph');
  assert.equal(f.history.status().canRedo, true);
});

for (const page of ['cases', 'accounts', 'analysis']) test(`history shortcuts and buttons ignore the hidden home canvas on ${page} and resume after returning`, async () => {
  const f = editor({ navigation: true }), checkbox = f.h.element('#showIdCk');
  checkbox.checked = false; await checkbox.onchange();
  assert.equal(f.state.showIds, false); assert.equal(f.history.status().canUndo, true);
  let prevented = 0;
  const shortcut = async keys => {
    f.event('keydown', { target: f.env.document.activeElement, preventDefault() { prevented++; }, ...keys });
    await flush();
  };
  f.nav.get(page).onclick(); f.env.document.activeElement = f.nav.get(page);
  assert.equal(f.h.element('#graphPage').inert, true);
  for (const keys of [{ ctrlKey: true, key: 'z' }, { metaKey: true, key: 'z' }]) await shortcut(keys);
  assert.equal(f.state.showIds, false, 'a parent-page rail shortcut must not undo the hidden home display');
  assert.equal(prevented, 0, 'other pages retain their native shortcut behavior');
  assert.equal(await f.h.element('#btnUndo').onclick(), false, 'a direct hidden undo button callback cannot bypass the page boundary');
  assert.equal(f.history.status().canUndo, true);

  f.nav.get('home').onclick(); f.env.document.activeElement = f.h.element('#btnFit');
  await shortcut({ ctrlKey: true, key: 'z' });
  assert.equal(f.state.showIds, true, 'returning home permits undo with Ribbon focus');
  assert.equal(f.history.status().canRedo, true);
  f.nav.get(page).onclick(); f.env.document.activeElement = f.nav.get(page);
  for (const keys of [{ ctrlKey: true, key: 'y' }, { metaKey: true, shiftKey: true, key: 'z' }]) await shortcut(keys);
  assert.equal(f.state.showIds, true, 'a parent-page rail shortcut must not redo the hidden home display');
  assert.equal(prevented, 1);
  assert.equal(await f.h.element('#btnRedo').onclick(), false, 'a direct hidden redo button callback cannot bypass the page boundary');
  assert.equal(f.history.status().canRedo, true);

  f.nav.get('home').onclick(); f.env.document.activeElement = f.h.element('#btnSearch');
  await shortcut({ metaKey: true, shiftKey: true, key: 'z' });
  assert.equal(f.state.showIds, false, 'returning home permits redo with query-sidebar focus');
  assert.equal(f.history.status().canUndo, true); assert.equal(prevented, 2);
});

test('selected-edge type undo and redo retain other overrides, the default and source facts', async () => {
  const f=editor({relationships:[{source:'SYN-A',target:'SYN-B'},{source:'SYN-B',target:'SYN-A'}]});
  const draw=f.env.renderGraph;f.env.renderGraph=()=>{draw();f.h.run('syncEdgeTypeControl()');};
  f.state.edgeTypes={'SYN-A=>SYN-B':'line','SYN-B=>SYN-A':'polyline'};
  f.env.renderGraph();
  const defaultType=f.state.edgeType,sourceBefore=JSON.stringify(f.state.lastGraph),camera=[...f.matrix];
  f.h.run('selectItem(state.graph.getEdges()[0])');
  assert.equal(f.h.element('#edgeTypeSel').value,'line');
  f.h.element('#edgeTypeSel').value='quadratic';await f.h.element('#edgeTypeSel').onchange({target:f.h.element('#edgeTypeSel')});
  assert.equal(f.state.edgeTypes['SYN-A=>SYN-B'],'quadratic');assert.equal(f.state.edgeTypes['SYN-B=>SYN-A'],'polyline');
  assert.equal(f.state.edgeType,defaultType);assert.equal(f.history.status().count,1);
  assert.equal(f.h.element('#edgeTypeSel').value,'quadratic');
  assert.equal(f.h.element('#edgeTypeSel').disabled,false);
  await f.h.element('#btnUndo').onclick();
  assert.equal(f.state.edgeTypes['SYN-A=>SYN-B'],'line');assert.equal(f.state.edgeTypes['SYN-B=>SYN-A'],'polyline');
  assert.equal(f.state.edgeType,defaultType);assert.equal(f.h.element('#edgeTypeSel').disabled,false);
  assert.equal(f.h.element('#edgeTypeSel').value,defaultType,'with the selection gone the control names the canvas line again');
  f.h.run('selectItem(state.graph.getEdges()[0])');
  assert.equal(f.h.element('#edgeTypeSel').value,'line');
  await f.h.element('#btnRedo').onclick();
  assert.equal(f.state.edgeTypes['SYN-A=>SYN-B'],'quadratic');assert.equal(f.state.edgeTypes['SYN-B=>SYN-A'],'polyline');
  assert.equal(f.state.edgeType,defaultType);assert.equal(f.h.element('#edgeTypeSel').disabled,false);
  assert.equal(f.h.element('#edgeTypeSel').value,defaultType,'with the selection gone the control names the canvas line again');
  f.h.run('selectItem(state.graph.getEdges()[0])');assert.equal(f.h.element('#edgeTypeSel').value,'quadratic');
  assert.equal(f.h.element('#edgeTypeSel').disabled,false);
  f.h.element('#edgeTypeSel').value='line';await f.h.element('#edgeTypeSel').onchange({target:f.h.element('#edgeTypeSel')});
  assert.equal(f.state.edgeTypes['SYN-A=>SYN-B'],'line');assert.equal(f.state.edgeTypes['SYN-B=>SYN-A'],'polyline');
  assert.equal(f.state.edgeType,defaultType);assert.equal(f.history.status().count,2);
  assert.equal(f.h.element('#edgeTypeSel').disabled,false);assert.equal(f.h.element('#edgeTypeSel').value,'line');
  f.h.run('selectItem(state.graph.getEdges()[1])');assert.equal(f.h.element('#edgeTypeSel').value,'polyline');
  assert.deepEqual(f.matrix,camera);assert.equal(JSON.stringify(f.state.lastGraph),sourceBefore);
  assert.doesNotMatch(JSON.stringify(f.snapshot()),/"(?:amount|photo|total|amount_totals)"|999999/);
});

test('clear canvas removes restored edge types and undo restores their geometry', async () => {
  const f=editor();f.state.edgeTypes={'SYN-A=>SYN-B':'polyline'};f.state.edgeBendPos={'SYN-A=>SYN-B':[{x:7,y:8}]};
  const automaticRoute={source:{x:3,y:4},target:{x:5,y:6},controlPoints:[{x:17,y:18}],curvePolicy:'obstacle-aware'};
  f.state.graphView.autoRoutes={'SYN-B=>SYN-A':automaticRoute};
  await f.h.element('#btnClearGraph').onclick();assert.deepEqual(Object.keys(f.state.edgeTypes),[]);
  assert.deepEqual(Object.keys(f.state.graphView.autoRoutes),[]);
  await f.h.element('#btnUndo').onclick();assert.equal(f.state.edgeTypes['SYN-A=>SYN-B'],'polyline');
  assert.deepEqual(JSON.parse(JSON.stringify(f.state.edgeBendPos['SYN-A=>SYN-B'])),[{x:7,y:8}]);
  assert.deepEqual(JSON.parse(JSON.stringify(f.state.graphView.autoRoutes)),{'SYN-B=>SYN-A':automaticRoute});
  await f.h.element('#btnRedo').onclick();assert.deepEqual(Object.keys(f.state.edgeTypes),[]);
  assert.deepEqual(Object.keys(f.state.graphView.autoRoutes),[]);
});

function annotations() {
  const f = editor(), shapes = [], container = f.h.element('#graphContainer');
  let rebuilt = 0;
  f.env.renderNodeAnnotations = () => {};
  f.env.rebuildGraphViewport = () => { rebuilt += 1; };
  f.env.scheduleGraphLabels = () => {};
  f.state.graph.findById = id => f.models.find(model => model.id === id) ? {
    getModel: () => ({ ...f.models.find(model => model.id === id), size: 32, fundsLabel: '合成账户' }),
    getContainer: () => ({ get: () => shapes }),
  } : null;
  f.state.graph.getPointByCanvas = (x, y) => ({ x, y });
  f.state.graph.getZoom = () => 1;
  f.state.graph.getCanvasByPoint = (x, y) => ({ x, y });
  f.state.graphSelection = { ids: new Set(['SYN-A']), status: () => ({ dragging: false }), refresh() {}, clear() {}, destroy() {}, rebind() {} };
  const dialog = f.h.element('#annotationDialog');
  dialog.showModal = () => { dialog.open = true; };
  dialog.querySelectorAll = () => [{ value: 'below', checked: true }];
  container.setPointerCapture = () => {};
  container.releasePointerCapture = () => {};
  container.removeEventListener = () => {};
  f.env.installAnnotationDrag(container);
  return { ...f, dialog, get rebuilt() { return rebuilt; },
    save(text) { f.env.openAnnotationEditor(); f.h.element('#annotationText').value = text; return f.env.saveAnnotationEditor(); },
    pointer(type, x = 3, y = 64, pointerId = 7) { f.gesture(type, { type, button: 0, pointerId, clientX: x, clientY: y,
      preventDefault() {}, stopPropagation() {}, stopImmediatePropagation() {} }); } };
}

test('annotations: add edit delete and undo share the existing display history without losing earlier annotations', async () => {
  const f = annotations();
  await f.save('第一行\n第二行');
  assert.equal(f.history.status().count, 1);
  assert.ok(f.rebuilt > 0, 'saving must refresh the annotation bounds');
  assert.equal(f.state.presentation.annotations[0].text, '第一行\n第二行');
  await f.env.window.FundsCanvasEditor.command('合成移动节点', () => { f.state.positions['SYN-A'].x = 30; f.models[0].x = 30; });
  await f.save('修改后的标注');
  await f.history.undo();
  assert.equal(f.state.presentation.annotations[0].text, '第一行\n第二行');
  await f.history.undo();
  assert.equal(f.state.presentation.annotations[0].text, '第一行\n第二行');
  f.state.graphSelection = { ids: new Set(['SYN-A']), status: () => ({}), clear() {}, destroy() {} };
  f.env.openAnnotationEditor(); await f.env.deleteAnnotation();
  assert.equal(f.state.presentation.annotations.length, 0);
  await f.history.undo(); assert.equal(f.state.presentation.annotations[0].text, '第一行\n第二行');
});

test('annotations: a dialog from an old same-case canvas binding cannot write into the new presentation', async () => {
  const f = annotations(); f.env.openAnnotationEditor();
  f.h.element('#annotationText').value = '旧画布的内容';
  f.state.canvasGeneration += 1;
  const result = await f.env.saveAnnotationEditor();
  assert.equal(result, false); assert.equal(f.state.presentation.annotations.length, 0);
  assert.equal(f.history.status().count, 0);
});

test('annotations: pointer drag records one undo step, ignores other pointers and rolls back cancellation', async () => {
  const f = annotations(); await f.save('合成多行\n第二行');
  const y = f.env.annotationAnchorY(f.state.graph.findById('SYN-A'), f.state.presentation.annotations[0]) + 4;
  f.pointer('pointerdown', 3, y); f.pointer('pointermove', 23, y + 30, 999);
  assert.equal(f.state.presentation.annotations[0].dx, 0, 'a second pointer cannot move the note');
  f.pointer('pointermove', 23, y + 30); f.pointer('pointerup', 23, y + 30);
  assert.equal(f.history.status().count, 2); assert.equal(f.state.presentation.annotations[0].dx, 20);
  await f.history.undo(); assert.equal(f.state.presentation.annotations[0].dx, 0);
  f.pointer('pointerdown', 3, y); f.pointer('pointermove', 43, y + 40); f.pointer('pointercancel', 43, y + 40);
  assert.equal(f.state.presentation.annotations[0].dx, 0); assert.equal(f.history.status().count, 2);
  f.pointer('pointerdown', 3, y); f.pointer('pointermove', 43, y + 40); f.pointer('lostpointercapture');
  assert.equal(f.state.presentation.annotations[0].dx, 0);
});

test('annotation capture owns the camera and Escape releases it without recording a move', async () => {
  const f=annotations(); await f.save('合成标注');
  const note=f.state.presentation.annotations[0];
  const y=f.env.annotationAnchorY(f.state.graph.findById('SYN-A'),note)+4;
  f.pointer('pointerdown',3,y); f.pointer('pointermove',33,y+15);
  assert.equal(note.dx,30);
  assert.equal(f.h.run('graphCameraInteractionAllowed()'),false);
  f.gesture('keydown',{key:'Escape',stopPropagation(){}});
  f.pointer('pointerup',33,y+15);
  assert.equal(note.dx,0);
  assert.equal(f.h.run('graphCameraInteractionAllowed()'),true);
  assert.equal(f.history.status().count,1);
});

test('annotations: view revision revocation rolls back a drag without recording unrelated new state', async () => {
  const f=annotations();await f.save('绑定合成标注');
  const note=f.state.presentation.annotations[0],y=f.env.annotationAnchorY(f.state.graph.findById('SYN-A'),note)+4;
  f.pointer('pointerdown',3,y);f.pointer('pointermove',40,y+20);
  f.state.graphView.revision+=1;f.state.presentation.nodeStyles={'SYN-A':{size:48}};
  f.pointer('pointerup',40,y+20);
  assert.equal(note.dx,0);assert.equal(f.history.status().count,1,'a revoked gesture cannot record unrelated later presentation');
});

function resolutionEditor({ split = false } = {}) {
  const f = editor();
  const scene = (revision, ids) => ({ resolution_revision: revision.repeat(64), tracked_ids: [...ids],
    nodes: [...new Set(ids.flatMap(id => [revision === 'a' ? 'SYN-CARD' : split && id === 1 ? 'SYN-CARD' : 'SYN-ACCOUNT', 'SYN-B']))].map(account => ({ account })),
    edges: ids.map(id => ({ source: revision === 'a' ? 'SYN-CARD' : split && id === 1 ? 'SYN-CARD' : 'SYN-ACCOUNT', target: 'SYN-B', ids: [id], cnt: 1, amount: '10.25' })),
    main_accounts: [], focus_nodes: [] });
  let revision = 'a';
  f.tracked.set('1:0', split ? [1, 2] : [1]);
  f.state.lastGraph = scene(revision, f.tracked.get('1:0')); f.state.tracked = new Set(f.tracked.get('1:0'));
  f.env.renderGraph();
  f.intercept(path => path.startsWith('/api/graph?') ? response(scene(revision, f.tracked.get('1:0'))) : null);
  return { ...f, setRevision(value) { revision = value; }, scene };
}

for (const split of [false, true]) test(`resolution publication invalidates old display history without recording automatic overview: split=${split}`, async () => {
  const f = resolutionEditor({ split });
  await f.history.run('old neighborhood', () => {
    f.state.graphView.visibleIds = new Set(['SYN-CARD', 'SYN-B']); f.state.graphView.root = 'SYN-CARD';
    f.state.presentation.onlyAccounts = ['SYN-CARD', 'SYN-B'];
  });
  f.setRevision('b'); await f.h.run('loadGraph()'); await flush();
  assert.equal(f.history.status().count, 0);
  assert.equal(await f.history.undo(), false);
  assert.equal(f.state.graphView.root, split ? null : 'SYN-ACCOUNT');
  assert.deepEqual(f.state.presentation.onlyAccounts && [...f.state.presentation.onlyAccounts], split ? null : ['SYN-ACCOUNT', 'SYN-B']);
  assert.equal(f.state.lastGraph.resolution_revision, 'b'.repeat(64));
});

test('automatic resolution overview bypasses edit lock while preserving in-flight command serialization', async () => {
  const f = resolutionEditor({ split: true }), gate = deferred();
  f.state.graphView.visibleIds = new Set(['SYN-CARD', 'SYN-B']); f.state.graphView.root = 'SYN-CARD';
  const pending = f.env.window.FundsCanvasEditor.command('in-flight display', () => gate.promise);
  await flush(); assert.equal(f.history.status().busy, true);
  f.setRevision('b'); await f.h.run('loadGraph()');
  assert.equal(f.state.graphView.visibleIds, null); assert.equal(f.state.graphView.root, null);
  assert.equal(f.history.status().busy, true, 'authority invalidation must not unlock a running edit');
  gate.resolve(); await pending;
  assert.equal(f.history.status().busy, false); assert.equal(f.history.status().count, 0);
});

test('undo that first reads a changed resolution publishes current authority without its old identity scope', async () => {
  const f = resolutionEditor();
  f.state.graphView.visibleIds = new Set(['SYN-CARD', 'SYN-B']); f.state.graphView.root = 'SYN-CARD';
  f.state.presentation.onlyAccounts = ['SYN-CARD', 'SYN-B'];
  await f.history.run('old labels', () => { f.state.edgeLabels.add('time'); });
  assert.equal(f.history.status().count, 1);
  f.setRevision('b'); await f.history.undo();
  assert.equal(f.state.lastGraph.resolution_revision, 'b'.repeat(64));
  assert.equal(f.state.graphView.visibleIds, null); assert.equal(f.state.graphView.root, null);
  assert.equal(f.state.presentation.onlyAccounts, null); assert.equal(f.history.status().count, 0);
  assert.deepEqual(f.tracked.get('1:0'), [1]);
});

test('failed tracking render after a changed resolution cannot resurrect the previous financial authority', async () => {
  const f = resolutionEditor(), render = f.env.renderGraph; let fail = true;
  f.state.graphView.visibleIds = new Set(['SYN-CARD', 'SYN-B']); f.state.graphView.root = 'SYN-CARD';
  f.env.renderGraph = () => {
    if (fail && f.state.lastGraph.resolution_revision === 'b'.repeat(64)) { fail = false; throw new Error('synthetic new resolution render failure'); }
    return render();
  };
  f.setRevision('b'); await f.h.run('trackFlows([2])');
  assert.deepEqual(f.tracked.get('1:0'), [1], 'only the attempted tracked-set change is compensated');
  assert.equal(f.state.lastGraph.resolution_revision, 'b'.repeat(64));
  assert.deepEqual([...f.state.tracked], [1]);
  assert.equal(f.state.graphView.visibleIds, null); assert.equal(f.state.presentation.onlyAccounts, null);
  assert.equal(f.history.status().count, 0);
});


test('shared trace reveals exactly returned neighbors already tracked outside the current view and is undoable', async () => {
  const f=editor(),data={tracked_ids:[1,2,3],nodes:['SYN-A','SYN-B','SYN-C','SYN-D','SYN-E'].map(account=>({account})),
    edges:[{source:'SYN-A',target:'SYN-B',ids:[1]},{source:'SYN-B',target:'SYN-C',ids:[2]},{source:'SYN-D',target:'SYN-E',ids:[3]}]};
  f.state.lastGraph=data;f.state.tracked=new Set(data.tracked_ids);f.tracked.set('1:0',data.tracked_ids);
  f.state.graphView.fullIndex=f.env.FundsGraphView.createIndex(data);
  f.state.graphView.visibleIds=new Set(['SYN-A','SYN-B']);f.state.graphView.root='SYN-A';
  f.env.renderGraph();const positions=JSON.stringify(f.state.positions),camera=JSON.stringify(f.matrix),boxes=f.boxes.map(box=>box.checked);
  f.intercept((path,options)=>{
    if(path==='/api/track/bulk'){
      const body=JSON.parse(options.body);assert.deepEqual(body.flow_ids,['1']);assert.equal(body.direction,'target');assert.equal(body.x,5);
      assert.deepEqual(body.expected_ids,[1,2,3]);
      return response({tracked_ids:[1,2,3],anchors:1,detail:[{picked:1,picked_ids:['2'],is_main:true}]});
    }
    if(path.startsWith('/api/graph?'))return response(data);
    return null;
  });
  const shown=[];f.env.window.revealGraphAdditions=async before=>{shown.push([...before].sort());throw Error('view unavailable')};
  assert.equal(await f.env.window.FundsCanvasEditor.traceAnchors(['1'],{direction:'target',x:5}),true,'the view never decides whether a trace succeeded');
  assert.deepEqual(shown,[['SYN-A','SYN-B']],'the accounts drawn before the trace tell what it added');
  assert.deepEqual([...f.state.graphView.visibleIds].sort(),['SYN-A','SYN-B','SYN-C']);
  assert.equal(JSON.stringify(f.state.positions),positions);assert.equal(JSON.stringify(f.matrix),camera);
  assert.deepEqual(f.boxes.map(box=>box.checked),boxes);assert.equal(f.history.status().count,1);
  assert.equal(await f.h.element('#btnUndo').onclick(),true);
  assert.deepEqual([...f.state.graphView.visibleIds].sort(),['SYN-A','SYN-B']);
  assert.deepEqual([...f.state.tracked],[1,2,3]);
});

test('shared trace rejects an expired binding and suppresses rapid duplicate submits', async () => {
  const f=editor(),api=f.env.window.FundsCanvasEditor;
  const stale={context:f.h.run('caseContext()'),graph:f.state.graph,view:f.state.graphView,revision:f.state.graphView.revision};
  f.state.graphView.revision++;
  assert.equal(await api.traceAnchors(['2'],{direction:'target',binding:stale}),false);
  f.state.graphView.exportDepth=1;
  assert.equal(await api.traceAnchors(['2'],{direction:'target'}),false);
  f.state.graphView.exportDepth=0;
  assert.equal(f.h.requests.length,0);
  const gate=deferred(),started=deferred();let writes=0;
  f.intercept((path,options)=>{
    if(path!=='/api/track/bulk')return null;
    writes++;started.resolve();return gate.promise.then(()=>{
      f.tracked.set('1:0',[1,2]);return response({tracked_ids:[1,2],anchors:1,detail:[{picked_ids:[],picked:0,is_main:true}]});
    });
  });
  const first=api.traceAnchors(['2'],{direction:'source'});await started.promise;
  assert.equal(await api.traceAnchors(['2'],{direction:'source'}),false);
  gate.resolve();assert.equal(await first,true);assert.equal(writes,1);assert.equal(f.history.status().count,1);
});

test('an unavailable preference store cannot erase a validated membership restore', async () => {
  const f=editor();
  assert.equal((await f.membership.set(['2','3'], true)).ok, true);
  f.env.saveEdgeLabels = () => { throw Error('preference storage failed'); };
  assert.equal(await f.history.undo(), true);
  assert.deepEqual(f.tracked.get('1:0'), [1]);
  assert.equal(f.state.graphLoading, false);
  assert.ok(f.models.length > 0);
  assert.ok(f.messages.some(item => item.type === 'warn' && /显示偏好/.test(item.message)));
  assert.equal(await f.history.redo(), true);
  assert.deepEqual(f.tracked.get('1:0'), [1,2,3]);
});

test('large membership history keeps only changed positions and member IDs with authoritative undo and redo',async()=>{
  const f=editor(), ids=Array.from({length:8000},(_,i)=>i+1), initial='a'.repeat(64), added='b'.repeat(64);
  f.tracked.set('1:0',ids);f.state.tracked=new Set(ids);
  const base=f.state.lastGraph;
  f.state.lastGraph={...base,tracked_ids:ids,membership_digest:initial};
  f.state.positions['SYN-A']={x:31.125,y:-4.75};f.models[0].x=31.125;f.models[0].y=-4.75;
  const writes=[];
  f.intercept((path,options)=>{
    if(path==='/api/track/state') writes.push(JSON.parse(options.body));
    if(path.startsWith('/api/graph?')){
      const tracked=f.tracked.get('1:0');
      return response({...base,tracked_ids:tracked,membership_digest:tracked.includes(9001)?added:initial});
    }
  });
  const result=await f.membership.set([9001],true);
  assert.equal(result.status,'confirmed');
  assert.ok(f.history.status().bytes<10000,'no duplicate 8000-ID arrays in the sparse entry');
  assert.equal(await f.history.undo(),true);
  assert.deepEqual(new Set(f.tracked.get('1:0')),new Set(ids));
  assert.equal(await f.history.redo(),true);
  assert.equal(f.tracked.get('1:0').length,8001);
  assert.equal(f.state.positions['SYN-A'].x,31.125);
  assert.deepEqual(writes.map(w=>[w.expected_ids.length,w.desired_ids.length]),[[8000,8001],[8001,8000],[8000,8001]]);
  f.state.lastGraph.membership_digest='f'.repeat(64);
  await assert.rejects(f.history.undo(),/追踪已变更/);
  assert.equal(writes.length,3);
  assert.equal(f.history.status().canUndo,true);
});

test('sparse history restores both removed and newly introduced coordinates and refuses intervening edits',async()=>{
  const f=editor(), ids=Array.from({length:8000},(_,i)=>i+1);
  const base=f.state.lastGraph;
  const data=tracked=>({...base,tracked_ids:tracked,membership_digest:(tracked.includes(9001)?'c':'b').repeat(64)});
  f.state.lastGraph=data(ids);f.state.tracked=new Set(ids);f.tracked.set('1:0',ids);
  f.state.positions['hidden-old']={x:-12,y:.001};
  f.intercept(path=>path.startsWith('/api/graph?')?response(data(f.tracked.get('1:0'))):null);
  assert(await f.history.run('synthetic coordinate edit',async()=>{
    const next=ids.slice(1).concat(9001);
    f.state.tracked=new Set(next);f.state.lastGraph=data(next);f.tracked.set('1:0',next);
    delete f.state.positions['hidden-old'];f.state.positions['hidden-new']={x:99,y:48};
  }));
  assert(f.history.status().bytes<10000);
  f.state.positions['hidden-new'].x++;
  assert.equal(await f.history.undo(),false);
  assert.equal(f.history.status().canUndo,true);
  f.state.positions['hidden-new'].x--;
  assert(await f.history.undo());
  assert.equal(f.state.positions['hidden-old'].y,.001);
  assert(!f.state.positions['hidden-new']);
  assert(await f.history.redo());
  assert(!f.state.positions['hidden-old']);
  assert.equal(f.state.positions['hidden-new'].x,99);
});

test('bulk route review starts after membership is read back and never resubmits the anchor', async () => {
  const f = editor(), tickets = [{ anchor_id: '2', ticket: 'b'.repeat(64) }];
  const calls = [];
  f.intercept((path, options) => {
    if (path === '/api/track/bulk') {
      calls.push('bulk');
      f.tracked.set('1:0', [1, 2]);
      return response({ ok: true, anchors: 1, tracked: 2, tracked_ids: [1, 2], trace_reviews: tickets });
    }
    if (path === '/api/track/review') {
      calls.push(JSON.parse(options.body));
      return response({ ok: true, checks: [{ domain: 'trace', position: 'step:0:2:target', state: 'pending' }] });
    }
    if (path === '/api/v1/cases/1/decisions/status') {
      calls.push('status');
      f.tracked.set('1:0', [1, 2, 3]);
      return response({ pending: [] });
    }
    return null;
  });
  assert.equal(await f.env.window.FundsCanvasEditor.traceAnchors(['2']), true);
  for (const deadline = Date.now() + 2000; !f.state.tracked.has(3) && Date.now() < deadline;)
    await new Promise(resolve => setTimeout(resolve, 5));
  assert.deepEqual(calls, ['bulk', { case_id: 1, canvas_id: 0, trace_reviews: tickets }, 'status']);
  assert.ok(f.state.tracked.has(3));
});

for (const offline of [false, true]) test('clear CAS rejection withdraws the old amounts until a complete reread, offline=' + offline, async () => {
  const f = editor(), read = deferred(), responseGate = deferred();
  const revision = 'a'.repeat(32);
  const graph = (ids, amounts) => ({ ...f.state.lastGraph, analysis_revision: revision, membership_digest: ids.join('-'),
    tracked_ids: ids, edges: ids.map((id, index) => ({ source: 'SYN-A', target: 'SYN-' + id, ids: [id], amount: amounts[index] })) });
  f.state.tracked = new Set([1, 2]); f.state.lastGraph = graph([1, 2], ['10.00', '15.00']);
  f.tracked.set('1:0', [2, 4]);
  let conflict = true, fail = offline, revoked = 0, table = [1, 2];
  f.env.window.FundsTableDrafts = { withdrawOpening() { table = []; }, openingCurrent: () => true };
  f.env.doSearch = async () => {
    table = [...f.state.tracked];
    return f.state.firstScreen?.follow(Promise.resolve(true)) ?? true;
  };
  f.h.run('exportWorkspace = { refresh() {}, revoke() { globalThis.retireFile(); } }');
  f.env.retireFile = () => revoked++;
  f.intercept((path, options) => {
    if (path === '/api/track/state' && conflict) {
      assert.deepEqual(JSON.parse(options.body).expected_ids, [1, 2]); conflict = false;
      return response({ detail: '画布追踪已变更，请刷新后重试' }, 409);
    }
    if (path.startsWith('/api/graph?') && f.tracked.get('1:0').length) {
      read.resolve();
      return responseGate.promise.then(() => fail ? response({ detail: 'offline' }, 503) : response(graph([2, 4], ['15.00', '31.00'])));
    }
  });
  const clear = f.h.element('#btnClearGraph').onclick();
  await Promise.race([read.promise, clear]);
  assert.deepEqual(table, []);
  assert.equal(f.state.tracked.size, 0, JSON.stringify(f.messages));
  assert.equal(f.h.element('#btnCanvasSave').disabled, true);
  assert.ok(revoked > 0);
  responseGate.resolve();
  assert.equal(await clear, false);
  if (offline) {
    assert.equal(f.state.screenRefreshRequired, true);
    assert.deepEqual(table, []);
    fail = false;
    assert.equal(await f.env.refreshChangedScreen({ retry: true }), true);
  }
  assert.deepEqual([...f.state.tracked], [2, 4]); assert.deepEqual(table, [2, 4]);
  assert.deepEqual(f.state.lastGraph.edges.map(edge => edge.amount), ['15.00', '31.00']);
  assert.equal(f.h.requests.filter(r => r.options?.method === 'PUT').length, 1);
  assert.equal(f.history.status().count, 0);
  assert.equal(f.h.element('#btnCanvasSave').disabled, false);
  await f.h.element('#btnClearGraph').onclick();
  assert.deepEqual(f.tracked.get('1:0'), []);
  assert.equal(f.h.requests.filter(r => r.options?.method === 'PUT').length, 2);
});

function editorScreen(f) {
  let rows = [...f.state.tracked];
  f.env.window.FundsTableDrafts = { withdrawOpening() { rows = []; }, openingCurrent: () => true };
  f.env.doSearch = async () => {
    rows = [...f.state.tracked];
    return f.state.firstScreen?.follow(Promise.resolve(true)) ?? true;
  };
  f.env.window.FundsAppNavigation = { invalidateCaseData() {} };
  return () => rows;
}

for (const remove of [true, false]) for (const early of [false, true])
test(`pending batch withdrawal retires a delayed row PUT, remove=${remove}, settlement first=${early}`, async () => {
  const f = editor(), gate = deferred(), sent = deferred(), rows = editorScreen(f);
  const before = remove ? [1, 2] : [2], after = remove ? [2] : [1, 2];
  f.state.lastGraph.tracked_ids = before; f.state.tracked = new Set(before);
  f.tracked.set('1:0', before);
  let channel;
  f.env.window.BroadcastChannel = class { constructor() { channel = this; } };
  f.h.run(source('unified-import.js'));
  const withdrawal = { id: 'untracked-other-batch', batchId: '31' };
  const receive = kind => channel.onmessage({ data: { kind, caseId: '1', withdrawal } });
  f.intercept((path, options) => {
    if (path === '/api/track/state' && f.tracked.get('1:0') === before) {
      const body = JSON.parse(options.body);
      assert.deepEqual(body.expected_ids, before); assert.deepEqual(body.desired_ids, after);
      f.tracked.set('1:0', after); sent.resolve();
      return gate.promise.then(() => response({ ok: true, tracked_ids: after }));
    }
  });
  const writing = f.h.run(remove ? 'untrackFlows([1])' : 'trackFlows([1])');
  await sent.promise;
  receive('withdrawal-pending');
  if (early) { receive('data'); await flush(); }
  assert.deepEqual(rows(), []);
  assert.equal(f.h.requests.some(r => r.path.startsWith('/api/graph?')), false);
  gate.resolve(); await writing;
  const puts = () => f.h.requests.filter(r => r.options.method === 'PUT').map(r => JSON.parse(r.options.body).desired_ids);
  assert.deepEqual(puts(), [after]);
  assert.deepEqual(f.tracked.get('1:0'), after);
  assert.equal(f.messages.some(m => /已移除|已上图/.test(m.message)), false);
  if (!early) { assert.equal(f.state.tracked.size, 0); receive('data'); }
  await flush();
  assert.deepEqual([...f.state.tracked].sort(), after); assert.deepEqual(rows().sort(), after);
  assert.deepEqual(puts(), [after]);
});

for (const reason of ['missing', 'moved', 'export conflict', 'unrelated', 'stale history']) test('held Excel and old screen after ' + reason, async () => {
  const f = editor(), gate = deferred(), revision = 'a'.repeat(32);
  const missing = reason === 'missing', unrelated = reason === 'unrelated', stale = reason === 'stale history';
  if (missing) { f.h.run('activateCanvas(7)'); f.state.graphLoading = false; }
  const graph = (ids, amounts) => ({ ...f.state.lastGraph, analysis_revision: revision, membership_digest: ids.join('-'),
    tracked_ids: ids, edges: ids.map((id, index) => ({ source: 'SYN-A', target: 'SYN-' + id, ids: [id], amount: amounts[index] })) });
  f.state.tracked = new Set([1, 2]); f.state.lastGraph = graph([1, 2], ['10.00', '15.00']);
  if (reason === 'moved' || stale) {
    f.state.graphView.nodeItems.set('SYN-A', { getModel: () => f.models[0] });
    f.event('funds:selection-drag-start', { detail: { ids: ['SYN-A'] } });
    f.models[0].x += 30;
    f.event('funds:selection-drag-end', { detail: { committed: true, dx: 30 } });
    assert.equal(f.history.status().count, 1);
  }
  f.intercept(path => {
    if (path.startsWith('/api/export/tracked.xlsx')) return reason === 'export conflict'
      ? { ...response({ detail: 'changed' }, 409), headers: { get: key => key === 'X-FundsTrace-Canvas-Error' ? 'membership' : null } }
      : { ...response({}), blob: () => gate.promise };
    if (path.startsWith('/api/graph?')) return response(graph([2, 4], ['15.00', '31.00']));
    if (path === '/api/track/state') return response({ detail: missing ? '画布不存在' : '流水不存在' }, 404);
  });
  if (stale) await f.h.run('loadGraph(false, caseContext())');
  const rows = editorScreen(f);
  f.h.element('#exportActions').showModal = function () { this.open = true; };
  f.h.run('exportWorkspace.open()');
  const file = f.h.element('#btnExportXlsx').onclick(); await flush();
  if (reason !== 'export conflict') {
    assert.equal(f.h.run('exportWorkspace.status().pending'), true);
    f.h.element('#btnExportCancel').onclick();
    assert.equal(await f.h.element(reason === 'moved' || stale ? '#btnUndo' : '#btnClearGraph').onclick(), false);
  }
  gate.resolve(new Blob(['synthetic'])); await file; await flush();
  assert.equal(f.h.downloads.length, unrelated || stale ? 1 : 0);
  assert.equal(f.h.element('#exportFeedback').textContent, unrelated || stale ? '已开始下载' : '');
  if (stale) { assert.equal(f.history.status().canUndo, true); assert.equal(f.history.status().canRedo, false); }
  const expected = missing ? [] : unrelated ? [1, 2] : [2, 4];
  assert.deepEqual([...f.state.tracked], expected); assert.deepEqual(rows(), expected);
  assert.equal(f.h.requests.filter(r => r.options.method === 'PUT').length, missing || unrelated ? 1 : 0);
  if (!missing && !unrelated) assert.deepEqual(f.state.lastGraph.edges.map(e => e.amount), ['15.00', '31.00']);
});

test('Excel needs the verified opening ledger and rechecks it at delivery', async () => {
  const f = editor(), body = deferred();
  let verified = false, pending = false, requests = 0;
  f.state.firstScreen = { context: f.h.run('caseContext()'), dirty: false };
  f.env.window.FundsTableDrafts = { openingCurrent: () => verified };
  f.env.window.FundsUnifiedImport = { pendingWithdrawal: () => pending };
  f.intercept(path => {
    if (!path.startsWith('/api/export/tracked.xlsx')) return;
    requests++;
    return { ...response({}), blob: () => body.promise };
  });
  const start = () => f.h.element('#btnExportXlsx').onclick();
  await start();
  verified = true; f.state.firstScreen.dirty = true;
  await start();
  f.state.firstScreen.dirty = false; pending = true;
  await start();
  assert.equal(requests, 0);
  pending = false;
  const writing = start(); await flush();
  assert.equal(requests, 1);
  verified = false; body.resolve(new Blob(['synthetic'])); await writing;
  assert.equal(f.h.downloads.length, 0);
  assert.equal(f.h.element('#exportFeedback').textContent, '');
});

async function hideExcel(f) {
  f.h.element('#exportActions').showModal = function () { this.open = true; };
  f.h.run('exportWorkspace.open()');
  const file = f.h.element('#btnExportXlsx').onclick();
  await flush();
  assert.equal(f.h.run('exportWorkspace.status().pending'), true);
  f.h.element('#btnExportCancel').onclick();
  assert.equal(f.h.element('#exportActions').open, false);
  return { file };
}

for (const action of ['remove','add','clear','bulk','undo','redo','same']) test('receipt before graph: ' + action, async () => {
  const f = editor(), body = deferred(), graph = deferred();
  if (['remove','undo','redo'].includes(action)) await f.h.run('trackFlows([2])');
  if (action === 'redo') await f.h.element('#btnUndo').onclick();
  const before = f.h.requests.length;
  let reading = false;
  const amounts = () => f.tracked.get('1:0').map(id => id === 1 ? '15.00' : '10.00');
  f.intercept(path => {
    if (path.startsWith('/api/export/tracked.xlsx')) {
      const blob = new Blob([JSON.stringify(amounts())]);
      return { ...response({}), blob: () => body.promise.then(() => blob) };
    }
    if (path.startsWith('/api/graph?')) {
      reading = true;
      return graph.promise.then(() => response({ ...f.state.lastGraph, tracked_ids: f.tracked.get('1:0') }));
    }
  });
  const { file } = await hideExcel(f);
  const edit = action === 'remove' ? f.h.run('untrackFlows([2])')
    : action === 'add' ? f.h.run('trackFlows([2])') : action === 'same' ? f.h.run('trackFlows([1])')
    : f.h.element({ clear:'#btnClearGraph', bulk:'#btnBulkTrack', undo:'#btnUndo', redo:'#btnRedo' }[action]).onclick();
  await flush(); assert.ok(reading, JSON.stringify(f.messages));
  body.resolve(new Blob(['old'])); await file;
  const delivered = [f.h.downloads.length, f.h.element('#exportFeedback').textContent];
  graph.resolve(); await edit;
  assert.deepEqual(delivered, action === 'same' ? [1, '已开始下载'] : [0, '']);
  assert.equal(f.h.requests.slice(before).filter(r => r.path.startsWith('/api/track/')).length, 1);
  const expected = action === 'clear' ? [] : ['add','bulk','redo'].includes(action) ? [1,2] : [1];
  assert.deepEqual([...f.state.tracked].sort(), expected);
  assert.deepEqual(f.tracked.get('1:0'), expected);
  if (expected.length) {
    await f.h.element('#btnExportXlsx').onclick();
    assert.equal(f.h.downloads.length, delivered[0] + 1);
    assert.deepEqual(JSON.parse(await f.h.objectUrls.at(-1).blob.text()),
      expected.length === 2 ? ['15.00','10.00'] : ['15.00']);
  }
});

test('history refresh freezes a tracked query through a failed read', async () => {
  const f = editor(), gate = deferred(), revision = 'a'.repeat(32);
  let rows = [], fail = false, waiting = false;
  f.env.renderFlows = values => { rows = Array.from(values, row => row.amount); };
  f.h.element('#flowTable').querySelector('.flow-amount-value').closest = () => null;
  f.h.run(source('table-workspace.js'));
  f.state.stats = { analysis_revision: revision };
  f.intercept(path => {
    const ids = f.tracked.get('1:0'), digest = ids.join('-');
    if (path.startsWith('/api/graph?')) return response({ ...f.state.lastGraph, analysis_revision: revision,
      membership_digest: digest, tracked_ids: ids });
    if (path.startsWith('/api/flows?')) {
      if (fail) { waiting = true; return gate.promise; }
      const rows = ids.map(id => ({ id, amount: id === 1 ? '15.00' : '10.00' }));
      return response({ case_id: 1, canvas_id: 0, rows, total: rows.length, size: 50, page: 1,
        analysis_revision: revision, membership_digest: digest });
    }
  });
  await f.h.run('loadGraph(false)');
  await f.h.run('trackFlows([2])');
  f.h.element('#fTracked').checked = true;
  assert.equal(await f.h.run('doSearch(1)'), true, f.h.element('#resultInfo').title);
  assert.deepEqual(rows, ['15.00','10.00']);
  f.h.element('#fKw').value = 'draft'; fail = true;
  const undo = f.h.element('#btnUndo').onclick(); await flush();
  assert.ok(waiting, JSON.stringify(f.messages));
  const held = rows;
  gate.resolve(response({ detail:'offline' }, 503));
  assert.equal(await undo, true);
  assert.deepEqual([...f.state.tracked], [1]);
  assert.deepEqual([held, rows], [[], []]);
  assert.match(f.h.element('#resultInfo').title, /请重试/);
  fail = false;
  await f.h.run('doSearch(1, { refresh:true })');
  assert.deepEqual(rows, ['15.00']);
  const url = new URL(f.h.requests.at(-1).path, 'http://synthetic.local');
  assert.equal(url.searchParams.get('tracked'), '1'); assert.ok(!url.searchParams.get('kw'));
  assert.equal(f.h.element('#fKw').value, 'draft');
  assert.equal(f.h.requests.filter(r => r.options.method === 'PUT').length, 2);
  assert.equal(await f.h.element('#btnRedo').onclick(), true);
  assert.deepEqual(rows, ['15.00','10.00']);
});

for (const rejection of ['time members','time revision','time missing','time offline','time foreign','time malformed',
  'edge members','edge revision','edge unrelated','edge missing','row revision','row missing','path revision','path missing','case missing','case retained'])
test('receipt contradiction: ' + rejection, async () => {
  const f = editor(), body = deferred(), rows = editorScreen(f);
  const { state, h, env } = f;
  state.canvasId = 7; state.canvasName = 'SYN';
  const revision = 'a'.repeat(32), digest = 'b'.repeat(64);
  Object.assign(state.lastGraph, { analysis_revision: revision, membership_digest: digest });
  const missing = rejection.endsWith('missing') && rejection !== 'row missing';
  const valid = /offline|unrelated|retained|foreign|malformed|row missing/.test(rejection);
  const next = { ...state.lastGraph, case_id: 1, canvas_id: 7,
    analysis_revision: rejection.endsWith('revision') ? 'd'.repeat(32) : revision,
    membership_digest: rejection.endsWith('revision') ? digest : 'c'.repeat(64),
    tracked_ids: rejection.endsWith('revision') ? [1] : [2] };
  const hits = [];
  f.intercept(path => {
    hits.push(path);
    if (path.startsWith('/api/export/tracked.xlsx')) return { ...response({}), blob: () => body.promise };
    if (path.startsWith('/api/graph?')) return response(next);
    if (path === '/api/canvas/investigation/time' || path === '/api/canvas/investigation/paths') {
      if (rejection.endsWith('foreign')) return response({ ...next, canvas_id: 19 });
      if (rejection.endsWith('malformed')) return response({ ...next, membership_digest: 'bad' });
      return missing ? response({ detail:'画布不存在' },404)
        : valid ? response({ detail:'offline' },503) : response(rejection.startsWith('path')
          ? { case_id:'1', canvas_id:'7', analysis_revision:next.analysis_revision, paths:[] } : next);
    }
    if (path.startsWith('/api/context/1?')) return valid ? response({detail:'流水不存在'},404)
      : response({ anchor:{id:'1'}, analysis_revision:next.analysis_revision, review:{token:'synthetic'}, rows:[] });
    if (path === '/api/context/edge') return missing ? response({detail:'画布不存在'},404)
      : response({ detail: valid ? '所选关系已变更，请刷新图谱后重新打开核对'
      : rejection.endsWith('revision') ? '图谱依据已更新，请刷新后核对' : '图谱上的关系成员已更新，请刷新后核对' },409);
    if (path === '/api/canvases/save') return Promise.reject(new Error('lost'));
    if (path.startsWith('/api/canvases?')) return response(missing ? [] : [{ id: 7, name: 'SYN' }]);
  });
  const { file } = await hideExcel(f);
  if (rejection.startsWith('time') || rejection.startsWith('path')) {
    env.AbortController = AbortController; env.document.readyState = 'loading';
    h.element('#investigationDialog').showModal = function () { this.open = true; };
    h.run(source('canvas-investigation.js'));
    if (rejection.startsWith('time')) {
      await env.window.FundsInvestigation.execute('timeWindow');
      assert.ok(hits.includes('/api/canvas/investigation/time'));
    } else {
      let search;
      h.element('#pathSearch').addEventListener = (_, fn) => { search = fn; };
      h.element('#pathResults').replaceChildren = () => {};
      await env.window.FundsInvestigation.execute('findGraphPaths');
      h.element('#pathSource').value = 'SYN-A'; h.element('#pathTarget').value = 'SYN-B';
      await search();
      assert.ok(hits.includes('/api/canvas/investigation/paths'));
    }
  } else if (rejection.startsWith('row')) {
    await h.run('openContext(1)').catch(error => assert.equal(error.status,404));
    assert.ok(hits.some(path => path.startsWith('/api/context/1?')));
  } else if (rejection.startsWith('edge')) {
    await h.run("openContext(null,{view:state.graphView, revision:state.graphView.revision, source:'SYN-A',target:'SYN-B', forward_ids:['1'],reverse_ids:[],analysis_revision:state.lastGraph.analysis_revision,membership_digest:state.lastGraph.membership_digest})")
      .catch(error => assert.equal(error.status,missing ? 404 : 409));
    assert.ok(hits.includes('/api/context/edge'));
  } else {
    env.window.__collectSnapshot = async () => ({ nodes:[], edges:[] });
    h.run('caseWorkspace.open()'); h.element('#btnExportCase').onclick();
    h.element('#caseSaveCanvas').checked = true;
    await h.element('#caseSubmit').onclick();
    assert.equal(h.run('caseWorkspace.status().phase'), 'unknown');
    await h.element('#caseSubmit').onclick();
    assert.equal(hits.filter(p => p === '/api/canvases/save').length, 1);
    assert.ok(hits.includes('/api/canvases?case_id=1'));
    assert.equal(hits.some(p => p.endsWith('/export')), false);
  }
  body.resolve(new Blob(['old'])); await file; await flush();
  assert.deepEqual([h.downloads.length, h.element('#exportFeedback').textContent], valid ? [1,'已开始下载'] : [0,'']);
  const ids = valid ? [1] : missing ? [] : next.tracked_ids;
  if (!valid && !missing) assert.equal(state.lastGraph.analysis_revision, next.analysis_revision);
  assert.deepEqual([...state.tracked], ids); assert.deepEqual(rows(), ids);
});

function mountSidebar({ h, env, state }, revision) {
  let change, mount, scroll, inspect;
  const viewport = h.element('#flowTableScroll');
  viewport.addEventListener = (type, fn) => { if (type === 'scroll') scroll = fn; };
  const table = h.element('#flowTbody');
  table.addEventListener = (name, fn) => { if (name === 'change') change = fn; if (name === 'dblclick') inspect = fn; };
  h.element('#flowTable').querySelector('.flow-amount-value').closest = () => null;
  h.element('#btnFlowOverview').closest = () => null;
  h.element('#btnFlowDisplay').getAttribute = () => 'false';
  env.refreshStats = async () => { state.stats = { analysis_revision: revision }; };
  const create = env.document.createElement;
  env.document.createElement = tag => Object.assign(create(tag), { append() {} });
  env.document.createComment = () => ({ replaceWith() {} });
  for (const key of ['.flow-table-tools', '#flowTableScroll', '#flowHorizontalScroll']) h.element('#tab-search ' + key).before = () => {};
  const listen = env.window.addEventListener;
  env.window.addEventListener = (type, fn) => type === 'DOMContentLoaded' ? mount = fn : listen(type, fn);
  h.run(source('table-workspace.js'));
  mount();
  state.stats = { analysis_revision: revision };
  return { viewport, scroll, change, inspect };
}

for (const timing of ['reversal', 'undo', 'old page', 'committed', 'undo committed', 'layout page']) test('sidebar search during membership readback: ' + timing, async () => {
  const undo = timing.startsWith('undo'), early = timing === 'old page';
  const committed = timing.endsWith('committed'), layout = timing === 'layout page';
  const f = editor(), { h, env, state } = f, revision = 'a'.repeat(32);
  const fileBody = deferred();
  const sent = deferred(), receipt = deferred(), reading = deferred(), graph = deferred();
  const painted = deferred(), render = env.renderGraph;
  let hold = false;
  env.renderGraph = () => {
    render();
    if (layout && hold && state.tracked.size === 1) h.run("layoutJob = { phase:'computing' }");
    if (state.tracked.size === (layout ? 1 : 2)) painted.resolve();
  };
  const writes = [], searches = [];
  const amounts = ['15.00', '10.00'];
  if (layout) { amounts.push(...Array(49).fill('1.00')); f.tracked.set('1:0', []); }
  const { viewport, scroll, change } = mountSidebar(f, revision);
  f.intercept((path, options) => {
    if (path.startsWith('/api/export/tracked.xlsx')) return { ...response({}), blob: () => fileBody.promise };
    const ids = f.tracked.get('1:0');
    const digest = committed || layout ? (ids.join('') || '0').padStart(64, '0') : ids.join('-');
    const scope = { case_id: 1, canvas_id: 0, analysis_revision: revision, membership_digest: digest };
    if (path === '/api/track/state') {
      const body = JSON.parse(options.body);
      writes.push([body.expected_ids, body.desired_ids]);
      if (hold && writes.length === (undo ? 2 : 1)) {
        assert.deepEqual(body.expected_ids, ids);
        if (committed) f.tracked.set('1:0', body.desired_ids);
        sent.resolve();
        return receipt.promise.then(() => {
          if (!committed) f.tracked.set('1:0', body.desired_ids);
          return response({ ok: true, tracked_ids: body.desired_ids });
        });
      }
    }
    if (path.startsWith('/api/graph?')) {
      const reply = response({ ...state.lastGraph, ...scope, tracked_ids: ids });
      if (hold) { reading.resolve(); return graph.promise.then(() => reply); }
      return reply;
    }
    if (path.startsWith('/api/flows?')) {
      const params = new URL(path, 'http://synthetic.local').searchParams;
      const number = Number(params.get('page'));
      searches.push(layout ? number : params.get('kw'));
      const rows = amounts.map((amount, index) => ({ id: index + 1, amount }));
      const page = response({ ...scope, rows: rows.slice((number - 1) * 50, number * 50), total: rows.length, size: 50, page: number });
      return early && hold ? painted.promise.then(() => page) : page;
    }
  });
  await h.run('loadGraph(false)');
  await h.element('#btnSearch').onclick();
  if (undo) await h.run('trackFlows([2])');
  const excel = committed && await hideExcel(f);
  hold = true;
  let command;
  if (undo) { command = h.element('#btnUndo').onclick(); await sent.promise; }
  else {
    h.element('#btnFlowOverview').onclick();
    const toggle = checked => change({ target: { dataset:{ id:'2' }, checked, matches: () => true }, stopImmediatePropagation() {} });
    toggle(true); await sent.promise; toggle(false);
  }
  if (!early && !committed) { receipt.resolve(); await reading.promise; }
  if (!undo && !layout) h.element('#btnCloseFlowOverview').onclick();
  searches.length = 0;
  let search;
  if (layout) {
    graph.resolve(); await painted.promise; await flush();
    assert.ok(h.run('layoutJob'));
    Object.assign(viewport, { clientHeight:200, scrollHeight:2000, scrollTop:1800 });
    scroll(); await flush();
    h.run('layoutJob = null'); f.event('funds:graph-metric');
  } else {
    h.element('#fKw').value = 'SYN';
    search = h.element('#btnSearch').onclick();
    h.element('#fKw').value = 'draft';
    if (early) { assert.equal(searches.length, 1); receipt.resolve(); await reading.promise; }
    if (!committed) assert.equal(f.membership.awaitingGraph, true);
    await flush();
    if (committed) {
      fileBody.resolve(new Blob(['old'])); await excel.file;
      assert.deepEqual([h.downloads.length, h.element('#exportFeedback').textContent], [0, '']);
      receipt.resolve();
    } else assert.equal(searches.length, early ? 1 : 0);
  }
  hold = false; graph.resolve();
  await Promise.all([command, search]); await flush();
  if (f.membership.snapshot().busy) {
    const settled = deferred();
    const unsubscribe = f.membership.subscribe(status => { if (!status.busy) settled.resolve(); });
    await settled.promise; unsubscribe();
  }
  if (layout) {
    assert.deepEqual({ writes, ids:f.tracked.get('1:0'), displayed:[...state.tracked], history:f.history.status().count, searches },
      { writes:[[[],[2]],[[2],[]]], ids:[], displayed:[], history:2, searches:[1,1] });
    viewport.scrollTop = 1799; scroll(); await flush();
    assert.deepEqual(searches, [1,1,2]);
    assert.equal(writes.length, 2);
    assert.equal(f.history.status().count, 2);
    h.element('#btnCloseFlowOverview').onclick();
    assert.equal(await h.element('#btnUndo').onclick(), true);
    assert.deepEqual([...state.tracked], [2]);
    assert.equal(await h.element('#btnRedo').onclick(), true);
    assert.deepEqual([...state.tracked], []);
    return;
  }
  assert.deepEqual({ writes, ids:f.tracked.get('1:0'), displayed:[...state.tracked], history:f.history.status().count },
    { writes:[[[1],[1,2]],[[1,2],[1]]], ids:[1], displayed:[1], history:undo ? 1 : 2 });
  assert.deepEqual(searches, Array((undo ? 1 : 2) + (early || committed ? 1 : 0)).fill('SYN'));
  assert.equal(h.element('#fKw').value, 'draft');
  const travel = async (button, ids) => {
    assert.equal(await h.element(button).onclick(), true);
    assert.deepEqual([...state.tracked], ids);
  };
  if (undo) await travel('#btnRedo', [1,2]);
  else { await travel('#btnUndo', [1,2]); await travel('#btnRedo', [1]); }
});

for (const timing of ['Q1 first', 'Q2 first', 'older continuation', 'card before receipt', 'card during read',
  'card after read', 'undo card during read', 'undo card concurrent',
  'undo card concurrent page last', 'undo card concurrent page first', 'undo card same page last',
  'undo card concurrent re-add page last', 'undo card concurrent re-add page first', 'undo old card page last'])
test('membership command ownership: ' + timing, async () => {
  const f = editor(), { h, state } = f, revision = 'a'.repeat(32);
  const { change, inspect, viewport, scroll } = mountSidebar(f, revision);
  const undo = !timing.startsWith('card'), card = timing.includes('card'), continuation = timing === 'older continuation';
  const body = deferred(), sent = deferred(), receipt = deferred(), reading = deferred(), graph = deferred();
  const concurrent = timing.includes('concurrent'), withPage = timing.includes(' page ');
  const readd = timing.includes('re-add'), oldCard = timing.includes('old card');
  const first = deferred(), second = deferred(), searches = [], writes = [], painted = [];
  const graphReads = [], peerWrites = [];
  const amounts = ['15.00', '10.00'];
  if (continuation) amounts.push(...Array(49).fill('1.00'));
  let holding = false, cards = 0;
  const connect = client => client.intercept((path, options) => {
    const ids = f.tracked.get('1:0');
    const delayed = holding && client === f;
    const scope = { case_id: 1, canvas_id: 0, analysis_revision: revision, membership_digest: ids.join('').padStart(64, '0') };
    if (path.startsWith('/api/export/tracked.xlsx')) {
      const blob = new Blob([JSON.stringify(ids.map(id => amounts[id - 1]))]);
      return { ...response({}), blob: () => body.promise.then(() => blob) };
    }
    if (path === '/api/track/state') {
      const { expected_ids, desired_ids } = JSON.parse(options.body);
      (client === f ? writes : peerWrites).push([expected_ids, desired_ids]);
      assert.equal(options.method, 'PUT');
      assert.deepEqual(expected_ids, ids);
      if (delayed) {
        if (!oldCard) f.tracked.set('1:0', desired_ids);
        sent.resolve();
        return receipt.promise.then(() => response({ ok:true, tracked_ids:desired_ids }));
      }
    }
    if (path.startsWith('/api/graph?')) {
      const reply = response({ ...client.state.lastGraph, ...scope, tracked_ids: ids });
      if (client === f) graphReads.push(ids);
      if (delayed) { reading.resolve(); return graph.promise.then(() => reply); }
      return reply;
    }
    if (path.startsWith('/api/flows?')) {
      const params = new URL(path, 'http://synthetic.local').searchParams;
      const page = Number(params.get('page')), key = params.get('kw');
      const rows = amounts.map((amount, index) => ({ id:index + 1, amount }));
      if (client === f) searches.push([key, page]);
      const reply = response({ ...scope, rows:rows.slice((page - 1) * 50, page * 50), total:rows.length, size:50, page });
      return delayed ? (key === 'Q2' || withPage ? second : first).promise.then(() => reply) : reply;
    }
    if (path.startsWith('/api/context/1?')) {
      cards++;
      const anchor = { id:'1', amount:'15.00', currency:'CNY', context_relation:'anchor' };
      const reply = response({ ...scope, anchor, rows:[anchor], review:{ token:'SYN-' + cards } });
      return delayed ? first.promise.then(() => reply) : reply;
    }
  });
  connect(f);
  await h.run('loadGraph(false)');
  await h.element('#btnSearch').onclick();
  if (undo) await h.run('trackFlows([2])');
  const { file } = await hideExcel(f);
  searches.length = 0;
  graphReads.length = 0;
  const render = f.env.renderGraph;
  f.env.renderGraph = (...args) => { painted.push([...state.tracked]); render(...args); };
  holding = true;
  let command;
  if (undo) { command = h.element('#btnUndo').onclick(); await sent.promise; }
  else {
    h.element('#btnFlowOverview').onclick();
    const toggle = checked => change({ target:{ dataset:{ id:'2' }, checked, matches:() => true }, stopImmediatePropagation() {} });
    toggle(true); await sent.promise; toggle(false);
    h.element('#btnCloseFlowOverview').onclick();
  }
  const openRow = () => inspect({ target:{ closest:key => key === 'tr[data-id]' ? { dataset:{ id:'1' } } : null },
    preventDefault() {}, stopImmediatePropagation() {} });
  if (card) {
    if (oldCard) {
      // The card snapshots the old set while the undo PUT is still in flight.
      openRow(); await flush();
      assert.equal(cards, 1);
      f.tracked.set('1:0', writes[1][1]);
    }
    if (withPage) {
      h.element('#btnSearch').onclick();
      assert.deepEqual(searches, [[null,1]]);
    }
    if (timing !== 'card before receipt') { receipt.resolve(); await reading.promise; }
    // The pending graph read may already have captured our PUT when a
    // different window changes the same canvas again.
    if (readd) {
      const peer = editor({ sharedTracked:f.tracked });
      mountSidebar(peer, revision);
      connect(peer);
      await peer.h.run('loadGraph(false)');
      await peer.h.element('#btnSearch').onclick();
      assert.deepEqual([...peer.state.tracked], [1]);
      peer.h.element('#btnFlowOverview').onclick();
      await peer.h.element('#overviewTrackAll').onchange({ target:{ checked:true } });
      assert.deepEqual([...peer.state.tracked], [1,2]);
      assert.equal(peer.history.status().count, 1);
    } else if (concurrent) f.tracked.set('1:0', [2]);
    if (!oldCard) openRow();
    await flush();
    assert.equal(cards, 1);
    if (timing.endsWith('page first')) { second.resolve(); await flush(); }
    if (timing !== 'card after read') first.resolve();
    if (timing.endsWith('page last')) { await flush(); second.resolve(); }
  } else {
    const submit = key => { h.element('#fKw').value = key; return h.element('#btnSearch').onclick(); };
    if (continuation) {
      Object.assign(viewport, { clientHeight:200, scrollHeight:2000, scrollTop:1800 });
      scroll(); await flush();
    } else submit('Q1');
    submit('Q2');
    assert.deepEqual(searches, [continuation ? [null,2] : ['Q1',1], ['Q2',1]]);
    (timing === 'Q2 first' ? second : first).resolve();
  }
  await flush();
  body.resolve(); await file;
  assert.deepEqual([h.downloads.length, h.element('#exportFeedback').textContent], [0,'']);
  const closedBeforeGraph = state.ctx?.closed;
  if (card && !oldCard && !concurrent && timing !== 'card after read') assert.equal(closedBeforeGraph, true);
  if (timing === 'Q1 first') { second.resolve(); await flush(); }
  holding = false; receipt.resolve(); graph.resolve();
  await command; await flush();
  if (f.membership.snapshot().busy) {
    const done = deferred();
    const unsubscribe = f.membership.subscribe(status => { if (!status.busy) done.resolve(); });
    await done.promise; unsubscribe();
  }
  first.resolve(); second.resolve(); await flush();
  if (concurrent) {
    const expected = readd ? [1,2] : [2];
    assert.deepEqual(writes, [[[1],[1,2]],[[1,2],[1]]]);
    if (readd) assert.deepEqual(peerWrites, [[[1],[1,2]]]);
    assert.deepEqual(f.tracked.get('1:0'), expected);
    assert.equal(f.history.status().count, 0);
    assert.deepEqual([...state.tracked], expected);
    assert.deepEqual(painted, [expected]);
    assert.deepEqual(graphReads, [[1],expected]);
    assert.equal(closedBeforeGraph, true);
    return;
  }
  if (oldCard || timing === 'undo card same page last') {
    assert.deepEqual(painted, [[1]]);
    assert.deepEqual(graphReads, [[1]]);
  }
  assert.deepEqual({ writes, stored:f.tracked.get('1:0'), shown:[...state.tracked], history:f.history.status().count },
    { writes:[[[1],[1,2]],[[1,2],[1]]], stored:[1], shown:[1], history:undo ? 1 : 2 });
  if (card) {
    assert.equal(state.ctx.closed, true);
    openRow(); await flush();
    assert.equal(state.ctx.phase, 'ready');
    assert.equal(state.ctx.data.review.token, 'SYN-2');
    h.run('closeContext()');
    assert.equal(writes.length, 2);
  } else {
    assert.deepEqual(searches.slice(2), [['Q2',1]]);
    assert.equal(h.element('#fKw').value, 'Q2');
    assert.equal(h.element('#queryState').textContent, '已应用');
  }
  await h.element('#btnExportXlsx').onclick();
  assert.equal(h.downloads.length, 1);
  assert.deepEqual(JSON.parse(await h.objectUrls.at(-1).blob.text()), ['15.00']);
  const travel = undo ? ['Redo'] : ['Undo','Undo','Redo','Redo'];
  for (const [index, button] of travel.entries()) {
    assert.equal(await h.element('#btn' + button).onclick(), true);
    assert.equal(writes.length, 3 + index);
    assert.deepEqual([...state.tracked], index % 2 ? [1] : [1,2]);
  }
});

// Hold the first row refresh until the card is open, then let the queued
// reversal or an external change invalidate its two-member ticket.
for (const timing of ['before receipt', 'during read', 'after read', 'external conflict', 'external offline'])
test('field refusal during local reversal: ' + timing, async () => {
  const f = editor(), { h, state } = f, revision = 'a'.repeat(32);
  const external = timing.startsWith('external');
  const { change, inspect } = mountSidebar(f, revision);
  const sent = deferred(), firstPut = deferred(), refreshing = deferred(), rows = deferred();
  const reversed = deferred(), receipt = deferred(), reading = deferred(), graph = deferred();
  const body = deferred(), refusal = deferred(), writes = [], checks = [];
  const scope = { source_id:'2'.repeat(32), sha256:'b'.repeat(64), parser_version:'funds-trace-table-v87',
    member_path:'table.csv', source_row:2, header_row:1 };
  f.intercept((path, options) => {
    const ids = f.tracked.get('1:0');
    const basis = { case_id:1, canvas_id:0, analysis_revision:revision, membership_digest:ids.join('').padStart(64,'0') };
    const anchor = { id:'1', amount:'15.00', currency:'CNY', context_relation:'anchor' };
    if (path.startsWith('/api/export/tracked.xlsx')) return { ...response({}), blob:() => body.promise };
    if (path === '/api/track/state') {
      const { expected_ids, desired_ids } = JSON.parse(options.body);
      writes.push([expected_ids, desired_ids]);
      assert.deepEqual(expected_ids, ids);
      if (external && writes.length === 2) {
        f.tracked.set('1:0', [2]);
        reversed.resolve();
        return receipt.promise.then(() => timing === 'external conflict'
          ? response({ detail:'画布追踪已变更，请刷新后重试' },409) : response({ detail:'服务暂不可用' },503));
      }
      f.tracked.set('1:0', desired_ids);
      (writes.length === 1 ? sent : reversed).resolve();
      return (writes.length === 1 ? firstPut : receipt).promise.then(() => response({ tracked_ids:desired_ids, ok:true }));
    }
    if (path.startsWith('/api/graph?')) {
      const result = response({ ...state.lastGraph, ...basis, tracked_ids:ids });
      if (writes.length === 2) { reading.resolve(); return graph.promise.then(() => result); }
      return result;
    }
    if (path.startsWith('/api/flows?')) {
      const result = response({ ...basis, page:1, size:50, total:2, rows:[{ id:1, amount:'15.00' }, { id:2, amount:'10.00' }] });
      if (writes.length === 1) { refreshing.resolve(); return rows.promise.then(() => result); }
      return result;
    }
    if (path.startsWith('/api/context/1?')) return response({ ...basis, anchor, rows:[anchor], review:{ token:'SYN-field' } });
    if (path.startsWith('/api/context/1/record/1?')) return response({ originals:[{ citation_scope:scope,
      source_row:2, member_path:'table.csv', cells:[{ column:3, header:'对方账号', value:'SYN-B' }] }] });
    if (path === '/api/context/1/record/1/verify') {
      checks.push([options.method, options.headers['X-FundsTrace-Review'], JSON.parse(options.body)]);
      return refusal.promise.then(() => response({ detail:'图谱上的关系成员已更新，请重新打开核对' },409));
    }
  });
  await h.run('loadGraph(false)'); await h.element('#btnSearch').onclick();
  h.element('#btnFlowOverview').onclick();
  const toggle = checked => change({ target:{ dataset:{ id:'2' }, checked, matches:() => true }, stopImmediatePropagation() {} });
  toggle(true); await sent.promise; toggle(false);
  h.element('#btnCloseFlowOverview').onclick();
  firstPut.resolve(); await refreshing.promise;
  assert.deepEqual([...state.tracked], [1,2]);
  const { file } = await hideExcel(f);
  inspect({ target:{ closest:key => key === 'tr[data-id]' ? { dataset:{ id:'1' } } : null },
    preventDefault() {}, stopImmediatePropagation() {} });
  await flush();
  assert.equal(state.ctx.phase, 'ready');
  await h.run("openContextRecord('1', {focus(){}})");
  assert.match(h.element('#ctxDetailContent').innerHTML, /核证所引原列/);
  h.element('#ctxFieldCandidate').value = 'account';
  h.element('#ctxFieldColumn').value = '3';
  h.element('#ctxFieldColumn').onchange();
  h.element('#ctxVerifyField').isConnected = h.element('#ctxFieldStatus').isConnected = true;
  rows.resolve(); await reversed.promise;
  if (!external && timing !== 'before receipt') { receipt.resolve(); await reading.promise; }
  const check = h.element('#ctxVerifyField').onclick();
  if (timing !== 'after read') {
    refusal.resolve(); await flush();
    assert.equal(state.ctx.closed, true);
  }
  body.resolve(new Blob(['old'])); await file;
  assert.deepEqual([h.downloads.length,h.element('#exportFeedback').textContent], [0,'']);
  receipt.resolve(); graph.resolve();
  const done = deferred();
  const unsubscribe = f.membership.subscribe(status => { if (!status.busy) done.resolve(); });
  await done.promise; unsubscribe();
  refusal.resolve(); await check; await flush();
  assert.deepEqual(checks, [['POST','SYN-field',{ case_id:1, canvas_id:0, analysis_revision:revision,
    candidate:'account', citation:{ ...scope, column:3 } }]]);
  assert.equal(state.ctx.closed, true);
  assert.deepEqual(writes, [[[1],[1,2]],[[1,2],[1]]]);
  if (external) {
    assert.deepEqual(f.tracked.get('1:0'), [2]);
    assert.deepEqual([...state.tracked], [2]);
    assert.equal(f.history.status().count, 0);
    assert.equal(f.membership.awaitingGraph, false);
    return;
  }
  assert.deepEqual(f.tracked.get('1:0'), [1]);
  assert.deepEqual([...state.tracked], [1]);
  assert.equal(f.history.status().count, 2);
  for (const [index, button] of ['Undo','Undo','Redo','Redo'].entries()) {
    assert.equal(await h.element('#btn' + button).onclick(), true);
    assert.deepEqual([...state.tracked], index % 2 ? [1] : [1,2]);
    assert.equal(writes.length, 3 + index);
  }
  assert.equal(checks.length, 1);
});

for (const end of ['settled', 'switched', 'offline', 'revoked']) test('pending route review outlives 60 polls, end=' + end, async () => {
  const f = editor({ navigation: true });
  const tickets = [{ anchor_id: '2', ticket: 'b'.repeat(64) }];
  const position = { domain: 'trace', position: 'step:0:2:target' };
  const requests = [], timers = [];
  f.env.setTimeout = (fn, delay) => {
    if (delay === 1500 || delay === 10000) return timers.push(fn);
    return setTimeout(fn, delay);
  };
  let polls = 0;
  f.intercept((path, options) => {
    if (path === '/api/track/bulk') {
      requests.push('bulk');
      f.tracked.set('1:0', [1, 2]);
      return response({ ok: true, anchors: 1, tracked: 2, tracked_ids: [1, 2], trace_reviews: tickets });
    }
    if (path === '/api/track/review') {
      requests.push(options.method);
      assert.deepEqual(JSON.parse(options.body), { case_id: 1, canvas_id: 0, trace_reviews: tickets });
      return response({ ok: true, checks: [position] });
    }
    if (path === '/api/v1/cases/1/decisions/status') {
      polls++;
      if (end === 'revoked' && polls === 62) return response({ detail: 'revoked' }, 403);
      if (polls === 2 || end === 'offline' && polls >= 62) return response({ detail: 'temporary' }, 503);
      if (polls <= 61) return response({ pending: [position] });
      f.tracked.set('1:0', [1, 2, 3]);
      return response({ pending: [] });
    }
    return null;
  });
  const watched = [];
  f.env.window.watchGraphAsking = bound => watched.push(bound.caseId);
  assert.equal(await f.env.window.FundsCanvasEditor.traceAnchors(['2']), true);
  await flush();
  assert.deepEqual(watched, [1], 'the canvas reads the queue once the steps were sent, after their graph was drawn');
  for (let n = 0; n < 61; n++) {
    assert.equal(timers.length, 1);
    timers.shift()();
    await flush();
    assert.deepEqual(requests, ['bulk', 'POST']);
  }
  if (end === 'switched') f.h.run('selectCase(2); selectCase(1)');
  if (end === 'settled') {
    f.state.graphLoading = true;
    timers.shift()();
    await flush();
    assert.deepEqual(requests, ['bulk', 'POST']);
    f.state.graphLoading = false;
  }
  if (end === 'offline') {
    for (let n = 0; n < 2; n++) { timers.shift()(); await flush(); }
  }
  timers.shift()();
  await flush();
  assert.equal(polls, { switched: 61, settled: 63, offline: 64, revoked: 62 }[end]);
  const cancelled = end === 'switched' || end === 'revoked';
  assert.deepEqual(requests, cancelled ? ['bulk', 'POST', 'DELETE'] : ['bulk', 'POST']);
  assert.equal(f.state.tracked.has(3), end === 'settled');
  if (end === 'offline') {
    f.h.run('activateCanvas(7); activateCanvas(0)');
    await flush();
    assert.deepEqual(requests, ['bulk', 'POST', 'DELETE']);
  }
  assert.equal(timers.length, 0);
});

for (const method of ['POST', 'GET']) test('known denial revokes a review before its body completes on ' + method, async () => {
  const f = editor(), requests = [], tickets = [{ anchor_id: '2', ticket: 'e'.repeat(64) }];
  let bodyReads = 0;
  const deny = () => ({ ok: false, status: method === 'POST' ? 401 : 403,
    text() { bodyReads++; return new Promise(() => {}); } });
  f.intercept((path, options) => {
    if (path === '/api/track/bulk') {
      f.tracked.set('1:0', [1, 2]);
      return response({ ok: true, anchors: 1, tracked: 2, tracked_ids: [1, 2], trace_reviews: tickets });
    }
    if (path === '/api/track/review') {
      requests.push(options.method);
      assert.deepEqual(JSON.parse(options.body).trace_reviews, tickets);
      if (options.method === 'DELETE') return response({ ok: true });
      if (method === 'POST') return deny();
      return response({ checks: [{ domain: 'trace', position: 'step:0:2:target' }] });
    }
    if (path === '/api/v1/cases/1/decisions/status') {
      requests.push('GET');
      return deny();
    }
    return null;
  });
  assert(await f.env.window.FundsCanvasEditor.traceAnchors(['2']));
  for (let n = 0; n < 20 && !requests.includes('DELETE'); n++) await new Promise(resolve => setTimeout(resolve, 5));
  assert.equal(bodyReads, 0);
  assert.deepEqual(requests, method === 'POST' ? ['POST', 'DELETE'] : ['POST', 'GET', 'DELETE']);
});
