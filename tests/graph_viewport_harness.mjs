import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';

const context = vm.createContext({ window: {} });
vm.runInContext(readFileSync(new URL('../static/graph-viewport.js', import.meta.url), 'utf8'), context);
const viewport = context.window.FundsGraphViewport;
const box = (minX = 0, minY = 0, maxX = 100, maxY = 100) => ({ minX, minY, maxX, maxY });
const ids = values => [...values].sort();

test('node bounds conservatively include radius, halo and exact padding boundaries', () => {
  const index = viewport.build({ nodes: [
    { id: 'CENTER', x: 50, y: 50, size: 48 }, { id: 'OUTSIDE', x: 500, y: 500, size: 48 },
    { id: 'PADDING', x: 142, y: 50, size: 48 },
  ] });
  assert.deepEqual(ids(index.query(box()).nodeIds), ['CENTER']);
  assert.deepEqual(ids(index.query(box(), 10).nodeIds), ['CENTER', 'PADDING']);
  assert.deepEqual(ids(index.query(box(), 9.999).nodeIds), ['CENTER']);
  assert.deepEqual(ids(index.query(box(), -100).nodeIds), ['CENTER']);
  assert.deepEqual(ids(index.query(box(), NaN).nodeIds), ['CENTER']);
  const origin = viewport.build({ nodes: [{ id: 'SYN', x: 0, y: 0, size: 48 }] });
  assert.deepEqual(ids(origin.query(box(32, -1, 40, 1)).nodeIds), ['SYN']);
  assert.equal(origin.query(box(32.0001, -1, 40, 1)).nodeIds.size, 0);
  const large = viewport.build({ nodes: [{ id: 'LARGE', x: 0, y: 0, size: 100 }] });
  assert.deepEqual(ids(large.query(box(58, -1, 60, 1)).nodeIds), ['LARGE']);
  assert.equal(large.query(box(58.0001, -1, 60, 1)).nodeIds.size, 0);
});

test('an edge crossing the viewport survives even when both endpoint nodes are outside', () => {
  const index = viewport.build({ nodes: [{ id: 'LEFT', x: -1000, y: 50 }, { id: 'RIGHT', x: 1000, y: 50 }],
    edges: [{ source: 'LEFT', target: 'RIGHT' }] });
  const result = index.query(box());
  assert.equal(result.nodeIds.size, 0); assert.deepEqual(ids(result.edgeKeys), ['LEFT=>RIGHT']);
});

test('control points, self-loop envelopes and dragged label bounds keep potentially visible edges', () => {
  const nodes = [
    { id: 'CURVE-A', x: -600, y: -600 }, { id: 'CURVE-B', x: -400, y: -600 },
    { id: 'LOOP', x: -80, y: 50 }, { id: 'LABEL-A', x: -500, y: -500 }, { id: 'LABEL-B', x: -400, y: -500 },
  ];
  const edges = [
    { source: 'CURVE-A', target: 'CURVE-B', controlPoints: [{ x: 50, y: 50 }] },
    { source: 'LOOP', target: 'LOOP', type: 'loop' },
    { source: 'LABEL-A', target: 'LABEL-B', lx: 50, ly: 50, bw: 40, bh: 20 },
  ];
  const result = viewport.build({ nodes, edges }).query(box());
  assert.equal(result.nodeIds.size, 0);
  assert.deepEqual(ids(result.edgeKeys), ['CURVE-A=>CURVE-B', 'LABEL-A=>LABEL-B', 'LOOP=>LOOP']);
  const unlabeled = viewport.build({ nodes, edges: [{ source: 'LABEL-A', target: 'LABEL-B' }] });
  assert.equal(unlabeled.query(box()).edgeKeys.size, 0);
  const wideLabel = viewport.build({ nodes, edges: [{ source: 'LABEL-A', target: 'LABEL-B', lx: 250, ly: 50, bw: 400, bh: 20 }] });
  assert.deepEqual(ids(wideLabel.query(box()).edgeKeys), ['LABEL-A=>LABEL-B']);
});

test('invalid or empty viewports safely return the entire indexed graph', () => {
  const index = viewport.build({ nodes: [{ id: 'A', x: -1000, y: -1000 }, { id: 'B', x: 1000, y: 1000 }],
    edges: [{ source: 'A', target: 'B' }] });
  for (const invalid of [null, undefined, {}, { minX: 0, minY: 0, maxX: NaN, maxY: 100 },
    { minX: 0, minY: 0, maxX: Infinity, maxY: 100 }, { minX: '0', minY: 0, maxX: 100, maxY: 100 },
    box(100, 0, 0, 100), box(0, 100, 100, 0), box(50, 0, 50, 100), box(0, 50, 100, 50)]) {
    const result = index.query(invalid);
    assert.deepEqual(ids(result.nodeIds), ['A', 'B'], JSON.stringify(invalid));
    assert.deepEqual(ids(result.edgeKeys), ['A=>B'], JSON.stringify(invalid));
  }
  const empty = viewport.build({});
  assert.equal(empty.query(box()).nodeIds.size, 0); assert.equal(empty.query(null).edgeKeys.size, 0);
});

test('a high-zoom world viewport reduces 5000 sparse nodes to the expected local point', () => {
  const graph = { nodes: Array.from({ length: 5000 }, (_, i) => ({ id: `SYN-${String(i).padStart(5, '0')}`,
    x: i % 100 * 200, y: Math.floor(i / 100) * 200, size: 48 })) };
  const index = viewport.build(graph);
  assert.equal(index.query(box(-100, -100, 20100, 10100)).nodeIds.size, 5000);
  const close = index.query(box(4900, 4900, 5100, 5100));
  assert.deepEqual(ids(close.nodeIds), ['SYN-02525']); assert.equal(close.edgeKeys.size, 0);
  assert.deepEqual(ids(index.query(box(5100, 4900, 5300, 5100)).nodeIds), ['SYN-02526']);
});

test('exact monetary metadata, string accounts and frozen raw geometry remain unchanged', () => {
  const graph = { nodes: [
    { id: '0009007199254740993', x: 10, y: 10, data: { total: '9999999999999999.99', currency: 'USD' } },
    { id: 'SYN-B', x: 50, y: 50, data: { total: '0.01', currency: 'CNY' } },
  ], edges: [{ source: '0009007199254740993', target: 'SYN-B', controlPoints: [{ x: 30, y: 20 }],
    data: { amount_totals: [{ currency: 'USD', amount: '9999999999999999.99' }, { currency: 'CNY', amount: '0.01' }] } }] };
  const original = JSON.stringify(graph);
  function freeze(value) { if (value && typeof value === 'object') { Object.values(value).forEach(freeze); Object.freeze(value); } }
  freeze(graph);
  const index = viewport.build(graph), result = index.query(box());
  assert.deepEqual(ids(result.nodeIds), ['0009007199254740993', 'SYN-B']);
  assert.deepEqual(ids(result.edgeKeys), ['0009007199254740993=>SYN-B']);
  result.nodeIds.clear(); result.edgeKeys.clear();
  assert.equal(index.query(box()).nodeIds.size, 2); assert.equal(index.query(box()).edgeKeys.size, 1);
  assert.equal(JSON.stringify(graph), original);
  assert.equal(graph.edges[0].data.amount_totals[0].amount, '9999999999999999.99');
  assert.equal(graph.edges[0].data.amount_totals[1].amount, '0.01');
});

test('two cases may reuse identical IDs without sharing viewport bounds or results', () => {
  const a = viewport.build({ nodes: [{ id: 'SHARED', x: 10, y: 10 }, { id: 'OTHER', x: 50, y: 50 }],
    edges: [{ source: 'SHARED', target: 'OTHER' }] });
  const b = viewport.build({ nodes: [{ id: 'SHARED', x: 10000, y: 10000 }, { id: 'OTHER', x: 10100, y: 10100 }],
    edges: [{ source: 'SHARED', target: 'OTHER' }] });
  assert.equal(a.query(box()).nodeIds.size, 2); assert.equal(a.query(box()).edgeKeys.size, 1);
  assert.equal(b.query(box()).nodeIds.size, 0); assert.equal(b.query(box()).edgeKeys.size, 0);
  assert.equal(b.query(box(9900, 9900, 10200, 10200)).nodeIds.size, 2);
  assert.equal(a.query(box()).nodeIds.size, 2);
});

test('measured group bounds retain long node labels and large focused self-loops beyond nominal envelopes', () => {
  const graph = { nodes: [
    { id: 'LONG-LABEL', x: 1000, y: 50, size: 48,
      bounds: { minX: 50, minY: 20, maxX: 1020, maxY: 80 } },
    { id: 'LARGE-LOOP', x: -300, y: 50, size: 100 },
  ], edges: [{ source: 'LARGE-LOOP', target: 'LARGE-LOOP', type: 'loop',
    bounds: { minX: -380, minY: -180, maxX: 30, maxY: 140 } }] };
  const before = JSON.stringify(graph), index = viewport.build(graph), visible = index.query(box());
  assert.deepEqual(ids(visible.nodeIds), ['LONG-LABEL']);
  assert.deepEqual(ids(visible.edgeKeys), ['LARGE-LOOP=>LARGE-LOOP']);
  // Measured bounds augment the fallback envelope; they cannot shrink it.
  assert.deepEqual(ids(index.query(box(1030, 45, 1040, 55)).nodeIds), ['LONG-LABEL']);
  const nominalOnly = viewport.build({ nodes: graph.nodes.map(({ bounds, ...node }) => node),
    edges: graph.edges.map(({ bounds, ...edge }) => edge) });
  assert.equal(nominalOnly.query(box()).nodeIds.size, 0); assert.equal(nominalOnly.query(box()).edgeKeys.size, 0);
  assert.equal(JSON.stringify(graph), before);
});

