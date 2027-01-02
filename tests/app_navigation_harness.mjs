import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';

const source = readFileSync(new URL('../static/app-navigation.js', import.meta.url), 'utf8');
const imports = readFileSync(new URL('../static/import-workflow.js', import.meta.url), 'utf8');
const plain = value => JSON.parse(JSON.stringify(value));
const flush = () => new Promise(resolve => setImmediate(resolve));
function deferred() {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  return { promise, resolve };
}

function harness(startup = {}) {
  const callbacks = new Map(), elements = new Map(), posts = [], calls = { refreshCases: 0, open: [], capture: 0, refresh: 0, camera: 0, dialog: [], click: [], loads: [], withWrites: 0, writes: [], canvasLists: 0,
    feedback: [], feedbackTasks: [], feedbackSync: 0, feedbackDispose: 0, feedbackBindings: [], feedbackDetached: [], modal: [],
    ledgerResets: [] };
  let feedbackOptions;
  const origin = 'http://synthetic.local', state = { caseId: 1, caseGeneration: 1, canvasId: 0, canvasGeneration: 1,
    graphLoading: false, graphView: { exportDepth: 0 },
    cases: [{ id: 1, name: 'Synthetic A' }, { id: 2, name: 'Synthetic B' }], graphFacts: 'initial',
    graphCamera: { resize() { calls.camera++; } } };
  let caseRead = async () => state.cases, caseOpen = async () => true, freshRead = async () => { state.graphFacts = 'fresh'; }, srcWrites = 0;
  function element(id) {
    if (elements.has(id)) return elements.get(id);
    const attributes = new Map(), classes = new Set(), listeners = new Map();
    const node = { id, inert: false, hidden: false, dataset: {},
      classList: { toggle(name, on) { if (on) classes.add(name); else classes.delete(name); }, contains: name => classes.has(name) },
      setAttribute(name, value) { attributes.set(name, String(value)); },
      getAttribute: name => attributes.get(name) ?? null, removeAttribute(name) { attributes.delete(name); },
      addEventListener(type, callback, options) { const list = listeners.get(type) || []; list.push({ callback, once: !!options?.once }); listeners.set(type, list); },
      async fire(type) {
        const list = [...(listeners.get(type) || [])];
        listeners.set(type, list.filter(item => !item.once));
        await Promise.all(list.map(item => item.callback({ type, target: node, preventDefault() {} })));
      },
      click() { calls.click.push(id); this.onclick?.(); }, showModal() { calls.dialog.push(id); }, close() {},
    };
    elements.set(id, node); return node;
  }
  const frame = element('casesFrame'), analysis = element('analysisFrame'), graph = element('graphPage');
  Object.defineProperty(frame, 'src', { set(value) { srcWrites++; frame.setAttribute('src', value); }, get: () => frame.getAttribute('src') });
  Object.defineProperty(analysis, 'src', { set(value) { analysis.setAttribute('src', value); }, get: () => analysis.getAttribute('src') });
  for (const [target, node] of [['workspace', frame], ['analysis', analysis]]) {
    node.contentWindow = {
      postMessage(message, targetOrigin) { posts.push({ message: plain(message), targetOrigin, target }); } };
    // A navigation replaces the document even when its WindowProxy stays put.
    node.contentDocument = {};
    node.reload = () => { node.contentDocument = {}; return node.fire('load'); };
  }
  const nav = ['home', 'cases', 'accounts', 'analysis'].map(page => { const node = element('nav-' + page); node.dataset.navPage = page; return node; });
  const algorithm = element('pathsLink'); algorithm.dataset.analysisAlgorithm = 'paths';
  const document = {
    querySelector(selector) {
      if (selector.startsWith('#')) return element(selector.slice(1));
      if (selector === '[data-nav-page="cases"]') return nav[1];
      if (selector === '[data-feedback-host="static"]') return null;
      throw new Error(`Unexpected selector ${selector}`);
    },
    querySelectorAll: selector => selector === '[data-nav-page]' ? nav :
      selector === '#analysisLink,[data-analysis-algorithm]' ? [algorithm, element('analysisLink')] : [],
  };
  const location = { origin, href: origin + '/' };
  const sandbox = { state, document, location, URL, AbortController, setTimeout: (fn, ms) => setTimeout(fn, ms).unref(), clearTimeout, requestAnimationFrame: callback => callback(),
    CustomEvent: class { constructor(type, options = {}) { this.type = type; this.detail = options.detail; } },
    history: { replaceState(_state, _unused, url) { location.href = String(url); } },
    window: { ...startup, addEventListener(type, callback) { const list = callbacks.get(type) || []; list.push(callback); callbacks.set(type, list); },
      dispatchEvent(event) { for (const callback of callbacks.get(event.type) || []) callback(event); return true; },
      FundsWorkspaceSession: { capture() { calls.capture++; }, retainedCaseIds: () => ['1'] },
      FundsFeedback: { bind(scope) { calls.feedbackBindings.push(plain(scope)); }, task(value) { calls.feedbackTasks.push(value); }, setModalBlocked(open) { calls.modal.push(open); } },
      FundsFeedbackWorkspace: { create(options) { feedbackOptions = options; return {
        sync() { calls.feedbackSync++; }, dispose() { calls.feedbackDispose++; },
        receive(event, target) { calls.feedback.push({ event: plain(event), target }); },
        detachSource(target) { calls.feedbackDetached.push(target); },
      }; } } },
    caseContext: () => ({ caseId: state.caseId, generation: state.caseGeneration, canvasId: state.canvasId, canvasGeneration: state.canvasGeneration }),
    async refreshManagedCases() { calls.refreshCases++; return caseRead(); },
    async openManagedCase(id, context) {
      calls.open.push({ id, context: plain(context) }); state.caseId = id; state.caseGeneration++;
      // selectCase's real adapter publishes this synchronously as it changes
      // the feedback binding, before its asynchronous load tail completes.
      await emit('funds:feedback-binding'); return caseOpen(id, context);
    },
    withdrawFirstScreen() { state.screenRefreshRequired = true; state.graphFacts = null; },
    async refreshAll() { calls.refresh++; await freshRead(); delete state.screenRefreshRequired; },
    resetTrialLedgerLookup(resetFields) { calls.ledgerResets.push(resetFields); },
    caseWorkspace: { open(trigger) { calls.dialog.push(trigger.id); }, status: () => ({ pending: false }) },
    exportWorkspace: { status: () => ({ pending: false }) }, batchView: { deleting: false }, accountDataWrites: new Set(), nodeWrites: new Map(),
    pcState: { binding: null }, nodeConfirmation: false, nodeWorkspace: { confirming: false }, cancelAnnotationDrag: false, layoutJob: null,
    isCurrentCase: (binding, canvas = true) => String(binding.caseId) === String(state.caseId) && binding.generation === state.caseGeneration
      && (!canvas || String(binding.canvasId) === String(state.canvasId) && binding.canvasGeneration === state.canvasGeneration),
    async loadCanvas(id) { calls.loads.push(String(id)); state.canvasId = Number(id); state.canvasGeneration++; },
    async refreshCanvasList() { calls.canvasLists++; },
    async caseRequest(path, options) { calls.writes.push({ path, options }); return { id: '9' }; }, jsonOpts: value => ({ body: JSON.stringify(value) }),
    scheduleGraphViewport() {}, scheduleGraphLabels() {}, toast() {},
  };
  sandbox.window.FundsImportWorkflow = { canWrite: async () => true };
  sandbox.window.FundsCanvasActions = { status: () => ({ pending: false, unknown: false }), blocked: () => false,
    async withWrite(_binding, action) { calls.withWrites++; return action(); } };
  vm.runInNewContext(source, sandbox, { filename: 'app-navigation.js' });
  for (const ready of callbacks.get('DOMContentLoaded') || []) ready();
  const request = (overrides = {}) => ({ channel: 'fundstrace:workspace', version: 1, type: 'request',
    requestId: 'request-1', caseId: String(state.caseId), generation: state.caseGeneration,
    action: 'select-case', payload: { caseId: '2' }, ...overrides });
  async function receive(message, overrides = {}) {
    const event = { origin, source: frame.contentWindow, data: message, ...overrides };
    await Promise.all((callbacks.get('message') || []).map(callback => callback(event)));
  }
  async function emit(type, event = {}) { await Promise.all((callbacks.get(type) || []).map(callback => callback({ type, ...event }))); }
  return { emitReady: () => { for (const ready of callbacks.get('DOMContentLoaded') || []) ready(); }, calls, posts, state, frame, analysis, graph, nav, request, receive, emit, element, sandbox, feedbackOptions,
    navigation: sandbox.window.FundsAppNavigation, srcWrites: () => srcWrites,
    ready: (instanceId = 'workspace-document-1', target = frame) => receive({ channel: 'fundstrace:workspace', version: 1, type: 'ready', instanceId }, { source: target.contentWindow }),
    caseRead(fn) { caseRead = fn; }, openRead(fn) { caseOpen = fn; }, freshRead(fn) { freshRead = fn; },
  };
}

