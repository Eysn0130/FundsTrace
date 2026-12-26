// static/default-canvas-layout.js over a synthetic page: what is written, and what an opening takes over.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const source = readFileSync(new URL('../static/default-canvas-layout.js', import.meta.url), 'utf8');
function page() {
  const sent = [], timers = new Map(), listeners = {}; let ids = 0;
  const env = vm.createContext({
    state: { caseId: 7, canvasId: 0, layout: 'auto', layoutDirection: 'LR', positions: {}, edgeBendPos: {}, edgeLabelPos: {},
      edgeTypes: {}, lastGraph: { nodes: [{ account: 'SYN-A' }, { account: '__proto__' }], edges: [{ source: 'SYN-A', target: '__proto__' }] } },
    layoutJob: null, edgeKey: e => `${e.source}|${e.target}`, savePositions() { return 'kept'; }, jsonOpts: body => ({ body }),
    caseRequest: async (path, options) => { sent.push([path, structuredClone(options.body)]); if (env.fail) throw new Error('synthetic'); },
    setTimeout: run => { timers.set(++ids, run); return ids; }, clearTimeout: id => timers.delete(id),
    document: { querySelector: () => null },
  });
  env.window = env; env.addEventListener = (name, run) => { listeners[name] = run; };
  vm.runInContext(source, env);
  env.settle = async () => { for (const [id, run] of [...timers]) { timers.delete(id); await run(); } };
  return { env, state: env.state, sent, timers, listeners };
}
const place = state => { state.positions = Object.fromEntries([['SYN-A', { x: 10.123, y: 20 }], ['__proto__', { x: 300, y: 40 }], ['GONE', { x: 1, y: 1 }]]); };
const plain = value => JSON.parse(JSON.stringify(value));

{ // The arrangement is written once it has settled, and an unchanged one is not written again.
  const { env, state, sent } = page();
  assert.equal(env.savePositions(), 'kept'); await env.settle();
  assert.equal(sent.length, 0, 'accounts without a place are not arranged yet');
  place(state); state.layoutDirection = 'TB'; state.edgeBendPos['SYN-A|__proto__'] = [{ x: 5, y: 6 }]; state.edgeLabelPos['SYN-A|__proto__'] = .25;
  env.savePositions(); env.savePositions(); await env.settle(); env.savePositions(); await env.settle();
  assert.equal(sent.length, 1);
  assert.equal(sent[0][0], '/api/canvases/default-layout'); assert.equal(sent[0][1].case_id, 7);
  const kept = sent[0][1].layout;
  assert.deepEqual(Object.entries(kept.positions), [['SYN-A', [10.12, 20]], ['__proto__', [300, 40]]]);

  // Another opening of the case shows it again, and then has nothing to write.
  const next = page(), graph = { ...next.state.lastGraph, default_layout: kept };
  assert.equal(next.env.FundsDefaultCanvasLayout.apply(graph), true);
  assert.deepEqual(plain(Object.entries(next.state.positions)), [['SYN-A', { x: 10.12, y: 20 }], ['__proto__', { x: 300, y: 40 }]]);
  assert.equal(next.state.layoutDirection, 'TB');
  assert.deepEqual(plain([next.state.edgeBendPos, next.state.edgeLabelPos]), [{ 'SYN-A|__proto__': [{ x: 5, y: 6 }] }, { 'SYN-A|__proto__': .25 }]);
  // A later read of the same canvas never replaces what the user has moved since.
  next.state.positions['SYN-A'] = { x: 99, y: 99 };
  assert.equal(next.env.FundsDefaultCanvasLayout.apply(graph), false);
  assert.equal(next.state.positions['SYN-A'].x, 99);
}
{ // A failed write is tried again with the next change; the picture stays.
  const { env, state, sent } = page(); place(state); env.fail = true;
  env.savePositions(); await env.settle(); env.fail = false; env.savePositions(); await env.settle();
  assert.equal(sent.length, 2);
}
for (const change of [s => { s.canvasId = 3; }, s => { s.graphLoading = true; }, s => { s.screenFailed = true; }, s => { s.firstScreen = {}; },
  s => { s.lastGraph.nodes = []; }, s => { s.lastGraph.nodes = Array.from({ length: 2001 }, (_, i) => ({ account: `S${i}` })); }]) {
  const { env, state, sent } = page(); place(state); env.savePositions(); change(state); await env.settle();
  assert.equal(sent.length, 0, String(change));
}
{ // A saved canvas has its own snapshot; an unusable or foreign arrangement leaves the usual layout.
  const { env, state } = page(), apply = env.FundsDefaultCanvasLayout.apply, graph = state.lastGraph;
  for (const kept of [undefined, {}, { positions: { 'SYN-A': ['1', null], OTHER: [1, 2] } }, { positions: null }]) assert.equal(apply({ ...graph, default_layout: kept }), false);
  state.canvasId = 3; assert.equal(apply({ ...graph, default_layout: { positions: { 'SYN-A': [1, 2] } } }), false);
  assert.deepEqual(plain(state.positions), {});
}
