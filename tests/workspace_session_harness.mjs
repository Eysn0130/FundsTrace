import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';

const source = name => readFileSync(new URL(`../static/${name}.js`, import.meta.url), 'utf8');
const app = source('app'), editor = source('canvas-editor');
function section(text, start, end) {
  const from = text.indexOf(start), to = text.indexOf(end, from);
  assert.ok(from >= 0 && to > from, `source section ${start}`);
  return text.slice(from, to);
}
const plain = value => JSON.parse(JSON.stringify(value));
const flush = () => new Promise(resolve => setImmediate(resolve));
function deferred() {
  let resolve; const promise = new Promise(done => { resolve = done; });
  return { promise, resolve };
}

// Run the shipped switch/query/session adapters. DOM, G6 and in-memory services
// are simulated; no copy of the capture, restore or switching implementation.
function harness({ legacyRevision = false, accountOperations = false, canvasDrafts = false } = {}) {
  const elements = new Map(), callbacks = new Map(), requests = [], timers = [], notices = [], posts = [];
  let boxes = [], tableRows = [], matrix = [1, 0, 0, 0, 1, 0, 40, 60, 1], intent = 0, fitCalls = 0;
  let renderedRows = [], beforeRequest;
  const authorities = new Map(), flowAuthorities = new Map(), canvasLists = new Map(), accountFacts = new Map();
  const attributes = () => new Map();
  let created = 0;
  function element(id) {
    if (elements.has(id)) return elements.get(id);
    const attrs = attributes(), classes = new Set(), listeners = new Map();
    const item = { id, value: '', checked: false, indeterminate: false, disabled: false, hidden: false, inert: false,
      style: {}, dataset: {}, textContent: '', scrollLeft: 0, scrollTop: 0, children: [],
      classList: { contains: key => classes.has(key), add: key => classes.add(key), remove: key => classes.delete(key),
        toggle(key, on) { if (on) classes.add(key); else classes.delete(key); } },
      setAttribute(key, value) { attrs.set(key, String(value)); }, getAttribute: key => attrs.get(key) ?? null,
      removeAttribute(key) { attrs.delete(key); },
      contains: () => false, closest: () => null, focus() {},
      addEventListener(type, callback) { const list = listeners.get(type) || []; list.push(callback); listeners.set(type, list); },
      append(...nodes) { this.children.push(...nodes); }, appendChild(node) { this.children.push(node); return node; },
      dispatchEvent(event) {
        event.target ||= this; event.currentTarget = this; this['on' + event.type]?.(event);
        for (const callback of listeners.get(event.type) || []) callback(event);
      }, click() { this.onclick?.({ currentTarget: this }); },
      querySelector: selector => selector === '.flow-amount-value' ? null : ({ src: '', textContent: '', title: '', classList: { toggle() {} } }), querySelectorAll: () => [],
      get selectedOptions() { return [{ textContent: this.value === '0' ? '默认画布' : `Canvas ${this.value}` }]; },
    };
    Object.defineProperty(item, 'innerHTML', { set(value) { this.html = value; if (id === 'flowTbody' && !value) { boxes = []; tableRows = []; } }, get() { return this.html || ''; } });
    if (id === 'flowTableScroll') {
      item.clientHeight = 180;
      item.getBoundingClientRect = () => ({ top: 100, bottom: 280, height: 180 });
      item.querySelector = selector => selector === 'thead'
        ? { getBoundingClientRect: () => ({ top: 100, height: 34 }) } : null;
    }
    elements.set(id, item); return item;
  }
  element('tab-batches').style.display = 'none'; element('bulkDir').value = 'target'; element('bulkX').value = '5';
  element('flowTableDensity').value = 'compact'; element('flowTableWrap').value = 'wrap';
  const body = element('body'), navItems = ['home', 'cases', 'accounts'].map(page => ({ ...element('nav-' + page), dataset: { navPage: page }, removeAttribute() {} }));
  const frame = element('casesFrame');
  frame.contentWindow = { postMessage(message, target) { posts.push({ message: plain(message), target }); } };
  const doc = { activeElement: body, body,
    querySelector: selector => selector.startsWith('#') ? element(selector.slice(1)) : element(selector),
    querySelectorAll: selector => selector === '[data-nav-page]' ? navItems : [],
    createElement: () => element('created-' + created++), addEventListener() {},
  };
  const $ = selector => doc.querySelector(selector);
  const $$ = selector => selector === '#flowTbody .flow-ck' ? boxes : selector === '#flowTbody tr[data-id]' ? tableRows : [];
  const state = { caseId: 1, caseGeneration: 1, canvasId: 0, canvasGeneration: 1, canvasName: '', graphLoading: false,
    cases: [{ id: 1, name: 'Synthetic A' }, { id: 2, name: 'Synthetic B' }], stats: {}, search: { page: 1, total: 0, size: 50 },
    positions: {}, edgeLabelPos: {}, edgeBendPos: {}, edgeSnapshotLabels: {}, edgeTypes: {},
    tracked: new Set(), mainAccounts: new Set(), focusNodes: new Map(), layout: 'auto', edgeType: 'quadratic',
    edgeLabels: new Set(['money']), showIds: true, showPhotos: false, lastGraph: { nodes: [], edges: [], tracked_ids: [] } };
  const selection = { ids: new Set(), rebind(ids) { this.ids = new Set(ids); }, clear() { this.ids.clear(); }, destroy() {} };
  const newView = () => ({ visibleIds: null, root: null, direction: 'both', labelMode: 'auto', selectedAccount: null,
    selectedEdge: null, edgeItems: new Map(), autoRoutes: {}, revision: 0, exportDepth: 0 });
  const graph = { clear() {}, get: key => key === 'group' ? { getMatrix: () => matrix, setMatrix(value) { matrix = Array.from(value); } } : null,
    getNodes: () => state.lastGraph.nodes.map(node => ({ getModel: () => ({ id: node.account, ...state.positions[node.account] }) })),
    paint() {}, getZoom: () => matrix[0] };
  state.graph = graph; state.graphSelection = selection; state.graphView = newView();
  state.graphCamera = { resize() {}, cancelFocus() { intent++; }, getIntent: () => intent,
    getOffset: () => ({ x: 0, y: 0 }), getTransform: () => ({ scale: 1, x: 0, y: 0 }) };
  let context, canvasOptions;
  const history = { replaceState() {}, status: () => ({ busy: false, canUndo: false, canRedo: false }) };
  const membership = { snapshot: () => ({ confirmedIds: [...state.tracked], desiredIds: [...state.tracked], pendingIds: [], failures: {}, available: true }),
    subscribe(callback) { callback(); return () => {}; } };
  const sandbox = { state, document: doc, $, $$, URL, URLSearchParams, Event: class { constructor(type) { this.type = type; } },
    CustomEvent: class { constructor(type, options = {}) { this.type = type; this.detail = options.detail; } },
    location: { href: 'http://synthetic.local/', origin: 'http://synthetic.local' }, history,
    window: { location: { href: 'http://synthetic.local/' }, history, FormData,
      dispatchEvent(event) { for (const callback of callbacks.get(event.type) || []) callback(event); return true; },
      addEventListener(type, callback) { const list = callbacks.get(type) || []; list.push(callback); callbacks.set(type, list); } },
    setTimeout(callback) { timers.push(callback); return timers.length; }, clearTimeout() {}, requestAnimationFrame: callback => callback(),
    preferenceStorage: { setItem() {} }, exportWorkspace: null, caseWorkspace: null, layoutSequence: 0, layoutJob: null,
    nodeDrafts: new Map(), retainedNodeInputs: new Map(), nodeWrites: new Map(), accountDataWrites: new Set(), pcState: {},
    nodeConfirmation: null, nodeWorkspace: null, cancelAnnotationDrag: null, batchView: {},
    captureNodeDraft() {}, nodeDraftDirty: draft => draft.idValue !== draft.idBase,
    resetNodeWorkspace() { sandbox.nodeDrafts.clear(); sandbox.retainedNodeInputs.clear(); },
    resetGraphView() { state.graphView = newView(); state.graphSelection = selection; selection.clear(); },
    cancelGraphLayout() {}, revokeZoomOptimization() {}, revokePhotoCrop() {}, closeDrawer() {}, resetBatchView() {},
    beginDisplayGesture() {}, finishDisplayGesture() {}, invalidateResolution() {},
    updateHeader() {}, updateGraphViewStatus() {}, syncEdgeTypeControl() {}, watchGraphAsking(bound) { sandbox.askingWatches.push(bound?.caseId); }, askingWatches: [], rebuildGraphViewport() {}, scheduleGraphViewport() {}, scheduleGraphLabels() {},
    syncFlowTableScroll() {}, closeBatchMenu() {}, fmtCount: String, hasNodeDrafts: () => false, leaveNodeDrafts: async () => true,
    command() {}, syncControls() {}, membership,
    trackedWrites: new Set(), publishMembership() {}, graphMetric() {}, savePositions() {}, syncNodeWorkspaceControls() {},
    point: value => value && Number.isFinite(value.x) && Number.isFinite(value.y) ? { x: value.x, y: value.y } : null,
    order: (a, b) => a < b ? -1 : a > b ? 1 : 0,
    cameraOffset: () => ({ x: 0, y: 0 }), cameraTransform: value => value,
    renderGraph() { state.graphView.revision++; state.graphView.edgeItems = new Map(state.lastGraph.edges.map(edge => [edge.source + '=>' + edge.target, edge])); },
    renderFlows(rows) {
      renderedRows = plain(rows);
      boxes = rows.map(row => ({ checked: false, disabled: false, dataset: { id: String(row.id) }, setAttribute() {} }));
      tableRows = boxes.map((box, index) => ({ dataset: box.dataset, children: [], setAttribute() {}, removeAttribute() {}, classList: { toggle() {} },
        getBoundingClientRect: () => ({ top: 134 + index * 40 - element('flowTableScroll').scrollTop, bottom: 174 + index * 40 - element('flowTableScroll').scrollTop, height: 40 }),
        querySelector: selector => selector === '.flow-ck' ? box : element('membership-' + box.dataset.id) }));
      context.syncFlowCkCount();
    }, syncFlowCkCount() {},
    toast(message) { notices.push(message); }, restoreEdgeLabelPositions() {}, fitGraph() { fitCalls++; },
    async refreshStats() { state.stats = { flows: (authorities.get(`${state.caseId}:${state.canvasId}`)?.tracked_ids || []).length }; },
    async loadGraph(_retry = true, binding = context.caseContext()) {
      requests.push({ path: `/api/graph?case_id=${binding.caseId}&canvas_id=${binding.canvasId}`, method: 'GET' });
      if (!context.isCurrentCase(binding)) return;
      state.lastGraph = plain(authorities.get(`${state.caseId}:${state.canvasId}`) || { nodes: [], edges: [], tracked_ids: [] });
      state.tracked = new Set(state.lastGraph.tracked_ids); state.graphLoading = false;
      sandbox.window.FundsCanvasDrafts?.apply(state.lastGraph); sandbox.renderGraph();
    },
    async api(path, options = {}) {
      const method = options.method || 'GET', request = { path, method };
      requests.push(request);
      const url = new URL(path, 'http://synthetic.local/');
      await beforeRequest?.(request);
      if (method !== 'GET') {
        assert.ok(accountOperations && method === 'POST' && url.pathname === '/api/account-ids/set', 'only the synthetic account command may write');
        const body = JSON.parse(options.body), fact = accountFacts.get(`${body.case_id}:${body.account}`);
        assert.ok(fact, 'an identity write requires a known synthetic account');
        fact.id_no = body.id_no;
        return body.id_no ? { ok: true, account: body.account, id_no: body.id_no } : { ok: true, account: body.account, cleared: true };
      }
      if (url.pathname === '/api/account-registry/profile') {
        const fact = accountFacts.get(`${url.searchParams.get('case_id')}:${url.searchParams.get('account')}`);
        assert.ok(accountOperations && fact, 'profile reads require a known synthetic account');
        return plain(fact);
      }
      if (url.pathname === '/api/cases') return plain(state.cases);
      if (url.pathname === '/api/stats') return { flows: (authorities.get(`${url.searchParams.get('case_id')}:${state.canvasId}`)?.tracked_ids || []).length };
      if (url.pathname === '/api/graph') return plain(authorities.get(`${url.searchParams.get('case_id')}:${url.searchParams.get('canvas_id') || 0}`) || { nodes: [], edges: [], tracked_ids: [] });
      if (url.pathname === '/api/canvases') return canvasLists.get(url.searchParams.get('case_id')) || [];
      if (url.pathname.startsWith('/api/canvases/')) return { id: Number(url.pathname.split('/').at(-1)),
        name:'Synthetic canvas', snapshot: { nodes: [], edges: [], display: {} } };
      if (url.pathname === '/api/flows') {
        let rows = flowAuthorities.get(`${state.caseId}:${state.canvasId}`)
          || (authorities.get(`${state.caseId}:${state.canvasId}`)?.tracked_ids || []).map(id => ({ id }));
        if (accountOperations) {
          const account = url.searchParams.get('account'), entity = url.searchParams.get('entity');
          rows = rows.filter(row => {
            const parties = [row.payer_account, row.payee_account];
            return (!account || parties.includes(account)) && (!entity || parties.some(value => value?.includes(entity)
              || accountFacts.get(`${url.searchParams.get('case_id')}:${value}`)?.id_no === entity));
          });
        }
        const page = Number(url.searchParams.get('page') || 1), size = Number(url.searchParams.get('size') || 50);
        return { rows: rows.slice((page - 1) * size, page * size), page, size, total: rows.length };
      }
      throw new Error(`Unexpected service ${path}`);
    },
  };
  sandbox.caseRequest = (...args) => sandbox.api(...args);
  context = vm.createContext(sandbox);
  for (const name of ['money', 'principal-analysis', 'graph-relations', 'graph-presentation', 'workspace-drafts']) vm.runInContext(source(name), context);
  vm.runInContext(section(app, 'function esc(s)', 'const fmtMoney ='), context);
  // A property, not a const: a test that runs the whole section later declares the consts itself.
  vm.runInContext(section(app, 'function fmtTime(', '// 操作时间（非交易时间）').replace('const CLOCK_UNPROVED', 'globalThis.CLOCK_UNPROVED').replace('const flowSummary', 'globalThis.flowSummary'), context);
  sandbox.window.FundsFacts = context.FundsFacts;
  sandbox.newGraphPresentation = value => sandbox.window.FundsGraphPresentation.create(value); state.presentation = sandbox.newGraphPresentation();
  vm.runInContext(section(app, 'function caseContext()', '/* ---------------- 初始化'), context);
  vm.runInContext(section(app, 'let pendingCanvasId =', 'async function loadCases('), context);
  vm.runInContext(section(app, 'function activateCanvas(', 'function graphMetric('), context);
  if (accountOperations) {
    vm.runInContext(source('graph-view'), context); sandbox.FundsGraphView = sandbox.window.FundsGraphView;
    vm.runInContext(section(app, 'function edgeKey(', 'function edgeKeyEndpoints('), context);
    vm.runInContext(section(app, 'function applyGraphOverview()', '/* ---------------- 图谱'), context);
    vm.runInContext(section(app, 'let graphRequestSequence =', 'function nodeStyle('), context);
    vm.runInContext(section(app, 'async function applyPendingFocusEdge()', 'async function refreshStats('), context);
    vm.runInContext(section(app, 'async function refreshStats()', 'function updateHeader('), context);
    sandbox.loadBatches = async () => {};
  }
  vm.runInContext(section(app, 'function searchParams(', 'async function doSearch('), context);
  vm.runInContext(section(app, 'function bindFlowTableView()', 'function bindTableHorizontalScroll('), context);
  context.bindFlowTableView();
  vm.runInContext(section(app, 'function switchTab(', '/* One export task'), context);
  vm.runInContext(section(app, 'function flowObservationIds(', '/* ---------------- 追踪上图'), context);
  sandbox.doSearch = async () => {};
  vm.runInContext(section(app, 'async function refreshCanvasList(', 'function externalImportPending('), context);
  vm.runInContext(section(app, 'async function openManagedCase(', 'function installCaseWorkspace('), context);
  vm.runInContext(section(app, 'function withdrawFirstScreen(', 'async function refreshAll('), context);
  vm.runInContext(section(app, 'async function refreshAll(', '/* ---------------- 线标注'), context);
  vm.runInContext(section(editor, '  function copyPositions(', '  function syncControls()'), context);
  vm.runInContext(section(editor, '  function traceAnchors(', '  window.FundsCanvasEditor ='), context);
  const exportLine = editor.split('\n').find(line => line.includes('window.FundsCanvasEditor ='));
  vm.runInContext(exportLine, context);
  if (accountOperations) vm.runInContext(section(editor, '  const readGraph = loadGraph;', '  function reset()'), context);
  vm.runInContext(source('table-workspace'), context);
  if (legacyRevision) {
    const create=sandbox.window.FundsWorkspaceDrafts.create;
    sandbox.window.FundsWorkspaceDrafts={create(){
      const store=create();return {...store,get(...args){const value=store.get(...args);if(value)delete value.resolutionRevision;return value;}};
    }};
  }
  vm.runInContext(source('workspace-session'), context);
  if (canvasDrafts) {
    Object.assign(sandbox, { crypto, TextEncoder, edgeKey: edge => edge.source + '=>' + edge.target,
      async fetch(_path, { body }) {
        const sent = JSON.parse(body), key = `${sent.case_id}:${sent.canvas_id}`;
        authorities.set(key, { ...authorities.get(key), canvas_draft: { draft: sent.draft, revision: sent.revision } });
        return { ok: true, status: 200 };
      } });
    vm.runInContext(source('canvas-drafts'), context);
  }
  for (const callback of callbacks.get('DOMContentLoaded') || []) callback();
  sandbox.window.FundsCanvasWorkspace = {
    createView: () => ({ onState() {}, attach() {} }),
    create(options) { canvasOptions = options; return { status: () => ({}), sync() {}, revoke() {} }; },
  };
  return { state, context, element, requests, notices, authorities, flowAuthorities, canvasLists, accountFacts, posts,
    session: sandbox.window.FundsWorkspaceSession, table: sandbox.window.FundsTableDrafts,
    box: id => boxes.find(box => box.dataset.id === String(id)), matrix: () => matrix,
    rows: () => plain(renderedRows),
    beforeRequest(callback) { beforeRequest = callback; },
    input(id, value) {
      const field = element(id); field.value = value;
      field.dispatchEvent({ type: 'input', target: field });
      element('queryFields').dispatchEvent({ type: 'input', target: field });
    },
    setMatrix(value) { matrix = value.slice(); }, fitCalls: () => fitCalls,
    drainTimers() { const pending = timers.splice(0); for (const callback of pending) callback(); },
    async openCase(id) { return context.openManagedCase(id, context.caseContext()); },
    switchCanvas(id) { context.activateCanvas(id); },
    async load() { await context.loadGraph(); },
    installNavigation() {
      if (accountOperations) vm.runInContext(source('account-workspace'), context);
      vm.runInContext(source('app-navigation'), context); return sandbox.window.FundsAppNavigation;
    },
    accountRequest(requestId, payload) { return { channel: 'fundstrace:workspace', version: 1, type: 'request', requestId,
      caseId: String(state.caseId), generation: state.caseGeneration, action: 'account-action', payload }; },
    async receive(message) {
      for (const callback of callbacks.get('message') || []) await callback({ origin: sandbox.location.origin, source: frame.contentWindow, data: message });
    },
    installCanvases() { vm.runInContext(section(app, 'function externalImportPending(', '\nlet graphRequestSequence'), context); context.bindCanvases(); return canvasOptions; },
  };
}
const data = (ids = ['flow-a']) => ({ nodes: [{ account: 'node-a' }, { account: 'node-b' }],
  edges: [{ source: 'node-a', target: 'node-b', amount: '1.01' }], tracked_ids: ids });

