import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';

const source = readFileSync(new URL('../static/graph-layout-motion.js', import.meta.url), 'utf8');
const at = (x, y) => [1, 0, 0, 0, 1, 0, x, y, 1];

function scene({ reduced = false } = {}) {
  const listeners = new Map(); let frames = [], clock = 0;
  const root = { console, matchMedia: () => ({ matches: reduced }), document: { visibilityState: 'visible', addEventListener: (type, work) => listeners.set(type, work), removeEventListener: type => listeners.delete(type) },
    requestAnimationFrame: work => { frames.push(work); return frames.length; }, cancelAnimationFrame: () => { frames = []; },
    addEventListener: (type, work) => listeners.set(type, work), removeEventListener: type => listeners.delete(type) };
  root.globalThis = root; vm.runInContext(source, vm.createContext(root));
  const shape = (type, attrs = {}, matrix = null) => { let m = matrix; return { attrs, getMatrix: () => m, setMatrix: v => { m = v && Array.from(v); },
    attr(name, value) { if (value === undefined) return attrs[name]; attrs[name] = value; return this; }, get: key => key === 'type' ? type : undefined }; };
  const nodes = [], edges = []; let paints = 0, autoPaint = true;
  const camera = at(0, 0);
  const graph = { nodes, edges, getNodes: () => nodes, getEdges: () => edges, paint() { paints++; }, setAutoPaint(v) { autoPaint = v; },
    get: key => key === 'autoPaint' ? autoPaint : key === 'group' ? { getMatrix: () => camera } : undefined };
  const add = (id, x, y) => { const model = { id, x, y, size: 32 }, container = shape('group', {}, at(x, y));
    nodes.push({ getModel: () => model, getContainer: () => container, model, container, move(nx, ny) { model.x = nx; model.y = ny; container.setMatrix(at(nx, ny)); } }); return nodes.at(-1); };
  const link = (a, b) => { const path = shape('path', { path: [['M', a.model.x, a.model.y], ['L', b.model.x, b.model.y]] }), text = shape('text', { text: '¥0.10', opacity: 1 });
    const group = { get: key => key === 'children' ? [path, text] : true }; const model = { source: a.model.id, target: b.model.id };
    edges.push({ getModel: () => model, getContainer: () => group, getKeyShape: () => ({ getPoint: () => ({ x: (a.model.x + b.model.x) / 2, y: (a.model.y + b.model.y) / 2 }) }), path, text }); return edges.at(-1); };
  const step = ms => { clock += ms; const work = frames; frames = []; for (const w of work) w(clock); };
  return { motion: root.FundsGraphMotion, graph, add, link, step, listeners, get paints() { return paints; }, get autoPaint() { return autoPaint; } };
}

test('accounts travel from their old place while the model stays final, and every shape ends exactly as drawn', () => {
  const s = scene(), a = s.add('A', 0, 0), b = s.add('B', 100, 0), start = s.motion.capture(s.graph);
  a.move(0, 300); b.move(400, 300); const e = s.link(a, b), path = JSON.stringify(e.path.attr('path'));
  assert.equal(s.motion.play(s.graph, start), true);
  assert.deepEqual([a.container.getMatrix()[6], a.container.getMatrix()[7]], [0, 0], 'the first frame is the old picture');
  assert.deepEqual([a.model.x, a.model.y], [0, 300], 'the model never holds an intermediate frame');
  s.step(16); s.step(40); s.step(40); s.step(40); s.step(40);
  const y = a.container.getMatrix()[7]; assert.ok(y > 0 && y < 300);
  assert.ok(Math.abs(e.path.attr('path')[0][2] - y) < 1e-6, 'relations follow their accounts');
  for (let i = 0; i < 20; i++) s.step(40);
  assert.equal(s.motion.moving(s.graph), false);
  assert.deepEqual(a.container.getMatrix(), at(0, 300)); assert.deepEqual(b.container.getMatrix(), at(400, 300));
  assert.equal(JSON.stringify(e.path.attr('path')), path); assert.equal(e.text.attr('text'), '¥0.10'); assert.equal(s.autoPaint, true);
});

for (const type of ['pointerdown', 'wheel', 'keydown', 'visibilitychange']) test(`${type} shows the finished canvas at once`, () => {
  const s = scene(), a = s.add('A', 0, 0); s.add('B', 100, 0); const start = s.motion.capture(s.graph);
  a.move(500, 0); s.motion.play(s.graph, start); s.step(16); s.step(100);
  s.listeners.get(type)();
  assert.equal(s.motion.moving(), false); assert.deepEqual(a.container.getMatrix(), at(500, 0)); assert.equal(s.listeners.size, 0);
});

test('a second journey starts from where the accounts are now', () => {
  const s = scene(), a = s.add('A', 0, 0); s.add('B', 100, 0); const start = s.motion.capture(s.graph);
  a.move(600, 0); s.motion.play(s.graph, start); s.step(16); for (let i = 0; i < 6; i++) s.step(40);
  const x = a.container.getMatrix()[6], again = s.motion.capture(s.graph);
  assert.ok(x > 0 && x < 600); assert.ok(Math.abs(again.get('A').x - x) < 1e-6);
});

test('new accounts grow out of the account they came from', () => {
  const s = scene(), a = s.add('A', 200, 80), start = s.motion.capture(s.graph), b = s.add('B', 500, 80); s.link(a, b);
  assert.equal(s.motion.play(s.graph, start, { grow: new Map([['B', 'A']]) }), true);
  const m = b.container.getMatrix(); assert.deepEqual([m[6], m[7]], [200, 80]); assert.ok(m[0] < 1);
  assert.deepEqual(a.container.getMatrix(), at(200, 80));
  s.motion.finish(s.graph); assert.deepEqual(b.container.getMatrix(), at(500, 80)); assert.equal(s.graph.edges[0].text.attr('opacity'), 1);
});

test('an edit made during the journey is not overwritten when it ends', () => {
  const s = scene(), a = s.add('A', 0, 0); s.add('B', 100, 0); const start = s.motion.capture(s.graph);
  a.move(300, 0); s.motion.play(s.graph, start); s.step(16); s.step(40);
  a.move(777, 5); s.step(40); assert.deepEqual(a.container.getMatrix(), at(777, 5), 'the next frame leaves the edit alone');
  s.motion.finish(s.graph); assert.deepEqual(a.container.getMatrix(), at(777, 5));
});

test('reduced motion and unmoved canvases never animate', () => {
  const calm = scene({ reduced: true }); calm.add('A', 0, 0); assert.equal(calm.motion.capture(calm.graph), null);
  const s = scene(); s.add('A', 0, 0); s.add('B', 100, 0); assert.equal(s.motion.play(s.graph, s.motion.capture(s.graph)), false);
  assert.equal(s.motion.play(s.graph, null), false);
});