test('a shortcut waits for the analysis handshake and is consumed once by its case, never by a later load', async () => {
  const h = harness();
  const sent = () => h.posts.filter(item => item.target === 'analysis' && item.message.type === 'algorithm').map(item => item.message);
  await h.element('pathsLink').fire('click');
  await h.analysis.fire('load');
  assert.deepEqual(sent(), []);
  await h.ready('analysis-synthetic-1', h.analysis);
  assert.deepEqual(sent().map(({algorithm, caseId, generation, revision}) => [algorithm,caseId,generation,revision]), [['paths','1',1,0]]);
  h.navigation.show('home');
  await h.element('pathsLink').fire('click');
  assert.equal(sent().length, 2);
  await h.analysis.fire('load');
  await h.ready('analysis-synthetic-2', h.analysis);
  assert.equal(sent().length, 2);
});

test('abandoning analysis or rebinding the same case cancels a pending algorithm selection', async () => {
  for (const change of ['navigate','rebind']) {
    const h = harness();
    await h.element('pathsLink').fire('click');
    if (change === 'navigate') { h.navigation.show('home'); h.navigation.show('analysis'); }
    else { h.state.caseGeneration++; h.navigation.sync(); }
    await h.analysis.fire('load'); await h.ready('analysis-synthetic-3', h.analysis);
    assert.ok(!h.posts.some(item => item.message.type === 'algorithm'), change);
  }
});

test('same-origin direct iframe request selects a verified case through the owning host', async () => {
  const h = harness(); await h.ready(); await h.receive(h.request());
  assert.equal(h.calls.refreshCases, 1);
  assert.deepEqual(h.calls.open, [{ id: 2, context: { caseId: 1, generation: 1, canvasId: 0, canvasGeneration: 1 } }]);
  assert.equal(h.state.caseId, 2);
  assert.ok(h.posts.some(item => item.message.type === 'context' && item.message.caseId === '2' && item.message.generation === 2));
  assert.ok(h.posts.some(item => item.message.type === 'result' && item.message.requestId === 'request-1' && item.message.ok === true));
  assert.ok(h.posts.every(item => item.targetOrigin === 'http://synthetic.local'));
});

for (const change of ['case','document','cancel']) test(`source-copy ${change} revocation prevents a late native open`, async () => {
  const h = harness(), gate = deferred(), opened = [], released = [];
  h.sandbox.window.FundsDesktopSources = { prepare: () => gate.promise, perform: async value => opened.push(value), release: async value => released.push(value) };
  await h.ready();
  const request = h.request({requestId:'source-request',instanceId:'workspace-document-1',action:'source-copy',payload:{sourceId:'0123456789ab',action:'open'}});
  const pending = h.receive(request); await flush();
  if (change === 'case') h.state.caseGeneration++;
  else if (change === 'document') await h.ready('workspace-document-2');
  else await h.receive({...request,type:'source-copy-cancel'});
  gate.resolve({ticket:'opaque',icon:'data:image/png;base64,AA=='}); await pending;
  assert.deepEqual(opened, []); assert.deepEqual(released, ['opaque']);
  assert.equal(h.posts.find(item => item.message.type === 'result' && item.message.requestId === 'source-request').message.ok, false);
});
test('source-copy requires the current document and passes only registered IDs to native Main', async () => {
  const h = harness(), prepared = [], opened = [];
  h.sandbox.window.FundsDesktopSources = {prepare:async value => {prepared.push(plain(value));return {ticket:'opaque',icon:'data:image/png;base64,AA=='};},perform:async value=>opened.push(plain(value)),release:async()=>{}};
  await h.ready();
  const payload = {sourceId:'0123456789ab',action:'reveal',path:'/untrusted'};
  await h.receive(h.request({requestId:'wrong-instance',instanceId:'old-document',action:'source-copy',payload}));
  assert.deepEqual(prepared, []);
  await h.receive(h.request({requestId:'source-valid',instanceId:'workspace-document-1',action:'source-copy',payload}));
  assert.deepEqual(prepared, [{caseId:'1',sourceId:'0123456789ab'}]); assert.deepEqual(opened, [{ticket:'opaque',action:'reveal'}]);
  assert.equal(h.posts.find(item=>item.message.requestId==='source-valid').message.icon,'data:image/png;base64,AA==');
});

test('bad origin/source/channel/version and unknown actions cannot execute host operations', async () => {
  const h = harness(); await h.ready();
  await h.receive(h.request({ requestId: 'bad-origin' }), { origin: 'https://untrusted.example' });
  await h.receive(h.request({ requestId: 'bad-source' }), { source: {} });
  for (const overrides of [
    { requestId: 'bad-channel', channel: 'different-channel' },
    { requestId: 'bad-version', version: 2 },
    { requestId: 'bad-action', action: 'run-command' },
    { requestId: 'bad-case-action', action: 'case-action', payload: { action: 'run-command' } },
    { requestId: 123 }, { requestId: 'x'.repeat(161) },
  ]) await h.receive(h.request(overrides));
  assert.equal(h.calls.refreshCases, 0); assert.deepEqual(h.calls.open, []);
  assert.deepEqual(h.calls.dialog, []); assert.deepEqual(h.calls.click, []); assert.equal(h.calls.refresh, 0);
  assert.equal(h.state.caseId, 1);
});

test('replayed request IDs never repeat an in-flight or completed case selection', async () => {
  const h = harness(), gate = deferred(); await h.ready(); h.caseRead(() => gate.promise);
  const message = h.request(), first = h.receive(message); await flush();
  await h.receive(message); assert.equal(h.calls.refreshCases, 1); assert.deepEqual(h.calls.open, []);
  gate.resolve(h.state.cases); await first;
  await h.receive(message);
  assert.equal(h.calls.refreshCases, 1); assert.equal(h.calls.open.length, 1);
  assert.equal(h.posts.filter(item => item.message.type === 'result' && item.message.requestId === message.requestId).length, 1);
});

test('binding changes during the awaited case list reject the old iframe selection', async () => {
  const h = harness(), gate = deferred(); await h.ready(); h.caseRead(() => gate.promise);
  const pending = h.receive(h.request()); await flush();
  h.state.caseGeneration++; gate.resolve(h.state.cases); await pending;
  assert.deepEqual(h.calls.open, []); assert.equal(h.state.caseId, 1);
  const reply = h.posts.find(item => item.message.type === 'result');
  assert.equal(reply.message.ok, false); assert.match(reply.message.error, /案件已变化/);
});

test('home/cases navigation preserves the iframe and graph while refreshing return-home facts', async () => {
  const h = harness(); const graph = h.graph, frame = h.frame;
  h.navigation.show('cases'); assert.equal(graph.inert, true); assert.equal(frame.hidden, false);
  assert.equal(h.srcWrites(), 1); assert.match(frame.src, /embedded=1&surface=cases&case_id=1/);
  h.navigation.show('home'); await flush();
  assert.equal(graph.inert, false); assert.equal(frame.hidden, true); assert.equal(h.calls.refresh, 1);
  assert.equal(h.state.graphFacts, 'fresh');
  h.navigation.show('cases'); h.navigation.show('cases');
  assert.equal(h.frame, frame); assert.equal(h.graph, graph); assert.equal(h.srcWrites(), 1);
  assert.equal(h.calls.capture, 2); assert.equal(h.calls.refresh, 1);
  assert.equal(h.nav[1].getAttribute('aria-current'), 'page');
});

test('only the first requested frame may replace the inert previous page', async () => {
  const h = harness(), show = h.navigation.show;
  show('cases');
  assert.ok(h.graph.inert && h.graph.classList.contains('page-outgoing'));
  assert.ok(h.frame.classList.contains('page-incoming'));
  show('analysis');
  await h.ready();
  assert.ok(h.analysis.classList.contains('page-incoming'), 'late workspace handshake');
  assert.ok(h.graph.classList.contains('page-outgoing'));
  await h.ready('analysis-document-1', h.analysis);
  assert.ok(!h.analysis.classList.contains('page-incoming'));
  assert.ok(h.graph.inert && !h.graph.classList.contains('page-outgoing'));
  show('accounts');
  assert.ok(!h.frame.classList.contains('page-incoming'), 'warm navigation');
  show('home');
  assert.equal(h.graph.inert, false);
});

test('case changes and rapid returns release the old surface while a frame loads', async () => {
  const h = harness();
  h.navigation.show('cases');
  await h.ready();
  h.navigation.show('analysis');
  assert.ok(h.frame.inert && h.frame.classList.contains('page-outgoing'));
  await h.emit('funds:feedback-binding');
  assert.ok(!h.frame.inert && !h.frame.classList.contains('page-outgoing'));
  h.navigation.show('home');
  await h.ready('analysis-document-1',h.analysis);
  assert.ok(!h.graph.inert && h.analysis.hidden);
});

