// Core trace review item 8: two different edges must keep their own facts in
// the current-view snapshot that the HTML export posts.
//
// Runs the real static/app.js renderGraph, collectGraphSnapshot and HTML export
// command against a synthetic G6 stand-in. Account texts are importable CSV
// values whose "source=>target" concatenations collide. Expected values are
// written by hand below, never read from production code.
//
// FT_REVIEW8_GRAPH may supply the real /api/graph response for the same
// synthetic case (tests/test_core_trace_review_8.py); the harness then prints
// the exact export request as FT_REVIEW8_HTML_REQUEST=<base64 json> so the Python test
// can replay it against the real HTML export endpoint.
import assert from 'node:assert/strict';
import test from 'node:test';
import { harness } from './legacy_navigation_harness.mjs';

const synthetic = {
  analysis_revision: '0'.repeat(32), membership_digest: '0'.repeat(64),
  statistics_policy: 'selected-transactions-v1', transaction_count: 2, tracked_ids: [1, 2], main_accounts: [], focus_nodes: [],
  nodes: ['SYN-A', 'SYN-A=>SYN-B', 'SYN-C', 'SYN-B=>SYN-C'].map(account => ({ account, name: '', is_main: 0, is_same_name: 0,
    in_cnt: 0, out_cnt: 0, in_amt: '0.00', out_amt: '0.00', in_totals: [], out_totals: [] })),
  edges: [
    { source: 'SYN-A=>SYN-B', target: 'SYN-C', ids: [1], cnt: 1, total: '12.00', currencies: ['CNY'],
      amount_totals: [{ currency: 'CNY', amount: '12.00' }], source_name: '', target_name: '', summaries: [] },
    { source: 'SYN-A', target: 'SYN-B=>SYN-C', ids: [2], cnt: 1, total: '8.00', currencies: ['CNY'],
      amount_totals: [{ currency: 'CNY', amount: '8.00' }], source_name: '', target_name: '', summaries: [] },
  ],
};

// Hand-written facts: each original transfer keeps its own endpoints and ID.
const expectedFacts = graph => {
  const twelve = graph.edges.find(edge => edge.total === '12.00'), eight = graph.edges.find(edge => edge.total === '8.00');
  return [
    { source: 'SYN-A=>SYN-B', target: 'SYN-C', ids: twelve.ids.map(String), total: '12.00' },
    { source: 'SYN-A', target: 'SYN-B=>SYN-C', ids: eight.ids.map(String), total: '8.00' },
  ];
};
// The snapshot is built inside the app's VM realm; copy its ID arrays into this
// realm so deepStrictEqual compares values, not array prototypes.
const factsOf = edges => Array.from(edges, edge => ({ source: edge.source, target: edge.target,
  ids: Array.from(edge.data?.ids || [], String), total: edge.data?.total }))
  .sort((a, b) => a.total.localeCompare(b.total));
const sortFacts = facts => [...facts].sort((a, b) => a.total.localeCompare(b.total));

const own = value => JSON.parse(JSON.stringify(value));   // copy VM-realm values into this realm