test('actual A–B–A switch restores display/query/selection while rereading graph facts without writes', async () => {
  const h = harness(); h.authorities.set('1:0', data()); h.authorities.set('2:0', data(['flow-b']));
  h.flowAuthorities.set('1:0', Array.from({ length: 150 }, (_, index) => ({ id: `SYN-ROW-${index + 1}` })));
  await h.load();
  h.state.positions = { 'node-a': { x: 150, y: 220 } }; h.state.graphSelection.rebind(['node-a']);
  h.element('fAccount').value = 'typed filter'; await h.context.doSearch(3);
  h.element('flowTableScroll').scrollTop = 12.25; h.element('flowTableScroll').scrollLeft = 421;
  h.setMatrix([2, 0, 0, 0, 2, 0, 91, 72, 1]);
  assert.equal(await h.openCase(2), true);
  assert.equal(h.element('fAccount').value, '', 'a new case starts with its own empty query inputs');
  h.authorities.set('1:0', data(['fresh-flow-a']));
  assert.equal(await h.openCase(1), true);
  assert.deepEqual(plain(h.state.positions), { 'node-a': { x: 150, y: 220 } });
  assert.equal(h.element('fAccount').value, 'typed filter'); assert.equal(h.state.search.page, 3);
  assert.deepEqual(plain(h.table.captureViewport()), { rowId: 'SYN-ROW-101', page: 3, offset: -12.25, scrollLeft: 421 });
  assert.equal(h.element('flowTableScroll').scrollTop, 12.25);
  assert.deepEqual([...h.state.graphSelection.ids], ['node-a']);
  assert.deepEqual([...h.state.tracked], ['fresh-flow-a']); assert.deepEqual(h.matrix(), [2, 0, 0, 0, 2, 0, 91, 72, 1]);
  assert.ok(h.requests.every(request => request.method === 'GET'));
});