test('a ready page is uncovered while the window paints no frames', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const h = harness(); h.sandbox.requestAnimationFrame = () => 0; // Minimised, locked or covered window.
  h.sandbox.setTimeout = setTimeout; h.sandbox.clearTimeout = clearTimeout;
  h.navigation.show('cases'); await h.ready();
  t.mock.timers.tick(1000);
  assert.ok(!h.frame.classList.contains('page-incoming'));
  assert.equal(h.element('pageOpening').hidden, true);
  assert.equal(h.graph.classList.contains('page-outgoing'), false);
});

test('a slow first page stays covered until its own ready or a return home', async () => {
  const h = harness(), status = h.element('pageOpening');
  let expire;
  h.sandbox.setTimeout = fn => { expire = fn; };
  h.navigation.show('analysis');
  expire();
  assert.equal(status.hidden, false);
  assert.equal(status.getAttribute('data-slow'), '');
  assert.ok(h.analysis.classList.contains('page-incoming'));
  h.navigation.show('home');
  assert.equal(status.hidden, true);
  assert.equal(h.graph.inert, false);
  h.navigation.show('cases');
  await h.ready();
  assert.equal(status.hidden, true);
  assert.equal(status.getAttribute('data-slow'), null);
});

test('only explicit supported case actions reach the existing action UI', async () => {
  const h = harness(); await h.ready();
  await h.receive(h.request({ requestId: 'export', action: 'case-action', payload: { action: 'export' } }));
  assert.deepEqual(h.calls.dialog, ['nav-cases']); assert.deepEqual(h.calls.click, ['btnExportCase']);
  await h.receive(h.request({ requestId: 'old-binding', generation: 0, action: 'case-action', payload: { action: 'delete' } }));
  assert.deepEqual(h.calls.click, ['btnExportCase']);
  assert.equal(h.calls.refreshCases, 0); assert.deepEqual(h.calls.open, []);
});

const replyFor = (h, id) => h.posts.findLast(item => item.message.type === 'result' && item.message.requestId === id)?.message;
const contexts = h => h.posts.filter(item => item.message.type === 'context').map(item => item.message);
const trackPayload = { name: 'SYN tracked canvas', flow_ids: ['71'], snapshot: {} };

for (const [action, button] of [['export', 'btnExportCase'], ['delete', 'btnDelCase']]) {
  test(`embedded ${action} reads case stats before opening the existing dialog`, async () => {
    const h = harness(), stats = deferred(), summaries = [];
    h.state.caseId = 2;
    h.navigation.show('cases'); await h.ready();
    h.state.stats = { flows: 1, accounts: 2 };
    let reads = 0;
    h.sandbox.refreshStats = async () => { reads++; h.state.stats = await stats.promise; };
    h.element(button).onclick = () => summaries.push(h.state.stats);
    const id = `${action}-with-stats`;
    const pending = h.receive(h.request({ requestId: id, action: 'case-action', payload: { action } })); await flush();
    assert.equal(reads, 1);
    assert.deepEqual(h.calls.dialog, []); assert.deepEqual(h.calls.click, []);
    assert.equal(replyFor(h, id), undefined);
    stats.resolve({ flows: 3, accounts: 4 }); await pending;
    assert.deepEqual(h.calls.dialog, ['nav-cases']); assert.deepEqual(h.calls.click, [button]);
    assert.deepEqual(summaries, [{ flows: 3, accounts: 4 }]);
    assert.equal(replyFor(h, id).ok, true);
    assert.equal(h.calls.refresh, 0); assert.deepEqual(h.calls.loads, []);
  });
}

test('embedded case package import opens without loading current case stats', async () => {
  const h = harness(); h.navigation.show('cases'); await h.ready();
  h.sandbox.refreshStats = () => assert.fail('case package import needs no case stats');
  await h.receive(h.request({ requestId: 'case-package', action: 'case-action', payload: { action: 'import' } }));
  assert.deepEqual(h.calls.click, ['btnImportCase']);
  assert.equal(replyFor(h, 'case-package').ok, true);
});

for (const change of ['binding change', 'page change', 'pending selection']) {
  test(`embedded delete abandons the dialog when case stats return after a ${change}`, async () => {
    const h = harness(), stats = deferred(), selection = deferred();
    h.state.caseId = 2;
    h.navigation.show('cases'); await h.ready(); h.sandbox.refreshStats = () => stats.promise;
    const id = 'delete-away';
    const pending = h.receive(h.request({ requestId: id, action: 'case-action', payload: { action: 'delete' } })); await flush();
    let owner;
    if (change === 'binding change') h.state.caseGeneration++;
    else if (change === 'page change') h.navigation.show('analysis');
    else {
      h.caseRead(() => selection.promise);
      owner = h.receive(h.request({ requestId: 'select-away', payload: { caseId: '1' } })); await flush();
    }
    stats.resolve(); await pending;
    assert.deepEqual(h.calls.dialog, []); assert.deepEqual(h.calls.click, []);
    assert.equal(replyFor(h, id).ok, false);
    if (owner) { selection.resolve(h.state.cases); await owner; }
  });
}

test('embedded data changes invalidate the current case and defer workbench reads until it returns', async () => {
  const h = harness(), refresh = deferred();
  h.navigation.show('analysis'); await h.ready('analysis-document-1', h.analysis);
  h.navigation.show('cases'); await h.ready();
  h.freshRead(async () => { await refresh.promise; h.state.graphFacts = 'fresh'; });
  const change = { action: 'data-changed', payload: {} }, staleStart = h.posts.length;
  const revision = contexts(h).at(-1).revision;
  await h.receive(h.request({ ...change, requestId: 'stale-change', generation: 0 }));
  assert.equal(replyFor(h, 'stale-change').ok, false);
  assert.match(replyFor(h, 'stale-change').error, /案件已变化/);
  assert.deepEqual(h.posts.slice(staleStart).map(({ message }) => message.type), ['result']);
  assert.deepEqual(h.calls.ledgerResets, []);

  const start = h.posts.length;
  const pending = h.receive(h.request({ ...change, requestId: 'embedded-change' })); await flush();
  assert.deepEqual(h.calls.ledgerResets, [false], 'drop stale source results while preserving lookup inputs');
  assert.equal(h.calls.refresh, 0, 'the hidden workbench starts no refresh');
  assert.deepEqual(h.posts.slice(start).filter(({ message }) => message.type === 'data-changed')
    .map(({ target, message }) => [target, message.caseId, message.generation]), [['workspace', '1', 1], ['analysis', '1', 1]]);
  assert.equal(contexts(h).at(-1).revision, revision + 1);
  assert.equal(replyFor(h, 'embedded-change')?.ok, true);
  await pending;

  h.navigation.show('home'); h.navigation.show('home');
  assert.equal(h.calls.refresh, 1);
  assert.equal(h.state.graphFacts, null, 'a pending replacement has no authority to display retired rows');
  refresh.resolve(); await flush();
  assert.equal(h.state.graphFacts, 'fresh');
  assert.equal(h.calls.refresh, 1);
});

test('a non-owner data refresh cannot unlock a pending selection, including an evicted reused request ID', async () => {
  for (const reuse of [false, true]) {
    const h = harness(), refresh = deferred(), selected = deferred(); await h.ready(); h.freshRead(() => refresh.promise);
    const id = reuse ? 'shared-id' : 'data-change', data = h.receive(h.request({ requestId: id, action: 'data-changed', payload: {} })); await flush();
    assert.equal(h.calls.refresh, 1, 'the visible workbench refreshes immediately');
    assert.equal(replyFor(h, id), undefined, 'the visible workbench waits for the refresh before acknowledging');
    if (reuse) for (let index = 0; index < 2049; index++) await h.receive(h.request({ requestId: `evict-${index}`, action: 'case-action', payload: { action: 'export' } }));
    h.caseRead(() => selected.promise);
    const ownerId = reuse ? id : 'select-owner', owner = h.receive(h.request({ requestId: ownerId })); await flush();
    await h.receive(h.request({ requestId: 'before-data-end', action: 'open-graph', payload: {} }));
    assert.equal(replyFor(h, 'before-data-end').ok, false); const start = h.posts.length;
    refresh.resolve(); await data;
    assert.equal(replyFor(h, id).ok, true);
    await h.receive(h.request({ requestId: 'after-data-end', action: 'open-graph', payload: {} }));
    assert.equal(replyFor(h, 'after-data-end').ok, false, 'a request without this owner object cannot release the selection');
    assert.equal(h.calls.open.length, 0); assert.ok(h.posts.slice(start).filter(item => item.message.type === 'context').every(item => item.message.navigationPending === true));
    selected.resolve(h.state.cases); await owner;
    assert.equal(replyFor(h, ownerId).ok, true); assert.equal(contexts(h).at(-1).navigationPending, false);
  }
});