test('lazy label measurements enlarge the private index without changing frozen source geometry or money', () => {
  const graph = { nodes: [{ id: 'SYN-A', x: 1000, y: 1000 }, { id: 'SYN-B', x: 1100, y: 1000 }],
    edges: [{ source: 'SYN-A', target: 'SYN-B', data: { amount: '9999999999999999.99', currency: 'USD' } }] };
  Object.freeze(graph.edges[0].data); graph.nodes.forEach(Object.freeze); graph.edges.forEach(Object.freeze);
  Object.freeze(graph.nodes); Object.freeze(graph.edges); Object.freeze(graph);
  const before = JSON.stringify(graph), index = viewport.build(graph);
  assert.equal(index.query(box()).nodeIds.size, 0); assert.equal(index.query(box()).edgeKeys.size, 0);
  const measured = Object.freeze({ minX: 10, minY: 10, maxX: 20, maxY: 20 });
  index.include('node', 'SYN-A', measured); index.include('edge', 'SYN-A=>SYN-B', measured);
  assert.deepEqual(ids(index.query(box()).nodeIds), ['SYN-A']);
  assert.deepEqual(ids(index.query(box()).edgeKeys), ['SYN-A=>SYN-B']);
  assert.equal(index.query(box(990, 990, 1110, 1010)).nodeIds.size, 2);
  assert.equal(index.query(box(990, 990, 1110, 1010)).edgeKeys.size, 1);
  // A later narrower measurement retains earlier conservative coverage.
  index.include('node', 'SYN-A', { minX: 2000, minY: 2000, maxX: 2010, maxY: 2010 });
  index.include('edge', 'SYN-A=>SYN-B', { minX: 2000, minY: 2000, maxX: 2010, maxY: 2010 });
  assert.equal(index.query(box()).nodeIds.size, 1); assert.equal(index.query(box()).edgeKeys.size, 1);
  index.include('node', 'UNKNOWN', measured); index.include('edge', 'UNKNOWN=>EDGE', measured);
  assert.equal(index.query(null).nodeIds.size, 2); assert.equal(index.query(null).edgeKeys.size, 1);
  assert.equal(JSON.stringify(graph), before); assert.equal(graph.edges[0].data.amount, '9999999999999999.99');
  const rebuilt = viewport.build(graph);
  assert.equal(rebuilt.query(box()).nodeIds.size, 0); assert.equal(rebuilt.query(box()).edgeKeys.size, 0);
});

test('overview coverage uses current node and measured-label extents with padding', () => {
  const index=viewport.build({nodes:[{id:'A',x:50,y:50,size:40},{id:'B',x:80,y:50,size:40}]});
  assert.equal(index.containsAll(box(0,0,110,100)),true);
  assert.equal(index.containsAll(box(0,0,100,100)),false);
  assert.equal(index.containsAll(box(0,0,100,100),8),true);
  index.include('node','A',box(-200,20,10,30));
  assert.equal(index.containsAll(box(0,0,110,100)),false);
  assert.equal(index.containsAll(box(-250,0,110,100)),true);
  assert.equal(index.containsAll(null),false);
  assert.equal(index.containsAll(box(100,0,0,100)),false);
  assert.equal(viewport.build({nodes:[],edges:[]}).containsAll(box()),true);
});

test('live movement replaces only the moved bounds, including text extending into the view', () => {
  const index=viewport.build({nodes:[{id:'A',x:50,y:50},{id:'B',x:80,y:50}],edges:[{source:'A',target:'B'}]});
  const scene=box(0,0,100,100);
  index.replace('node','A',box(-500,25,-400,70));
  index.replace('edge','A=>B',box(-450,40,-280,60),box(-340,45,18,80));
  assert.deepEqual(ids(index.query(scene).nodeIds),['B']);
  assert.deepEqual(ids(index.query(scene).edgeKeys),['A=>B']);
  index.replace('node','A',box(-50,10,3,40));
  index.replace('edge','A=>B',box(200,40,600,60));
  assert.deepEqual(ids(index.query(scene).nodeIds),['A','B']);
  assert.deepEqual(ids(index.query(scene).edgeKeys),[]);
});

test('full viewport shortcut includes routed edges and their measured labels', () => {
  const index=viewport.build({nodes:[{id:'A',x:50,y:50},{id:'B',x:80,y:50}],
    edges:[{source:'A',target:'B',controlPoints:[{x:600,y:20}]}]});
  assert.equal(index.containsAll(box(-150,-150,300,200)),false,'a visible control hull extends beyond the endpoint extent');
  assert.equal(index.containsAll(box(-150,-150,800,200)),true);
  index.include('edge','A=>B',box(790,-50,900,70));
  assert.equal(index.containsAll(box(-150,-150,800,200)),false,'measured edge text extends the extent as well');
});

test('overlapping hits use current G6 painter order within each priority', () => {
  const index = viewport.createHitIndex();
  const root = { get: () => null, getChildren: () => order };
  const group = () => ({ get: key => key === 'parent' ? root : true });
  const low = group(), high = group(), order = [low, high];
  const item = container => ({getContainer: () => container, getModel: () => ({source:'A'})});
  const shape = parent => ({get: key => key === 'parent' ? parent : true});
  const a = shape(low), z = shape(high), line = shape(high);
  index.put('A', box(), a, item(low), 1);
  index.put('Z', box(), z, item(high), 1);
  assert.equal(index.pick(10, 10, () => z), z);
  assert.equal(index.pick(10, 10, () => line), z, 'crossing path above two labels');
  const graph={get:()=>root}, view={edgeItems:new Map([['A',item(low)],['Z',item(high)]]),selectedEdge:'A'};
  viewport.setReadingOrder(graph,view,{localDirections:true,nodeIds:new Set()},new Set());
  assert.equal(index.pick(10,10,()=>line),a,'selected amount still on top after native pick restores its children');
  viewport.setReadingOrder(graph,view,{},new Set());
  assert.equal(index.pick(10,10,()=>line),z);
  order.reverse();
  assert.equal(index.pick(10, 10, () => line), a, 'a later toFront takes effect immediately');
  const dot = shape(high);
  index.put('dot', box(6, 6, 12, 12), dot, item(high), 3);
  assert.equal(index.pick(10, 10, () => line), dot);
  index.remove('dot');
  assert.equal(index.pick(10, 10, () => a), a);
});

test('a hovered amount owns the pointer among the amounts, a selected one over the accounts as well', () => {
  const index = viewport.createHitIndex();
  const root = { get: () => null, getChildren: () => order };
  const group = () => ({ get: key => key === 'parent' ? root : true });
  const low = group(), high = group(), account = group(), order = [low, high];
  const item = (container, model = {source:'A'}) => ({getContainer: () => container, getModel: () => model});
  const shape = parent => ({get: key => key === 'parent' ? parent : true, onCanvasChange(){}});
  const under = shape(low), over = shape(high), dot = shape(high), ownDot = shape(low), body = shape(account);
  const lowItem = item(low), highItem = item(high);
  index.put('under', box(), under, lowItem, 1);
  index.put('over', box(), over, highItem, 1);
  const noNativeScan = () => assert.fail('a raised amount needs no native traversal');
  assert.equal(index.pick(10, 10, () => over), over);
  try {
    // Hovered: painted last among the amounts, below every review dot and every account.
    viewport.raiseLabel(under, 1);
    assert.equal(index.pick(10, 10, noNativeScan), under);
    under.isHit = () => false;
    assert.equal(index.pick(10, 10, noNativeScan), under, 'the plate also covers the blank corners of its box');
    index.put('dot', box(6, 6, 12, 12), dot, highItem, 3);
    assert.equal(index.pick(10, 10, noNativeScan), dot, 'review dots are painted after every amount');
    index.remove('dot');
    index.put('body', box(), body, item(account, {x:0, y:0}), 2);
    index.setNodeOrder([account]);
    assert.equal(index.pick(10, 10, noNativeScan), body, 'hovering never changes what is in front of an account');
    // Selected: repainted after the accounts with its own review dot.
    viewport.raiseLabel(under, 2);
    assert.equal(index.pick(10, 10, noNativeScan), under, 'the picture shows the amount over the account, so the amount is hit');
    assert.equal(index.pick(60, 60, noNativeScan), under);
    index.put('dot', box(6, 6, 12, 12), dot, highItem, 3);
    assert.equal(index.pick(10, 10, noNativeScan), under, 'the dot of another relation lies under the plate');
    index.remove('dot');
    // Its own dot sits at the corner of the amount, mostly outside the plate.
    index.put('under', box(0, 0, 50, 50), under, lowItem, 1);
    index.put('own-dot', box(45, 0, 59, 14), ownDot, lowItem, 3);
    assert.equal(index.pick(48, 5, noNativeScan), ownDot, 'on the plate its own dot keeps its target');
    assert.equal(index.pick(56, 5, noNativeScan), ownDot, 'outside the plate the dot is still in front of the account');
    ownDot.isHit = () => false;
    assert.equal(index.pick(56, 5, noNativeScan), body, 'beside the disc the account is hit');
    assert.equal(index.pick(48, 5, noNativeScan), under);
    index.remove('own-dot');
    viewport.raiseLabel(over, 1);
    assert.equal(index.pick(10, 10, noNativeScan), under, 'the selected amount stays over a hovered one');
  } finally { viewport.raiseLabel(under, 0); viewport.raiseLabel(over, 0); }
  assert.equal(index.pick(10, 10, noNativeScan), body, 'once lowered, the account is in front again');
});