function scene(graph) {
  const h = harness('app.js'), env = h.run('globalThis'), state = h.run('state');
  const makeItem = model => ({ model, states: new Set(), getModel() { return this.model; },
    getContainer: () => ({ get: () => [] }), getKeyShape: () => ({ attr: () => [['M', 0, 0], ['L', 200, 200]] }) });
  class Graph {
    constructor(options) { this.options = options; this.events = new Map(); this.nodes = []; this.edges = []; this.zoom = 1; }
    on(name, callback) { if (!this.events.has(name)) this.events.set(name, []); this.events.get(name).push(callback); }
    get(name) { return name === 'canvas' ? { get: () => ({ style: {} }) } : this.options?.[name] ?? null; }
    getNodes() { return this.nodes; }
    getEdges() { return this.edges; }
    findById(id) { return [...this.nodes, ...this.edges].find(item => item.getModel().id === id); }
    getPointByClient(x, y) { return { x, y }; } getPointByCanvas(x, y) { return { x, y }; }
    getCanvasByPoint(x, y) { return { x, y }; } getZoom() { return this.zoom; }
    data(data) { this.changeData(data); }
    // Real G6 keeps every edge model as its own item; it never merges two
    // edges because an application-level string key happens to coincide.
    changeData(data) {
      const update = (models, old) => models.map(model => {
        const previous = old.find(item => model.id ? item.model.id === model.id
          : item.model.source === model.source && item.model.target === model.target);
        if (previous) { previous.model = { ...model }; return previous; }
        return makeItem({ ...model });
      });
      this.nodes = update(data.nodes, this.nodes); this.edges = update(data.edges, this.edges);
    }
    updateItem(item, changes) { Object.assign(item.model, changes); }
    setItemState(item, name, on) { on ? item.states.add(name) : item.states.delete(name); }
    clearItemStates(item) { for (const target of item ? [item] : [...this.nodes, ...this.edges]) target.states.clear(); }
    findAllByState(kind, name) { return (kind === 'node' ? this.nodes : this.edges).filter(item => item.states.has(name)); }
    destroy() { this.destroyed = true; } clear() { this.nodes = []; this.edges = []; }
    render() {} paint() {} setAutoPaint() {} stopLayout() {} changeSize() {}
  }
  env.G6 = { Graph };
  for (const name of ['scheduleGraphLabels', 'scheduleGraphViewport', 'rebuildGraphViewport', 'restoreGraphClipping',
    'applyGraphLabels', 'fitGraph']) env[name] = () => {};
  const caseId = Number(process.env.FT_REVIEW8_CASE || 1);
  h.element('#caseSelect').value = String(caseId);
  state.caseId = caseId; state.graphLoading = false; state.forceFit = false; state.edgeType = 'polyline';
  h.run('initGraph()');
  h.bindApp();
  state.lastGraph = JSON.parse(JSON.stringify(graph));
  state.positions = Object.fromEntries(graph.nodes.map((node, index) => [node.account, { x: 100 + index * 150, y: 100 + (index % 2) * 120 }]));
  h.run('renderGraph()');
  state.graphInited = true; state.graphLoading = false;
  return { h, env, state };
}

test('core trace review 8: rendered graph keeps both colliding-key edges as separate items', () => {
  const graph = process.env.FT_REVIEW8_GRAPH ? JSON.parse(process.env.FT_REVIEW8_GRAPH) : synthetic;
  const { state } = scene(graph);
  const live = state.graph.getEdges().map(item => item.getModel());
  assert.deepEqual(sortFacts(live.map(model => ({ source: model.source, target: model.target,
    ids: (model.data?.ids || []).map(String), total: model.data?.total }))), sortFacts(expectedFacts(graph)));
});

test('core trace review 8: current-view snapshot and HTML export request keep each edge\'s own facts', async () => {
  const graph = process.env.FT_REVIEW8_GRAPH ? JSON.parse(process.env.FT_REVIEW8_GRAPH) : synthetic;
  const { h } = scene(graph);
  const posted = [];
  h.network(async (path, options = {}) => {
    if (path === '/api/export/graph.html') {
      posted.push(JSON.parse(options.body));
      return { ok: true, status: 200, headers: { get: () => 'text/html' }, blob: async () => new Blob(['synthetic']) };
    }
    if (path.startsWith('/api/main-accounts')) return { ok: true, status: 200, headers: { get: () => 'application/json' }, json: async () => [] };
    return { ok: true, status: 200, headers: { get: () => 'application/json' }, json: async () => ({}) };
  });
  const snapshot = await h.run('window.__collectSnapshot()');
  await h.sampleExport('html');
  assert.equal(posted.length, 1, 'the real HTML export command posts one snapshot');
  if (process.env.FT_REVIEW8_GRAPH) console.log('FT_REVIEW8_HTML_REQUEST=' + Buffer.from(JSON.stringify(posted[0])).toString('base64'));
  const expected = sortFacts(expectedFacts(graph));
  assert.deepEqual(factsOf(snapshot.edges), expected, 'current-view snapshot');
  assert.deepEqual(factsOf(posted[0].edges), expected, 'HTML export request');
});