test('a case chosen while the workbench is still opening is opened once it is ready, also when the opening settled on another canvas', async () => {
  for (const [settle, ok] of [[state => { state.canvasId = 7; state.canvasGeneration += 1; }, true], [() => {}, true],
    [state => { state.caseId = 2; state.caseGeneration += 1; }, false], [null, false]]) {
    const h = harness(), startup = deferred(); await h.ready();
    h.state.firstScreen = { context: h.sandbox.caseContext(), startup: startup.promise };
    const operation = h.receive(h.request({ requestId: 'opening' })); await flush();
    assert.equal(replyFor(h, 'opening'), undefined, 'nothing is answered before the opening ends');
    // The opening resolves its canvas (here: the one the case last showed), or fails, or the case changes under it.
    if (settle) settle(h.state);
    delete h.state.firstScreen; startup.resolve(settle !== null); await operation;
    const result = replyFor(h, 'opening');
    assert.equal(result.ok, ok, JSON.stringify(result));
    if (ok) assert.deepEqual(h.calls.open.map(call => String(call[0] ?? call.id ?? call)), ['2']);
    else { assert.equal(result.error, '工作台未就绪或已切换，请重新操作'); assert.equal(h.calls.open.length, 0); }
  }
});
test('a case chosen during a canvas write waits for the user to ask again, never displacing the write', async () => {
  const h = harness(), gate = deferred(); await h.ready(); await h.ready('analysis-synthetic-w', h.analysis);
  h.sandbox.caseRequest = () => gate.promise;
  const write = h.receive(h.request({ requestId: 'write', action: 'track-cycle', payload: { name: 'synthetic', flow_ids: ['1'], snapshot: {} } }));
  await flush();
  await h.receive(h.request({ requestId: 'choice' }));
  assert.equal(h.posts.find(item => item.message.requestId === 'choice').message.ok, false);
  assert.equal(h.state.caseId, 1);
  gate.resolve({ id: '9' }); await write;
  assert.equal(h.posts.find(item => item.message.requestId === 'write').message.ok, true);
});

for (const action of ['select-case', 'open-canvas', 'track-cycle']) test(`${action} publishes owner pending and releases before its success or failure result`, async () => {
  for (const failed of [false, true]) {
    const h = harness(), gate = deferred(); await h.ready();
    const id = `${action}-${failed}`, payload = action === 'select-case' ? { caseId: '2' } : action === 'open-canvas' ? { canvasId: '9' } : trackPayload;
    if (action === 'select-case') h.caseRead(() => gate.promise);
    if (action === 'open-canvas') h.sandbox.window.FundsImportWorkflow.canWrite = () => gate.promise;
    if (action === 'track-cycle') h.sandbox.window.FundsCanvasActions.withWrite = async (_binding, write) => {
      h.calls.withWrites++; await gate.promise; if (failed) throw new Error('SYN owner write failed'); return write();
    };
    const operation = h.receive(h.request({ requestId: id, action, payload })); await flush();
    assert.equal(contexts(h).at(-1).navigationPending, true); const whileBusy = h.posts.length;
    await h.receive(h.request({ requestId: 'busy-navigation', action: 'open-graph', payload: {} }));
    assert.equal(replyFor(h, 'busy-navigation').ok, false);
    assert.ok(h.posts.slice(whileBusy).filter(item => item.message.type === 'context').every(item => item.message.navigationPending === true), 'busy rejection never publishes a false release');
    gate.resolve(action === 'select-case' ? failed ? [] : h.state.cases : !failed); await operation;
    const result = replyFor(h, id); assert.equal(result.ok, !failed);
    const resultIndex = h.posts.findLastIndex(item => item.message === result || item.message.type === 'result' && item.message.requestId === id);
    const lastContext = h.posts.findLastIndex((item, index) => index < resultIndex && item.message.type === 'context');
    assert.equal(h.posts[lastContext].message.navigationPending, false, 'release context precedes the corresponding result');
    assert.equal(h.posts.slice(resultIndex + 1).filter(item => item.message.type === 'context').length, 0, 'finally cannot clear an error with a later context');
    await h.receive(h.request({ requestId: 'after-owner', action: 'open-graph', payload: {} })); assert.equal(replyFor(h, 'after-owner').ok, true);
  }
});

test('track-cycle rechecks owner and the full canvas binding after canWrite before acquiring or writing', async () => {
  for (const interference of ['owner', 'canvas-generation']) {
    const h = harness(), permission = deferred(), selected = deferred(); await h.ready();
    h.sandbox.window.FundsImportWorkflow.canWrite = () => permission.promise;
    const track = h.receive(h.request({ requestId: 'waiting-track', action: 'track-cycle', payload: trackPayload })); await flush();
    let owner;
    if (interference === 'owner') { h.caseRead(() => selected.promise); owner = h.receive(h.request({ requestId: 'new-owner' })); await flush(); }
    else h.state.canvasGeneration++;
    permission.resolve(true); await track;
    assert.equal(h.calls.withWrites, 0, 'a stale or superseded permission cannot acquire the write lease'); assert.equal(h.calls.writes.length, 0);
    assert.equal(replyFor(h, 'waiting-track').ok, false);
    if (owner) {
      await h.receive(h.request({ requestId: 'still-owned', action: 'open-graph', payload: {} })); assert.equal(replyFor(h, 'still-owned').ok, false);
      assert.equal(contexts(h).at(-1).navigationPending, true); selected.resolve(h.state.cases); await owner;
    }
  }
});

test('the newly selected case context remains pending until the owning case-open tail finishes', async () => {
  const h = harness(), tail = deferred(); await h.ready(); h.openRead(() => tail.promise);
  const owner = h.receive(h.request({ requestId: 'select-tail' })); await flush();
  assert.equal(h.state.caseId, 2); h.navigation.sync();
  assert.equal(contexts(h).at(-1).caseId, '2'); assert.equal(contexts(h).at(-1).navigationPending, true);
  await h.receive(h.request({ requestId: 'new-case-entry', action: 'open-graph', payload: {} }));
  assert.equal(replyFor(h, 'new-case-entry').ok, false);
  tail.resolve(true); await owner; assert.equal(contexts(h).at(-1).navigationPending, false);
});

const feedbackMessage = (h, instanceId, overrides = {}) => ({ channel: 'fundstrace:workspace', version: 1,
  type: 'feedback', caseId: String(h.state.caseId), generation: h.state.caseGeneration, instanceId,
  event: { id: 'synthetic-task', kind: 'task', operation: 'import', status: 'running', title: '合成任务' }, ...overrides });
const modalMessage = (h, instanceId, open, overrides = {}) => ({ channel: 'fundstrace:workspace', version: 1,
  type: 'feedback-modal', caseId: String(h.state.caseId), generation: h.state.caseGeneration, instanceId, open, ...overrides });

test('feedback requires a valid ready document and routes each iframe with its own instance namespace', async () => {
  const h = harness(), workspaceId = 'workspace-document-feedback', analysisId = 'analysis-document-feedback';
  await h.receive(feedbackMessage(h, workspaceId));
  await h.ready('short'); await h.receive(feedbackMessage(h, 'short'));
  assert.equal(h.calls.feedback.length, 0);
  await h.ready(workspaceId);
  const event = feedbackMessage(h, workspaceId);
  await h.receive(event);
  await h.ready(analysisId, h.analysis);
  const analysis = feedbackMessage(h, analysisId, { event: { id: 'run-1', kind: 'task', operation: 'analysis', status: 'success', title: '分析完成' } });
  await h.receive(analysis, { source: h.analysis.contentWindow });
  assert.deepEqual(h.calls.feedback, [
    { event: event.event, target: 'workspace:' + workspaceId },
    { event: analysis.event, target: 'analysis:' + analysisId },
  ]);
  assert.equal(h.calls.refreshCases, 0); assert.deepEqual(h.calls.writes, []);
  assert.ok(h.posts.some(item => item.target === 'analysis' && item.message.type === 'context'));
});

test('feedback rejects foreign origin, source, protocol, case, generation and document identity on both frames', async () => {
  const h = harness();
  for (const [target, instanceId, operation] of [[h.frame, 'workspace-document-boundary', 'import'], [h.analysis, 'analysis-document-boundary', 'analysis']]) {
    await h.ready(instanceId, target);
    const message = feedbackMessage(h, instanceId, { event: { id: 'boundary-task', kind: 'task', operation, status: 'running', title: '合成边界任务' } });
    const before = h.calls.feedback.length;
    await h.receive(message, { source: target.contentWindow, origin: 'https://foreign.invalid' });
    await h.receive(message, { source: {} });
    for (const invalid of [{ channel: 'foreign' }, { version: 2 }, { caseId: '2' }, { generation: 0 }, { generation: '1' }, { instanceId: 'old-document-instance' }]) {
      await h.receive({ ...message, ...invalid }, { source: target.contentWindow });
    }
    await h.receive(message, { source: target === h.frame ? h.analysis.contentWindow : h.frame.contentWindow });
    assert.equal(h.calls.feedback.length, before);
    await h.receive(message, { source: target.contentWindow });
    assert.equal(h.calls.feedback.length, before + 1);
  }
  const before = h.calls.feedback.length;
  await h.receive(feedbackMessage(h, 'analysis-document-boundary'), { source: h.analysis.contentWindow });
  assert.equal(h.calls.feedback.length, before, 'analysis may publish only analysis or download operations');
  assert.equal(h.calls.refreshCases, 0); assert.deepEqual(h.calls.writes, []);
});