test('visible node groups own the hit in painter order before internal hit priority', () => {
  const index = viewport.createHitIndex();
  const lower = {get:()=>true}, upper = {get:()=>true}, relation = {get:()=>true};
  const item = (group, model) => ({getContainer:()=>group, getModel:()=>model});
  const a = item(lower,{x:20,y:20}), b = item(upper,{x:20,y:20}), edge = item(relation,{source:'A'});
  const body = {get:()=>true}, text = {get:()=>true}, dot = {get:()=>true}, edgeDot = {get:()=>true};
  index.put('a-body',box(),body,a,2);
  index.put('a-dot',box(0,0,15,15),dot,a,3);
  index.put('b-text',box(0,0,50,50),text,b,1);
  index.put('edge-dot',box(),edgeDot,edge,3);
  index.setNodeOrder([lower,upper]);
  const noNativeScan = () => assert.fail('ordered node hits need no native traversal');
  assert.equal(index.pick(10,10,noNativeScan),text);
  assert.equal(index.pick(75,75,noNativeScan),body,'an exposed lower body remains selectable');
  index.nodeToFront(lower);
  assert.equal(index.pick(30,30,noNativeScan),body);
  assert.equal(index.pick(10,10,noNativeScan),dot);
  index.setNodeOrder([lower,upper]);
  assert.equal(index.pick(10,10,noNativeScan),text,'a rebuild reads the new renderer order');
});

test('large visible painter slices preserve order, restore after exceptions and never trim export', () => {
  const group = visible => ({ get: key => key === 'visible' && visible });
  const a = group(true), b = group(true), edge = group(true);
  const nodes = [b, group(false), a], edges = [group(false), edge];
  const groups = { nodeGroup: { cfg: { children: nodes } }, edgeGroup: { cfg: { children: edges } } };
  const graph = { get: key => groups[key] }, view = { clipResult: {}, clipped: {size:3000} };
  const slice = fn => viewport.withVisibleItems(graph, view, fn);
  assert.throws(() => slice(() => {
    assert.deepEqual(groups.nodeGroup.cfg.children, [b, a]);
    slice(() => assert.deepEqual(groups.edgeGroup.cfg.children, [edge]));
    throw Error('interrupted draw');
  }), /interrupted draw/);
  assert.equal(groups.nodeGroup.cfg.children, nodes);
  assert.equal(groups.edgeGroup.cfg.children, edges);
  view.exportDepth = 1;
  slice(() => assert.equal(groups.nodeGroup.cfg.children, nodes));
  view.exportDepth = 0;
  groups.nodeGroup.cfg.children = [a, b];
  slice(() => assert.deepEqual(groups.nodeGroup.cfg.children, [a, b]));
});

test('panning defers hidden descendants only until the gesture ends and restores the published arrays', () => {
  const matrices = [], layer = { getTotalMatrix: () => [1, 0, 0, 1, 70, -20] };
  const hidden = { get: key => key === 'parent' ? layer : false, applyMatrix: m => matrices.push(m) };
  const visible = { get: () => true };
  const nodes = [visible, hidden], nodeGroup = { cfg: { children: nodes } }, edgeGroup = { cfg: { children: [] } };
  const clipped = new Set(Array.from({ length:2000 }, () => ({ getContainer: () => hidden })));
  const graph = { get: key => ({ nodeGroup, edgeGroup })[key] }, view = { clipResult:{}, clipped };
  for (let i = 0; i < 3; i++) {
    viewport.pan(graph, view, () => assert.deepEqual(nodeGroup.cfg.children, [visible]));
    assert.equal(nodeGroup.cfg.children, nodes);
  }
  assert.equal(matrices.length, 0);
  clipped.delete(clipped.values().next().value); // an arrival was already synchronized before show
  viewport.settlePan(view);
  assert.equal(matrices.length, 1999);
  assert.deepEqual(matrices[0], layer.getTotalMatrix());
  viewport.settlePan(view);
  assert.equal(matrices.length, 1999);
});

test('subpixel overview damage uses the painted path instead of a detached world-space arrow', () => {
  const group = children => ({ cfg:{ children, cacheCanvasBBox:box(0,0,500,400) } });
  const nodeGroup = group([]), edgeGroup = group([]), root = group([edgeGroup, nodeGroup]);
  const child = (parent, bounds) => ({
    cfg:{cacheCanvasBBox:bounds}, get: k => k === 'parent' ? parent : k === 'item' ? {} : undefined,
  });
  const moved = child(nodeGroup, box(200,200,240,240)), off = child(nodeGroup, box(300,300,400,400));
  const stationary = child(nodeGroup, box(11,19,14,23)), edge = child(edgeGroup, box(15,12,20,30));
  const nodes = nodeGroup.cfg.children = [off, stationary, moved], edges = edgeGroup.cfg.children = [edge];
  const arrow = { get:k => k === 'isArrowShape' };
  const path = { get:k => k === 'parent' ? edge : k === 'name' ? 'funds-edge-visible-path' : undefined };
  const dirty = [moved, path, arrow];
  const full = box(10,10,900,600);
  const measure = () => canvas.queue.includes(arrow) ? full : box(10,10,40,50);
  const canvas = { queue: dirty, get: () => canvas.queue, set: (k,v) => { canvas.queue=v; }, _getRefreshRegion:measure };
  const graph = {get:k => ({nodeGroup,edgeGroup,group:root})[k]};
  assert.throws(() => viewport.drawOverviewRegion(graph, canvas, () => {
    assert.equal(canvas.queue, dirty);
    assert.equal(canvas._getRefreshRegion().maxX, 43);
    assert.deepEqual(nodeGroup.cfg.children, [stationary, moved]);
    assert.deepEqual(edgeGroup.cfg.children, [edge]);
    root.cfg.cacheCanvasBBox = box(7,7,43,53);
    throw Error('paint cancelled');
  }), /paint cancelled/);
  assert.equal(canvas._getRefreshRegion, measure);
  assert.equal(nodeGroup.cfg.children, nodes);
  assert.equal(edgeGroup.cfg.children, edges);
  assert.equal(root.cfg.cacheCanvasBBox.maxX, 500);
  canvas.queue = [arrow];
  viewport.drawOverviewRegion(graph, canvas, () => assert.equal(canvas._getRefreshRegion(), full));
});

test('a captured overview reuses only the fixed pixels and redraws the complete active groups on every move', () => {
  const draws=[], transforms=[];
  const context = {save(){},restore(){},resetTransform(){},scale(){},beginPath(){},rect(){},clip(){},clearRect(){},
    setTransform(...matrix){ transforms.push(matrix); }, drawImage(source){ draws.push(source===surface?'capture':'replay'); }};
  const surface={width:1200,height:800,ownerDocument:{createElement:()=>({getContext:()=>context})}};
  const layer=()=>({cfg:{children:[]}});
  const edgeGroup=layer(), nodeGroup=layer(), root=layer();
  const matrix=[.01,0,0,0,.01,0,33,50,1];
  root.getMatrix=()=>matrix;
  const graph={get:key=>({nodeGroup,edgeGroup,group:root})[key],getWidth:()=>600,getHeight:()=>400};
  const add=(parent,name,area)=>{
    const item={cfg:{cacheCanvasBBox:area},draw:()=>draws.push(name),set(){},
      get:k=>k==='item'?{}:k==='parent'?parent:k==='visible'?true:undefined};
    parent.cfg.children.push(item);
    return item;
  };
  const edge=add(edgeGroup,'amount',box(10,10,60,50));
  add(nodeGroup,'overlap',box(0,0,15,15));
  const distant=add(nodeGroup,'distant',box(310,310,340,340));
  const node=add(nodeGroup,'account',box(40,40,60,60));
  const gesture={groups:[edge,node]};
  const canvas={el:surface,context,getPixelRatio:()=>2,_getRefreshRegion:()=>box(10,10,100,110),
    get(k){return this[k];},set(k,v){this[k]=v;}};
  const paint=(elements)=>{canvas.refreshElements=elements;viewport.drawOverviewRegion(graph,canvas,()=>draws.push('native'),gesture);};
  paint([edge,node]);paint([node,edge]);
  assert.deepEqual(draws,['capture','overlap','replay','amount','account','replay','amount','account']);
  assert.deepEqual(transforms[0],[.02,0,0,.02,66,100]);
  assert.equal(canvas.refreshElements.length,0);
  paint([edge,node,distant]);
  assert.equal(draws.at(-1),'native','an unrelated edit cannot reuse the frozen layer');
  assert.equal(gesture.rejected,true);
});

test('a fitted whole scene pans as one layer and commits its exact offset once, cropped scenes stay native', () => {
  const selection={style:{}};
  const surface={style:{translate:''},parentElement:{querySelector:()=>selection}}, canvas={get:()=>surface};
  let bounds=box(20,20,580,380);
  const calls=[], group={getCanvasBBox:()=>bounds};
  const graph={get:k=>k==='canvas'?canvas:group,getWidth:()=>600,getHeight:()=>400,
    getZoom:()=>.01,translate:(x,y)=>calls.push([x,y])};
  const view={drawnNodes:100000,clipped:new Set(),clipResult:{},cameraFit:{fits:true}};
  assert.equal(viewport.translateSurface(graph,view,10.5,5),true);
  viewport.translateSurface(graph,view,9.25,-3.25);
  assert.equal(surface.style.translate,'19.75px 1.75px');
  assert.equal(selection.style.translate,surface.style.translate);
  assert.deepEqual(calls,[]);
  viewport.settlePan(view);viewport.settlePan(view);
  assert.deepEqual(calls,[[19.75,1.75]]);
  assert.equal(surface.style.translate,'');
  assert.equal(selection.style.translate,'');
  viewport.translateSurface(graph,view,50,40);
  viewport.finishSurface(view,false);
  assert.equal(surface.style.translate,'');
  assert.equal(selection.style.translate,'');
  assert.equal(calls.length,1);
  bounds=box(-20,20,580,380);
  assert.equal(viewport.translateSurface(graph,view,10,0),false);
});

