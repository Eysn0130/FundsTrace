import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';

// The real 2+1-in-progress dot code from static/app.js: the blue dot, the
// passive queue reads and the breathing rings, with synthetic relations and a
// scripted queue. No server, browser or business data.
const app = readFileSync(new URL('../static/app.js', import.meta.url), 'utf8');
const slice = (from, to) => {
  const start = app.indexOf(from), end = app.indexOf(to, start);
  assert.ok(start >= 0 && end > start, `${from} not found`);
  return app.slice(start, end);
};
const code = slice('function traceDotEdgeHits(', 'async function openDirectionQuestion(')
  + slice('const DOT_PAINT=', '/* P0-3: a small dot')
  + slice('const MIRROR_DOT_SHAPES', 'function syncGraphEdgeLabels(')
  + slice('const TRACE_NODE_DOT_SHAPES', '// Commands retain their opening selection');
const YELLOW = '#ffb81c', BLUE = '#3b9eff';

function shapeOf(name, attrs, at) {
  const cfg = { name };
  return { cfg, attrs: { ...attrs }, destroyed: false, get: key => cfg[key], set(key, value) { cfg[key] = value; },
    attr(next) { if (typeof next === 'object') Object.assign(this.attrs, next); else return this.attrs[next]; },
    remove() { this.destroyed = true; at.splice(at.indexOf(this), 1); }, show() {},
    getCanvasBBox() { const { x, y, r } = this.attrs; return { minX: x - r, minY: y - r, maxX: x + r, maxY: y + r }; } };
}
function groupOf() {
  const children = [], cfg = { children };
  return { children, get: key => cfg[key], set(key, value) { cfg[key] = value; },
    addShape(_kind, config) { const shape = shapeOf(config.name, config.attrs, children); children.push(shape); return shape; } };
}
function harness({ reduced = false } = {}) {
  const timers = [], requests = [], loads = [], layers = [], order = [], signals = [];
  let paints = 0;
  const element = kind => {
    const node = { kind, children: [], style: {}, hidden: false, className: '', attributes: {},
      setAttribute(key, value) { node.attributes[key] = value; },
      appendChild(child) { node.children.push(child); child.parent = node; return child; },
      remove() { const list = node.parent?.children; if (list) list.splice(list.indexOf(node), 1); node.parent = null; } };
    return node;
  };
  const container = Object.assign(element('div'), { clientWidth: 900, clientHeight: 600 });
  const graph = { destroyed: false, get: () => undefined, paint() { paints++; } };
  const state = { caseId: 2, canvasId: 0, caseGeneration: 1, canvasGeneration: 1, graph, graphLoading: false, ctx: null, search: { page: 3 },
    lastGraph: { analysis_revision: 'r1' },
    graphView: { exportDepth: 0, mirrorDotEdges: new Map(), traceDotNodes: new Set(), cardMarkNodes: new Set(), edgeItems: new Map(), nodeItems: new Map() } };
  let answer = { analysis_revision: 'r1', busy: false, pending: [] };
  const context = vm.createContext({
    state, layoutJob: null, console, edgeKey: edge => edge.source + '=>' + edge.target, Date, Number, Math, Object, Set, Map, Array, String, AbortController, encodeURIComponent,
    $: selector => selector === '#graphContainer' ? container : null,
    document: { createElement: kind => { const node = element(kind); if (kind === 'div') layers.push(node); return node; } },
    window: { matchMedia: () => ({ matches: reduced }) },
    setTimeout(callback, delay) { const timer = { callback, delay, live: true }; timers.push(timer); return timer; },
    clearTimeout(timer) { if (timer) timer.live = false; },
    caseContext: () => ({ caseId: state.caseId, canvasId: state.canvasId, generation: state.caseGeneration, canvasGeneration: state.canvasGeneration }),
    isCurrentCase: bound => bound.caseId === state.caseId && bound.generation === state.caseGeneration
      && bound.canvasId === state.canvasId && bound.canvasGeneration === state.canvasGeneration,
    api: async (url, options) => {
      requests.push(url); signals.push(options?.signal);
      const reply = typeof answer === 'function' ? answer(options) : answer;
      if (reply instanceof Error) throw reply;
      return reply;
    },
    loadGraph: async (...args) => { loads.push(args); order.push('graph:' + args[2]?.tableQuery); await context.onLoad?.(); },
    refreshStats: async () => { order.push('stats'); },
    doSearch: async (page, options) => { order.push(`rows:${page}:${options?.refresh}`); },
    graphTextSize: text => ({ width: String(text).length * 6 + 12 }), effectiveGraphLabelStyle: () => ({ fill: '#223344' }),
    indexNodeHit: () => ({ minX: 0, maxX: 1, minY: 0, maxY: 1 }),
  });
  vm.runInContext(code, context);
  // One relation per kind of dot, drawn with the real edge-dot code.
  const edge = (key, hits, x) => {
    const group = groupOf(), item = { destroyed: false, getContainer: () => group, getKeyShape: () => ({ getPoint: () => ({ x, y: 40 }) }) };
    state.graphView.mirrorDotEdges.set(key, hits); state.graphView.edgeItems.set(key, item);
    item.sync = () => context.syncMirrorDot(item, key, { label: '¥1.00\n1笔' }, { bbox: { minX: x - 30, maxX: x, minY: 30, maxY: 60 } });
    item.sync();
    item.dot = () => group.children.find(shape => shape.get('name') === 'funds-mirror-dot');
    return item;
  };
  // Timers fire in the order they were set, each at most once.
  const run = async delay => {
    const timer = timers.find(item => item.live && (delay === undefined || item.delay === delay));
    assert.ok(timer, `no live timer${delay === undefined ? '' : ' of ' + delay + ' ms'}`);
    timer.live = false; await timer.callback();
    await new Promise(resolve => setImmediate(resolve));
  };
  // The queue reads, apart from the 220 ms settling of the rings.
  const live = () => timers.filter(timer => timer.live && timer.delay !== 220).map(timer => timer.delay);
  const poll = () => run(live()[0]);
  return { context, state, container, graph, timers, requests, loads, layers, order, signals, edge, run, live, poll,
    paints: () => paints, reply(value) { answer = value; },
    rings: () => container.children.flatMap(layer => layer.children) };
}
const scene = options => {
  const h = harness(options);
  const pair = h.edge('A=>B', [{ group_key: 'g1', anchor: '11' }], 200);
  const step = h.edge('B=>C', [{ kind: 'trace', anchor: '21' }], 400);
  const side = h.edge('C=>D', [{ kind: 'same_side', group_key: 'g1', anchor: '31' }], 600);
  return { ...h, pair, step, side, fills: () => [pair, step, side].map(item => item.dot().attrs.fill).join() };
};
const asking = { domain: 'pair', position: 'group:g1' }, tracing = { domain: 'trace', position: 'step:0:21:target' };