test('an exported page says where a relation counts records of another relation\'s payment', async () => {
  const graph = own(synthetic), [paid, other] = graph.edges;
  graph.nodes.find(node => node.account === 'SYN-C').name = '合成丙';
  Object.assign(other, { cnt: 0, total: '0.00', currencies: [], amount_totals: [], counted_elsewhere: 1,
    counted_on: [{ source: paid.source, target: paid.target }] });
  const { h } = scene(graph);
  const said = async options => own(await h.run(`window.__collectSnapshot(${JSON.stringify(options)})`)).edges
    .map(edge => [edge.label, edge.data.counted_on_text]);
  assert.deepEqual(await said({}), [['¥12.00\n1笔', undefined],
    ['已计入另一连线', '本连线有 1 条记录计入另一连线「SYN-A=>SYN-B → 合成丙 SYN-C，原始账号」，此处不重复计。']]);
  // An internal key is never shown: neither an account resolved from evidence nor a party known by name only.
  for (const [end, name, leaf, words] of [['fte_0123', '合成丁', undefined, '「合成丁 → 合成丙 SYN-C，证据解析的账户」'],
    ['fte_0123', '', undefined, '「— → 合成丙 SYN-C，证据解析的账户」'],
    ['ftn_0123', '合成戊', { own_account: 'SYN-C' }, '「合成戊 → 合成丙 SYN-C，原始账号」']]) {
    const inner = own(graph);
    Object.assign(inner.nodes.find(node => node.account === paid.source), { account: end, name, ...(leaf ? { name_leaf: leaf } : {}) });
    inner.edges[0].source = inner.edges[1].counted_on[0].source = end;
    const shown = own(await scene(inner).h.run('window.__collectSnapshot()')).edges[1].data.counted_on_text;
    assert.equal(shown, `本连线有 1 条记录计入另一连线${words}，此处不重复计。`);
  }
  // A saved canvas is drawn again from the case: it keeps no such sentence.
  assert.deepEqual((await said({ scope: 'all', embedPhotos: false })).map(([, text]) => text), [undefined, undefined]);
});

// ---- the key itself, and canvases saved before it -------------------------------------------

test('the edge key is an endpoint pair that reads back one way and keeps ordinary keys', () => {
  const { h } = scene(synthetic);
  const key = (source, target) => h.run(`edgeKey(${JSON.stringify({ source, target })})`);
  assert.equal(key('SYN-A', 'SYN-B'), 'SYN-A=>SYN-B', 'ordinary accounts keep the historical text');
  const pairs = [['SYN-A=>SYN-B', 'SYN-C'], ['SYN-A', 'SYN-B=>SYN-C'], ['SYN-A=', '>SYN-B'], ['SYN-A', '=>SYN-B'], ['SYN-A=>', 'SYN-B'],
    ['50%', 'SYN-B'], ['SYN-A=%3ESYN-B', 'SYN-C'], ['%25', '%'], ['=', '>'], ['', '=>']];
  const keys = pairs.map(pair => key(...pair));
  assert.equal(new Set(keys).size, pairs.length, 'no two endpoint pairs share a key');
  for (const [index, [source, target]] of pairs.entries()) {
    assert.deepEqual(own(h.run(`edgeKeyEndpoints(${JSON.stringify(keys[index])})`)), { source, target });
  }
  // Every module that keys relations builds the same text.
  const edge = { source: 'SYN-A=>SYN-B', target: '50%' }, expected = key(edge.source, edge.target);
  const env = h.run('globalThis');
  assert.equal(env.FundsGraphRelations.edgeKey(edge), expected);
  const node = id => ({ account: id, id, x: 0, y: 0, size: 32 });
  assert.deepEqual([...env.FundsGraphView.createIndex({ nodes: [node(edge.source), node(edge.target)], edges: [edge] }).edgeKeys], [expected]);
});

const legacySnapshot = (edges, presentation, display = {}) => ({
  nodes: synthetic.nodes.map((item, index) => ({ id: item.account, x: 100 + index * 150, y: 100 })),
  edges, presentation, display: { layout: 'auto', edgeType: 'polyline', ...display }, view: {} });