function gpuScene({disabled=false,local=false}={}) {
  const events=new Map(), frames=[], calls=[];
  const root={requestAnimationFrame:fn=>frames.push(fn)};
  vm.runInNewContext(readFileSync(new URL('../static/graph-gpu.js', import.meta.url),'utf8'),{window:root,setTimeout,clearTimeout});
  const on=(name,fn)=>events.set(name,fn), off=name=>events.delete(name);
  const selection={style:{}};
  const parent={querySelector:()=>selection,addEventListener:on,removeEventListener:off,appendChild:()=>calls.push('mount')};
  const noop=()=>{};
  const gl=new Proxy({getProgramParameter:()=>true,getParameter:()=>8192,getError:()=>0,NO_ERROR:0,
    texImage2D:()=>calls.push('upload'),drawArrays:()=>calls.push('draw'),isContextLost:()=>false},
    { get:(obj,key)=>obj[key]??noop });
  const layer={setAttribute:noop,remove:()=>calls.push('unmount'),addEventListener:on,removeEventListener:off,
    getContext:()=>disabled?null:gl};
  const surface={parentElement:parent,width:1600,height:1000,ownerDocument:{createElement:()=>layer},
    getBoundingClientRect:()=>({left:0,top:0}),style:{opacity:''}};
  const ctx={save:noop,resetTransform:noop,restore:noop,drawImage:()=>calls.push('restore')};
  const dirty=[];
  const canvas={get:k=>k==='el'?surface:k==='context'?ctx:dirty};
  let matrix=[.01,0,0,0,.01,0,30,20,1],current=true;
  const group={getMatrix:()=>matrix,setMatrix:m=>{matrix=m;},getCanvasBBox:()=>box(25,15,700,440)};
  const graph={get:k=>({canvas,group,minZoom:.0001,maxZoom:4})[k],getWidth:()=>800,getHeight:()=>500,
    getZoom:()=>matrix[0],emit:noop,paint:()=>calls.push('paint')};
  if (local) {
    matrix[0]=matrix[4]=1;
    root.FundsGraphViewport={drawZoomDetail:()=>true};
  }
  const api=root.FundsGraphGPU.create(graph,()=>current,()=>true,local?()=>new Set():null);
  return {api,surface,selection,dirty,calls,events,frames,graph,gl,ctx,stale(){current=false;}};
}

test('GPU background uploads once per drag and restores the original backing store on context loss',()=>{
  const f=gpuScene(),key={image:{width:1600,height:1000}};
  for(let i=0;i<60;i++)assert.equal(f.api.present(key,key.image),true);
  assert.equal(f.api.stats.heldFrames,60);
  assert.deepEqual(f.calls,['upload','mount','draw']);
  assert.equal(f.api.present({},key.image),false);
  f.events.get('webglcontextlost')();
  assert.deepEqual(f.calls.slice(-2),['restore','unmount']);
  assert.equal(f.api.present(key,key.image),false);
  f.api.dispose();
  assert.equal(f.events.size,0);
  assert.equal(gpuScene({disabled:true}).api,null);
});

test('GPU wheel shares one texture, retains the pointer anchor, and never commits an obsolete camera',()=>{
  for (const stale of [false,true]) {
    const f=gpuScene();
    for(let i=0;i<3;i++) f.events.get('wheel')({clientX:300,clientY:200,deltaY:-1,preventDefault(){},stopImmediatePropagation(){}});
    assert.equal(f.api.stats.uploads,1);
    assert.equal(f.api.stats.frames,3);
    assert.equal(f.surface.style.opacity,'0');
    assert.match(f.selection.style.transform,/^translate.*scale/);
    if(stale)f.stale();
    f.events.get('pointerdown')();
    assert.equal(f.api.settling,!stale);
    for(const callback of f.frames)callback();
    assert.equal(f.api.settling,false);
    assert.equal(f.surface.style.opacity,'');
    assert.equal(f.selection.style.transform,'');
    assert.equal(f.calls.filter(s=>s==='paint').length,stale?0:1);
    const m=f.graph.get('group').getMatrix();
    assert.ok(Math.abs(m[0]*27000+m[6]-300)<1e-6);
    assert.ok(Math.abs(m[4]*18000+m[7]-200)<1e-6);
    f.api.dispose();
  }
});

test('relationship amounts and pending markers draw over crossing paths, below nodes, in hit order', () => {
  const log=[], ctx={}, groups=[];
  class Shape {
    constructor(name,id) {this.name=name; this.id=id; this.cfg={hasChanged:true};}
    get(key){return this[key];}
    set(key,value){this.cfg[key]=value;}
    draw(context){assert.equal(context,ctx); log.push(this.id);}
    cacheCanvasBBox(){this.cached=true;}
  }
  const layer={get:k=>k==='className'?'edge-container':null,
    draw(context,region){for(const group of groups)for(const shape of group.children)shape.draw(context,region);}};
  for (const id of ['A','B']) {
    const group={get:k=>k==='parent'?layer:null,getChildren(){return this.children;},
      children:[new Shape('edge-shape','wire'+id),new Shape('text-shape','amount'+id),new Shape('funds-mirror-dot','dot'+id)]};
    groups.push(group);
    for (const shape of group.children) shape.parent=group;
    viewport.layerEdgeLabels({getContainer:()=>group});
  }
  layer.draw(ctx);log.push('node');
  assert.deepEqual(log,['wireA','wireB','amountA','amountB','dotA','dotB','node']);
  log.length=0;
  groups.reverse();
  groups[0].children[1].cfg.refresh=false;
  layer.draw(ctx,box());
  assert.deepEqual(log,['wireB','wireA','amountA','dotB','dotA']);
  assert.equal(groups[1].children[1].cached,true);
  groups[0].children[0].draw=()=>{throw Error('interrupted');};
  assert.throws(()=>layer.draw(ctx),/interrupted/);
  groups[1].children[1].draw(ctx);
  assert.equal(log.at(-1),'amountA');
});

test('nested zoom windows retain crossing lines and invalidate candidates on move or new text bounds',()=>{
  const v=viewport.build({nodes:[{id:'left',x:-3000,y:0},{id:'right',x:3000,y:0},{id:'note',x:5000,y:20}],
    edges:[{source:'left',target:'right'}]});
  const large=v.query(box(-600,-400,600,400));
  large.edgeKeys.clear();
  const small=box(-20,-20,20,20);
  assert.deepEqual(ids(v.query(small).edgeKeys),['left=>right']);
  assert.deepEqual(ids(v.query(small).nodeIds),[]);
  v.include('node','note',box(-1,-2,10,3));
  assert.deepEqual(ids(v.query(small).nodeIds),['note']);
  v.replace('node','note',box(4990,10,5010,30));
  assert.deepEqual(ids(v.query(small).nodeIds),[]);
  assert.deepEqual(ids(v.query(box(4900,0,5100,50)).nodeIds),['note']);
});

test('zoom preview uses the full label envelope at native DPR, including boundary intersections',()=>{
  const calls=[];
  const item=(id,bounds)=>({get:()=>true,cfg:{cacheCanvasBBox:bounds},draw:()=>calls.push(id)});
  const paths=[item('crossing',box(-500,90,900,95)),item('outside',box(280,20,310,60))];
  const edges={getChildren:()=>paths};
  const accounts=[item('label',box(75,65,83,105)),item('unmeasured',null)];
  const nodes={getChildren:()=>accounts};
  const scene={getChildren:()=>[edges,nodes]};
  const g={get:k=>({group:scene,edgeGroup:edges,nodeGroup:nodes,canvas:{getPixelRatio:()=>2}})[k],getWidth:()=>400,getHeight:()=>240};
  const ctx={canvas:{width:800,height:480},save(){},restore(){},clearRect(){},resetTransform(){},setTransform(...m){calls.push(m)}};
  const camera={matrix:[.05,0,0,0,.05,0,20,10,1],groups:new Set([paths[0],...accounts])};
  assert(viewport.drawZoomDetail(g,ctx,camera,5,-400,-400));
  assert.deepEqual(calls,[[.5,0,0,.5,-600,-700],'crossing','label','unmeasured']);
  calls.length=0;
  camera.groups=new Set([paths[1],accounts[1]]);
  assert(viewport.drawZoomDetail(g,ctx,camera,5,-1400,-100));
  assert.deepEqual(calls,[[.5,0,0,.5,-2600,-100],'outside','unmeasured']);
});

test('cancelling a wheel preview resumes pending native paint only on the current graph',()=>{
  for (const stale of [false,true]) {
    const f=gpuScene();
    f.events.get('wheel')({clientX:300,clientY:200,deltaY:-1,preventDefault(){},stopImmediatePropagation(){}});
    f.dirty.push({name:'direction'});
    if(stale)f.stale();
    f.api.stop(false);
    assert.equal(f.surface.style.opacity,'');
    assert.equal(f.graph.getZoom(),.01);
    assert.equal(f.calls.filter(action=>action==='paint').length,stale?0:1);
    f.api.dispose();
  }
});

test('packed candidates maintain the native order, even when an account or relationship moves forward', () => {
  const make=id=>({id, get:k=>k==='visible',getContainer(){return this;}});
  const a=make('A'), b=make('B'), c=make('C'), e=make('A=>B'), r=make('B=>A');
  const allNodes=[a,c,b],allEdges=[r,e];
  const layers={nodeGroup:{cfg:{children:allNodes}},edgeGroup:{cfg:{children:allEdges}}};
  const graph={get:k=>layers[k]},hitIndex=viewport.createHitIndex();
  hitIndex.setNodeOrder(allNodes);hitIndex.setEdgeOrder(allEdges);
  const clipIndex=viewport.build({nodes:[{id:'A',x:0,y:0},{id:'B',x:12,y:0},{id:'C',x:999,y:500}],
    edges:[{source:'A',target:'B'},{source:'B',target:'A'}]});
  const view={hitIndex,clipIndex,clipResult:{},nodeItems:new Map(allNodes.map(x=>[x.id,x])),edgeItems:new Map(allEdges.map(x=>[x.id,x]))};
  const pick=()=>viewport.pickNearby(graph,view,5,5,()=>[...layers.nodeGroup.cfg.children,...layers.edgeGroup.cfg.children].map(x=>x.id));
  assert.deepEqual(pick(),['A','B','B=>A','A=>B']);
  hitIndex.nodeToFront(a);hitIndex.edgeToFront(r);
  assert.deepEqual(pick(),['B','A','A=>B','B=>A']);
  clipIndex.replace('node','C',box(1,1,3,3));
  assert.deepEqual(pick(),['C','B','A','A=>B','B=>A']);
  assert.throws(()=>viewport.pickNearby(graph,view,5,5,()=>{throw Error('cancelled');}),/cancelled/);
  assert.equal(layers.nodeGroup.cfg.children,allNodes);
  assert.equal(layers.edgeGroup.cfg.children,allEdges);
  assert.equal(view.drawingSlice,false);
});