test('only a question the queue still holds turns its dot blue, and only for the kinds asked in the background', async () => {
  const h = scene();
  assert.equal(h.fills(), [YELLOW, YELLOW, YELLOW].join(), 'an undecided question starts as the static yellow dot');
  h.context.watchGraphAsking();
  assert.deepEqual(h.live(), [300]);
  h.reply({ analysis_revision: 'r1', busy: true, pending: [asking, tracing, { domain: 'import', position: 'group:g1' }] });
  await h.run(300);
  assert.deepEqual(h.requests, ['/api/v1/cases/2/decisions/status']);
  assert.equal(h.fills(), [BLUE, BLUE, YELLOW].join(), 'a same-side pair is never asked in the background and stays yellow');
  assert.equal(h.pair.dot().attrs.stroke, '#0b4a8f');
  assert.equal(h.paints(), 1, 'one repaint for the whole change');
  const place = dot => [dot.attrs.x, dot.attrs.y, dot.attrs.r, dot.attrs.cursor].join();
  assert.equal(place(h.pair.dot()), '202,31,2.5,pointer', 'place, size and click target are those of the yellow dot');
  // A relation drawn again while its question is asked is drawn blue at once.
  h.pair.sync();
  assert.equal(h.pair.dot().attrs.fill, BLUE);
  // A step asked from its source is the same dot.
  h.reply({ analysis_revision: 'r1', busy: true, pending: [{ domain: 'trace', position: 'step:0:21:source' }] });
  await h.run(1500);
  assert.equal(h.fills(), [YELLOW, BLUE, YELLOW].join());
  // Another canvas of the case asks about its own steps.
  h.reply({ analysis_revision: 'r1', busy: true, pending: [{ domain: 'trace', position: 'step:7:21:target' }] });
  await h.run(1500);
  assert.equal(h.fills(), [YELLOW, YELLOW, YELLOW].join());
  // Never in an exported picture.
  h.reply({ analysis_revision: 'r1', busy: true, pending: [asking] });
  await h.run(1500);
  assert.equal(h.pair.dot().attrs.fill, BLUE);
  h.state.graphView.exportDepth = 1; h.pair.sync();
  assert.equal(h.pair.dot(), undefined);
  h.state.graphView.exportDepth = 0; h.pair.sync();
  assert.equal(h.pair.dot().attrs.fill, BLUE, 'and back after it');
});

test('a question left undecided gives the yellow dot back; reads stop when the case has nothing queued', async () => {
  const h = scene();
  h.context.watchGraphAsking();
  h.reply({ analysis_revision: 'r1', busy: true, pending: [asking] });
  await h.run(300);
  assert.equal(h.fills(), [BLUE, YELLOW, YELLOW].join());
  const painted = h.paints();
  await h.run(1500);
  assert.equal(h.paints(), painted, 'a read that changes nothing repaints nothing');
  h.reply({ analysis_revision: 'r1', busy: false, pending: [] });
  await h.run(1500);
  assert.equal(h.fills(), [YELLOW, YELLOW, YELLOW].join(), 'same revision: nothing was written, the question stays for the user');
  assert.deepEqual(h.live(), [], 'no timer is left');
  assert.equal(h.loads.length, 0, 'and the graph is not read again');
  assert.equal(h.requests.length, 3);
  // The reads slow down while the queue works.
  h.context.watchGraphAsking();
  h.reply({ analysis_revision: 'r1', busy: true, pending: [tracing] });
  const waits = [];
  for (let i = 0; i < 14; i++) { waits.push(h.live()[0]); await h.poll(); }
  assert.deepEqual(waits, [300, ...Array(6).fill(1500), ...Array(6).fill(3000), 10000]);
});

test('an answered question keeps its dot until the graph without it is drawn, with one read of the graph', async () => {
  const h = scene();
  h.context.watchGraphAsking();
  h.reply({ analysis_revision: 'r1', busy: true, pending: [asking, tracing] });
  await h.run(300);
  assert.equal(h.fills(), [BLUE, BLUE, YELLOW].join());
  // The pair was answered and written: the case has a new revision.
  let during;
  h.context.onLoad = () => { during = h.fills(); };
  h.reply({ analysis_revision: 'r2', busy: true, pending: [tracing] });
  await h.run(1500);
  assert.equal(h.loads.length, 1);
  assert.equal(during, [BLUE, BLUE, YELLOW].join(), 'no yellow flash before the fresh graph');
  // The reader owns the table query: the screen is not withdrawn, the camera and filters stay.
  assert.deepEqual(h.order, ['graph:caller', 'stats', 'rows:3:true'], 'graph, then statistics, then the rows shown');
  // This graph read published nothing new: the dot is shown as left undecided, and the graph is not read in a loop.
  assert.equal(h.fills(), [YELLOW, BLUE, YELLOW].join());
  await h.poll(); await h.poll();
  assert.equal(h.loads.length, 1, 'one read of the graph per answer');
  // While a review card is open the graph under it is not replaced.
  h.reply({ analysis_revision: 'r3', busy: false, pending: [] });
  h.state.ctx = { closed: false };
  await h.poll();
  assert.equal(h.loads.length, 1);
  assert.equal(h.fills(), [YELLOW, BLUE, YELLOW].join(), 'the answered step keeps its dot meanwhile');
  h.state.ctx = { closed: true };
  // Nor while a picture is exported, a selection dragged, a layout or a command runs, or a graph loads.
  for (const [hold, release] of [
    [() => { h.state.graphView.exportDepth = 1; }, () => { h.state.graphView.exportDepth = 0; }],
    [() => { h.state.graphSelection = { status: () => ({ dragging: true }) }; }, () => { h.state.graphSelection = null; }],
    [() => { h.context.window.FundsCanvasEditor = { history: { status: () => ({ busy: true }) } }; }, () => { delete h.context.window.FundsCanvasEditor; }],
    [() => { h.context.window.FundsGraphMotion = { moving: () => true }; }, () => { delete h.context.window.FundsGraphMotion; }],
    [() => { h.state.graphLoading = true; }, () => { h.state.graphLoading = false; }]]) {
    hold(); await h.poll(); release();
    assert.equal(h.loads.length, 1);
  }
  await h.poll();
  assert.equal(h.loads.length, 2);
  assert.deepEqual(h.live(), [], 'nothing is queued any more');
});