test('a frame load clears its ready instance and modal, sends hello, and requires the new document handshake', async () => {
  for (const [page, key] of [['cases', 'workspace'], ['analysis', 'analysis']]) {
    const h = harness(), target = key === 'workspace' ? h.frame : h.analysis;
    h.navigation.show(page);
    const oldId = key + '-document-before-load', newId = key + '-document-after-load';
    await h.ready(oldId, target);
    await h.receive(modalMessage(h, oldId, true), { source: target.contentWindow });
    assert.equal(h.calls.modal.at(-1), true);
    const posted = h.posts.length; await target.reload();
    assert.equal(h.calls.modal.at(-1), false);
    const hello = h.posts.slice(posted).find(item => item.message.type === 'feedback-hello');
    assert.deepEqual(hello, { target: key, targetOrigin: 'http://synthetic.local', message: { channel: 'fundstrace:workspace', version: 1, type: 'feedback-hello' } });
    const event = feedbackMessage(h, oldId, { event: { id: 'reload-task', kind: 'task', operation: key === 'analysis' ? 'analysis' : 'import', status: 'success', title: '合成完成' } });
    const before = h.calls.feedback.length;
    await h.receive(event, { source: target.contentWindow });
    await h.receive(modalMessage(h, oldId, true), { source: target.contentWindow });
    assert.equal(h.calls.feedback.length, before); assert.equal(h.calls.modal.at(-1), false);
    await h.ready(newId, target);
    await h.receive(event, { source: target.contentWindow });
    assert.equal(h.calls.feedback.length, before, 'the reloaded frame cannot reuse its old document identity');
    await h.receive({ ...event, instanceId: newId }, { source: target.contentWindow });
    assert.equal(h.calls.feedback.length, before + 1);
  }
});

test('only the visible iframe and its current modal identity can block global feedback', async () => {
  const h = harness(), workspaceId = 'workspace-modal-document', analysisId = 'analysis-modal-document';
  await h.ready(workspaceId); await h.ready(analysisId, h.analysis);
  h.navigation.show('cases');
  await h.receive(modalMessage(h, analysisId, true), { source: h.analysis.contentWindow });
  assert.equal(h.calls.modal.at(-1), false, 'a hidden analysis confirmation does not block the cases page');
  for (const invalid of [{ instanceId: 'stale-modal-document' }, { caseId: '2' }, { generation: 0 }, { open: 'true' }]) {
    await h.receive({ ...modalMessage(h, workspaceId, true), ...invalid });
    assert.equal(h.calls.modal.at(-1), false);
  }
  await h.receive(modalMessage(h, workspaceId, true), { origin: 'https://foreign.invalid' });
  await h.receive(modalMessage(h, workspaceId, true), { source: {} });
  assert.equal(h.calls.modal.at(-1), false);
  await h.receive(modalMessage(h, workspaceId, true)); assert.equal(h.calls.modal.at(-1), true);
  h.navigation.show('home'); assert.equal(h.calls.modal.at(-1), false);
  h.navigation.show('analysis'); assert.equal(h.calls.modal.at(-1), true, 'the retained analysis modal applies only after that page is shown');
  await h.receive(modalMessage(h, analysisId, false), { source: h.analysis.contentWindow });
  assert.equal(h.calls.modal.at(-1), false);
  h.navigation.show('accounts'); assert.equal(h.calls.modal.at(-1), true, 'cases and accounts share the retained workspace frame');
  await h.receive(modalMessage(h, workspaceId, false)); assert.equal(h.calls.modal.at(-1), false);
});

test('case binding changes clear both retained modal states and reject old-case feedback', async () => {
  const h = harness(), workspaceId = 'workspace-case-document', analysisId = 'analysis-case-document';
  await h.ready(workspaceId); await h.ready(analysisId, h.analysis); h.navigation.show('cases');
  await h.receive(modalMessage(h, workspaceId, true));
  await h.receive(modalMessage(h, analysisId, true), { source: h.analysis.contentWindow });
  const oldWorkspace = feedbackMessage(h, workspaceId), oldAnalysis = feedbackMessage(h, analysisId, {
    event: { id: 'old-analysis', kind: 'task', operation: 'analysis', status: 'success', title: '旧案分析' },
  });
  const syncs = h.calls.feedbackSync;
  await h.receive(h.request({ requestId: 'feedback-select-case' }));
  assert.equal(h.state.caseId, 2); assert.ok(h.calls.feedbackSync > syncs);
  assert.equal(h.calls.modal.at(-1), false);
  h.navigation.show('analysis'); assert.equal(h.calls.modal.at(-1), false);
  h.navigation.show('cases'); assert.equal(h.calls.modal.at(-1), false);
  await h.receive(oldWorkspace); await h.receive(oldAnalysis, { source: h.analysis.contentWindow });
  assert.equal(h.calls.feedback.length, 0);
  await h.receive(feedbackMessage(h, workspaceId)); assert.equal(h.calls.feedback.length, 1);
  await h.emit('pagehide'); assert.equal(h.calls.feedbackDispose, 1);
});

async function importHost(surface = 'v1') {
  const h = harness(), id = '0123456789ab', instanceId = 'workspace-import-document';
  const session = { case_id: '1', import_id: id, stage: 'ready', attempt: 0, surface };
  const reads = [];
  h.sandbox.fetch = async path => {
    reads.push(path);
    const result = path.includes('/imports?') ? { case_id: '1', items: [session] } : session;
    return { ok: true, json: async () => plain(result) };
  };
  vm.runInNewContext(imports, h.sandbox, { filename: 'import-workflow.js' });
  h.navigation.show('cases'); await h.ready(instanceId);
  let sequence = 0;
  async function request(action = 'import-acquire', payload = {}, documentId = instanceId) {
    const requestId = 'import-' + ++sequence;
    await h.receive(h.request({ requestId, instanceId: documentId, action, payload: { importId: id, ...payload } }));
    return h.posts.find(item => item.message.type === 'result' && item.message.requestId === requestId).message;
  }
  return { ...h, id, instanceId, session, reads, requestImport: request,
    workflow: h.sandbox.window.FundsImportWorkflow, binding: h.sandbox.caseContext() };
}

test('panel access belongs to the loaded document and the current screen, including a read-only retry', async () => {
  const h = await importHost(), child = h.frame.contentDocument = {};
  const access = () => h.navigation.panelAccess(child, '1', 1);
  assert.equal(access().writable, true);
  assert.equal(h.navigation.panelAccess({}, '1', 1), null);
  assert.equal(h.navigation.panelAccess(child, '2', 1), null);
  assert.equal(h.navigation.panelAccess(child, '1', 2), null);
  for (const phase of ['firstScreen', 'graphLoading', 'screenRefreshRequired', 'screenFailed']) {
    h.state[phase] = true;
    assert.equal(access().writable, false);
    delete h.state[phase];
  }
  const original = access().canvasGeneration;
  h.state.canvasGeneration++;
  assert.notEqual(access().canvasGeneration, original);
  h.navigation.show('home');
  assert.equal(access().writable, false);
  await h.emit('pagehide');
  assert.equal(access(), null);
});

test('the case panel and both canvas import surfaces share the workbench write boundary', async () => {
  for (const surface of ['v1', 'legacy']) {
    const h = await importHost(surface);
    for (const phase of ['firstScreen', 'screenRefreshRequired', 'screenFailed']) {
      h.state[phase] = true;
      const reason = h.navigation.importBlocker(h.binding);
      assert.match(reason, phase === 'screenFailed' ? /只读/ : /载入/);
      const reply = await h.requestImport();
      assert.equal(reply.ok, false); assert.equal(reply.error, reason);
      // Only a canvas that will settle by itself invites the same import again.
      const waits = phase !== 'screenFailed';
      assert.equal(h.navigation.importWaits(h.binding), waits);
      assert.equal(reply.code, waits ? 'case_not_editable' : undefined);
      await assert.rejects(h.workflow.acquireExternal(h.binding, h.id, surface), { message: reason, code: waits ? 'case_not_editable' : 'import-unresolved' });
      assert.equal(h.reads.length, 0);
      assert.equal(h.workflow.externalStatus(h.binding).length, 0);
      delete h.state[phase];
    }
    await h.workflow.acquireExternal(h.binding, h.id, surface);
    assert.equal(h.workflow.externalStatus(h.binding).length, 1);
    await h.workflow.releaseExternal(h.binding, h.id, undefined, true);
    assert.equal(h.workflow.externalStatus(h.binding).length, 0);
  }
});