test('preview commit synchronizes arrivals first and cancels stale background work',()=>{
  const frames=[];
  const root={requestAnimationFrame:fn=>frames.push(fn),performance:{now:()=>1}};
  vm.runInNewContext(readFileSync(new URL('../static/graph-viewport.js',import.meta.url),'utf8'),{window:root});
  let matrix=null,valid=true;
  const updates=[];
  const layer={getTotalMatrix:()=>matrix};
  const make=()=>({get:k=>k==='parent'?layer:false, applyMatrix:m=>updates.push(m),getContainer(){return this;}});
  const clipped=new Set(Array.from({length:2000},make)),visible={get:()=>true};
  const nodes=[visible,...clipped],ng={cfg:{children:nodes}},eg={cfg:{children:[]}};
  const graph={get:k=>({nodeGroup:ng,edgeGroup:eg,group:{setMatrix:m=>{matrix=m;assert.deepEqual(ng.cfg.children,[visible]);}}})[k]};
  const view={clipped,clipResult:{}},commit=m=>root.FundsGraphViewport.commitZoom(graph,view,m,()=>valid);
  const first=[1],second=[2];
  commit(first);commit(second);frames.shift()();
  assert.equal(updates.length,0);
  const arrival=nodes[1];view.syncHidden(arrival);clipped.delete(arrival);
  assert.deepEqual(updates,[second]);
  frames.shift()();
  assert.equal(updates.length,2000);
  assert.ok(updates.every(m=>m===second));
  assert.equal(view.syncHidden,null);
  clipped.add(arrival);commit(first);valid=false;frames.shift()();
  assert.equal(updates.length,2000);
  assert.equal(ng.cfg.children,nodes);
});

test('text contrast follows the paper theme without changing glyph metrics or removing tiny labels',()=>{
  const calls=[];
  const ctx={save(){},restore(){}};
  class Label {
    constructor(){this.zoom=1;this.attrs={fontSize:13,stroke:null};}
    attr(name){return this.attrs[name];}
    getTotalMatrix(){return [this.zoom];}
    stroke(c){calls.push([c.strokeStyle,c.lineWidth]);}
    fill(){calls.push('ink');}
  }
  const text=new Label();
  viewport.prepareLabel(text);
  text.fill(ctx);
  assert.equal(calls[0][0],'rgba(24,24,24,.91)');
  assert.ok(Math.abs(calls[0][1]-13*.36)<1e-9,'the edge is 36% of the glyph size on screen');
  assert.equal(calls[1],'ink');
  // Larger glyphs stop at five screen pixels, whatever the zoom.
  text.zoom=2;text.fill(ctx);
  assert.equal(calls.splice(-2)[0][1],5/2);
  text.zoom=1;
  // An export paints on white paper while the screen keeps its dark theme.
  viewport.setPrinting(true);
  try { text.fill(ctx); } finally { viewport.setPrinting(false); }
  assert.equal(calls.splice(-2)[0][0],'rgba(255,255,255,.91)');
  text.zoom=.05;text.fill(ctx);
  assert.equal(calls.length,3);assert.equal(calls[2],'ink');
  assert.deepEqual(text.attrs,{fontSize:13,stroke:null});
});

test('a hovered amount is painted last among the amounts, a selected one once more after the accounts, never on an export',()=>{
  const log=[],ctx={save(){},restore(){},fillRect(...box){log.push(['plate',this.fillStyle,...box]);}};
  class Label {
    constructor(name){this.name=name;this.cfg={};this.attrs={fontSize:13,stroke:null};this.changes=0;}
    get(k){return k==='name'?'text-shape':null;}
    attr(name){return this.attrs[name];}
    getTotalMatrix(){return [2];}
    getBBox(){return {minX:10,minY:20,maxX:70,maxY:50};}
    cacheCanvasBBox(){}
    onCanvasChange(){this.changes++;}
    stroke(){log.push(this.name+':edge');}
    fill(){log.push(this.name+':ink');}
    draw(context){this.fill(context);}
  }
  class Mark{
    constructor(name,label){this.name=name;this.label=label;this.cfg={};this.changes=0;}
    get(k){return k==='name'?this.name:null;}
    cacheCanvasBBox(){}
    onCanvasChange(){this.changes++;}
    draw(){log.push(this.label);}
  }
  const [under,over,third]=['under','over','third'].map(name=>new Label(name));
  for(const text of [under,over,third])viewport.prepareLabel(text);
  const dot=new Mark('funds-mirror-dot','dot'),line=new Mark('funds-label-underline','underline');
  const accounts={get:k=>k==='className'?'node-container':null,draw(){log.push('accounts');}};
  const root={getChildren:()=>[layer,accounts]},edges=[];
  // The first relation carries an underline and a review dot beside its amount.
  const members=text=>text===under?[line,dot,text]:[text];
  const layer={get:k=>k==='className'?'edge-container':k==='parent'?root:null,getChildren:()=>edges,
    draw(context){for(const text of [under,over,third])for(const shape of members(text))shape.draw(context);}};
  for(const text of [under,over,third]){
    const group={get:k=>k==='parent'?layer:null,getChildren:()=>members(text)};
    edges.push(group);
    for(const shape of members(text)){const get=shape.get.bind(shape);shape.get=k=>k==='parent'?group:get(k);}
  }
  for(const group of edges)viewport.layerEdgeLabels({getContainer:()=>group});
  const ordinary=['underline','under:edge','under:ink','over:edge','over:ink','third:edge','third:ink','dot'];
  layer.draw(ctx);accounts.draw(ctx);
  assert.deepEqual(log.splice(0),[...ordinary,'accounts'],'nothing is repainted over the accounts while no amount is raised');
  const plate=['plate','rgba(24,24,24,1)',10,20,60,30];
  // Hovered.
  assert.equal(viewport.raiseLabel(under,1),true);assert.equal(viewport.raiseLabel(under,1),false);
  assert.equal(under.changes,1,'raising repaints the glyph area once');assert.equal(dot.changes,0);
  layer.draw(ctx);accounts.draw(ctx);
  assert.deepEqual(log.splice(0),['over:edge','over:ink','third:edge','third:ink',plate,'under:ink','underline','dot','accounts'],
    'the plate replaces the glyph edge, covers what lies under it, and the underline follows its amount');
  // Selected.
  assert.equal(viewport.raiseLabel(under,2),true);assert.equal(dot.changes,1,'the dot is repainted with it, partly outside the plate');
  layer.draw(ctx);accounts.draw(ctx);
  assert.deepEqual(log.splice(0),['over:edge','over:ink','third:edge','third:ink',plate,'under:ink','underline','dot',
    'accounts',plate,'under:ink','underline','dot'],'after the accounts: plate, amount, underline, then its own review dot');
  // A relation the layer is not painting in this frame is not painted over the accounts either.
  edges.shift();accounts.draw(ctx);assert.deepEqual(log.splice(0),['accounts']);edges.unshift(under.get('parent'));
  viewport.setPrinting(true);
  try{layer.draw(ctx);accounts.draw(ctx);}finally{viewport.setPrinting(false);}
  const printed=log.splice(0);
  assert.equal(printed.some(entry=>Array.isArray(entry)),false,'an exported picture has no plate');
  assert.ok(printed.includes('under:edge'),'and keeps the ordinary glyph edge');
  assert.equal(printed.at(-1),'accounts','and nothing over its accounts');
  assert.equal(viewport.raiseLabel(under,0),true);assert.equal(under.changes,3);assert.equal(dot.changes,2,'lowering clears the dot from the accounts');
  layer.draw(ctx);accounts.draw(ctx);
  assert.deepEqual(log.splice(0),[...ordinary,'accounts']);
  assert.equal(viewport.raiseLabel(null,1),false);
  // A graph rebuilt while an amount is raised leaves nothing behind.
  viewport.raiseLabel(under,2);under.destroyed=true;
  viewport.raiseLabel(over,1);viewport.raiseLabel(over,0);
  under.destroyed=false;
  assert.equal(viewport.raiseLabel(under,1),true,'the destroyed amount had been dropped');
  viewport.raiseLabel(under,0);
});

test('an exported picture switches both the ink and its edge, and gives the screen theme back',()=>{
  const app=readFileSync(new URL('../static/app.js',import.meta.url),'utf8');
  const start=app.indexOf("  const PRINT_PAPER ="), end=app.indexOf('  const imageExportQueue',start);
  assert.ok(start>0&&end>start);
  const applyPrintInk=vm.runInContext(`(()=>{${app.slice(start,end)};return applyPrintInk;})()`,context);
  const text={attrs:{fill:'#dfe3ea'},get:name=>({type:'text',name:'text-shape'})[name],
    attr(name,value){if(arguments.length===1)return this.attrs[name];this.attrs[name]=value;}};
  const restore=applyPrintInk([{getContainer:()=>({get:()=>[text]})}]);
  assert.equal(text.attrs.fill,'#111111');assert.equal(viewport.labelEdge(),'rgba(255,255,255,.91)');
  restore();
  assert.equal(text.attrs.fill,'#dfe3ea');assert.equal(viewport.labelEdge(),'rgba(24,24,24,.91)');
});