test('questions of other domains keep no read going, and the watch ends with the run budget', async () => {
  const h = scene();
  h.context.watchGraphAsking();
  h.reply({ analysis_revision: 'r1', busy: true, pending: [{ domain: 'import', position: 'group:g1' }] });
  await h.run(300);
  assert.equal(h.fills(), [YELLOW, YELLOW, YELLOW].join());
  assert.deepEqual(h.live(), [], 'an import question changes no dot of the canvas');
  // Four hours after its last trigger the watch stops and gives the yellow dots back.
  const clock = h.context.Date.now; let now = clock();
  h.context.Date = Object.assign(Object.create(Date), { now: () => now });
  h.context.watchGraphAsking();
  h.reply({ analysis_revision: 'r1', busy: true, pending: [asking] });
  await h.run(300);
  assert.equal(h.pair.dot().attrs.fill, BLUE);
  now += 4 * 60 * 60 * 1000 + 1;
  await h.poll();
  assert.equal(h.pair.dot().attrs.fill, YELLOW);
  assert.deepEqual(h.live(), []);
});

test('while the background still lists its questions the canvas waits without a blue dot, for a bounded time', async () => {
  const h = scene();
  let now = 1000;
  h.context.Date = Object.assign(Object.create(Date), { now: () => now });
  h.context.watchGraphAsking();
  h.reply({ analysis_revision: 'r1', busy: true, pending: [] });
  await h.run(300);
  for (let i = 0; i < 7; i++) await h.poll();
  assert.equal(h.fills(), [YELLOW, YELLOW, YELLOW].join(), 'no position, no blue');
  assert.equal(h.paints(), 0);
  assert.deepEqual(h.live(), [3000]);
  h.reply({ analysis_revision: 'r1', busy: true, pending: [asking] });
  await h.poll();
  assert.equal(h.fills(), [BLUE, YELLOW, YELLOW].join(), 'only the position given');
  assert.deepEqual(h.live(), [1500], 'the interval starts again with the questions');
  // Listing that never ends is given up; a later trigger waits anew.
  h.reply({ analysis_revision: 'r1', busy: true, pending: [] });
  await h.poll();
  assert.equal(h.fills(), [YELLOW, YELLOW, YELLOW].join());
  now += 10 * 60 * 1000 + 1;
  await h.poll();
  assert.deepEqual(h.live(), []);
  h.context.watchGraphAsking(); await h.run(300);
  assert.equal(h.live().length, 1);
  h.reply({ analysis_revision: 'r1', busy: false, pending: [] });
  await h.poll();
  assert.deepEqual(h.live(), [], 'an idle queue is not read again');
  // Leaving the canvas ends the wait.
  h.reply({ analysis_revision: 'r1', busy: true, pending: [] });
  h.context.watchGraphAsking(); await h.run(300);
  h.context.resetGraphAsking();
  assert.deepEqual(h.live(), []);
});

test('the listing field decides over an import question; a second listing and one after an answer are waited for too', async () => {
  const h = scene(), importing = { domain: 'import', position: 'group:g1' };
  let now = 1000;
  h.context.Date = Object.assign(Object.create(Date), { now: () => now });
  h.context.watchGraphAsking();
  h.reply({ analysis_revision: 'r1', busy: true, listing: true, pending: [importing] });
  await h.run(300);
  assert.deepEqual(h.live(), [1500], 'still listing beside an import question');
  assert.equal(h.fills(), [YELLOW, YELLOW, YELLOW].join());
  // Questions asked for longer than the listing limit do not use up the wait of the next listing.
  h.reply({ analysis_revision: 'r1', busy: true, listing: true, pending: [asking] });
  await h.poll();
  assert.equal(h.fills(), [BLUE, YELLOW, YELLOW].join());
  now += 11 * 60 * 1000;
  h.reply({ analysis_revision: 'r1', busy: true, listing: true, pending: [importing] });
  await h.poll();
  assert.equal(h.live().length, 1);
  // The answer is written while the background lists on: one graph read, and the queue is still read.
  h.reply({ analysis_revision: 'r1', busy: true, listing: true, pending: [asking] });
  await h.poll();
  h.reply({ analysis_revision: 'r2', busy: true, listing: true, pending: [] });
  await h.poll();
  assert.equal(h.loads.length, 1);
  assert.equal(h.live().length, 1);
  // Listing ended with nothing for this canvas.
  h.reply({ analysis_revision: 'r2', busy: true, listing: false, pending: [] });
  await h.poll();
  assert.deepEqual(h.live(), []);
});

test('an explicit listing is bounded too, and keeps the reads going without the busy flag', async () => {
  const h = scene(), importing = { domain: 'import', position: 'group:g1' };
  let now = 1000;
  h.context.Date = Object.assign(Object.create(Date), { now: () => now });
  h.context.watchGraphAsking();
  h.reply({ analysis_revision: 'r1', busy: false, listing: true, pending: [] });
  await h.run(300);
  assert.equal(h.live().length, 1);
  h.reply({ analysis_revision: 'r1', busy: true, listing: true, pending: [importing] });
  now += 10 * 60 * 1000 + 1;
  await h.poll();
  assert.deepEqual(h.live(), []);
});