test('display controls and the live viewport switch together even for a case without a draft', async () => {
  const h = harness(); h.authorities.set('1:0',data()); h.authorities.set('2:0',data(['flow-b'])); await h.load();
  const density = h.element('flowTableDensity'), wrap = h.element('flowTableWrap'), mode = h.element('flowTableScroll').dataset;
  const read = () => [density.value, wrap.value, mode.flowDensity, mode.flowWrap];
  const defaults = read();
  density.value = 'comfortable'; wrap.value = 'single'; wrap.dispatchEvent({type:'change'});
  const custom = read();
  assert.deepEqual(custom, ['comfortable','single','comfortable','single']);
  await h.openCase(2); assert.deepEqual(read(), defaults);
  await h.openCase(1); assert.deepEqual(read(), custom);
});

test('restored table anchors survive the follow-up authoritative query', async () => {
  const h = harness(); h.authorities.set('1:0', data()); await h.load();
  h.table.restore(['flow-a']);
  await h.context.doSearch(1);
  assert.equal(h.box('flow-a').checked, true);
  assert.deepEqual(plain(h.table.capture()), ['flow-a']);
});

test('inactive graph cannot overwrite its captured work during case-page switches', async () => {
  const h = harness(); h.authorities.set('1:0', data()); h.authorities.set('2:0', data(['flow-b'])); await h.load();
  h.state.positions = { 'node-a': { x: 81, y: 95 } }; h.session.capture();
  h.element('graphPage').inert = true;
  h.state.positions = { 'node-a': { x: -1, y: -1 } };
  await h.openCase(2); await h.openCase(1);
  assert.deepEqual(plain(h.state.positions), { 'node-a': { x: 81, y: 95 } });
});

test('session restore invalidates the formal snapshot delayed fit', async () => {
  const h = harness(); h.authorities.set('1:0', data()); await h.load();
  h.state.positions = { 'node-a': { x: 120, y: 30 } }; h.setMatrix([1.5, 0, 0, 0, 1.5, 0, 95, 105, 1]); h.session.capture();
  h.context.applyCanvasSnapshot({ nodes: [], edges: [], display: {} });
  assert.equal(h.session.restore(), true); h.drainTimers();
  assert.equal(h.fitCalls(), 0); assert.deepEqual(h.matrix(), [1.5, 0, 0, 0, 1.5, 0, 95, 105, 1]);
});

test('deleting a named canvas restores the retained default-canvas display draft', async () => {
  const h = harness(); h.authorities.set('1:0', data()); h.authorities.set('1:2', data());
  h.canvasLists.set('1', [{ id: 2, name: 'Canvas 2' }]); await h.load();
  h.state.positions = { 'node-a': { x: 331, y: 225 } };
  h.switchCanvas(2); await h.load();
  h.state.positions = { 'node-a': { x: -20, y: -20 } };
  const options = h.installCanvases(); h.canvasLists.set('1', []);
  await options.publish('delete', h.context.caseContext(), {}, null);
  assert.equal(h.state.canvasId, 0);
  assert.deepEqual(plain(h.state.positions), { 'node-a': { x: 331, y: 225 } });
  assert.equal(h.session.lastCanvas(1), '0');
});

test('returning home rereads current facts after a same-case import or deletion', async () => {
  const h = harness(); h.authorities.set('1:0', data()); await h.load();
  const navigation = h.installNavigation(); navigation.show('cases');
  h.authorities.set('1:0', data(['new-source-flow']));
  navigation.show('home'); await flush();
  assert.deepEqual([...h.state.tracked], ['new-source-flow']);
  assert.deepEqual(plain(h.table.capture()), []);
  assert.ok(h.requests.every(request => request.method === 'GET'));
});

const oldIdentity = '110101199001010011', newIdentity = '110101199001010029';
function accountReturnHarness() {
  const h = harness({ accountOperations: true });
  h.flowAuthorities.set('1:0', [
    { id: 'SYN-FLOW-A', payer_account: 'SYN-A', payee_account: 'SYN-C', amount: '1.01' },
    { id: 'SYN-FLOW-B', payer_account: 'SYN-B', payee_account: 'SYN-C', amount: '2.02' },
  ]);
  h.authorities.set('1:0', { nodes: ['SYN-A', 'SYN-B', 'SYN-C'].map(account => ({ account })),
    edges: h.flowAuthorities.get('1:0').map(row => ({ source: row.payer_account, target: row.payee_account, amount: row.amount, ids: [row.id] })),
    tracked_ids: ['SYN-FLOW-A', 'SYN-FLOW-B'] });
  for (const account of ['SYN-A', 'SYN-B', 'SYN-C']) h.accountFacts.set('1:' + account,
    { case_id: '1', account, id_no: account === 'SYN-A' ? oldIdentity : '', photo: null, is_main: false, main_source: null });
  return h;
}
const flowQueries = (h, from = 0) => h.requests.slice(from).filter(request => request.path.startsWith('/api/flows?'))
  .map(request => new URL(request.path, 'http://synthetic.local/'));
const rowIds = h => h.rows().map(row => row.id);

