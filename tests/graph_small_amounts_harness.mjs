import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

// Loaded directly: a sandbox makes every arithmetic call many times slower.
const own = {}; new Function('globalThis', 'self', readFileSync(new URL('../static/graph-layout.js', import.meta.url), 'utf8'))(own, own);
const run = graph => { const model = own.FundsGraphLayout.simulation(graph); while (model.step()) {} return model.result(); };
const canonical = result => result.nodes.map(p => [p.id, p.x, p.y]).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0);
const points = result => new Map(result.nodes.map(p => [p.id, p]));
function assertSeparated(graph, result, gap) {
  const p = points(result), boxes = graph.nodes.map(n => { const { x, y } = p.get(n.id); return [x - n.width / 2, x + n.width / 2, y + n.offsetY - n.height / 2, y + n.offsetY + n.height / 2]; });
  boxes.forEach((a, i) => boxes.slice(0, i).forEach(b => assert.ok(a[0] >= b[1] + gap || b[0] >= a[1] + gap || a[2] >= b[3] + gap || b[2] >= a[3] + gap, 'accounts keep apart')));
}

// Measured apart from the layout: where the canvas draws each amount, and the
// largest share of it that a body, a name or another amount takes away.
function hiddenShares(graph, result) {
  const p = points(result), of = new Map(graph.nodes.map(n => [n.id, n])), solid = graph.nodes.flatMap(n => { const { x, y } = p.get(n.id), r = n.size / 2;
    return [[x - r, x + r, y - r, y + r], [x - n.width / 2, x + n.width / 2, y + r + n.gapWorld, y + n.offsetY + n.height / 2]]; });
  const both = new Set(graph.edges.map(e => `${e.source}|${e.target}`));
  const amounts = graph.edges.map(e => { const a = p.get(e.source), b = p.get(e.target), dx = b.x - a.x, dy = b.y - a.y, bend = graph.straight ? 0 : .16;
    const c = { x: (a.x + b.x) / 2 - dy * bend, y: (a.y + b.y) / 2 + dx * bend }, rim = (q, id) => { const r = of.get(id).size / 2, d = Math.hypot(c.x - q.x, c.y - q.y); return { x: q.x + (c.x - q.x) * r / d, y: q.y + (c.y - q.y) * r / d }; };
    const s = rim(a, e.source), t = rim(b, e.target); let x = s.x / 4 + c.x / 2 + t.x / 4, y = s.y / 4 + c.y / 2 + t.y / 4; const w = e.labelWidth / 2, h = e.labelHeight / 2;
    if (graph.straight && both.has(`${e.target}|${e.source}`)) { const d = Math.hypot(dx, dy), nx = -dy / d, ny = dx / d, out = 11 + Math.abs(nx) * w + Math.abs(ny) * h; x += nx * out; y += ny * out; }
    return [x - w, x + w, y - h, y + h]; });
  return amounts.map((m, i) => Math.max(0, ...[...solid, ...amounts.filter((_, j) => j !== i)].map(b => {
    const w = Math.min(m[1], b[1]) - Math.max(m[0], b[0]), h = Math.min(m[3], b[3]) - Math.max(m[2], b[2]); return w > 0 && h > 0 ? w * h / ((m[1] - m[0]) * (m[3] - m[2])) : 0; })));
}
const smallCase = (count, pairs) => { const id = i => `S${String(i).padStart(2, '0')}`, degree = Array(count).fill(0); for (const [a, b] of pairs) { degree[a]++; degree[b]++; }
  return { nodes: degree.map((d, i) => { const size = 32 + Math.min(30, d * 4); return { id: id(i), size, width: 130, height: size + 38, offsetY: 19, gapWorld: 6 }; }),
    edges: pairs.map(([a, b], i) => ({ source: id(a), target: id(b), labelWidth: [58, 74, 90][i % 3], labelHeight: 32 })) }; };
const smallCases = { 'one account trading both ways with three': [4, [1, 2, 3].flatMap(i => [[0, i], [i, 0]])],
  'five accounts and nine relations': [5, [[0, 1], [1, 0], [0, 2], [2, 0], [0, 3], [3, 0], [0, 4], [4, 2], [4, 3]]],
  'two accounts trading both ways with five': [7, [2, 3, 4, 5, 6].flatMap(i => [[i, 0], [0, i], [i, 1], [1, i]])] };