test('a case listed anew keeps the dots that were blue, until the list is there or the wait is over', async () => {
  const h = scene();
  let now = 1000;
  h.context.Date = Object.assign(Object.create(Date), { now: () => now });
  h.context.watchGraphAsking();
  h.reply({ analysis_revision: 'r1', busy: true, listing: false, pending: [asking, tracing] });
  await h.run(300);
  assert.equal(h.fills(), [BLUE, BLUE, YELLOW].join());
  const painted = h.paints();
  h.reply({ analysis_revision: 'r1', busy: true, listing: true, pending: [] });
  await h.poll();
  h.reply({ analysis_revision: 'r1', busy: true, listing: true, pending: [asking] });
  await h.poll();
  assert.equal(h.fills(), [BLUE, BLUE, YELLOW].join());
  assert.equal(h.paints(), painted, 'no yellow flash');
  h.reply({ analysis_revision: 'r1', busy: true, listing: false, pending: [tracing] });
  await h.poll();
  assert.equal(h.fills(), [YELLOW, BLUE, YELLOW].join(), 'what the new list leaves out has ended');
  h.reply({ analysis_revision: 'r1', busy: true, listing: true, pending: [] });
  await h.poll();
  now += 10 * 60 * 1000 + 1;
  await h.poll();
  assert.equal(h.fills(), [YELLOW, YELLOW, YELLOW].join(), 'a list that never comes leaves no dot blue');
  assert.deepEqual(h.live(), []);
  assert.equal(h.loads.length, 0);
});

test('an answer written while the case is listed anew leaves the other questions blue throughout', async () => {
  const h = scene(), more = { domain: 'pair', position: 'group:more' };
  h.context.watchGraphAsking();
  h.reply({ analysis_revision: 'r1', busy: true, listing: false, pending: [more, asking, tracing] });
  await h.run(300);
  const seen = [];
  h.context.onLoad = () => { seen.push(h.fills()); h.state.lastGraph.analysis_revision = 'r2'; };
  h.reply({ analysis_revision: 'r2', busy: true, listing: true, pending: [] });
  await h.poll(); seen.push(h.fills());
  await h.poll(); seen.push(h.fills());
  h.reply({ analysis_revision: 'r2', busy: true, listing: false, pending: [asking, tracing] });
  await h.poll(); seen.push(h.fills());
  assert.deepEqual(seen, Array(4).fill([BLUE, BLUE, YELLOW].join()));
  assert.equal(h.loads.length, 1);
  // A graph that could not be read is not asked for again and again under the same revision.
  // The rest after the first read, which grows with the time it took, is over.
  const later = Date.now() + 61000;
  h.context.Date = Object.assign(Object.create(Date), { now: () => later });
  h.context.onLoad = () => { throw new Error('offline'); };
  h.reply({ analysis_revision: 'r3', busy: true, listing: true, pending: [] });
  await h.poll(); await h.poll(); await h.poll();
  assert.equal(h.loads.length, 2);
});

test('a question that ended without an answer turns yellow while others are still asked and listed', async () => {
  const h = scene();
  let now = 1000;
  h.context.Date = Object.assign(Object.create(Date), { now: () => now });
  h.context.watchGraphAsking();
  h.reply({ analysis_revision: 'r1', busy: true, listing: true, pending: [asking, tracing] });
  await h.run(300);
  assert.equal(h.fills(), [BLUE, BLUE, YELLOW].join());
  h.reply({ analysis_revision: 'r1', busy: true, listing: true, pending: [tracing], ended: [{ ...asking, reason: 'first_disagreement' }] });
  await h.poll();
  assert.equal(h.fills(), [YELLOW, BLUE, YELLOW].join());
  // The reason of an earlier revision comes back while a question asked again is only on the list to be made.
  h.reply({ analysis_revision: 'r1', busy: true, listing: false, pending: [tracing, asking], ended: [] });
  await h.poll();
  h.reply({ analysis_revision: 'r1', busy: true, listing: true, pending: [], ended: [{ ...asking, reason: 'first_disagreement' }] });
  await h.poll(); await h.poll();
  assert.equal(h.fills(), [BLUE, BLUE, YELLOW].join());
  h.reply({ analysis_revision: 'r1', busy: true, listing: true, pending: [asking, tracing] });
  await h.poll();
  // One that leaves without a word is kept for as long as a listing is waited for, whatever else is queued.
  h.reply({ analysis_revision: 'r1', busy: true, listing: true, pending: [asking] });
  await h.poll();
  assert.equal(h.fills(), [BLUE, BLUE, YELLOW].join());
  now += 10 * 60 * 1000 + 1;
  await h.poll();
  assert.equal(h.fills(), [BLUE, YELLOW, YELLOW].join());
  assert.equal(h.live().length, 1);
});

test('one graph read at a time: an answer written meanwhile keeps its dot and has the next one', async () => {
  const h = scene(), more = { domain: 'pair', position: 'group:more' };
  h.context.watchGraphAsking();
  h.reply({ analysis_revision: 'r1', busy: true, listing: false, pending: [asking, tracing, more] });
  await h.run(300);
  let finish;
  h.context.refreshStats = () => new Promise(resolve => { finish = resolve; });
  h.context.onLoad = () => { h.state.lastGraph.analysis_revision = 'r2'; h.context.watchGraphAsking(); };
  h.reply({ analysis_revision: 'r2', busy: true, listing: false, pending: [tracing, more] });
  const reading = h.poll();
  await new Promise(resolve => setImmediate(resolve));
  h.reply({ analysis_revision: 'r3', busy: true, listing: false, pending: [more] });
  await h.run(300);
  assert.equal(h.loads.length, 1);
  h.context.refreshStats = async () => {};
  finish(); await reading;
  assert.equal(h.step.dot().attrs.fill, BLUE);
  // A read that never finishes stands in the way for two minutes at most.
  let now = Date.now() + 60000;
  h.context.Date = Object.assign(Object.create(Date), { now: () => now });
  h.context.refreshStats = () => new Promise(() => {});
  h.context.onLoad = undefined;
  h.reply({ analysis_revision: 'r3', busy: true, listing: false, pending: [more] });
  void h.poll(); await new Promise(resolve => setImmediate(resolve));
  assert.equal(h.loads.length, 2);
  h.context.watchGraphAsking();
  now += 119000; await h.run(300);
  assert.equal(h.loads.length, 2);
  now += 2000; void h.poll(); await new Promise(resolve => setImmediate(resolve));
  assert.equal(h.loads.length, 3);
  // Nor does one of a canvas that was left hold up the next, or end its read when it returns at last.
  let late; h.context.refreshStats = () => new Promise(resolve => { late = resolve; });
  h.context.resetGraphAsking(); h.context.watchGraphAsking();
  h.reply({ analysis_revision: 'r1', busy: true, listing: false, pending: [asking, more] });
  await h.run(300);
  h.reply({ analysis_revision: 'r4', busy: true, listing: false, pending: [more] });
  void h.poll(); await new Promise(resolve => setImmediate(resolve));
  assert.equal(h.loads.length, 4);
  const former = late;
  h.context.resetGraphAsking(); h.context.watchGraphAsking();
  h.reply({ analysis_revision: 'r1', busy: true, listing: false, pending: [asking, tracing, more] });
  await h.run(300);
  h.reply({ analysis_revision: 'r5', busy: true, listing: false, pending: [tracing, more] });
  void h.poll(); await new Promise(resolve => setImmediate(resolve));
  assert.equal(h.loads.length, 5);
  former(); await new Promise(resolve => setImmediate(resolve));
  h.context.watchGraphAsking();
  h.reply({ analysis_revision: 'r6', busy: true, listing: false, pending: [more] });
  await h.run(300);
  assert.equal(h.loads.length, 5, 'the later one is still being read');
});