test('a history withdrawal with no import lease requires a complete screen read before the next edit', async () => {
  const h = await importHost(), child = h.frame.contentDocument = {};
  const access = () => h.navigation.panelAccess(child, '1', 1);
  await h.receive(modalMessage(h, h.instanceId, true));
  assert.deepEqual(h.reads, []);
  const previous = access().revision, gate = deferred(), changes = [];
  h.sandbox.window.addEventListener('funds:case-data-changed', event => changes.push(plain(event.detail)));
  h.freshRead(() => gate.promise);
  const first = h.requestImport('data-changed');
  await flush();
  assert.equal(h.calls.refresh, 1);
  assert.equal(access().revision, previous + 1);
  assert.deepEqual(changes, [{ type: 'data-changed', caseId: '1', generation: 1 }]);
  assert.equal(access().writable, false);
  gate.resolve();
  assert.equal((await first).ok, true);
  assert.equal(access().writable, true);

  h.freshRead(async () => { throw new Error('synthetic read failed'); });
  assert.equal((await h.requestImport('data-changed')).ok, false);
  assert.equal(access().revision, previous + 2);
  assert.equal(access().writable, false);
  assert.equal((await h.requestImport()).ok, false);
  assert.deepEqual(h.reads, []);

  await h.receive(modalMessage(h, h.instanceId, false));
  h.freshRead(async () => { h.state.graphFacts = 'after retry'; });
  await h.receive(modalMessage(h, h.instanceId, true));
  await flush();
  assert.equal(h.calls.refresh, 3);
  assert.equal(access().writable, true);
  assert.equal(h.state.graphFacts, 'after retry');
  assert.deepEqual(h.reads, []);
});

test('a submitted file settles in the panel before the next file can acquire a write', async () => {
  const h = await importHost(), gate = deferred();
  await h.receive(modalMessage(h, h.instanceId, true));
  assert.equal((await h.requestImport()).ok, true);
  Object.assign(h.session, { stage: 'done', attempt: 1 });
  assert.equal((await h.requestImport('import-release', { jobId: h.id })).ok, true);
  h.freshRead(() => gate.promise);
  const change = h.requestImport('data-changed');
  await flush();
  assert.equal(h.calls.refresh, 1);
  assert.equal((await h.requestImport()).ok, false);
  gate.resolve();
  assert.equal((await change).ok, true);
  h.session.stage = 'ready';
  assert.equal((await h.requestImport()).ok, true);
  assert.equal((await h.requestImport('import-release', { rejected: true })).ok, true);
});

test('a closed workbench or dialog cannot start another import until reopened', async () => {
  const h = await importHost();
  h.sandbox.window.closed = true;
  await assert.rejects(h.workflow.acquireExternal(h.binding, h.id), /关闭/);
  assert.equal((await h.requestImport()).ok, false);
  h.sandbox.window.closed = false;
  await h.receive(modalMessage(h, h.instanceId, true));
  await h.receive(modalMessage(h, h.instanceId, false));
  assert.equal((await h.requestImport()).ok, false);
  await h.emit('funds:feedback-modal', { detail: { open: true } });
  await h.emit('funds:feedback-modal', { detail: { open: false } });
  await assert.rejects(h.workflow.acquireExternal(h.binding, h.id));
  assert.equal(h.reads.length, 0);
  assert.equal(h.workflow.externalStatus(h.binding).length, 0);
  await h.emit('funds:feedback-modal', { detail: { open: true } });
  await h.workflow.acquireExternal(h.binding, h.id);
  await h.workflow.releaseExternal(h.binding, h.id, undefined, true);
  await h.receive(modalMessage(h, h.instanceId, true));
  assert.equal((await h.requestImport()).ok, true);
  assert.equal((await h.requestImport('import-release', { rejected: true })).ok, true);
});

for (const change of ['failed', 'pagehide', 'switch', 'reload', 'dialog']) test(
  'an unsent case-panel import cannot outlive its preflight: ' + change, async () => {
    const h = await importHost(), gate = deferred(), read = h.sandbox.fetch;
    h.sandbox.fetch = async path => { await gate.promise; return read(path); };
    await h.receive(modalMessage(h, h.instanceId, true));
    const pending = h.requestImport(); await flush();
    assert.equal(h.workflow.externalStatus(h.binding).length, 1);
    if (change === 'failed') h.state.screenFailed = true;
    if (change === 'pagehide') {
      await h.emit('pagehide');
      assert.match(h.navigation.importBlocker(), /关闭/);
      await h.emit('pageshow', { persisted: true });
    }
    if (change === 'switch') { h.navigation.show('home'); h.navigation.show('cases'); }
    if (change === 'reload') { await h.frame.reload(); await h.ready('workspace-next-document'); }
    if (change === 'dialog') {
      await h.receive(modalMessage(h, h.instanceId, false));
      await h.receive(modalMessage(h, h.instanceId, true));
    }
    gate.resolve();
    assert.equal((await pending).ok, false);
    assert.equal(h.workflow.externalStatus(h.binding).length, 0);
    if (change === 'reload') assert.equal((await h.requestImport()).ok, false);
    delete h.state.screenFailed;
    const instance = change === 'reload' ? 'workspace-next-document' : h.instanceId;
    assert.equal((await h.requestImport('import-acquire', {}, instance)).ok, true);
    assert.equal((await h.requestImport('import-release', { rejected: true }, instance)).ok, true);
    assert.equal(h.workflow.externalStatus(h.binding).length, 0);
  });

test('reopening does not wait for a closed panel’s unanswered record read or lose its own reservation', async () => {
  const h = await importHost(), gate = deferred(), read = h.sandbox.fetch;
  h.sandbox.fetch = async path => { await gate.promise; return read(path); };
  await h.receive(modalMessage(h, h.instanceId, true));
  const old = h.requestImport(); await flush();
  await h.receive(modalMessage(h, h.instanceId, false));
  await h.receive(modalMessage(h, h.instanceId, true));
  h.sandbox.fetch = read;
  const next = await h.requestImport();
  gate.resolve();
  assert.equal((await old).ok, false);
  assert.equal(next.ok, true);
  assert.equal(h.workflow.externalStatus(h.binding).length, 1);
  assert.equal((await h.requestImport('import-release', { rejected: true })).ok, true);
});

test('closing the canvas dialog retires its in-flight check, but a submitted task still settles in its original case', async () => {
  const h = await importHost(), gate = deferred(), read = h.sandbox.fetch;
  h.sandbox.fetch = async path => { await gate.promise; return read(path); };
  await h.emit('funds:feedback-modal', { detail: { open: true } });
  const pending = h.workflow.acquireExternal(h.binding, h.id); await flush();
  await h.emit('funds:feedback-modal', { detail: { open: false } });
  await h.emit('funds:feedback-modal', { detail: { open: true } });
  gate.resolve(); await assert.rejects(pending);
  assert.equal(h.workflow.externalStatus(h.binding).length, 0);
  assert.equal((await h.requestImport()).ok, true);
  h.session.stage = 'importing'; h.session.attempt = 1;
  h.state.screenFailed = true; await h.emit('pagehide');
  await assert.rejects(h.workflow.releaseExternal(h.binding, h.id, h.id));
  assert.equal(h.workflow.externalStatus(h.binding).length, 1);
  h.state.caseId = 2; h.state.caseGeneration++;
  assert.equal(h.workflow.externalStatus(h.sandbox.caseContext()).length, 0);
  h.session.stage = 'done';
  await h.workflow.releaseExternal(h.binding, h.id, h.id);
  assert.equal(h.workflow.externalStatus(h.binding).length, 0);
  assert.ok(h.reads.every(path => path.startsWith('/api/v1/cases/1/')));
});

test('opening an import from tasks queues the first workspace visit until ready publishes its current context', async () => {
  const h = harness(), importId = '0123456789abcdef';
  h.feedbackOptions.openImport(importId, 'v1', h.sandbox.caseContext());
  assert.equal(h.frame.hidden, false); assert.equal(h.graph.inert, true);
  assert.equal(h.srcWrites(), 1); assert.equal(h.posts.some(item => item.message.type === 'feedback-open-import'), false);
  await h.frame.fire('load');
  assert.equal(h.posts.some(item => item.message.type === 'feedback-hello'), true);
  assert.equal(h.posts.some(item => item.message.type === 'feedback-open-import'), false);
  const start = h.posts.length; await h.ready('workspace-first-import-document');
  const messages = h.posts.slice(start).filter(item => item.target === 'workspace').map(item => item.message);
  const opening = messages.findIndex(message => message.type === 'feedback-open-import');
  const bound = messages.findIndex(message => message.type === 'context');
  assert.ok(bound >= 0 && opening > bound, 'the iframe receives a valid case context before opening its queued import');
  assert.equal(messages[bound].caseId, '1'); assert.equal(messages[bound].generation, 1);
  assert.deepEqual(messages[opening], { channel: 'fundstrace:workspace', version: 1, type: 'feedback-open-import', caseId: '1', generation: 1, importId });
  await h.ready('workspace-first-import-document'); h.navigation.sync();
  assert.equal(h.posts.filter(item => item.message.type === 'feedback-open-import').length, 1, 'ready replay never opens the same queued task twice');
  assert.deepEqual(h.calls.writes, []); assert.equal(h.calls.refreshCases, 0);
});

