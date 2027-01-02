// static/default-canvas-layout.js over a synthetic page: what is written, and what an opening takes over.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const source = readFileSync(new URL('../static/default-canvas-layout.js', import.meta.url), 'utf8');
function page() {
  const sent = [], timers = new Map(), listeners = {}; let ids = 0;
  const env = vm.createContext({
    state: { caseId: 7, canvasId: 0, caseGeneration: 1, canvasGeneration: 1, layout: 'auto', layoutDirection: 'LR', positions: {}, edgeBendPos: {}, edgeLabelPos: {},
      edgeTypes: {}, lastGraph: { nodes: [{ account: 'SYN-A' }, { account: '__proto__' }], edges: [{ source: 'SYN-A', target: '__proto__' }] } },
    layoutJob: null, edgeKey: e => `${e.source}|${e.target}`, savePositions() { return 'kept'; }, selectCase(id) { env.state.caseId = id; env.state.caseGeneration++; }, activateCanvas(id) { env.state.canvasId = id; env.state.canvasGeneration++; },
    caseContext: () => ({ caseId: env.state.caseId, canvasId: env.state.canvasId, generation: env.state.caseGeneration, canvasGeneration: env.state.canvasGeneration }),
    fetch: async (path, options) => { sent.push([path, JSON.parse(options.body)]); await env.hold; return { ok: !env.fail, status: env.fail || 200 }; },
    setTimeout: run => { timers.set(++ids, run); return ids; }, clearTimeout: id => timers.delete(id),
    document: { querySelector: () => null },
  });
  env.window = env; env.timers = timers; env.addEventListener = (name, run) => { listeners[name] = run; };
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
  next.state.lastGraph.nodes.reverse(); next.env.savePositions(); await next.env.settle();
  assert.equal(next.sent.length, 0, 'an unchanged opening writes nothing, in whatever order the accounts are read');
  // A later read of the same canvas never replaces what the user has moved since.
  next.state.positions['SYN-A'] = { x: 99, y: 99 };
  assert.equal(next.env.FundsDefaultCanvasLayout.apply(graph), false);
  assert.equal(next.state.positions['SYN-A'].x, 99);
}
{ // A failed write is tried again with the next change; the picture stays.
  const { env, state, sent } = page(); place(state); env.fail = 500;
  env.savePositions(); await env.settle(); env.fail = false; env.savePositions(); await env.settle();
  assert.equal(sent.length, 2);
}
{ // Refused while a case is recalculated, it is sent again without a change, also from another case; the newest wins.
  const { env, state, sent } = page(); place(state); env.fail = 409;
  env.savePositions(); await env.settle(); assert.equal(env.timers.size, 1);
  state.positions['SYN-A'] = { x: 77, y: 0 }; env.savePositions(); env.selectCase(8);
  env.fail = 0; await env.settle(); await env.settle();
  assert.deepEqual(sent.slice(1).map(([, body]) => [body.case_id, body.layout.positions['SYN-A'][0]]), [[7, 77]]);
}
for (const change of [s => { s.canvasId = 3; }, s => { s.graphLoading = true; }, s => { s.screenFailed = true; }, s => { s.firstScreen = {}; }]) {
  const { env, state, sent } = page(); place(state); env.savePositions(); change(state); await env.settle();
  assert.equal(sent.length, 0, String(change));
}
{ // A saved canvas has its own snapshot; an unusable or foreign arrangement leaves the usual layout.
  const { env, state } = page(), apply = env.FundsDefaultCanvasLayout.apply, graph = state.lastGraph;
  for (const kept of [undefined, {}, { positions: { 'SYN-A': ['1', null], OTHER: [1, 2] } }, { positions: null }]) assert.equal(apply({ ...graph, default_layout: kept }), false);
  state.canvasId = 3; assert.equal(apply({ ...graph, default_layout: { positions: { 'SYN-A': [1, 2] } } }), false);
  assert.deepEqual(plain(state.positions), {});
}
{ // Only the first graph of an opening takes it over, an empty one included; the next opening does again.
  const { env, state } = page(), apply = env.FundsDefaultCanvasLayout.apply, graph = state.lastGraph;
  const default_layout = { positions: Object.fromEntries([['SYN-A', [1, 2]], ['__proto__', [3, 4]]]) };
  assert.equal(apply({ nodes: [], edges: [], default_layout }), false);
  assert.equal(apply({ ...graph, default_layout }), false);
  env.selectCase(8); env.selectCase(7); assert.equal(apply({ ...graph, default_layout }), true);
}
{ // A few old places among many new accounts are no picture.
  const { env, state } = page(), nodes = Array.from({ length: 100 }, (_, i) => ({ account: `S${i}` }));
  const some = count => ({ positions: Object.fromEntries(nodes.slice(0, count).map(({ account }, i) => [account, [i, i]])) });
  assert.equal(env.FundsDefaultCanvasLayout.apply({ nodes, edges: [], default_layout: some(3) }), false);
  env.selectCase(8); env.selectCase(7);
  assert.equal(env.FundsDefaultCanvasLayout.apply({ nodes, edges: [], default_layout: some(90) }), true);
  assert.equal(Object.keys(state.positions).length, 90);
}
for (const nodes of [[], Array.from({ length: 2001 }, (_, i) => ({ account: `S${i}` }))]) {
  // An emptied canvas, or one grown past the limit, keeps nothing, and says so once.
  const { env, state, sent } = page(); place(state); env.savePositions(); await env.settle();
  state.lastGraph.nodes = nodes; env.savePositions(); await env.settle(); env.savePositions(); await env.settle();
  assert.deepEqual(plain(sent.slice(1)), [['/api/canvases/default-layout', { case_id: 7, layout: {} }]]);
}
{ // One request at a time, the newest content last.
  const { env, state, sent } = page(); place(state);
  let release; env.hold = new Promise(done => { release = done; });
  const move = x => { state.positions['SYN-A'] = { x, y: 0 }; env.savePositions(); for (const [id, run] of [...env.timers]) { env.timers.delete(id); run(); } };
  move(1); move(2); move(3); assert.equal(sent.length, 1);
  release(); await new Promise(done => setTimeout(done));
  assert.deepEqual(sent.map(([, body]) => body.layout.positions['SYN-A'][0]), [1, 3]);
}
{ // A move just before leaving is written for the case it was made in.
  const { env, state, sent } = page(); place(state); env.savePositions(); env.selectCase(8); await env.settle();
  assert.deepEqual(sent.map(([, body]) => body.case_id), [7]);
}