test('another canvas inherits neither a listing waited for nor the rest between two graph reads', async () => {
  const h = scene(), more = { domain: 'pair', position: 'group:more' };
  let now = 1000;
  h.context.Date = Object.assign(Object.create(Date), { now: () => now });
  h.context.onLoad = () => { now += 20000; h.state.lastGraph.analysis_revision = 'r2'; };
  h.context.watchGraphAsking();
  h.reply({ analysis_revision: 'r1', busy: true, listing: true, pending: [asking, tracing, more] });
  await h.run(300);
  h.reply({ analysis_revision: 'r2', busy: true, listing: false, pending: [tracing, more] });
  await h.poll();
  h.reply({ analysis_revision: 'r3', busy: true, listing: false, pending: [more] });
  now += 59999; await h.poll();
  assert.equal(h.loads.length, 1);
  now += 1; await h.poll();
  assert.equal(h.loads.length, 2, 'never more than a minute');
  h.reply({ analysis_revision: 'r2', busy: true, listing: true, pending: [asking, more] });
  await h.poll();
  h.context.resetGraphAsking(); h.context.watchGraphAsking();
  h.reply({ analysis_revision: 'r4', busy: true, listing: false, pending: [asking, more] });
  await h.run(300);
  assert.equal(h.loads.length, 2, 'nothing was listed for this canvas');
  h.reply({ analysis_revision: 'r4', busy: true, listing: false, pending: [more] });
  await h.poll();
  assert.equal(h.loads.length, 3, 'and its first answer does not wait');
});

test('a question listed and answered between two reads has the graph read once', async () => {
  const h = scene();
  h.context.watchGraphAsking();
  h.reply({ analysis_revision: 'r1', busy: true, listing: true, pending: [] });
  await h.run(300);
  h.reply({ analysis_revision: 'r2', busy: true, listing: true, pending: [] });
  await h.poll();
  assert.equal(h.loads.length, 0, 'not while it is still being listed');
  h.reply({ analysis_revision: 'r2', busy: true, listing: false, pending: [tracing] });
  await h.poll();
  assert.equal(h.loads.length, 1);
  await h.poll(); await h.poll();
  assert.equal(h.loads.length, 1);
  // Without a listing before it, a revision changed by something else is not this watch's to follow.
  h.context.resetGraphAsking(); h.context.watchGraphAsking();
  await h.run(300);
  assert.equal(h.loads.length, 1);
});

test('answers in quick succession do not have a slow graph read for each of them', async () => {
  const h = scene();
  let now = 1000;
  h.context.Date = Object.assign(Object.create(Date), { now: () => now });
  h.context.onLoad = () => { now += 2000; h.state.lastGraph.analysis_revision = 'r2'; };
  h.context.watchGraphAsking();
  h.reply({ analysis_revision: 'r1', busy: true, listing: false, pending: [asking, tracing, { domain: 'pair', position: 'group:more' }] });
  await h.run(300);
  h.reply({ analysis_revision: 'r2', busy: true, listing: false, pending: [tracing, { domain: 'pair', position: 'group:more' }] });
  await h.poll();
  assert.equal(h.loads.length, 1);
  h.reply({ analysis_revision: 'r3', busy: true, listing: false, pending: [{ domain: 'pair', position: 'group:more' }] });
  await h.poll(); now += 19000; await h.poll();
  assert.equal(h.loads.length, 1);
  assert.equal(h.step.dot().attrs.fill, BLUE, 'the answered dot waits as it is');
  now += 1001; await h.poll();
  assert.equal(h.loads.length, 2);
  // The last answer waits for nothing.
  h.reply({ analysis_revision: 'r4', busy: false, listing: false, pending: [] });
  await h.poll();
  assert.equal(h.loads.length, 3);
});

test('a relation with several undecided steps is blue while any of them is asked; the canvas number is part of the position', async () => {
  const h = harness();
  const hits = h.context.traceDotEdgeHits([{ source: 'A', target: 'B', ids: [21, 22, 23] }, { source: 'B', target: 'C', ids: [31] },
    { source: 'C', target: 'D', kind: 'source_ledger', ids: [22] }],
    [{ anchor_id: '21', direction: 'target' }, { anchor_id: '22', direction: 'target' }, { anchor_id: '31', direction: 'target' }]);
  assert.deepEqual(JSON.parse(JSON.stringify([...hits])), [['A=>B', [{ anchor: '21', kind: 'trace', anchors: ['21', '22'] }]],
    ['B=>C', [{ anchor: '31', kind: 'trace' }]]], 'the dot still opens the first step');
  h.state.canvasId = 7;
  const many = h.edge('A=>B', hits.get('A=>B'), 200), one = h.edge('B=>C', hits.get('B=>C'), 400);
  h.context.watchGraphAsking();
  h.reply({ analysis_revision: 'r1', busy: true, pending: [{ domain: 'trace', position: 'step:7:22:target' }] });
  await h.run(300);
  assert.equal(many.dot().attrs.fill, BLUE, 'the second step is still asked');
  assert.equal(one.dot().attrs.fill, YELLOW);
  h.reply({ analysis_revision: 'r1', busy: true, pending: [{ domain: 'trace', position: 'step:0:22:target' }] });
  await h.poll();
  assert.equal(many.dot().attrs.fill, YELLOW, 'a step of the default canvas is not this canvas');
});