test('a new reading zoom can start before the preceding camera is released',()=>{
  const f=gpuScene({local:true}),wheel=f.events.get('wheel');
  const spin=deltaY=>wheel({clientX:330,clientY:220,deltaY,deltaMode:0,preventDefault(){},stopImmediatePropagation(){}});
  spin(-10); f.api.stop(true);
  assert.ok(Math.abs(f.graph.getZoom()-Math.pow(.9,-.1))<1e-9);
  assert.equal(f.api.settling,true);
  spin(-190);
  assert.equal(f.api.zooming,true);
  f.frames.shift()();
  assert.equal(f.surface.style.opacity,'0','the prior frame cannot clear the new camera');
  f.api.stop(true);f.frames.shift()();
  assert.ok(Math.abs(f.graph.getZoom()-1/.81)<1e-9);
  spin(200);f.api.stop(true);f.frames.shift()();
  assert.ok(Math.abs(f.graph.getZoom()-1)<1e-9);
  assert.equal(f.surface.style.opacity,'');
  f.api.dispose();
});

test('crossing strokes cannot cover an arrow and an arrow does not cover the amount',()=>{
  const log=[],ctx={globalAlpha:.65,save(){},restore(){}};
  class Path {
    get(k){return k==='name'?'funds-edge-visible-path':k==='endArrowShape'?{}:undefined;}
    getClip(){return 'gap';}
    _applyClip(context,clip){assert.equal(context,ctx);assert.equal(clip,'gap');}
    afterDrawPath(context){assert.equal(context.globalAlpha,.65);log.push('arrow');}
  }
  class Text {
    constructor(){this.cfg={};}
    get(k){return k==='name'?'text-shape':null;}
    cacheCanvasBBox(){}
    draw(){log.push('amount');}
  }
  const path=new Path(),label=new Text();
  const layer={get:k=>k==='className'?'edge-container':null,
    draw(context){log.push('first');path.afterDrawPath(context);label.draw(context);log.push('crossing');}};
  const group={get:()=>layer,getChildren:()=>[path,label]};
  viewport.layerEdgeLabels({getContainer:()=>group});
  layer.draw(ctx);
  assert.deepEqual(log,['first','crossing','arrow','amount']);
});

test('a removed contour still contributes its previous pixels to overview cleanup',()=>{
  const layer=()=>({cfg:{children:[]}});
  const parts={group:layer(),nodeGroup:layer(),edgeGroup:layer()};
  const retired={destroyed:true,_cacheCanvasBBox:box(20,35,40,50)};
  const queue=[retired],canvas={get:()=>queue,set(){},_getRefreshRegion:()=>retired._cacheCanvasBBox};
  const graph={get:name=>parts[name]};
  let clean;
  viewport.drawOverviewRegion(graph,canvas,()=>{clean=canvas._getRefreshRegion();});
  assert.equal(clean.minY,32);
  assert.equal(clean.maxY,53);
  assert.equal(canvas._getRefreshRegion(),retired._cacheCanvasBBox);
});

test('a cropped reading window paints and picks local, hovered and selected links above through traffic',()=>{
  const make=(target)=>({group:{get:()=>true},getModel(){return {target}},getContainer(){return this.group}});
  const items=new Map(['A','B','C','D'].map(id=>[id,make(id)]));
  const group=id=>items.get(id).getContainer();
  const original=['A','B','C','D'].map(group);
  const edgeGroup={cfg:{children:original}},nodeGroup={cfg:{children:[]}};
  const graph={get:k=>k==='edgeGroup'?edgeGroup:nodeGroup};
  const view={edgeItems:items,clipResult:{},clipped:{size:4000},selectedEdge:'A',hoveredEdge:'B'};
  const reading={localDirections:true,nodeIds:new Set(['A','B','C'])};
  viewport.setReadingOrder(graph,view,reading,new Set(items.keys()));
  viewport.withVisibleItems(graph,view,()=>{
    assert.deepEqual([...edgeGroup.cfg.children],['D','C','B','A'].map(group));
  });
  assert.equal(edgeGroup.cfg.children,original);
  view.clipped.size=1200;
  viewport.withVisibleItems(graph,view,()=>{
    assert.deepEqual([...edgeGroup.cfg.children],['D','C','B','A'].map(group));
  });
  assert.equal(edgeGroup.cfg.children,original);
  viewport.setReadingOrder(graph,view,{},new Set());
  viewport.withVisibleItems(graph,view,()=>assert.deepEqual([...edgeGroup.cfg.children],original));
});

test('release after a local pan never lets a superseded batch overwrite the next camera',()=>{
  const frames=[],updates=[],root={requestAnimationFrame:f=>frames.push(f),performance:{now:()=>0}};
  vm.runInNewContext(readFileSync(new URL('../static/graph-viewport.js',import.meta.url),'utf8'),{window:root});
  let matrix=[1,0,0,0,1,0,42,11,1];
  const layer={getTotalMatrix:()=>matrix};
  const clipped=new Set(Array.from({length:2000},()=>({
    getContainer(){return this;},get:k=>k==='parent'?layer:null,applyMatrix:m=>updates.push(m)
  })));
  const v={clipped,panDeferred:true};
  root.FundsGraphViewport.settlePan(v,()=>true);
  assert.equal(updates.length,0);
  matrix=[1,0,0,0,1,0,-30,11,1];v.panDeferred=true;
  root.FundsGraphViewport.settlePan(v,()=>true);
  const arriving=[...clipped][0];v.syncHidden(arriving);clipped.delete(arriving);
  assert.deepEqual(updates,[matrix]);
  frames.shift()();
  assert.equal(updates.length,1);
  frames.shift()();
  assert.equal(updates.length,2000);
  assert(updates.every(m=>m===matrix));
});

test('membership edits invalidate cached windows, retain crossing geometry and remove stale label hits',()=>{
  const left={id:'A',x:-500,y:20},right={id:'B',x:1200,y:20},extra={id:'C',x:3000,y:20};
  const line={source:'A',target:'B'}, other={source:'B',target:'C',labelBounds:box(40,10,70,30)};
  const idx=viewport.build({nodes:[left,right],edges:[line]});
  const center=box(0,0,100,100),lookup=id=>[left,right,extra].find(n=>n.id===id);
  assert.deepEqual(ids(idx.query(center).edgeKeys),['A=>B']);
  for(let i=0;i<10;i++){
    idx.patch([extra],[other],lookup);
    assert.deepEqual(ids(idx.query(center).edgeKeys),['A=>B','B=>C']);
    assert.deepEqual(ids(idx.query(box(2950,-50,3020,60)).nodeIds),['C']);
    idx.patch([],[],lookup,['C'],['B=>C']);
    assert.deepEqual(ids(idx.query(null).nodeIds),['A','B']);
    assert.deepEqual(ids(idx.query(center).edgeKeys),['A=>B']);
    assert.equal(idx.query(box(2950,-50,3020,60)).nodeIds.size,0);
  }
  idx.patch([extra],[{...other,labelBounds:box(5000,0,5200,100)}],lookup);
  assert.deepEqual(ids(idx.query(center).edgeKeys),['A=>B']);
  assert.deepEqual(ids(idx.query(box(5080,5,5100,10)).edgeKeys),['B=>C']);
});

test('a resident hub uses one upload, respects direction and camera changes, and declines after a loss',()=>{
  const {api,graph,gl,ctx,events}=gpuScene({local:true});
  const payloads=[],draws=[];
  let ready=false;
  Object.assign(gl,{
    createShader:()=>({}),createProgram:()=>({}),createBuffer:()=>({}),createVertexArray:()=>({}),
    getExtension:()=>({COMPLETION_STATUS_KHR:41}),getProgramParameter:(_,k)=>k===41?ready:true,
    bufferData:(_,values)=>payloads.push([...values]),drawArraysInstanced:(_mode,_first,_count,n)=>draws.push(n)
  });
  const pivot={id:'A',x:0,y:0,type:'circle'},other={id:'B',x:1000,y:0,type:'circle'};
  graph.findById=()=>({getModel:()=>other});
  const group=reverse=>{
    const m=reverse?{source:'B',target:'A'}:{source:'A',target:'B'};
    const path=reverse?[['M',980,0],['Q',500,-28,10,0]]:[['M',10,0],['Q',500,28,980,0]];
    const item={getModel:()=>m,getKeyShape:()=>({attr:()=>path})};
    return {get:()=>item};
  };
  const groups=[group(false),group(true)],matrix=[1,0,0,0,1,0,0,0,1];
  api.prepareFan();
  const draw=()=>api.drawFan(ctx,groups,pivot,matrix,1);
  assert.equal(draw(),false,'pending compile uses native drawing');
  ready=true;
  assert(draw());
  pivot.x=1;assert(draw());pivot.x=0;
  assert.deepEqual(payloads,[[1000,0,10,20,1000,0,-10,20]]);
  assert.deepEqual(draws,[2,2]);
  matrix[6]=4;assert(draw());assert.equal(payloads.length,2);
  api.finishFan();other.type='rect';
  assert.equal(draw(),false);
  other.type='circle';assert(draw());assert.equal(payloads.length,3);
  const writes=[],offsets=[];
  gl.bufferSubData=(_,offset,src,start,count)=>writes.push([offset,...src.slice(start,start+count)]);
  gl.vertexAttribPointer=(...args)=>offsets.push(args.at(-1));
  assert(api.drawFan(ctx,[groups[1]],pivot,matrix,1,'#c9c9c9'));
  assert.deepEqual(writes,[]);
  assert.equal(draws.at(-1),1);
  assert(draw());
  assert.equal(draws.at(-1),2);
  assert.deepEqual(offsets,[16,0]);
  assert.equal(api.stats.fanSubranges,1);
  const bytes=api.stats.fanBytes;
  api.parkFan();
  assert(draw());
  assert.equal(api.stats.fanBytes,bytes);
  assert.equal(api.stats.fanReuses,1);
  assert(api.drawFan(ctx,[group(true)],pivot,matrix,1,'#c9c9c9'));
  assert.deepEqual(writes,[[8,-10]]);
  assert.equal(payloads.length,3);
  const mutable=[null,group(false),null];
  assert(api.drawFan(ctx,mutable,pivot,matrix,1,'#c9c9c9',1,1));
  const uploads=api.stats.fanUploads;
  assert(api.drawFan(ctx,mutable,pivot,matrix,1,'#c9c9c9',1,1));
  assert.equal(api.stats.fanUploads,uploads);
  mutable[1]=group(true);
  assert(api.drawFan(ctx,mutable,pivot,matrix,1,'#c9c9c9',1,1));
  assert.equal(api.stats.fanUploads,uploads+1);
  assert.equal(api.drawFan(ctx,groups,pivot,matrix,1,'#123456'),false);
  events.get('webglcontextlost')();
  assert.equal(draw(),false);api.dispose();
});

