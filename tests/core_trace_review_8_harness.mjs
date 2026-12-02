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
const factsOf = edges => edges.map(edge => ({ source: edge.source, target: edge.target,
  ids: (edge.data?.ids || []).map(String), total: edge.data?.total }))
  .sort((a, b) => a.total.localeCompare(b.total));
const sortFacts = facts => [...facts].sort((a, b) => a.total.localeCompare(b.total));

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