for (const saved of [false,true]) test(`edits during case opening stay drafts until submitted (saved=${saved})`, async t => {
  const h=harness(), gate=deferred(); t.after(()=>gate.resolve());
  h.authorities.set('1:0',data()); h.authorities.set('2:0',data(['flow-b']));
  await h.load();
  if (saved) {
    h.input('fKw','last keyword'); h.input('fName','restored name');
    h.input('fAccount','00001'); h.context.bindFlowAccount(h.element('fAccount'),'old-key');
    await h.context.doSearch(1); await h.openCase(2);
  }
  h.beforeRequest(request=>request.path.startsWith('/api/canvases?') ? gate.promise : undefined);
  const start=h.requests.length, task=h.openCase(saved?1:2); await flush();
  assert.equal(h.state.graphLoading,true);
  h.input('fKw','new keyword'); h.input('fAccount','00002');
  h.element('fTracked').checked=true; h.input('fTracked','on');
  gate.resolve(); await task;
  assert.equal(h.element('fKw').value,'new keyword');
  assert.equal(h.element('fAccount').value,'00002');
  assert.equal(h.element('fAccount').dataset.exactAccount,undefined);
  assert.equal(h.element('fTracked').checked,true);
  assert.equal(h.element('fName').value,saved?'restored name':'');
  assert.equal(h.element('queryState').textContent,'待查询');
  const initial=flowQueries(h,start); assert.equal(initial.length,1);
  assert.equal(initial[0].searchParams.get('kw'),saved?'last keyword':null);
  assert.equal(initial[0].searchParams.get('account'),saved?'old-key':null);
  assert.equal(initial[0].searchParams.get('entity'),null);
  assert.equal(initial[0].searchParams.get('tracked'),null);
  await h.context.doSearch(1);
  const submitted=flowQueries(h,start).at(-1).searchParams;
  assert.equal(submitted.get('kw'),'new keyword'); assert.equal(submitted.get('entity'),'00002');
  assert.equal(submitted.get('tracked'),'1'); assert.equal(submitted.has('account_exact'),false);
  assert.ok(h.requests.every(r=>r.method==='GET'));
});

test('a query submitted during case opening supersedes the old draft without submitting subsequent edits', async t => {
  const h=harness(), gate=deferred(); t.after(()=>gate.resolve());
  h.authorities.set('1:0',data()); h.authorities.set('2:0',data(['flow-b']));
  await h.load(); h.input('fKw','old'); await h.context.doSearch(1); await h.openCase(2);
  h.beforeRequest(request=>request.path.startsWith('/api/canvases?') ? gate.promise : undefined);
  const start=h.requests.length, opening=h.openCase(1); await flush();
  h.input('fKw','submitted'); await h.context.doSearch(1); h.input('fKw','later');
  gate.resolve(); await opening;
  assert.equal(h.element('fKw').value,'later');
  const queries=flowQueries(h,start);
  assert.ok(queries.length>0 && queries.every(url=>url.searchParams.get('kw')==='submitted'));
  assert.equal(h.element('queryState').textContent,'待查询');
});

test('the latest explicit opening search owns a retry even when a preceding search succeeded', async t => {
  const h=harness(), gate=deferred(); t.after(()=>gate.resolve());
  h.authorities.set('1:0',data()); h.authorities.set('2:0',data(['flow-b'])); await h.load();
  let fail=false;
  h.beforeRequest(request=>{
    if (request.path.startsWith('/api/canvases?')) return gate.promise;
    if (fail && request.path.startsWith('/api/flows?')) {fail=false;throw Error('synthetic offline');}
  });
  const start=h.requests.length, opening=h.openCase(2);await flush();
  h.input('fKw','first'); assert.equal(await h.context.doSearch(1),true);
  h.input('fKw','second'); fail=true; assert.equal(await h.context.doSearch(1),false);
  h.input('fKw','draft-only');gate.resolve();await opening;
  assert.deepEqual(flowQueries(h,start).map(url=>url.searchParams.get('kw')),['first','second','second']);
  assert.equal(h.element('fKw').value,'draft-only');
  assert.equal(h.element('queryState').textContent,'待查询');
});

for (const submit of ['draft','submitted','failed']) test(`returning through a named canvas keeps an early ${submit} query separate from later input`, async t => {
  const h=harness(), gate=deferred(); t.after(()=>gate.resolve());
  h.authorities.set('1:0',data()); h.authorities.set('1:7',data(['named'])); h.authorities.set('2:0',data(['other']));
  h.canvasLists.set('1',[{id:7,name:'Saved'}]); await h.load(); h.switchCanvas(7); await h.load();
  h.input('fKw','saved'); await h.context.doSearch(1); await h.openCase(2);
  let fail=submit==='failed';
  h.beforeRequest(request=>{
    if (request.path.startsWith('/api/canvases?')) return gate.promise;
    if (fail && request.path.startsWith('/api/flows?')) {fail=false;throw Error('synthetic offline');}
  });
  const opening=h.openCase(1); await flush();
  if (submit!=='draft') {
    h.input('fKw','explicit');
    assert.equal(await h.context.doSearch(1),submit!=='failed');
  }
  h.input('fKw','draft-only');
  const start=h.requests.length;
  gate.resolve(); await opening;
  assert.equal(h.state.canvasId,7); assert.equal(h.element('fKw').value,'draft-only');
  assert.equal(h.element('queryState').textContent,'待查询');
  assert.deepEqual(flowQueries(h,start).map(url=>url.searchParams.get('kw')),[submit==='draft'?'saved':'explicit']);
  h.switchCanvas(0); assert.equal(h.element('fKw').value,'','explicit canvas switches clear the previous intent');
  assert.ok(h.requests.every(r=>r.method==='GET'));
});

function startLinkedCanvas(h, canvas = 7) {
  const c = h.context;
  c.window.location.search = '?case_id=1&canvas_id=' + canvas;
  vm.runInContext(section(app, 'async function loadCases()', 'async function applyPendingFocusEdge()'), c);
  let start;
  c.window.addEventListener = (name, callback) => { if (name === 'DOMContentLoaded') start = callback; };
  Object.assign(c, { initWatermark(){}, bindUI(){}, bindTrialLedgerLookup(){}, installNeighborhood(){},
    installNodeFinder(){}, initGraph(){}, installAnnotationDialog(){} });
  vm.runInContext(section(app,"window.addEventListener('DOMContentLoaded', async () => {",'async function refreshAll('),c);
  return start();
}

for (const path of ['/api/cases', '/api/canvases?', '/api/canvases/7?', '/api/graph?']) test(
  'a named opening cannot take over a replacement binding after ' + path, async () => {
    const h = harness({ accountOperations: true }), gate = deferred(), signals = [];
    h.context.window.addEventListener('funds-trace:workbench', event => signals.push(event.detail));
    h.canvasLists.set('1', [{ id: 7, name: 'Synthetic canvas' }]);
    h.beforeRequest(request => request.path.startsWith(path) ? gate.promise : undefined);
    const opening = startLinkedCanvas(h);
    await flush();
    assert.ok(h.requests.at(-1).path.startsWith(path));
    const canvas = h.state.canvasId;
    h.switchCanvas(9); h.switchCanvas(canvas);
    gate.resolve();
    await assert.rejects(opening);
    assert.deepEqual(signals, ['failed']);
    assert.equal(flowQueries(h).length, 0);
    assert.equal(h.state.canvasId, canvas);
  });

test('each published graph reads the 2+1 queue once, for its own binding', async () => {
  const h = harness({ accountOperations: true });
  h.authorities.set('1:0', data());
  await h.context.loadGraph();
  assert.deepEqual(plain(h.context.askingWatches), [h.state.caseId]);
  await h.context.loadGraph();
  assert.equal(h.context.askingWatches.length, 2);
});

test('a scoped opening cannot publish a background graph before its snapshot, even on retry', async () => {
  const h = harness({ accountOperations: true }), gate = deferred();
  h.state.cases[0].scoped_canvas_id = 7;
  h.canvasLists.set('1', [{ id: 7, name: 'Synthetic canvas' }]);
  h.authorities.set('1:7', data(['scoped']));
  let pending = true;
  h.beforeRequest(async request => {
    if (pending && request.path.startsWith('/api/canvases/7?')) {
      await gate.promise;
      throw Error('snapshot unavailable');
    }
  });
  const opening = startLinkedCanvas(h, 9);
  await flush();
  await h.load();
  const before = h.requests.filter(r => r.path.startsWith('/api/graph?'));
  gate.resolve();
  await assert.rejects(opening, /snapshot unavailable/);
  pending = false;
  assert.equal(await h.context.doSearch(), true);
  assert.deepEqual(before, []);
  assert.equal(h.element('canvasSel').value, '7');
  assert.deepEqual(rowIds(h), ['scoped']);
  assert.equal(h.state.screenFailed, true);
});