test('a pending import-open belongs to its original binding and cannot survive a case switch', async () => {
  const h = harness(), original = h.sandbox.caseContext();
  h.feedbackOptions.openImport('original-import-id', 'v1', original);
  await h.sandbox.openManagedCase(2, original);
  await h.frame.fire('load'); await h.ready('workspace-new-case-document');
  assert.equal(h.posts.some(item => item.message.type === 'feedback-open-import'), false);
  h.navigation.show('home');
  h.feedbackOptions.openImport('stale-import-id', 'v1', original);
  assert.equal(h.graph.inert, false, 'a stale task action cannot navigate the newer case to imports');
  h.feedbackOptions.openImport('current-import-id', 'v1', h.sandbox.caseContext());
  const openings = h.posts.filter(item => item.message.type === 'feedback-open-import');
  assert.equal(openings.length, 1); assert.equal(openings[0].message.importId, 'current-import-id');
  assert.equal(openings[0].message.caseId, '2'); assert.equal(openings[0].message.generation, 2);
});

test('frame reload detaches its feedback source and suppresses context until the next ready handshake', async () => {
  for (const [key, page] of [['workspace', 'cases'], ['analysis', 'analysis']]) {
    const h = harness(), target = key === 'workspace' ? h.frame : h.analysis;
    const oldId = key + '-old-feedback-document', newId = key + '-new-feedback-document';
    h.navigation.show(page); await h.ready(oldId, target);
    const task = feedbackMessage(h, oldId, { event: { id: 'reload-running', kind: 'task', operation: key === 'analysis' ? 'analysis' : 'import', status: 'running', title: '合成执行任务' } });
    await h.receive(task, { source: target.contentWindow }); assert.equal(h.calls.feedback.length, 1);
    assert.deepEqual(h.calls.feedbackDetached, []);
    await target.reload();
    assert.deepEqual(h.calls.feedbackDetached, [key + ':' + oldId]);
    const afterLoad = h.posts.length; h.navigation.sync();
    assert.equal(h.posts.slice(afterLoad).some(item => item.target === key && item.message.type === 'context'), false,
      'the parent cannot send a context into the frame before its replacement document is ready');
    await h.receive(task, { source: target.contentWindow }); assert.equal(h.calls.feedback.length, 1);
    await h.ready(newId, target);
    assert.ok(h.posts.slice(afterLoad).some(item => item.target === key && item.message.type === 'context'));
    assert.deepEqual(h.calls.feedbackDetached, [key + ':' + oldId]);
  }
});

test('replacing a ready instance detaches its predecessor once while duplicate ready preserves current tasks', async () => {
  for (const key of ['workspace', 'analysis']) {
    const h = harness(), target = key === 'workspace' ? h.frame : h.analysis;
    const first = key + '-ready-document-first', next = key + '-ready-document-next';
    await h.ready(first, target); await h.ready(first, target);
    assert.deepEqual(h.calls.feedbackDetached, []);
    await h.ready(next, target);
    assert.deepEqual(h.calls.feedbackDetached, [key + ':' + first]);
    await h.ready(next, target);
    assert.deepEqual(h.calls.feedbackDetached, [key + ':' + first], 'the hello response from the same document must not retire its live task display');
    const old = feedbackMessage(h, first, { event: { id: 'instance-task', kind: 'task', operation: key === 'analysis' ? 'analysis' : 'import', status: 'success', title: '合成完成' } });
    await h.receive(old, { source: target.contentWindow }); assert.equal(h.calls.feedback.length, 0);
    await h.receive({ ...old, instanceId: next }, { source: target.contentWindow });
    assert.equal(h.calls.feedback.length, 1); assert.equal(h.calls.feedback[0].target, key + ':' + next);
  }
});

test('an import-settled message follows successful lease release and carries only the exact owning case and task', async () => {
  const h = harness(), gate = deferred(), releases = [], context = h.sandbox.caseContext(), importId = '0123456789abcdef';
  await h.ready();
  h.sandbox.window.FundsImportWorkflow.releaseExternal = async (...args) => { releases.push(plain(args)); await gate.promise; };
  const settled = () => h.posts.filter(item => item.message.type === 'feedback-import-settled');
  const pending = h.feedbackOptions.release(context, importId); await flush();
  assert.deepEqual(releases, [[context, importId, importId]]); assert.equal(settled().length, 0);
  gate.resolve(); await pending;
  assert.deepEqual(settled(), [{ target: 'workspace', targetOrigin: 'http://synthetic.local', message: {
    channel: 'fundstrace:workspace', version: 1, type: 'feedback-import-settled', caseId: '1', generation: 1, importId,
  } }]);
  assert.deepEqual(h.calls.writes, []);
});

test('failed or unavailable lease reconciliation never tells the iframe that its import settled', async () => {
  for (const unavailable of [false, true]) {
    const h = harness(); await h.ready();
    if (!unavailable) h.sandbox.window.FundsImportWorkflow.releaseExternal = async () => { throw new Error('合成回执仍待核对'); };
    await assert.rejects(h.feedbackOptions.release(h.sandbox.caseContext(), '0123456789abcdef'), unavailable ? /尚未就绪/ : /仍待核对/);
    assert.equal(h.posts.some(item => item.message.type === 'feedback-import-settled'), false);
  }
});

test('a late lease-release success cannot settle another case or a new A-B-A generation', async () => {
  for (const returning of [false, true]) {
    const h = harness(), gate = deferred(), original = h.sandbox.caseContext(); await h.ready();
    h.sandbox.window.FundsImportWorkflow.releaseExternal = () => gate.promise;
    const pending = h.feedbackOptions.release(original, '0123456789abcdef');
    await h.sandbox.openManagedCase(2, original);
    if (returning) await h.sandbox.openManagedCase(1, h.sandbox.caseContext());
    gate.resolve(); await pending;
    assert.equal(h.posts.some(item => item.message.type === 'feedback-import-settled'), false);
  }
});

const graphMetric = (h, phase, values = {}) => h.emit('funds:graph-metric', { detail: { ...h.sandbox.caseContext(), phase, ...values } });

test('layout feedback starts only on real computation and completes once with its full case and canvas binding', async () => {
  const h = harness(); h.state.canvasId = 7; h.state.canvasGeneration = 4;
  for (const [phase, values] of [['layout-phase', { layoutPhase: 'idle' }], ['layout-phase', { layoutPhase: 'committing' }], ['request', {}], ['layout', { outcome: 'committed' }]]) {
    await graphMetric(h, phase, values);
  }
  assert.equal(h.calls.feedbackTasks.length, 0, 'idle and unrelated metrics cannot fabricate a layout task');
  await graphMetric(h, 'layout-phase', { layoutPhase: 'computing' });
  await graphMetric(h, 'layout-phase', { layoutPhase: 'committing' });
  await graphMetric(h, 'layout', { outcome: 'committed' });
  const tasks = h.calls.feedbackTasks;
  assert.deepEqual(tasks.map(task => task.status), ['running', 'running', 'success']);
  assert.equal(tasks.every(task => task.id === 'graph:layout' && task.announce === false), true);
  assert.deepEqual(plain(tasks[0].scope), { caseId: 1, generation: 1, canvasId: 7, canvasGeneration: 4 });
  assert.equal(tasks.every(task => JSON.stringify(task.scope) === JSON.stringify(tasks[0].scope)), true);
  assert.match(tasks[0].title, /计算/); assert.match(tasks[1].title, /应用/);
  await graphMetric(h, 'layout-phase', { layoutPhase: 'idle' });
  assert.equal(h.calls.feedbackTasks.length, 3, 'the post-completion idle signal cannot replace success with cancellation');
  assert.deepEqual(h.calls.writes, []);
});

test('retained geometry and a layout status message remain warnings instead of a successful completion', async () => {
  for (const outcome of ['retained', 'committed']) {
    const h = harness();
    await graphMetric(h, 'layout-phase', { layoutPhase: 'computing' });
    if (outcome === 'committed') h.element('graphLayoutStatus').textContent = '合成局部路径未能优化';
    await graphMetric(h, 'layout', { outcome });
    const task = h.calls.feedbackTasks.at(-1);
    assert.equal(task.status, 'warning'); assert.equal(task.announce, false);
    if (outcome === 'retained') assert.match(task.title, /保留原图/);
    else assert.equal(task.detail, '合成局部路径未能优化');
  }
});