test('a GPU batch cannot reorder an intervening stroke or take a label touching the viewport',()=>{
  const log=[],arcs=new Map(),groups=[];
  for(let i=0;i<615;i++){
    const group={id:i,draw(){log.push('label:'+i)}};
    groups.push(group);
    arcs.set(group,{stroke:'#3f4854',lineWidth:.75,bounds:i===301?box(100,5,125,10):box(160,8,200,19),
      path:[['M',i,5],['Q',100,100,300,300]]});
  }
  const layer=children=>({cfg:{children},getMatrix:()=>null});
  const edges=layer(groups),nodes=layer([{draw(){log.push('node')}}]);
  const graph={get:k=>({nodeGroup:nodes,edgeGroup:edges,group:{getChildren:()=>[edges,nodes],getMatrix:()=>[1,0,0,0,1,0,0,0,1]}})[k]};
  const noop=()=>{};
  const ctx={resetTransform:noop,save:noop,restore:noop,clearRect:noop,setTransform:noop,stroke:noop,
    beginPath:noop,moveTo:x=>log.push(x),quadraticCurveTo:noop};
  const canvas={get:k=>k==='context'?ctx:k==='el'?{width:100,height:100}:[],getPixelRatio:()=>1,set:noop};
  const view={movingArcs:arcs,drawnNodes:1,drawnEdges:groups.length,viewportRect:box(),drawingSlice:true,fanPivot:{},
    gpu:{drawFan(_ctx,run,_p,_m,_r,_s,start,count){assert.equal(run,groups);log.push(...run.slice(start,start+count).map(g=>g.id));return true}}};
  assert(viewport.drawLocalArcs(graph,canvas,view));
  assert.deepEqual(log,[...groups.map(g=>g.id===301?'label:301':g.id),'node']);
  log.length=0;view.gpu.drawFan=()=>false;
  assert(viewport.drawLocalArcs(graph,canvas,view));
  assert.deepEqual(log,[...groups.map(g=>g.id===301?'label:301':g.id),'node']);
});

test('packed label hits reuse slots, refresh owners and preserve subpixel and large-coordinate boundaries', () => {
  const index=viewport.createHitIndex(), skip=()=>null;
  const layer={get:()=>true}, owner={getContainer:()=>layer,getModel:()=>({source:'A'})};
  const labels=Array.from({length:160},()=>({get:()=>true}));
  for (let i=0;i<labels.length;i++) {
    const x=i*512-128;
    index.put(i,box(x-.00001,-1,x+.00001,1),labels[i],owner,1);
  }
  for (let i=0;i<labels.length;i++) {
    const x=i*512-128;
    assert.equal(index.pick(x+.00001,0,skip),labels[i]);
    assert.equal(index.pick(x+.00002,0,skip),undefined);
    index.remove(i);
    assert.equal(index.pick(x,0,skip),undefined);
    const far=2**39+i*512;
    index.put('next'+i,box(far-1,-3,far+1,3),labels[i],owner,1);
    assert.equal(index.pick(far,0,skip),labels[i]);
  }
  index.put('body',box(),labels[0],owner,1);
  index.put('dot',box(),labels[1],owner,3);
  assert.equal(index.pick(1,1,skip),labels[1]);
  index.put('body',box(),labels[0],owner,4);
  assert.equal(index.pick(1,1,skip),labels[0]);
  index.put('body',box(),labels[0],{...owner,destroyed:true},4);
  assert.equal(index.pick(1,1,skip),labels[1]);
  index.remove('body');
  assert.equal(index.pick(1,1,skip),labels[1]);
});


test('a light fan keeps the short reversed tangent and visible text on the original renderer',()=>{
  const groups=[],arcs=new Map(),native=[],batches=[];
  for(let i=0;i<600;i++){
    const g={id:i,draw:()=>native.push(i)};
    groups.push(g);
    arcs.set(g,{stroke:'#c9c9c9',lineWidth:.75,bounds:i===401?box():box(405,400,515,500),
      path:[['M',0,0],['Q',100,10,i===80?90:200,0]]});
  }
  const layer=children=>({cfg:{children},getMatrix:()=>null}),edges=layer(groups),nodes=layer([]);
  const graph={get:k=>({nodeGroup:nodes,edgeGroup:edges,
    group:{getChildren:()=>[edges,nodes],getMatrix:()=>[1,0,0,0,1,0,0,0,1]}})[k]};
  const noop=()=>{},ctx={save:noop,restore:noop,resetTransform:noop,clearRect:noop,setTransform:noop,
    beginPath:noop,moveTo:noop,quadraticCurveTo:noop,stroke:noop};
  const canvas={get:k=>k==='context'?ctx:k==='el'?{width:100,height:100}:[],getPixelRatio:()=>1,set:noop};
  const view={movingArcs:arcs,drawnNodes:0,drawnEdges:600,viewportRect:box(),drawingSlice:true,fanPivot:{},
    gpu:{drawFan(_ctx,run,_pivot,_matrix,_ratio,ink,start,count){batches.push([run[start].id,count,ink]);return true}}};
  assert(viewport.drawLocalArcs(graph,canvas,view));
  assert.deepEqual(batches,[[81,320,'#c9c9c9']]);
  assert.deepEqual(native,[401]);
});

test('large-scene preparation preserves live style, exact quadratic ratios and native fallback',()=>{
  class Path {
    constructor(){
      this.cfg={type:'path',name:'edge-shape',isKeyShape:true,curve:[{}],totalLength:25,tCache:[[0,1]],
        parent:{},custom:'retained'};
      this.attrs={path:[['M',-14,7],['Q',60,41,117,-19]]};
    }
    getPoint(t){return 'native '+t;}
    attr(k){return this.attrs[k];}
  }
  const path=new Path(), text={cfg:{type:'text',name:'text-shape',attrs:{text:'¥10,000,000,000,000,000.01\nUSD 0.02\n3笔'}},attrs:{x:5,y:10}};
  const group={getChildren:()=>[path,text]},parent=path.cfg.parent;
  const item={getContainer:()=>group,getModel:()=>({curvePolicy:'compact-arc'})};
  const original=structuredClone([path.attrs,text.attrs,text.cfg.attrs]);
  viewport.prepareItem(item);
  assert.equal(path.cfg.parent,parent);
  assert.equal(path.cfg.custom,'retained');
  assert.equal(path.cfg.tCache,null);
  assert.equal(path.cfg.curve,null);
  assert.deepEqual(JSON.parse(JSON.stringify([path.attrs,text.attrs,text.cfg.attrs])),original);
  for (const t of [0,.03,.5,.984,1]) {
    const p=path.getPoint(t);
    const lerp=(a,b)=>a+(b-a)*t;
    assert(Math.abs(p.x-lerp(lerp(-14,60),lerp(60,117)))<1e-9);
    assert(Math.abs(p.y-lerp(lerp(7,41),lerp(41,-19)))<1e-9);
  }
  assert.equal(path.getPoint(-1),'native -1');
  path.attrs.path=[['M',0,0],['Q',30,40,0,0]];
  assert.equal(path.getPoint(.5).x,15);
  path.attrs.path.push(['L',50,60]);
  assert.equal(path.getPoint(.5),'native 0.5');
  path.attrs.path=[['M',0,0],['C',30,40,50,50,60,65]];
  assert.equal(path.getPoint(.5),'native 0.5');
});

test('streamed viewport construction includes crossing paths and labels and keeps current endpoints after edits',()=>{
  const nodes=[{id:'A',x:-600,y:11,size:32},{id:'B',x:900,y:20,size:32}];
  const e={source:'A',target:'B',controlPoints:[{x:10,y:300}],labelBounds:box(100,1800,180,1840)};
  const items=new Map(nodes.map(n=>[n.id,{getModel:()=>n}]));
  const live={nodes:items,edges:new Map([['A=>B',e]]),measureNode:item=>item.getModel(),
    measureEdge:(key,item)=>{assert.equal(key,'A=>B');return item}};
  const streamed=viewport.build({live}),full=viewport.build({nodes,edges:[e]});
  for(const area of [null,box(),box(10,290,12,310),box(110,1820,111,1821),box(3000,10,3200,80)]) {
    for(const key of ['nodeIds','edgeKeys']) assert.deepEqual(ids(streamed.query(area)[key]),ids(full.query(area)[key]));
  }
  streamed.patch([],[],id=>items.get(id).getModel(),['B'],['A=>B']);
  assert.equal(streamed.query(null).edgeKeys.size,0);
});