test('a missing canvas cannot be replaced on retry, and a late snapshot cannot cross A–B–A', async () => {
  const h = harness({ accountOperations: true }), gate = deferred();
  h.canvasLists.set('1', [{ id: 7, name: 'Synthetic canvas' }]);
  h.authorities.set('1:7', data(['current']));
  let attempts = 0;
  h.beforeRequest(request => {
    if (!request.path.startsWith('/api/canvases/7?')) return;
    if (++attempts === 1) throw Error('snapshot unavailable');
    if (attempts === 2) throw Error('canvas deleted');
    return gate.promise;
  });
  await assert.rejects(startLinkedCanvas(h), /snapshot unavailable/);
  assert.equal(await h.context.doSearch(), false);
  assert.equal(attempts, 2);
  assert.equal(h.state.canvasId, 7);
  assert.equal(h.state.screenFailed, true);
  assert.ok(!h.requests.some(r => /^\/api\/(graph|flows)\?/.test(r.path)));
  const retry = h.context.doSearch();
  await flush();
  assert.equal(attempts, 3);
  h.switchCanvas(0); h.switchCanvas(7);
  await h.load();
  const count = h.requests.length;
  gate.resolve(); await retry; await flush();
  assert.equal(h.requests.length, count);
  assert.deepEqual(rowIds(h), ['current']);
  assert.ok(h.requests.every(r => r.method === 'GET'));
});

for (const submit of [false,true]) test('named startup draws the saved canvas first and keeps edits separate (submitted='+submit+')', async t => {
  const h=harness({accountOperations:true}),gate=deferred(),frames=[];
  t.after(()=>gate.resolve());
  h.authorities.set('1:7',data(['named']));
  h.canvasLists.set('1',[{id:7,name:'Synthetic canvas'}]);
  const c=h.context, read=c.api, render=c.renderGraph;
  c.api=async(...args)=>{
    const result=await read(...args);
    if(args[0].startsWith('/api/canvases/7?'))result.snapshot.nodes=[{id:'node-a',x:120,y:40}];
    return result;
  };
  c.renderGraph=(...args)=>{frames.push(plain(h.state.positions));render(...args)};
  h.beforeRequest(request=>request.path.startsWith('/api/canvases?') ? gate.promise : undefined);
  const loading=startLinkedCanvas(h); await flush();
  assert.equal(h.state.graphLoading,true);
  if(submit){h.input('fKw','committed');assert.equal(await c.doSearch(1),true)}
  h.input('fKw','unsubmitted');
  const before=h.requests.length;
  gate.resolve();await loading;
  assert.equal(c.window.fundsWorkbenchReady,true);
  assert.equal(h.state.canvasId,7);
  assert.deepEqual(frames,[{'node-a':{x:120,y:40}}]);
  assert.equal(h.requests.filter(r=>r.path.startsWith('/api/graph?')).length,1);
  assert.equal(h.element('fKw').value,'unsubmitted');
  assert.equal(h.element('queryState').textContent,'待查询');
  assert.deepEqual(flowQueries(h,before).map(url=>url.searchParams.get('kw')),[submit?'committed':null]);
  assert.ok(h.requests.every(r=>r.method==='GET'));
});

test('an automatic graph-owned first query does not submit a fresh draft',async()=>{
  const h=harness();h.authorities.set('1:0',data());h.authorities.set('1:9',data());await h.load();
  h.switchCanvas(9);h.input('fKw','pending');await h.load();
  assert.equal(flowQueries(h).at(-1).searchParams.get('kw'),null);
  assert.equal(h.element('fKw').value,'pending');
  assert.equal(h.element('queryState').textContent,'待查询');
});

test('opening a saved canvas from another page waits for its draft and preserves new input during graph loading', async t => {
  const h=harness(), gate=deferred(); t.after(()=>gate.resolve());
  h.authorities.set('1:0',data()); h.authorities.set('1:7',data(['named'])); await h.load();
  h.switchCanvas(7); await h.load(); h.input('fKw','saved'); await h.context.doSearch(1);
  h.switchCanvas(0); await h.load();
  const read=h.context.loadGraph, start=h.requests.length;
  h.context.loadGraph=async(...args)=>{await gate.promise;return read(...args);};
  const loading=h.context.loadCanvas(7); await flush();
  assert.equal(h.state.canvasId,7); assert.equal(h.state.graphLoading,true);
  h.input('fKw','typed-during-load'); gate.resolve(); await loading;
  assert.equal(h.element('fKw').value,'typed-during-load');
  assert.equal(h.element('queryState').textContent,'待查询');
  assert.deepEqual(flowQueries(h,start).map(url=>url.searchParams.get('kw')),['saved']);
});

for (const changed of [false, true]) test(`returning to a case restores both exact query keys only at the same identity revision (changed=${changed})`, async () => {
  const h = harness(), graph = {...data(), resolution_revision:'a'.repeat(64)};
  h.authorities.set('1:0', graph); h.authorities.set('2:0', data(['flow-b']));
  await h.load();
  for (const [field, text, key] of [['fAccount','000A','entity-01'], ['fCounter','000B','entity-02']]) {
    h.input(field, text);
    h.context.bindFlowAccount(h.element(field),key);
  }
  await h.context.doSearch(1); await h.openCase(2);
  const other = flowQueries(h).at(-1).searchParams;
  assert.equal(other.has('account'),false); assert.equal(other.has('counter'),false);
  if (changed) h.authorities.set('1:0', {...graph, resolution_revision:'b'.repeat(64)});
  await h.openCase(1);
  const query = flowQueries(h).at(-1).searchParams;
  assert.equal(h.element('fAccount').value,'000A'); assert.equal(h.element('fCounter').value,'000B');
  assert.equal(query.get('account_exact'),changed ? null : '1');
  assert.equal(query.get('counter_exact'),changed ? null : '1');
  assert.equal(query.get('account'),changed ? null : 'entity-01');
  assert.equal(query.get('entity'),changed ? '000A' : null);
  assert.equal(query.get('counter'),changed ? '000B' : 'entity-02');
  assert.ok(h.requests.every(request => request.method === 'GET'));
});

test('an identity refresh before leaving the case cannot restamp old filters as new selections', async () => {
  const h = harness();
  h.authorities.set('1:0', {...data(), resolution_revision:'a'.repeat(64)});
  h.authorities.set('2:0',data(['flow-b'])); await h.load();
  for (const [id, value, account] of [['fAccount','000A','first-key'],['fCounter','000B','second-key']]) {
    h.input(id,value); h.context.bindFlowAccount(h.element(id),account);
  }
  await h.context.doSearch(1);
  h.authorities.set('1:0', {...data(), resolution_revision:'b'.repeat(64)});
  await h.load();
  assert.equal(h.element('fAccount').dataset.exactAccount,undefined);
  assert.equal(h.element('fCounter').dataset.exactAccount,undefined);
  await h.openCase(2); await h.openCase(1);
  const query=flowQueries(h).at(-1).searchParams;
  assert.equal(query.get('entity'),'000A'); assert.equal(query.get('counter'),'000B');
  assert.equal(query.has('account_exact'),false); assert.equal(query.has('counter_exact'),false);
  assert.ok(h.requests.every(request => request.method === 'GET'));
});

for (const pending of [false,true]) test(`refresh after an identity change expires only submitted keys, including in-flight searches (pending=${pending})`, async t => {
  const h=accountReturnHarness(), graph=h.authorities.get('1:0');
  graph.resolution_revision='a'.repeat(64); await h.load();
  h.input('fAccount','SYN-B'); h.context.bindFlowAccount(h.element('fAccount'),'SYN-A');
  h.input('fCounter','000C'); h.context.bindFlowAccount(h.element('fCounter'),'internal-C');
  h.input('fKw','submitted');
  const gate=deferred(); t.after(()=>gate.resolve());
  if (pending) h.beforeRequest(request=>{
    if (request.path.startsWith('/api/flows?') && request.path.includes('account_exact=1')) return gate.promise;
  });
  const initial=h.context.doSearch(1); if (pending) await flush(); else await initial;
  h.input('fAccount','NOT-SUBMITTED'); h.input('fKw','editing');
  const start=h.requests.length;
  graph.resolution_revision='b'.repeat(64); await h.context.refreshAll();
  gate.resolve(); await initial;
  const queries=flowQueries(h,start);
  assert.equal(queries.length,1,'refresh owns one read');
  const params=queries[0].searchParams;
  assert.equal(params.get('entity'),'SYN-B'); assert.equal(params.get('counter'),'000C');
  assert.equal(params.get('kw'),'submitted');
  assert.equal(params.has('account_exact'),false); assert.equal(params.has('counter_exact'),false);
  assert.equal(h.element('fAccount').value,'NOT-SUBMITTED'); assert.equal(h.element('fKw').value,'editing');
  assert.deepEqual(rowIds(h),['SYN-FLOW-B'],'the earlier exact response cannot replace the new result');
});