test('a queue that cannot be read never leaves a dot blue', async () => {
  const h = scene();
  h.context.watchGraphAsking();
  h.reply({ analysis_revision: 'r1', busy: true, pending: [asking] });
  await h.run(300);
  assert.equal(h.pair.dot().attrs.fill, BLUE);
  h.reply(new Error('offline'));
  await h.poll(); await h.poll();
  assert.equal(h.pair.dot().attrs.fill, BLUE, 'two lost reads are retried');
  await h.poll();
  assert.equal(h.pair.dot().attrs.fill, YELLOW);
  assert.deepEqual(h.live(), []);
  // A read that never returns is given up after 30 seconds and counts as lost.
  h.context.watchGraphAsking();
  h.reply({ analysis_revision: 'r1', busy: true, pending: [asking] });
  await h.run(300);
  assert.equal(h.pair.dot().attrs.fill, BLUE);
  h.reply(options => new Promise((_, reject) => options.signal.addEventListener('abort', () => reject(new Error('aborted')))));
  for (let lost = 1; lost <= 3; lost++) {
    const reading = h.poll();
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(h.pair.dot().attrs.fill, BLUE);
    await h.run(30000); await reading;
  }
  assert.equal(h.pair.dot().attrs.fill, YELLOW, 'three reads without a reply');
  assert.deepEqual(h.live(), []);
  assert.equal(h.timers.filter(timer => timer.live && timer.delay === 30000).length, 0, 'no request is left behind');
  // A new trigger ends the read in flight instead of racing it.
  h.context.watchGraphAsking();
  const first = h.run(300);
  await new Promise(resolve => setImmediate(resolve));
  const signal = h.signals.at(-1);
  h.context.watchGraphAsking();
  const second = h.run(300);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(signal.aborted, true, 'the newer read replaces it');
  const later = h.signals.at(-1);
  h.context.stopGraphAsking(false);
  assert.equal(later.aborted, true, 'and stopping ends that one');
  await first; await second;
  // A refusal ends the watch at once.
  h.context.watchGraphAsking();
  h.reply({ analysis_revision: 'r1', busy: true, pending: [asking] });
  await h.run(300);
  h.reply(Object.assign(new Error('denied'), { status: 403 }));
  await h.poll();
  assert.equal(h.pair.dot().attrs.fill, YELLOW);
  assert.deepEqual(h.live(), []);
});

test('a canvas without a question of these kinds asks nothing, and another case never receives an old answer', async () => {
  const quiet = harness();
  quiet.edge('C=>D', [{ kind: 'same_side', group_key: 'g1', anchor: '31' }], 600);
  quiet.edge('D=>E', [{ kind: 'direction_question', anchor: '41', ids: ['41'] }], 700);
  quiet.context.watchGraphAsking();
  assert.deepEqual(quiet.live(), []);
  assert.equal(quiet.requests.length, 0);

  const h = scene();
  h.context.watchGraphAsking();
  let release;
  h.reply(() => new Promise(resolve => { release = resolve; }));
  const pending = h.run(300);
  await new Promise(resolve => setImmediate(resolve));
  h.state.caseId = 3; h.state.caseGeneration = 2;
  release({ analysis_revision: 'r1', busy: true, pending: [asking] });
  await pending;
  assert.equal(h.fills(), [YELLOW, YELLOW, YELLOW].join(), 'the reply of the case that was left changes nothing');
  assert.deepEqual(h.live(), []);
  // Positions kept from one binding are not shown on the next.
  const kept = scene();
  kept.context.watchGraphAsking();
  kept.reply({ analysis_revision: 'r1', busy: true, pending: [asking] });
  await kept.run(300);
  kept.state.canvasGeneration = 2; kept.pair.sync();
  assert.equal(kept.pair.dot().attrs.fill, YELLOW);
});

test('a ring breathes around each blue dot in view, rests while the picture moves, and respects reduced motion', async () => {
  const h = scene();
  h.context.watchGraphAsking();
  h.reply({ analysis_revision: 'r1', busy: true, pending: [asking, tracing] });
  await h.run(300);
  assert.equal(h.rings().length, 0, 'the rings wait for the picture to settle');
  await h.run(220);
  const rings = h.rings();
  assert.equal(rings.length, 2);
  assert.deepEqual(rings.map(ring => [ring.className, ring.style.left, ring.style.top, ring.style.width]),
    [['graph-asking-pulse', '202px', '31px', '6px'], ['graph-asking-pulse', '402px', '31px', '6px']]);
  assert.equal(h.container.children[0].attributes['aria-hidden'], 'true');
  assert.equal(new Set(rings.map(ring => ring.style.animationDelay)).size, 1, 'they breathe together');
  // A read that changes nothing leaves the rings breathing where they are.
  const layer = h.container.children[0];
  await h.poll();
  assert.equal(h.container.children[0], layer); assert.equal(layer.hidden, false);
  assert.equal(h.timers.filter(timer => timer.live && timer.delay === 220).length, 0);
  // The camera moved: hidden at once, drawn again where the dots are.
  h.pair.dot().attr({ x: 950 });
  h.context.scheduleGraphAskingPulses();
  assert.equal(h.container.children[0].hidden, true);
  await h.run(220);
  assert.equal(h.rings().length, 1, 'a dot outside the window has no ring');
  assert.equal(h.container.children.length, 1, 'the former layer is gone');
  // A preview that holds the picture away from the camera has no rings until it is committed.
  h.state.graphView.surfacePan = {};
  h.context.scheduleGraphAskingPulses(); await h.run(220);
  assert.equal(h.container.children.length, 0);
  h.state.graphView.surfacePan = null; h.state.graphView.gpu = { zooming: true };
  await h.run(220);
  assert.equal(h.container.children.length, 0);
  h.state.graphView.gpu = null;
  // Accounts travelling to a new layout: rings only where the dots come to rest.
  let moving = true;
  h.context.window.FundsGraphMotion = { moving: graph => moving && graph === h.state.graph };
  await h.run(220);
  assert.equal(h.container.children.length, 0);
  moving = false;
  await h.run(220);
  assert.equal(h.rings().length, 1);
  // A hidden relation has none either.
  h.step.getContainer().set('visible', false);
  h.context.scheduleGraphAskingPulses(); await h.run(220);
  assert.equal(h.rings().length, 0);
  assert.equal(h.container.children.length, 0);
  // The question ends: its ring goes with the blue.
  h.step.getContainer().set('visible', true); h.pair.dot().attr({ x: 202 });
  h.context.scheduleGraphAskingPulses(); await h.run(220);
  assert.equal(h.rings().length, 2);
  h.reply({ analysis_revision: 'r1', busy: false, pending: [] });
  await h.run(1500); await h.run(220);
  assert.equal(h.container.children.length, 0);
  assert.deepEqual(h.live(), []);

  const still = scene({ reduced: true });
  still.context.watchGraphAsking();
  still.reply({ analysis_revision: 'r1', busy: true, pending: [asking] });
  await still.run(300); await still.run(220);
  assert.equal(still.pair.dot().attrs.fill, BLUE, 'the dot is blue');
  assert.equal(still.container.children.length, 0, 'and nothing moves');
});