test('compact scene keeps string identities and label bounds across pages, including a moved endpoint',()=>{
  const api=vm.createContext({window:{FundsGraphLabelGeometry:{useTextLineHit(){}},
    FundsGraphViewport:{textScale:()=>1,queueLabel:(_ctx,s)=>s.draw(_ctx)}}});
  vm.runInContext(readFileSync(new URL('../static/graph-scene.js',import.meta.url),'utf8'),api);
  class Group {
    constructor(){this.cfg={children:[]};this.attrs={};}
    getChildren(){return this.cfg.children;}
    getTotalMatrix(){return this.attrs.matrix;}
    onCanvasChange(){this.dirty=true;}
    addShape(){throw Error('unexpected native allocation');}
  }
  class Shape {
    constructor(name,type){this.name=name;this.type=type;}
    get(name){return this[name];}
    calculateBBox(){return {width:this.attr('text').length*6,height:31};}
  }
  class Item {
    get(k){return this._cfg[k];}
    getModel(){return this.get('model');}
    getContainer(){return this.get('group');}
    getID(){return this.get('id');}
    getType(){return this.get('type');}
    getKeyShape(){return this.get('keyShape');}
    setOptimize(){}
    clearCache(){}
    addEdge(edge){this.get('edges').push(edge);}
    updatePosition(p){Object.assign(this.getModel(),p);this.getContainer().attrs.matrix=[1,0,0,0,1,0,p.x,p.y,1];}
    getLinkPoint(){const {x,y}=this.getModel();return {x,y};}
  }
  const layer={addGroup:()=>new Group()}, base={nodeGroup:layer,edgeGroup:layer,itemMap:{},nodes:[],edges:[]};
  const graph={get:k=>base[k],getNodes:()=>base.nodes,findById:id=>base.itemMap[id],emit(){}};
  const ctrl=base.itemController={addItem(type,m){
    const item=new Item(), g=new Group(), node=type==='node';
    const k=node?new Shape('circle-keyShape','circle'):new Shape('edge-shape','path');
    g.cfg.children=[k,new Shape('text-shape','text')];
    item._cfg={model:m,id:m.id||'native-edge',type,shapeFactory:{},styles:{},keyShape:k,group:g,edges:[]};
    base.itemMap[item.getID()]=item;base[type+'s'].push(item);return item;
  }};
  const install=api.window.FundsGraphScene.install;
  install(graph,(_type,m)=>!m.custom,{});
  const style={fontSize:13,fontFamily:'Arial',lineHeight:18,fontStyle:'normal',fontWeight:'normal',fill:'#dfe3ea'};
  const account=(id,x)=>({id,type:'circle',style:{lineWidth:1.5},x,y:40,size:38,label:'账户\n'+id,labelCfg:{style}});
  ctrl.addItem('node',account('template',0));
  const src=ctrl.addItem('node',account('00001',0));
  const dest=ctrl.addItem('node',account('900719925474099312345',100));
  assert(src.passive&&dest.passive);
  const native=ctrl.addItem('node',{...account('special',10),custom:true});
  assert.equal(native.passive,undefined);
  const model={source:src.getID(),target:dest.getID(),type:'quadratic',curvePolicy:'compact-arc',
    controlPoints:[{x:50,y:20}],label:'¥10,000,000,000,000,000.01\n1笔',style:{lineWidth:.75,lineAppendWidth:8},labelCfg:{style}};
  ctrl.addItem('edge',{...model});
  const edge=ctrl.addItem('edge',{...model});
  const key=edge.getKeyShape(), text=edge.getContainer().getChildren()[1];
  for(let i=0;i<2050;i++)ctrl.addItem('node',account('leaf'+i,i));
  assert.deepEqual([...src.get('edges')],[edge]);
  assert.equal(text.attr('text'),model.label);
  assert.equal(key.getPoint(.5).x,50);
  assert.equal(text.getBBox().minY,14.5);
  const original=dest.getContainer().getChildren()[1];
  dest.updatePosition({x:120,y:48});edge.refresh('move');
  assert.equal(key.getPoint(.5).x,55);
  assert.equal(text.getBBox().minY,16.5);
  assert.equal(original.getCanvasBBox().minY,73.75);
  assert.equal(edge.getContainer().dirty,true);
  assert.equal(edge.getContainer().getChildren()[1],text);
  assert.equal(text.attr('text'),model.label);
  assert.equal(src.getContainer().getChildren()[1].attr('text'),'账户\n00001');
  assert.equal(dest.getContainer().getChildren()[1].attr('text'),'账户\n900719925474099312345');
});

test('deep wheel zoom retains subpixel position only for a matching live mouse on the same surface',()=>{
  for(const condition of ['held','leave','cancel','other','pen','mismatch','fractional']){
    const f=gpuScene(), events=f.events;
    events.get('pointermove')({target:f.surface,pointerType:condition==='pen'?'pen':'mouse',isPrimary:true,
      clientX:300.25,clientY:200.999,buttons:0});
    if(condition==='leave')events.get('pointerleave')();
    if(condition==='cancel')events.get('pointercancel')();
    const x=condition==='mismatch'?301:condition==='fractional'?300.75:300;
    const y=condition==='fractional'?200.5:200;
    for(let i=0;i<55;i++) events.get('wheel')({clientX:x,clientY:y,deltaY:-100,deltaMode:0,
      target:condition==='other'?{}:f.surface,preventDefault(){},stopImmediatePropagation(){}});
    events.get('pointerdown')();
    const m=f.graph.get('group').getMatrix();
    const [u,v]=condition==='held'?[300.25,200.999]:[x,y];
    assert(m[0]>3);
    assert(Math.abs(m[0]*(u-30)/.01+m[6]-u)<1e-6,condition);
    assert(Math.abs(m[4]*(v-20)/.01+m[7]-v)<1e-6,condition);
    f.api.dispose();
    assert.equal(events.size,0);
  }
});

test('packed hit cells preserve order through growth, cross-cell movement, removal and slot reuse',()=>{
  const index=viewport.createHitIndex();
  const groups=Array.from({length:180},()=>({get:()=>true}));
  const items=groups.map(group=>({getContainer:()=>group,getModel:()=>({x:0,y:0})}));
  const shapes=groups.map((_,i)=>({id:i,get:()=>true}));
  const put=(i,b)=>index.put('body:'+i,b,shapes[i],items[i],2);
  const testAt=(x,y,i)=>assert.equal(index.pick(x,y,()=>null),shapes[i]);
  index.setNodeOrder(groups);
  for(let i=0;i<180;i++) put(i,box(-40,-50,60,56));
  for(const x of [-15,15])for(const y of [-30,30])testAt(x,y,179);
  for(const i of [0,17,179,27,90])index.remove('body:'+i);
  testAt(-35,12,178);
  for(let i=178;i>=1;i--)if(![17,27,90].includes(i))put(i,box(600,650,690,700));
  assert.equal(index.pick(-35,12,()=>null),undefined);
  testAt(655,671,178);
  put(0,box(600,650,690,700));
  index.nodeToFront(groups[0]);testAt(655,671,0);
  for(let i=0;i<180;i++)index.remove('body:'+i);
  assert.equal(index.pick(655,671,()=>null),undefined);
  put(14,box(-1e11,-2e11,-1e11+30,-2e11+50));testAt(-1e11+21,-2e11+17,14);
});

test('streaming text metrics: exact raw and ink widths, duplicates, stale stream, failures and fallback',async()=>{
  const workers=[], context={font:'13px Arial',measureText(line){return {width:line.length*7,actualBoundingBoxLeft:1,actualBoundingBoxRight:line.length*7+1}}};
  class Worker {
    constructor(){workers.push(this);this.queue=[]}
    postMessage(v){this.queue.push(v)}
    terminate(){this.stopped=true}
    answer(wrong=0) {
      for(const {id,texts} of this.queue.reverse()){
        const sizes=Float64Array.from(texts.flatMap(text=>{
          const width=Math.max(...text.split('\n').map(l=>7*l.length));return [width+wrong,width+2+wrong];
        }));
        this.onmessage({data:{id,sizes}});
      }
    }
  }
  const root={Worker,OffscreenCanvas:class{},document:{fonts:{status:'loaded'}},
    FundsGraphLabelGeometry:{layoutFont:(ctx)=>({context:ctx,measure:ctx.measureText,key:'font'})}};
  const c=vm.createContext({window:root,Float64Array,setTimeout,clearTimeout});
  vm.runInContext(readFileSync(new URL('../static/graph-scene.js',import.meta.url),'utf8'),c);
  const style={fontFamily:'Arial',fontSize:13,lineHeight:18,fontStyle:'normal',fontWeight:'normal'};
  let current=true;
  const make=()=>root.FundsGraphScene.measureStream(8000,2,context,{node:style,edge:style},()=>current);
  const job=make();
  const value='账户\n00009', amount='¥10,000,000,000,000,000.01\nUSD 3.14\n2笔';
  job.add('node',[{name:value},{name:value}],row=>row.name);
  job.add('edge',[amount],s=>s);
  const done=job.finish();workers.at(-1).answer();const tables=await done;
  assert.equal(tables.node.slots.size,1);
  assert.equal(tables.node.advances[0],35);
  assert.deepEqual([...tables.node.sizes.slice(0,2)],[49,37]);
  assert.equal(tables.edge.sizes[1],55);
  assert.equal(tables.edge.slots.get(amount),0);
  assert(workers.at(-1).stopped);
  for(const reason of ['width','stale','malformed','cancel','error']){
    current=true;const j=make(), w=workers.at(-1);
    j.add('edge',[amount],s=>s);const ready=j.finish();
    if(reason==='stale')current=false;
    if(reason==='malformed')w.onmessage({data:{id:1,sizes:new Float64Array(1)}});
    else if(reason==='cancel')j.cancel();
    else if(reason==='error')w.onerror({preventDefault(){}});
    else w.answer(reason==='width'?1:0);
    assert.equal(await ready,null);assert(w.stopped);
  }
  root.document.fonts.status='loading';assert.equal(make(),undefined);
  root.document.fonts.status='loaded';root.OffscreenCanvas=null;assert.equal(make(),undefined);
});