test('account view-flows owns its target query while the same-case home refresh settles', async t => {
  const h = accountReturnHarness(); await h.load();
  h.input('fAccount', '000A'); h.context.bindFlowAccount(h.element('fAccount'),'SYN-A');
  h.input('fCounter', '000C'); h.context.bindFlowAccount(h.element('fCounter'),'SYN-C');
  await h.context.doSearch(1);
  assert.deepEqual(rowIds(h), ['SYN-FLOW-A']);
  let collapsed=true;
  h.element('workspace').fundsWorkspaceShell={setSidebarCollapsed: value=>{collapsed=value;}};
  h.element('tab-search').style.display='none';h.element('tab-batches').style.display='flex';
  const navigation = h.installNavigation(); navigation.show('accounts');
  const returning = deferred(), target = deferred();
  t.after(() => { returning.resolve(); target.resolve(); });
  h.beforeRequest(request => {
    const url = new URL(request.path, 'http://synthetic.local/');
    if (url.pathname === '/api/stats') return returning.promise;
    if (url.pathname === '/api/flows' && url.searchParams.get('account') === 'SYN-B') return target.promise;
  });
  const start = h.requests.length;
  const pending = h.receive(h.accountRequest('view-synthetic-b', { action: 'view-flows', account: 'SYN-B' }));
  await flush();
  // On the baseline B is already pending here. Releasing home stats/graph
  // lets its refresh of applied A finish before B's response is allowed back.
  returning.resolve(); await flush();
  assert.equal(flowQueries(h, start).filter(url => url.searchParams.get('account') === 'SYN-B').length, 1);
  target.resolve(); await pending; await flush();
  assert.equal(h.posts.find(item => item.message.requestId === 'view-synthetic-b')?.message.ok, true);
  const queries = flowQueries(h, start).map(url => url.search);
  assert.deepEqual(rowIds(h), ['SYN-FLOW-B'], `the requested account owns the final rows; queries: ${JSON.stringify(queries)}`);
  assert.equal(h.state.search.total, 1);
  assert.equal(h.element('fAccount').value, 'SYN-B');
  assert.equal(collapsed,false); assert.equal(h.element('tab-search').style.display,'');
  assert.equal(h.element('tab-batches').style.display,'none');
  assert.equal(flowQueries(h,start)[0].searchParams.has('counter_exact'),false);
  assert.equal(h.element('fCounter').dataset.exactValue,'');
  assert.equal(queries.length, 1, 'returning home must not add a second table-query owner');
  assert.equal(flowQueries(h, start)[0].searchParams.get('account_exact'), '1');
  assert.ok(h.requests.every(request => request.method === 'GET'));
});

for (const slow of ['graph','flows']) test(`account navigation binds to the returning graph revision and can continue with a slow ${slow} read`, async t => {
  const h=accountReturnHarness(), graph=h.authorities.get('1:0');
  const [a,b]=h.flowAuthorities.get('1:0');
  h.flowAuthorities.set('1:0',[a,...Array.from({length:55},(_,i)=>({...b,id:'B-'+i}))]);
  graph.resolution_revision='a'.repeat(64); await h.load();
  h.input('fAccount','A-display'); h.context.bindFlowAccount(h.element('fAccount'),'SYN-A');
  await h.context.doSearch(1); assert.deepEqual(rowIds(h),['SYN-FLOW-A']);
  h.installNavigation().show('accounts');
  graph.resolution_revision='b'.repeat(64);
  const gate=deferred(); t.after(()=>gate.resolve());
  h.beforeRequest(request=>{
    if (request.path.startsWith('/api/'+slow+'?')) return gate.promise;
  });
  const start=h.requests.length;
  const task=h.receive(h.accountRequest('changed-while-away',{action:'view-flows',account:'SYN-B'}));
  await flush();
  if (slow==='graph') assert.equal(flowQueries(h,start).length,0, 'an old graph cannot start the B query');
  gate.resolve(); await task; await flush();
  assert.equal(h.posts.find(item=>item.message.requestId==='changed-while-away')?.message.ok,true);
  assert.equal(h.element('fAccount').dataset.exactRevision,graph.resolution_revision);
  assert.equal(h.element('resultInfo').hidden,true);
  assert.equal(h.rows().length,50); assert.equal(rowIds(h)[0],'B-0');
  const viewport=h.element('flowTableScroll');
  viewport.scrollHeight=viewport.clientHeight;
  viewport.dispatchEvent({type:'wheel',deltaX:0,deltaY:100}); await flush();
  assert.equal(h.rows().length,55); assert.equal(rowIds(h).at(-1),'B-54');
  const queries=flowQueries(h,start);
  assert.deepEqual(queries.map(url=>url.searchParams.get('page')),['1','2']);
  assert.ok(queries.every(url=>url.searchParams.get('account')==='SYN-B' && url.searchParams.get('account_exact')==='1'));
});

for (const interruption of ['draft','search','canvas']) test(`a late account handoff cannot overwrite a newer ${interruption}`, async t => {
  const h=accountReturnHarness(); await h.load();
  h.installNavigation().show('accounts');
  const gate=deferred(); t.after(()=>gate.resolve());
  h.beforeRequest(request=>{ if (request.path.startsWith('/api/graph?')) return gate.promise; });
  const start=h.requests.length;
  const task=h.receive(h.accountRequest('superseded',{action:'view-flows',account:'SYN-B'}));
  await flush();
  if (interruption==='canvas') h.switchCanvas(7);
  else {
    h.input('fAccount','SYN-A');
    if (interruption==='search') await h.context.doSearch(1);
  }
  gate.resolve(); await task; await flush();
  assert.equal(h.posts.find(item=>item.message.requestId==='superseded')?.message.ok,false);
  assert.ok(!flowQueries(h,start).some(url=>url.searchParams.get('account')==='SYN-B'));
  if (interruption!=='canvas') assert.equal(h.element('fAccount').value,'SYN-A');
});

for (const returnBeforeCommit of [false, true])
test('identity save refreshes the applied query with a separate unsubmitted draft when returning '
  + (returnBeforeCommit ? 'before commit' : 'after completion'), async t => {
  const h = accountReturnHarness(); await h.load();
  h.input('fAccount', oldIdentity); await h.context.doSearch(1);
  assert.deepEqual(rowIds(h), ['SYN-FLOW-A']);
  h.input('fAccount', 'SYN-UNSUBMITTED-DRAFT');
  const navigation = h.installNavigation(); navigation.show('accounts');
  const profile = deferred(); t.after(() => profile.resolve());
  if (returnBeforeCommit) h.beforeRequest(request => {
    if (request.path.startsWith('/api/account-registry/profile?')) return profile.promise;
  });
  const pending = h.receive(h.accountRequest('save-synthetic-identity', { action: 'mutate',
    mutation: { kind: 'identity-set', account: 'SYN-A', idNo: newIdentity } }));
  await flush();
  if (returnBeforeCommit) {
    assert.equal(h.accountFacts.get('1:SYN-A').id_no, oldIdentity, 'the pause precedes the identity commit');
    assert.equal(h.requests.filter(request => request.method === 'POST').length, 0);
    navigation.show('home'); await flush();
    assert.deepEqual(rowIds(h), ['SYN-FLOW-A'], 'the home read still sees the old identity before the commit');
    assert.equal(flowQueries(h).at(-1).searchParams.get('entity'), oldIdentity);
    profile.resolve();
  }
  await pending;
  if (!returnBeforeCommit) { navigation.show('home'); await flush(); }
  assert.equal(h.posts.find(item => item.message.requestId === 'save-synthetic-identity')?.message.ok, true);
  assert.equal(h.accountFacts.get('1:SYN-A').id_no, newIdentity);
  assert.equal(h.requests.filter(request => request.method === 'POST').length, 1);
  assert.equal(h.element('fAccount').value, 'SYN-UNSUBMITTED-DRAFT', 'authoritative refresh keeps the editable draft');
  assert.deepEqual(rowIds(h), [], 'the previously applied old identity no longer matches after the acknowledged commit');
  assert.equal(h.state.search.total, 0);
  const writeIndex = h.requests.findIndex(request => request.method === 'POST');
  const afterCommit = flowQueries(h, writeIndex + 1);
  assert.ok(afterCommit.length > 0, 'completion must reread table authority after the write');
  assert.ok(afterCommit.every(url => url.searchParams.get('entity') === oldIdentity), 'refresh owns the applied condition, not the unsubmitted draft');
  await h.context.doSearch(1, { refresh: true });
  assert.equal(flowQueries(h).at(-1).searchParams.get('entity'), oldIdentity);
  assert.deepEqual(rowIds(h), []);
});