test('no ring outlives its dot: a relation drawn away, a stopped watch, another case or canvas', async () => {
  const h = scene();
  const settle = async () => { h.context.watchGraphAsking(); h.reply({ analysis_revision: 'r1', busy: true, pending: [asking, tracing] }); await h.run(300); await h.run(220); };
  await settle();
  assert.equal(h.rings().length, 2);
  // The next drawing no longer holds the relation of the step.
  h.step.dot().remove(); h.state.graphView.mirrorDotEdges.delete('B=>C'); h.state.graphView.edgeItems.delete('B=>C');
  // The real drawing function does this first, before it takes anything away.
  const drawing = app.indexOf('function renderGraph(');
  assert.match(app.slice(drawing, drawing + 400), /\{\n  \/\/ [^\n]*\n  if \(graphAsking\.layer\) scheduleGraphAskingPulses\(\);\n/);
  h.context.scheduleGraphAskingPulses();
  assert.equal(h.container.children[0].hidden, true, 'hidden at once');
  await h.run(220);
  assert.equal(h.rings().length, 1);
  // No askable dot is left: the watch stops and takes the ring with it, with no timer to wait for.
  h.pair.dot().remove(); h.state.graphView.mirrorDotEdges.delete('A=>B'); h.state.graphView.edgeItems.delete('A=>B');
  h.context.watchGraphAsking();
  assert.equal(h.container.children.length, 0);
  assert.deepEqual(h.timers.filter(timer => timer.live).map(timer => timer.delay), []);

  // The real first statement of the view reset, run for each way the view is reset.
  const reset = h => vm.runInContext(`(function () {${slice('function resetGraphView() {', '  state.graphView.syncHidden=null;').replace('function resetGraphView() {', '')}})()`, h.context);
  const asked = async () => {
    const next = scene();
    next.context.watchGraphAsking(); next.reply({ analysis_revision: 'r1', busy: true, pending: [asking, tracing] });
    await next.run(300); await next.run(220);
    assert.equal(next.rings().length, 2);
    return next;
  };
  // The full graph, undo and redo reset the view of the same canvas: its questions are still asked.
  const same = await asked();
  reset(same);
  assert.equal(same.fills(), [BLUE, BLUE, YELLOW].join(), 'the dots stay blue');
  assert.equal(same.rings().length, 2);
  assert.deepEqual(same.live(), [1500], 'and the queue is still read');
  same.pair.sync();
  assert.equal(same.pair.dot().attrs.fill, BLUE, 'a relation drawn again after the reset is still blue');
  // Another case or canvas: withdrawn before its graph arrives, even with a read in flight.
  for (const leave of [h => { h.state.caseId = 3; h.state.caseGeneration = 2; }, h => { h.state.canvasId = 7; h.state.canvasGeneration = 2; },
    h => { h.state.graphLoading = true; }]) {
    const next = await asked();
    const reading = next.poll();
    await new Promise(resolve => setImmediate(resolve));
    leave(next); reset(next);
    assert.equal(next.container.children.length, 0, 'the rings leave with the view');
    assert.deepEqual(next.timers.filter(timer => timer.live).map(timer => timer.delay), [], 'and nothing is read for it any more');
    await reading;
    next.state.graphLoading = false; next.pair.sync();
    assert.equal(next.pair.dot().attrs.fill, YELLOW, 'what the former binding was asked is forgotten');
    assert.deepEqual(next.live(), []);
  }
});

test('an answer read for a canvas that was left refreshes nothing of the next one', async () => {
  for (const [leaveAt, expected] of [['graph', ['graph:caller']], ['stats', ['graph:caller', 'stats']]]) {
    const h = scene();
    h.context.watchGraphAsking();
    h.reply({ analysis_revision: 'r1', busy: true, pending: [asking] });
    await h.run(300);
    const leave = () => { h.state.canvasId = 7; h.state.canvasGeneration = 2; };
    if (leaveAt === 'graph') h.context.onLoad = leave;
    else h.context.refreshStats = async () => { h.order.push('stats'); leave(); };
    h.reply({ analysis_revision: 'r2', busy: false, pending: [] });
    await h.poll();
    assert.deepEqual(h.order, expected, `left during the ${leaveAt} read`);
  }
});

test('rings are capped on a canvas with very many questions', async () => {
  const h = harness();
  const pending = [];
  for (let i = 0; i < 150; i++) {
    h.edge(`N${i}=>M${i}`, [{ group_key: 'k' + i, anchor: String(i) }], 10 + i * 5);
    pending.push({ domain: 'pair', position: 'group:k' + i });
  }
  h.context.watchGraphAsking();
  h.reply({ analysis_revision: 'r1', busy: true, pending });
  await h.run(300); await h.run(220);
  assert.equal([...h.state.graphView.edgeItems.values()].filter(item => item.dot().attrs.fill === BLUE).length, 150, 'every dot is blue');
  assert.equal(h.rings().length, 120, 'at most 120 rings breathe');
});

test('the subtotal dot of an account follows the questions of its traced steps', async () => {
  const h = harness();
  const group = groupOf(), label = '合成户名\n6222-NEW\n现金收入 1笔·1.00';
  const text = { ...shapeOf('text-shape', { text: label }, group.children), getBBox: () => ({ minX: -50, maxX: 50, minY: 20, maxY: 65 }) };
  text.attr = key => key === 'text' ? label : undefined;
  group.children.push(text);
  const data = { account: 'SYN-A', terminal_subtotals: [{ label: '现金收入', trace_anchors: ['9'] }] };
  const item = { destroyed: false, getModel: () => ({ id: 'SYN-A', label, data }), getContainer: () => group };
  h.state.graphView.traceDotNodes.add('SYN-A'); h.state.graphView.nodeItems.set('SYN-A', item);
  h.context.syncTraceNodeDot(item);
  const dot = () => group.children.find(shape => shape.get('name') === 'funds-trace-node-dot');
  assert.equal(dot().attrs.fill, YELLOW);
  h.context.watchGraphAsking();
  h.reply({ analysis_revision: 'r1', busy: true, pending: [{ domain: 'trace', position: 'step:0:9:target' }] });
  await h.run(300);
  assert.equal(dot().attrs.fill, BLUE);
  h.context.syncTraceNodeDot(item);
  assert.equal(dot().attrs.fill, BLUE, 'drawn again while asked');
  h.reply({ analysis_revision: 'r1', busy: false, pending: [] });
  await h.run(1500);
  assert.equal(dot().attrs.fill, YELLOW);
});

test('a canvas whose ledgers wait is drawn again in place once its figures are others, and asks no more once they are settled', async () => {
  const h = harness(), route = '/api/graph/ledgers-unread?case_id=2'; h.state.lastGraph.ledgers_unread = 'pending';
  h.context.watchGraphAsking(); assert.deepEqual(h.live(), [10000]);
  h.reply({ analysis_revision: 'r1', ledgers_unread: 'pending' }); await h.run(10000);
  assert.deepEqual(h.requests, [route]); assert.equal(h.loads.length, 0);
  h.reply(new Error('synthetic')); await h.run(10000); assert.equal(h.loads.length, 0, 'an unanswered turn is asked again');
  // Derived, and its books are still compared: the new figures do not wait for that.
  h.reply({ analysis_revision: 'r2', ledgers_unread: 'pending' });
  h.state.ctx = { closed: false }; await h.run(10000); assert.equal(h.loads.length, 0, 'never under an open card');
  h.state.ctx = null; h.context.onLoad = () => { h.state.lastGraph = { analysis_revision: 'r2', ledgers_unread: 'pending' }; h.context.watchGraphAsking(); };
  await h.run(10000); assert.equal(h.loads.length, 1); assert.deepEqual(h.order, ['graph:caller', 'stats', 'rows:3:true']);
  assert.deepEqual(h.live(), [10000], 'one watch at a time');
  // Compared without a finding: no figure changes, but what the canvas marks as unsettled is settled now.
  h.context.onLoad = () => { h.state.lastGraph = { analysis_revision: 'r2', ledgers_unread: null }; h.context.watchGraphAsking(); };
  h.reply({ analysis_revision: 'r2', ledgers_unread: null }); await h.run(10000);
  assert.equal(h.loads.length, 2); assert.deepEqual(h.live(), []);
  // Broken off, it is started again from the overview: the canvas then says that it waits.
  h.state.lastGraph.ledgers_unread = 'failed'; h.context.watchGraphAsking();
  h.reply({ analysis_revision: 'r2', ledgers_unread: 'failed' }); await h.run(10000); assert.equal(h.loads.length, 2);
  h.context.onLoad = () => { h.state.lastGraph = { analysis_revision: 'r2', ledgers_unread: null }; h.context.watchGraphAsking(); };
  h.reply({ analysis_revision: 'r2', ledgers_unread: 'pending' }); await h.run(10000); assert.equal(h.loads.length, 3);
  // Another case is not drawn by the watch of the one before.
  h.state.lastGraph.ledgers_unread = 'pending'; h.context.watchGraphAsking(); h.state.caseId = 3;
  h.reply({ analysis_revision: 'r9', ledgers_unread: null }); await h.run(10000);
  assert.equal(h.loads.length, 3); assert.deepEqual(h.live(), []);
});

test('the watch is wired to the events that can start or end a question, and the rings to the camera', () => {
  // Behaviour of the first two is asserted where the real callers run (workspace session and canvas editor harnesses).
  assert.match(slice('async function loadGraph(', '/* A case whose traced steps wait'), /refreshStaleTracing\(g, context\);\n  watchGraphAsking\(context\);\n\}/);
  const editor = readFileSync(new URL('../static/canvas-editor.js', import.meta.url), 'utf8');
  assert.match(editor, /window\.watchGraphAsking\?\.\(context\);\n      if \(!checks\.length\) \{/);
  assert.match(slice('function closeContext() {', 'function contextTimeBound('), /mirrorJudgmentClosed\(\);\n[^\n]*\n  if \(previous && !previous\.closed && state\.graph\) watchGraphAsking\(\);\n\}/);
  // Drawing the same canvas again resets its view, which ends a watch whose dots were gone.
  assert.match(slice('function applyGraphOverview() {', 'function minimapCameraAvailable('), /renderGraph\(\);\n  watchGraphAsking\(\);\n\}/);
  assert.match(editor, /renderGraph\(null, reuse\); state\.forceRebuild = false;\n    window\.watchGraphAsking\?\.\(\);/);
  assert.match(slice("graph.on('viewportchange', () => {", "graph.on('wheelzoom'"), /clearGraphHover\(\);\n    scheduleGraphAskingPulses\(\);/);
  assert.match(slice('function initGraph() {', 'if (state.graph) {'), /clearGraphAskingPulses\(\);/);
  assert.match(app, /for\(const type of \['pointermove','wheel'\]\)c\.addEventListener\(type,restPulses,\{capture:true,passive:true\}\);/);
});