const style = color => ({ stroke: color, lineWidth: 2 });
// Opening a saved canvas rebuilds the G6 stand-in; the DOM stub only lacks this listener removal.
const apply = (h, snapshot) => { h.run('document.removeEventListener = document.removeEventListener || (() => {})');
  h.run(`applyCanvasSnapshot(${JSON.stringify(snapshot)})`); };

test('an old canvas restores styles only for keys that name one endpoint pair', () => {
  const { h, state } = scene(synthetic);
  const shared = 'SYN-A=>SYN-B=>SYN-C';   // the old text of both synthetic relations
  apply(h, legacySnapshot(
    [{ source: 'SYN-A=>SYN-B', target: 'SYN-C', type: 'polyline', routeManual: true, controlPoints: [{ x: 10, y: 20 }] },
     { source: 'SYN-A', target: 'SYN-B=>SYN-C', type: 'line', routeManual: true, controlPoints: [] }],
    { edgeStyles: { [shared]: style('#ff0000'), 'SYN-X=>SYN-Y': style('#00ff00'), 'SYN-P=>SYN-Q=>SYN-R': style('#0000ff'), '50%=>SYN-Y': style('#123456') },
      edgeLabels: { [shared]: { underline: true } } }));
  // The shared key cannot say which relation was styled: neither gets it.
  // An absent relation whose old key reads one way moves to its new key ('%' is escaped there);
  // the key two relations shared and the key with two separators are dropped.
  assert.deepEqual(Object.keys(own(state.presentation.edgeStyles)).sort(), ['50%25=>SYN-Y', 'SYN-X=>SYN-Y']);
  assert.deepEqual(own(state.presentation.edgeLabels), {});
  // Bend points and line types were saved with explicit endpoints: each relation keeps its own.
  assert.deepEqual(own(state.edgeBendPos), { 'SYN-A=%3ESYN-B=>SYN-C': [{ x: 10, y: 20 }] });
  assert.deepEqual(own(state.edgeTypes), { 'SYN-A=%3ESYN-B=>SYN-C': 'polyline', 'SYN-A=>SYN-B=%3ESYN-C': 'line' });
});

test('an old key naming exactly one relation follows it to the new key', () => {
  const one = { ...synthetic, nodes: synthetic.nodes.filter(item => item.account !== 'SYN-A' && item.account !== 'SYN-B=>SYN-C'),
    edges: [synthetic.edges[0]], tracked_ids: [1], transaction_count: 1 };
  const { h, state } = scene(one);
  apply(h, legacySnapshot([{ source: 'SYN-A=>SYN-B', target: 'SYN-C' }],
    { edgeStyles: { 'SYN-A=>SYN-B=>SYN-C': style('#ff0000') }, edgeLabels: { 'SYN-A=>SYN-B=>SYN-C': { underline: true } } }));
  assert.deepEqual(Object.keys(own(state.presentation.edgeStyles)), ['SYN-A=%3ESYN-B=>SYN-C']);
  assert.deepEqual(Object.keys(own(state.presentation.edgeLabels)), ['SYN-A=%3ESYN-B=>SYN-C']);
});

test('a canvas saved with the new key keeps both relations\' own styles', async () => {
  const { h, state } = scene(synthetic);
  state.presentation.edgeStyles = { 'SYN-A=%3ESYN-B=>SYN-C': style('#ff0000'), 'SYN-A=>SYN-B=%3ESYN-C': style('#00ff00') };
  h.run('renderGraph()');
  const saved = own(await h.run("window.__collectSnapshot({ scope: 'all', embedPhotos: false })"));
  assert.equal(saved.display.edgeKeys, 'endpoint-pair-v2');
  assert.deepEqual(saved.edges.map(edge => [edge.source, edge.target, edge.style.stroke]).sort(),
    [['SYN-A', 'SYN-B=>SYN-C', '#00ff00'], ['SYN-A=>SYN-B', 'SYN-C', '#ff0000']]);
  state.presentation.edgeStyles = {};
  apply(h, saved);
  assert.deepEqual(own(state.presentation.edgeStyles), { 'SYN-A=%3ESYN-B=>SYN-C': style('#ff0000'), 'SYN-A=>SYN-B=%3ESYN-C': style('#00ff00') });
});