test('identity publication preserves a newer pending first-page query and its separate draft', async t => {
  const h = accountReturnHarness(), original = h.flowAuthorities.get('1:0');
  const aRows = Array.from({ length: 51 }, (_, index) => ({ ...original[0], id: 'SYN-A-' + (index + 1) }));
  h.flowAuthorities.set('1:0', [...aRows, original[1]]);
  const graph = h.authorities.get('1:0'); graph.tracked_ids = [...aRows.map(row => row.id), original[1].id];
  graph.edges[0].ids = aRows.map(row => row.id); graph.edges[0].amount = '51.51';
  await h.load(); h.input('fAccount', oldIdentity); await h.context.doSearch(2);
  assert.deepEqual(rowIds(h), ['SYN-A-51']); assert.equal(h.state.search.page, 2);
  const navigation = h.installNavigation(); navigation.show('accounts');
  const profile = deferred(), bQuery = deferred();
  t.after(() => { profile.resolve(); bQuery.resolve(); });
  h.beforeRequest(request => {
    const url = new URL(request.path, 'http://synthetic.local/');
    if (url.pathname === '/api/account-registry/profile') return profile.promise;
    if (url.pathname === '/api/flows' && url.searchParams.get('entity') === 'SYN-B') return bQuery.promise;
  });
  const saving = h.receive(h.accountRequest('save-with-new-query', { action: 'mutate',
    mutation: { kind: 'identity-set', account: 'SYN-A', idNo: newIdentity } }));
  await flush(); assert.equal(h.requests.filter(request => request.method === 'POST').length, 0);
  navigation.show('home'); await flush();
  assert.deepEqual(rowIds(h), ['SYN-A-51']); assert.equal(h.state.search.page, 2);
  const queryStart = h.requests.length;
  h.input('fAccount', 'SYN-B'); const searching = h.element('btnSearch').onclick(); await flush();
  assert.equal(flowQueries(h, queryStart).length, 1, 'the user submitted B before the identity commit');
  h.input('fAccount', 'SYN-C');
  profile.resolve(); await flush();
  assert.equal(h.accountFacts.get('1:SYN-A').id_no, newIdentity);
  bQuery.resolve(); await Promise.all([saving, searching]); await flush();
  assert.equal(h.posts.find(item => item.message.requestId === 'save-with-new-query')?.message.ok, true);
  assert.deepEqual(rowIds(h), ['SYN-FLOW-B']); assert.equal(h.state.search.total, 1); assert.equal(h.state.search.page, 1);
  assert.equal(h.element('fAccount').value, 'SYN-C', 'publishing facts retains the unsubmitted C draft');
  assert.ok(flowQueries(h, queryStart).every(url => url.searchParams.get('entity') === 'SYN-B'
    && url.searchParams.get('page') === '1'), 'the new query owns both its parameters and first page');
  await h.context.doSearch(h.state.search.page, { refresh: true });
  assert.equal(flowQueries(h).at(-1).searchParams.get('entity'), 'SYN-B');
  assert.equal(flowQueries(h).at(-1).searchParams.get('page'), '1');
  assert.deepEqual(rowIds(h), ['SYN-FLOW-B']); assert.equal(h.element('fAccount').value, 'SYN-C');
});

test('a returning-home refresh cannot continue through a completed canvas switch', async t => {
  const h = accountReturnHarness(); await h.load(); await h.context.doSearch(1);
  const original = h.authorities.get('1:0');
  h.authorities.set('1:2', { nodes: original.nodes, edges: [original.edges[1]], tracked_ids: ['SYN-FLOW-B'] });
  h.flowAuthorities.set('1:2', h.flowAuthorities.get('1:0'));
  h.canvasLists.set('1', [{ id: 2, name: 'Synthetic named canvas' }]);
  h.installCanvases(); const navigation = h.installNavigation(); navigation.show('accounts');
  const stats = deferred(); t.after(() => stats.resolve());
  h.beforeRequest(request => { if (request.path.startsWith('/api/stats?')) return stats.promise; });
  const start = h.requests.length; navigation.show('home'); await flush();
  assert.equal(h.requests.slice(start).filter(request => request.path.startsWith('/api/stats?')).length, 1);
  const select = h.element('canvasSel'); select.value = '2'; await select.onchange({ target: select });
  assert.equal(h.state.canvasId, 2); assert.deepEqual([...h.state.tracked], ['SYN-FLOW-B']);
  assert.deepEqual(rowIds(h), ['SYN-FLOW-A', 'SYN-FLOW-B']); assert.equal(h.state.search.page, 1);
  const graphReads = () => h.requests.slice(start).filter(request => request.path.startsWith('/api/graph?'));
  assert.equal(graphReads().length, 1); assert.equal(flowQueries(h, start).length, 1);
  assert.equal(new URL(graphReads()[0].path, 'http://synthetic.local/').searchParams.get('canvas_id'), '2');
  assert.deepEqual(h.notices, [], 'the public canvas selector completes without an error');
  stats.resolve(); await flush();
  assert.equal(graphReads().length, 1, 'the old home refresh cannot reread the new canvas binding');
  assert.equal(flowQueries(h, start).length, 1, 'the old home refresh cannot consume another table refresh');
  assert.deepEqual([...h.state.tracked], ['SYN-FLOW-B']); assert.deepEqual(rowIds(h), ['SYN-FLOW-A', 'SYN-FLOW-B']);
  assert.ok(h.requests.every(request => request.method === 'GET'));
});


for(const revision of [null,'a'.repeat(64)])
test('same explicit resolution revision preserves a restored neighborhood: '+revision,async()=>{
  const h=harness(),graph={...data(),resolution_revision:revision};h.authorities.set('1:0',graph);await h.load();
  h.state.graphView.visibleIds=new Set(['node-a','node-b']);h.state.graphView.root='node-a';h.state.graphView.direction='in';
  h.state.graphSelection.rebind(['node-a']);h.setMatrix([2,0,0,0,2,0,91,72,1]);h.session.capture();
  h.state.graphView.visibleIds=null;h.state.graphView.root=null;h.setMatrix([1,0,0,0,1,0,4,5,1]);
  assert.equal(h.session.restore(),true);
  assert.deepEqual([...h.state.graphView.visibleIds],['node-a','node-b']);assert.equal(h.state.graphView.root,'node-a');
  assert.equal(h.state.graphView.direction,'in');assert.deepEqual([...h.state.graphSelection.ids],['node-a']);
  assert.deepEqual(h.matrix(),[2,0,0,0,2,0,91,72,1]);assert.ok(h.requests.every(request=>request.method==='GET'));
});
for(const kind of ['changed','unknown'])
test('a stale or unknown session neighborhood restores the complete fresh graph without guessing identity: '+kind,async()=>{
  const h=harness({legacyRevision:kind==='unknown'});
  h.authorities.set('1:0',{...data(),resolution_revision:'a'.repeat(64)});await h.load();
  h.state.graphView.visibleIds=new Set(['node-a','node-b']);h.state.graphView.root='node-a';
  h.state.graphSelection.rebind(['node-a']);h.setMatrix([2,0,0,0,2,0,91,72,1]);h.session.capture();
  const fresh={nodes:[{account:'node-c'},{account:'node-b'},{account:'unrelated-current'}],
    edges:[{source:'node-c',target:'node-b',amount:'1.01'}],tracked_ids:['flow-a'],resolution_revision:kind==='changed'?'b'.repeat(64):'a'.repeat(64)};
  h.authorities.set('1:0',fresh);await h.load();h.setMatrix([1,0,0,0,1,0,4,5,1]);
  assert.equal(h.session.restore(),true);
  assert.equal(h.state.graphView.visibleIds,null);assert.equal(h.state.graphView.root,null);
  assert.deepEqual([...h.state.graphSelection.ids],[]);assert.deepEqual(plain(h.state.lastGraph),fresh);
  assert.deepEqual(h.matrix(),[1,0,0,0,1,0,4,5,1],'stale partial-view camera is not reapplied');
  assert.ok(h.requests.every(request=>request.method==='GET'));
});

for(const revision of [null,'a'.repeat(64)])
test('same explicit revision preserves identity-only session filters and camera: '+revision,async()=>{
  const h=harness(),graph={...data(),resolution_revision:revision};h.authorities.set('1:0',graph);await h.load();
  h.state.graphView.visibleIds=null;h.state.graphView.root=null;
  h.state.presentation.onlyAccounts=['node-a','node-b'];h.state.presentation.hiddenAccounts=['node-b'];
  h.state.graphSelection.rebind(['node-a']);h.setMatrix([2,0,0,0,2,0,91,72,1]);h.session.capture();
  h.state.presentation=h.context.newGraphPresentation();h.setMatrix([1,0,0,0,1,0,4,5,1]);
  assert.equal(h.session.restore(),true);assert.equal(h.state.graphView.visibleIds,null);
  assert.deepEqual(plain(h.state.presentation.onlyAccounts),['node-a','node-b']);assert.deepEqual(plain(h.state.presentation.hiddenAccounts),['node-b']);
  assert.deepEqual(h.matrix(),[2,0,0,0,2,0,91,72,1]);assert.deepEqual([...h.state.graphSelection.ids],['node-a']);
  assert.ok(h.requests.every(request=>request.method==='GET'));
});
for(const kind of ['changed','unknown']) for(const mode of ['only','hidden'])
test('stale identity-only session filters restore the complete graph without old fact storage: '+kind+' '+mode,async()=>{
  const h=harness({legacyRevision:kind==='unknown'});h.authorities.set('1:0',{...data(),resolution_revision:'a'.repeat(64)});await h.load();
  h.state.graphView.visibleIds=null;h.state.graphView.root=null;
  h.state.presentation.onlyAccounts=mode==='only'?['node-a','node-b']:null;
  h.state.presentation.hiddenAccounts=mode==='hidden'?['node-a']:[];
  h.state.graphSelection.rebind(['node-a']);h.setMatrix([2,0,0,0,2,0,91,72,1]);h.session.capture();
  const fresh={nodes:[{account:'node-c'},{account:'node-b'},{account:'unrelated-current'}],
    edges:[{source:'node-c',target:'node-b',amount:'1.01'}],tracked_ids:['flow-a'],resolution_revision:kind==='changed'?'b'.repeat(64):'a'.repeat(64)};
  h.authorities.set('1:0',fresh);await h.load();h.setMatrix([1,0,0,0,1,0,4,5,1]);
  assert.equal(h.session.restore(),true);assert.equal(h.state.graphView.visibleIds,null);assert.equal(h.state.graphView.root,null);
  assert.equal(h.state.presentation.onlyAccounts,null);assert.deepEqual(plain(h.state.presentation.hiddenAccounts),[]);
  assert.deepEqual([...h.state.graphSelection.ids],[]);assert.deepEqual(plain(h.state.lastGraph),fresh);
  assert.deepEqual(h.matrix(),[1,0,0,0,1,0,4,5,1]);assert.ok(h.requests.every(request=>request.method==='GET'));
});