for (const [count, relations, seed] of [[6, 12, 3], [8, 16, 5], [10, 20, 7], [12, 24, 11], [12, 30, 13]]) {
  let at = seed; const next = n => (at = (at * 7621 + 1) % 32768) % n, pairs = new Set();
  for (let i = 1; i < count; i++) pairs.add(next(2) ? `${next(Math.min(i, 3))},${i}` : `${i},${next(Math.min(i, 3))}`);
  while (pairs.size < relations) { const a = next(count), b = next(count); if (a !== b) { pairs.add(`${a},${b}`); if (next(3) === 0 && pairs.size < relations) pairs.add(`${b},${a}`); } }
  smallCases[`${count} accounts and ${relations} mixed relations`] = [count, [...pairs].map(pair => pair.split(',').map(Number))];
}
for (const [name, [count, pairs]] of Object.entries(smallCases)) test(`${name}: every amount in the middle of its relation can be read`, () => {
  const { nodes, edges } = smallCase(count, pairs);
  for (const [width, height] of [[1109, 815], [629, 715]]) for (const direction of ['LR', 'TB']) for (const straight of [false, true]) {
    const graph = { nodes, edges, kind: 'auto', width, height, direction, straight }, before = JSON.stringify(graph), result = run(graph), what = `${direction} ${width} ${straight ? 'straight' : 'curved'}`;
    const worst = Math.max(...hiddenShares(graph, result)); assert.ok(worst < .1, `${what}: ${worst.toFixed(2)} of an amount is hidden`);
    assertSeparated(graph, result, 8); assert.equal(JSON.stringify(graph), before);
    assert.deepEqual(canonical(run({ ...graph, nodes: [...nodes].reverse(), edges: [...edges].reverse() })), canonical(result), `${what}: input order`);
  }
});

test('amounts of separate groups do not cover each other', () => {
  for (const labelWidth of [90, 140, 170]) for (const groups of [2, 3, 5]) for (const direction of ['LR', 'TB']) for (const straight of [false, true]) {
    const { nodes, edges } = smallCase(groups * 2, Array.from({ length: groups }, (_, i) => [[i * 2, i * 2 + 1], [i * 2 + 1, i * 2]]).flat());
    const graph = { nodes, edges: edges.map(e => ({ ...e, labelWidth, labelHeight: 60 })), kind: 'auto', width: 1109, height: 815, direction, straight };
    assert.ok(Math.max(...hiddenShares(graph, run(graph))) < .1, `${groups} groups ${labelWidth} ${direction} ${straight}`);
  }
});

test('making room for amounts never turns a payment backwards', () => {
  // No money comes back here, so every payment must read the chosen way.
  let covered = 0;
  for (let round = 1; round <= 6; round++) {
    let at = round * 31; const next = n => (at = (at * 7621 + 1) % 32768) % n, pairs = new Set();
    for (let i = 1; i < 9; i++) pairs.add(`${next(i)},${i}`);
    while (pairs.size < 17) { const a = next(9), b = next(9); if (a < b) pairs.add(`${a},${b}`); }
    const { nodes, edges } = smallCase(9, [...pairs].map(pair => pair.split(',').map(Number)));
    for (const [direction, axis] of [['LR', 'x'], ['TB', 'y']]) {
      const result = run({ nodes, edges, kind: 'auto', width: 1109, height: 815, direction }), p = points(result);
      if (result.layout.regions[0].coveredAmounts !== undefined) covered++;
      for (const e of edges) assert.ok(p.get(e.target)[axis] > p.get(e.source)[axis], `${round} ${direction} ${e.source} to ${e.target}`);
    }
  }
  assert.ok(covered >= 6, 'accounts were moved in most of these');
});

test('a canvas of many separate groups is not searched group by group', () => {
  const [count, pairs] = smallCases['12 accounts and 24 mixed relations'], many = 30;
  const { nodes, edges } = smallCase(count * many, Array.from({ length: many }, (_, g) => pairs.map(([a, b]) => [a + g * count, b + g * count])).flat());
  const result = run({ nodes, edges, kind: 'auto', width: 1109, height: 815, direction: 'LR' });
  assert.equal(result.layout.regions.length, many);
  assert.ok(result.layout.regions.every(region => region.coveredAmounts === undefined));
});
