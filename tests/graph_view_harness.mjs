import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';
import test from 'node:test';

const root = fileURLToPath(new URL('../', import.meta.url));
const sandbox = { window: {} };
vm.runInNewContext(readFileSync(`${root}static/graph-view.js`, 'utf8'), sandbox, { filename: 'graph-view.js' });
const view = sandbox.window.FundsGraphView;
const sorted = values => [...values].sort();
const account = i => `SYN-${String(i).padStart(5, '0')}`;
function star(size = 1000) {
  return { nodes: [{ account: 'ROOT', is_main: 1 }, ...Array.from({ length: size }, (_, i) => ({ account: account(i) }))],
    edges: Array.from({ length: size }, (_, i) => ({ source: 'ROOT', target: account(i),
      total: i % 2 ? '9999999999999999.99' : '0.01',
      amount_totals: [{ currency: i % 2 ? 'USD' : 'CNY', amount: i % 2 ? '9999999999999999.99' : '0.01' }] })) };
}

test('indexing and expansion leave huge amounts, cents, currency groups and frozen graph objects unchanged', () => {
  const graph = star(), original = JSON.stringify(graph);
  for (const edge of graph.edges) { Object.freeze(edge.amount_totals[0]); Object.freeze(edge.amount_totals); Object.freeze(edge); }
  graph.nodes.forEach(Object.freeze); Object.freeze(graph.nodes); Object.freeze(graph.edges); Object.freeze(graph);
  const index = view.createIndex(graph);
  view.neighborhood(index, 'ROOT', { visible: new Set(['ROOT']), limit: 200 });
  view.neighborhood(index, account(999), { visible: new Set(['ROOT']) });
  assert.equal(JSON.stringify(graph), original);
  assert.equal(index.edgeByKey.get(`ROOT=>${account(999)}`).total, '9999999999999999.99');
  assert.equal(index.edgeByKey.get(`ROOT=>${account(999)}`).amount_totals[0].amount, '9999999999999999.99');
  assert.equal(index.edgeByKey.get(`ROOT=>${account(0)}`).amount_totals[0].amount, '0.01');
  assert.equal(index.edgeByKey.get(`ROOT=>${account(0)}`).amount_totals[0].currency, 'CNY');
});

test('one-hop expansion reports every hidden neighbor and adds deterministic batches', () => {
  const graph = star(), index = view.createIndex(graph), visible = new Set(['ROOT']);
  const first = view.neighborhood(index, 'ROOT', { limit: 50, visible });
  assert.equal(first.rootFound, true); assert.equal(first.totalNeighbors, 1000);
  assert.equal(first.added, 50); assert.equal(first.remaining, 950); assert.equal(first.nodeIds.size, 51);
  assert.equal(visible.size, 1);
  assert.deepEqual(sorted(first.nodeIds), ['ROOT', ...Array.from({ length: 50 }, (_, i) => account(i))]);
  const second = view.neighborhood(index, 'ROOT', { limit: 50, visible: first.nodeIds });
  assert.equal(second.added, 50); assert.equal(second.remaining, 900); assert.equal(second.nodeIds.size, 101);
  assert.equal(first.nodeIds.size, 51);
  let current = second;
  for (let i = 0; i < 18; i++) current = view.neighborhood(index, 'ROOT', { visible: current.nodeIds });
  assert.equal(current.nodeIds.size, 1001); assert.equal(current.remaining, 0);
  assert.equal(view.neighborhood(index, 'ROOT', { visible: current.nodeIds }).added, 0);
});

test('expansion respects direction, excludes self-loops and never traverses a second hop', () => {
  const index = view.createIndex({ nodes: ['R', 'IN', 'OUT', 'TWO', 'ISOLATED'].map(account => ({ account })), edges: [
    { source: 'IN', target: 'R' }, { source: 'R', target: 'OUT' }, { source: 'OUT', target: 'TWO' },
    { source: 'R', target: 'R' }, { source: 'R', target: 'MISSING' },
  ] });
  assert.deepEqual(sorted(view.neighborhood(index, 'R', { direction: 'in' }).nodeIds), ['IN', 'R']);
  assert.deepEqual(sorted(view.neighborhood(index, 'R', { direction: 'out' }).nodeIds), ['OUT', 'R']);
  assert.deepEqual(sorted(view.neighborhood(index, 'R').nodeIds), ['IN', 'OUT', 'R']);
  const isolated = view.neighborhood(index, 'ISOLATED');
  assert.deepEqual(sorted(isolated.nodeIds), ['ISOLATED']); assert.equal(isolated.remaining, 0);
  assert.equal(index.edgeKeys.size, 4);
});

test('limits remain bounded and malformed limits use safe defaults', () => {
  const index = view.createIndex(star());
  assert.equal(view.neighborhood(index, 'ROOT', { limit: 1e9 }).added, 200);
  assert.equal(view.neighborhood(index, 'ROOT', { limit: -5 }).added, 1);
  assert.equal(view.neighborhood(index, 'ROOT', { limit: 3.9 }).added, 3);
  for (const limit of [NaN, Infinity, '200', undefined]) assert.equal(view.neighborhood(index, 'ROOT', { limit }).added, 50);
});

test('indexes remain case-local even for overlapping account IDs and stale visible sets', () => {
  const a = view.createIndex({ nodes: [{ account: 'SHARED' }, { account: 'CASE-A' }], edges: [{ source: 'SHARED', target: 'CASE-A' }] });
  const b = view.createIndex({ nodes: [{ account: 'SHARED' }, { account: 'CASE-B' }], edges: [{ source: 'SHARED', target: 'CASE-B' }] });
  const visibleA = view.neighborhood(a, 'SHARED').nodeIds;
  assert.deepEqual(sorted(view.neighborhood(b, 'SHARED', { visible: visibleA }).nodeIds), ['CASE-B', 'SHARED']);
  const missing = view.neighborhood(b, 'CASE-A', { visible: visibleA });
  assert.equal(missing.rootFound, false); assert.deepEqual(sorted(missing.nodeIds), ['SHARED']);
  assert.equal(missing.added, 0); assert.equal(missing.totalNeighbors, 0); assert.equal(missing.remaining, 0);
  assert.deepEqual(sorted(visibleA), ['CASE-A', 'SHARED']);
});

test('packed incidence keeps endpoint direction, duplicate order, isolated accounts and one self-loop entry',()=>{
  const nodes=['0001','%=>','C','empty'].map(account=>({account}));
  const edges=[
    {source:'0001',target:'%=>',total:'10000000000000000.01'},
    {source:'%=>',target:'0001'}, {source:'0001',target:'0001'},
    {source:'C',target:'0001'}, {source:'C',target:'missing'}, {source:'0001',target:'%=>',total:'1.01'}
  ];
  const index=view.createIndex({nodes,edges});
  const first='0001=>%25=%3E', order=[first,'%25=%3E=>0001','0001=>0001','C=>0001'];
  assert.deepEqual([...index.incidentEdges.get('0001')],order);
  assert.equal(index.incidentEdges.maxDegree,4);
  assert.equal(index.incidentEdges.get('missing'),undefined);
  assert.equal(index.incidentEdges.get('empty').size,0);
  assert.equal(index.incidentEdges.has('empty'),true);
  assert.equal(index.edgeByKey.get(first),edges.at(-1));
  assert.deepEqual([...index.incoming.get('0001')],['%=>','C']);
  assert.deepEqual([...index.outgoing.get('0001')],['%=>']);
  index.incidentEdges.get('0001').clear();
  assert.deepEqual([...index.incidentEdges.get('0001')],order);
});