for (const revision of ['same','changed']) test('case round trip restores the submitted query separately from its draft: ' + revision, async () => {
  const h=accountReturnHarness(), graph=h.authorities.get('1:0');
  graph.resolution_revision='a'.repeat(64);
  h.authorities.set('2:0',data(['flow-b'])); await h.load();
  h.input('fAccount','SYN-B'); h.context.bindFlowAccount(h.element('fAccount'),'SYN-A');
  h.input('fKw','submitted'); await h.context.doSearch(1);
  h.input('fKw','draft-only'); h.input('fAccount','SYN-C');
  h.element('fTracked').checked=true; h.input('fTracked','on');
  await h.openCase(2); if (revision==='changed') graph.resolution_revision='b'.repeat(64);
  const start=h.requests.length;
  await h.openCase(1);
  const reads=flowQueries(h,start);
  assert.equal(reads.length,1);
  assert.equal(reads[0].searchParams.get('kw'),'submitted');
  assert.equal(reads[0].searchParams.has('tracked'),false);
  assert.equal(reads[0].searchParams.get('account'),revision==='same'?'SYN-A':null);
  assert.equal(reads[0].searchParams.get('entity'),revision==='changed'?'SYN-B':null);
  assert.equal(h.element('fKw').value,'draft-only'); assert.equal(h.element('fAccount').value,'SYN-C');
  assert.equal(h.element('fTracked').checked,true); assert.equal(h.element('queryState').textContent,'待查询');
  await h.context.doSearch(1);
  const applied=flowQueries(h,start).at(-1).searchParams;
  assert.equal(applied.get('kw'),'draft-only'); assert.equal(applied.get('tracked'),'1');
  assert.equal(applied.get('entity'),'SYN-C');
});

for (const next of ['refresh', 'case round trip', 'identity change']) test(
  'a failed first read preserves the submitted filters and separate draft through ' + next, async () => {
    const h = accountReturnHarness(), graph = h.authorities.get('1:0');
    graph.resolution_revision = 'a'.repeat(64);
    h.authorities.set('2:0', data(['other']));
    await h.load();
    h.input('fAccount', 'SYN-A'); h.context.bindFlowAccount(h.element('fAccount'), 'SYN-A');
    h.input('fKw', 'submitted'); await h.context.doSearch(1);
    assert.deepEqual(rowIds(h), ['SYN-FLOW-A']);
    h.input('fAccount', 'SYN-B'); h.input('fKw', 'draft-only');
    h.element('fTracked').checked = true; h.input('fTracked', 'on');
    await h.openCase(2);
    let fail = true;
    h.beforeRequest(request => {
      if (fail && request.path.startsWith('/api/flows?')) { fail = false; throw Error('synthetic offline'); }
    });
    const start = h.requests.length;
    await h.openCase(1);
    assert.equal(flowQueries(h, start)[0].searchParams.get('kw'), 'submitted');
    assert.match(h.element('resultInfo').textContent, /查询失败/);
    assert.deepEqual(rowIds(h), []);
    if (next === 'case round trip') {
      await h.openCase(2);
      const other = flowQueries(h, start).at(-1).searchParams;
      assert.equal(other.get('case_id'), '2');
      for (const key of ['kw', 'account', 'entity', 'tracked']) assert.equal(other.has(key), false);
      await h.openCase(1);
    } else {
      if (next === 'identity change') graph.resolution_revision = 'b'.repeat(64);
      await h.context.refreshAll();
    }
    const reads = flowQueries(h, start).filter(url => url.searchParams.get('case_id') === '1');
    assert.equal(reads.length, 2);
    const restored = reads[1].searchParams;
    assert.equal(restored.get('kw'), 'submitted');
    assert.equal(restored.has('tracked'), false);
    assert.equal(restored.get(next === 'identity change' ? 'entity' : 'account'), 'SYN-A');
    assert.equal(restored.has('account_exact'), next !== 'identity change');
    assert.deepEqual(rowIds(h), ['SYN-FLOW-A']);
    assert.equal(h.element('fKw').value, 'draft-only');
    assert.equal(h.element('fAccount').value, 'SYN-B');
    assert.equal(h.element('fTracked').checked, true);
    assert.equal(h.element('queryState').textContent, '待查询');
    await h.context.doSearch(1);
    await h.context.refreshAll();
    assert.deepEqual(rowIds(h), ['SYN-FLOW-B']);
    assert.equal(flowQueries(h, start).at(-1).searchParams.get('kw'), 'draft-only');
    assert.equal(h.element('queryState').textContent, '已应用');
    assert.ok(h.requests.every(request => request.method === 'GET'));
  });

test('a draft left on a named canvas never becomes a query on return, including new edits while opening', async t => {
  const h=harness(), gate=deferred(); t.after(()=>gate.resolve());
  h.authorities.set('1:0',data()); h.authorities.set('1:7',data(['named'])); await h.load();
  h.switchCanvas(7); await h.load();
  h.input('fKw','never searched'); h.input('fName','restore draft');
  h.switchCanvas(0); await h.load();
  const read=h.context.loadGraph, start=h.requests.length;
  h.context.loadGraph=async(...args)=>{await gate.promise;return read(...args);};
  const returning=h.context.loadCanvas(7); await flush();
  h.input('fKw','edited while opening');gate.resolve();await returning;
  const reads=flowQueries(h,start);
  assert.equal(reads.length,1); assert.equal(reads[0].searchParams.has('kw'),false);
  assert.equal(reads[0].searchParams.has('name'),false);
  assert.equal(h.element('fKw').value,'edited while opening');
  assert.equal(h.element('fName').value,'restore draft');
  assert.equal(h.element('queryState').textContent,'待查询');
});

test('an in-flight submitted search survives a case switch without adopting a later edit or stale response', async t => {
  const h = accountReturnHarness(), gate = deferred(); t.after(()=>gate.resolve());
  h.authorities.set('2:0',data(['flow-b'])); await h.load();
  await h.context.doSearch(1);
  let delayed = true;
  h.beforeRequest(request => {
    if (delayed && request.path.startsWith('/api/flows?') && request.path.includes('kw=searched')) {
      delayed=false;return gate.promise;
    }
  });
  h.input('fKw','searched'); const reading=h.context.doSearch(1);await flush();
  assert.equal(delayed,false);
  h.input('fKw','not-submitted'); await h.openCase(2);
  const start=h.requests.length; await h.openCase(1);
  assert.deepEqual(flowQueries(h,start).map(url=>url.searchParams.get('kw')),['searched']);
  assert.equal(h.element('fKw').value,'not-submitted');
  const fresh = rowIds(h); gate.resolve(); assert.equal(await reading,false);
  assert.deepEqual(rowIds(h),fresh); assert.equal(h.element('queryState').textContent,'待查询');
});

test('work made since the session draft was captured is neither hidden nor written over by it', async () => {
  const h = harness({ canvasDrafts: true }); h.authorities.set('1:0', data()); h.authorities.set('2:0', data(['flow-b'])); await h.load();
  const notes = () => plain(h.state.presentation.annotations.map(item => item.text));
  const kept = () => h.authorities.get('1:0').canvas_draft.draft;
  h.state.positions = { 'node-a': { x: 1, y: 2 }, 'node-b': { x: 3, y: 4 } };
  h.state.presentation = h.context.newGraphPresentation({ hiddenAccounts: ['node-b'] });
  await h.openCase(2); await h.openCase(1);
  h.state.presentation = h.context.newGraphPresentation({ ...h.state.presentation, annotations: [{ id: 'node-a', text: 'SYN later' }] });
  h.state.positions['node-a'] = { x: 50, y: 2 };
  h.context.window.FundsCanvasDrafts.save();
  // The screen is being read again when the case is left: nothing is captured for the session.
  h.state.graphLoading = true; await h.openCase(2); await h.openCase(1); await flush();
  assert.deepEqual([notes(), plain(h.state.presentation.hiddenAccounts), h.state.positions['node-a'].x], [['SYN later'], ['node-b'], 50]);
  h.context.window.FundsCanvasDrafts.save(); await flush();
  assert.deepEqual([kept().work.annotations.length, kept().positions['node-a'][0]], [1, 50]);
});