test('layout stop and binding revocation cannot invent tasks or accept stale case and canvas metrics', async () => {
  const h = harness();
  for (const invalid of [{ caseId: 2 }, { generation: 0 }, { canvasId: 9 }, { canvasGeneration: 0 }]) {
    await graphMetric(h, 'layout-phase', { layoutPhase: 'computing', ...invalid });
  }
  assert.equal(h.calls.feedbackTasks.length, 0);
  await graphMetric(h, 'layout-phase', { layoutPhase: 'computing' });
  await graphMetric(h, 'layout-phase', { layoutPhase: 'idle' });
  assert.deepEqual(h.calls.feedbackTasks.map(task => task.status), ['running', 'cancelled']);
  await graphMetric(h, 'layout-phase', { layoutPhase: 'idle' });
  assert.equal(h.calls.feedbackTasks.length, 2);
  await graphMetric(h, 'layout-phase', { layoutPhase: 'computing' });
  const previous = h.sandbox.caseContext();
  h.state.canvasId = 8; h.state.canvasGeneration++; await h.emit('funds:feedback-binding');
  await graphMetric(h, 'layout', { outcome: 'committed', ...previous });
  await graphMetric(h, 'layout-phase', { layoutPhase: 'idle' });
  assert.equal(h.calls.feedbackTasks.length, 3, 'a changed canvas cannot finish or cancel its predecessor task');
  await graphMetric(h, 'layout-phase', { layoutPhase: 'computing' });
  await h.sandbox.openManagedCase(2, h.sandbox.caseContext());
  await graphMetric(h, 'layout-phase', { layoutPhase: 'idle' });
  assert.equal(h.calls.feedbackTasks.length, 4, 'case rebinding also clears the current layout task identity');
});

test('the layout task return action reveals the canvas while preserving its camera transform', async () => {
  const h = harness(), transform = { scale: 1.75, x: 83, y: -42 };
  const camera = { transform: { ...transform }, resize() { h.calls.camera++; }, fit() { this.transform = { scale: 1, x: 0, y: 0 }; } };
  h.state.graphCamera = camera;
  await graphMetric(h, 'layout-phase', { layoutPhase: 'computing' });
  const task = h.calls.feedbackTasks.at(-1);
  h.navigation.show('cases'); const resizes = h.calls.camera;
  await task.actions[0].run(); await flush();
  assert.equal(h.graph.inert, false); assert.equal(h.frame.hidden, true);
  assert.equal(h.state.graphCamera, camera); assert.deepEqual(camera.transform, transform);
  assert.equal(h.calls.camera, resizes + 1, 'returning lets the existing camera resize without fitting or resetting it');
  assert.deepEqual(h.calls.writes, []); assert.deepEqual(h.calls.loads, []);
});


test('optional desktop analysis warm-up is idle, once, current-case only and never activates a tab', async () => {
  const idle = [];
  const requestIdleCallback = fn => idle.push(fn);
  const low = harness({ FundsAgentStartup: { prewarm: false }, requestIdleCallback });
  assert.equal(idle.length, 0);
  assert.equal(low.analysis.src, null);
  low.navigation.show('analysis');
  assert.equal(low.analysis.src, '/analysis?embedded=1&case_id=1');

  const h = harness({ FundsAgentStartup: { prewarm: true }, requestIdleCallback });
  h.navigation.sync();
  assert.equal(idle.length, 1);
  assert.equal(h.analysis.src, null);
  h.state.caseGeneration++;
  h.state.caseId = 2;
  idle.shift()();
  assert.equal(h.analysis.src, null, 'the old binding cannot initiate a load');
  h.navigation.sync();
  idle.shift()();
  assert.equal(h.analysis.src, '/analysis?embedded=1&case_id=2');
  assert.equal(h.navigation.page, 'home');
  assert.ok(h.analysis.hidden && !h.graph.inert);
  assert.equal(h.frame.src, null);
  await h.ready('warm-analysis', h.analysis);
  h.navigation.show('analysis');
  assert.equal(idle.length, 0);
  assert.ok(!h.analysis.hidden && !h.analysis.classList.contains('page-incoming'));
  assert.equal(h.posts.at(-1).message.caseId, '2');
});

test('a page chosen on the rail before the workbench scripts loaded is the one that opens', async () => {
  const opens = (early, address) => {
    const h = harness(early === undefined ? {} : { FundsEarlyNavigation: { take: () => early } });
    // The address is read when the document is ready, which the harness has already announced: announce it again.
    if (address) { h.sandbox.location.href = 'http://synthetic.local/?page=' + address; h.emitReady(); }
    return h.navigation.page;
  };
  assert.equal(opens('cases'), 'cases'); assert.equal(opens('accounts'), 'accounts'); assert.equal(opens('analysis'), 'analysis');
  // The choice stands over the page the address asked for, also when it is the home page.
  assert.equal(opens('home', 'cases'), 'home'); assert.equal(opens('accounts', 'analysis'), 'accounts');
  // Nothing chosen, or no early script at all: the address decides as before.
  assert.equal(opens(null, 'cases'), 'cases'); assert.equal(opens(undefined, 'accounts'), 'accounts'); assert.equal(opens(null), 'home');
  assert.equal(opens('settings'), 'home');
});

test('the early script keeps the last rail page clicked, hands it over once and then stops listening', () => {
  const listeners = new Map();
  const document = { addEventListener: (type, callback, capture) => listeners.set(type, [callback, capture]),
    removeEventListener: (type, callback) => { if (listeners.get(type)?.[0] === callback) listeners.delete(type); } };
  const window = {};
  vm.runInNewContext(readFileSync(new URL('../static/early-navigation.js', import.meta.url), 'utf8'), { window, document });
  const [click, capture] = listeners.get('click'); assert.equal(capture, true);
  const on = page => ({ target: { closest: selector => selector === '#appRail [data-nav-page]' && page ? { dataset: { navPage: page } } : null } });
  click(on(null)); click({ target: null }); click(on('accounts')); click(on(null)); click(on('cases'));
  assert.equal(window.FundsEarlyNavigation.take(), 'cases');
  assert.equal(listeners.has('click'), false); assert.equal(window.FundsEarlyNavigation.take(), null);
});

test('an answer on the canvas makes the analysis read the case again', async () => {
  const app = readFileSync(new URL('../static/app.js', import.meta.url), 'utf8');
  const cut = (from, to) => app.slice(app.indexOf(from), app.indexOf(to, app.indexOf(from)));
  const h = harness(), c = h.sandbox, state = h.state;
  await h.element('pathsLink').fire('click');
  await h.analysis.fire('load');
  await h.ready('analysis-synthetic-1', h.analysis);
  h.navigation.show('cases'); await h.ready(); h.navigation.show('home');
  let revision = 'r1', certainty;
  Object.assign(c, { api: async () => ({ analysis_revision: revision, certainty }), updateHeader() {}, rejectedScreenRead() {},
    refreshChangedScreen: async () => true, doSearch: async () => {}, document: { ...c.document } });
  state.lastGraph = { analysis_revision: 'r1' }; state.search = { page: 1 };
  vm.runInContext(cut('async function refreshStats()', 'function updateHeader('), c);
  vm.runInContext(cut('async function refreshMirrorRows(', '// Graph and row counts belong'), c);
  const told = target => h.posts.filter(item => item.target === target && item.message.type === 'data-changed').length;
  const answered = async next => {
    revision = next; state.lastGraph = { analysis_revision: next };
    await c.refreshMirrorRows(c.caseContext());
  };
  await c.refreshStats();
  assert.deepEqual([told('analysis'), told('workspace')], [0, 0], 'opening a case changes nothing');
  await answered('r2');
  assert.deepEqual([told('analysis'), told('workspace')], [1, 1]);
  const context = h.posts.filter(item => item.target === 'analysis' && item.message.type === 'context').at(-1).message;
  assert.equal(context.revision, 1, 'the finished run becomes a snapshot of earlier data');
  await c.refreshStats();
  assert.equal(told('analysis'), 1, 'the same data is not announced again');
  await answered('r1');
  assert.equal(told('analysis'), 2, 'taking the answer back counts as well');
  // An import says so itself, before the canvas is read again at a revision the pages may not have seen.
  h.freshRead(() => answered('r3'));
  await h.navigation.dataChanged();
  assert.equal(told('analysis'), 4);
  await c.refreshStats();
  assert.equal(told('analysis'), 4);
  // Announced while the canvas was not shown, then changed once more before it is read.
  h.navigation.invalidateCaseData();
  assert.equal(told('analysis'), 5);
  await answered('r5');
  assert.equal(told('analysis'), 6);
  // Copied books wait to be compared, and the comparison ends without a finding: the revision stays.
  certainty = { state: 'pending', confirmed: null, open: null };
  await c.refreshStats(); await c.refreshStats();
  assert.equal(told('analysis'), 7, 'its figures are marked now');
  certainty = undefined;
  await c.refreshStats(); await c.refreshStats();
  assert.equal(told('analysis'), 8, 'and no longer once they are compared');
  state.caseId = 2; state.caseGeneration++;
  await answered('r4');
  assert.equal(told('analysis'), 8, 'another case is opened, not changed');
});
