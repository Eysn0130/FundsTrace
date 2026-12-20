import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';

// The real dot code from static/app.js for rows whose direction the rules and
// 2+1 left undecided, with synthetic graph data. No server, browser or
// business data.
const app = readFileSync(new URL('../static/app.js', import.meta.url), 'utf8');
const slice = (from, to) => {
  const start = app.indexOf(from), end = app.indexOf(to, start);
  assert.ok(start >= 0 && end > start, `${from} not found`);
  return app.slice(start, end);
};
const code = slice('function directionQuestionDotHits(', 'function mergeDotHits(')
  + slice('function mergeDotHits(', 'function mirrorJudgmentBinding(')
  + slice('const MIRROR_DOT_SHAPES', 'function syncGraphEdgeLabels(');

function harness() {
  const opened = [];
  const context = vm.createContext({
    edgeKey: m => m.source + '=>' + m.target, opened,
    state: { graphView: {}, ctx: null }, graphTextSize: () => ({ width: 10 }), effectiveGraphLabelStyle: () => ({}),
    openContext: async id => { opened.push(['context', id]); context.state.ctx = { flowId: id, data: { review: { token: 't' } } }; },
    openContextRecord: async id => { opened.push(['record', id]); },
  });
  vm.runInContext(code, context);
  return context;
}

const sourceEdge = (ids, extra = {}) => ({ source: 'SYN-B', target: 'SYN-A', kind: 'source_ledger', ids,
  direction_question: { count: ids.length, ids: ids.map(String) }, ...extra });

test('a source relation holding an undecided row carries the dot, anchored at its first row', () => {
  const h = harness();
  const hits = h.directionQuestionDotHits([sourceEdge([7, 9]), { source: 'SYN-A', target: 'SYN-C', ids: [3] }]);
  assert.deepEqual([...hits.keys()], ['SYN-B=>SYN-A']);
  assert.deepEqual(JSON.parse(JSON.stringify(hits.get('SYN-B=>SYN-A'))),
    [{ kind: 'direction_question', anchor: '7', ids: ['7', '9'] }]);
});

test('a money edge or a source relation without a question has no direction dot', () => {
  const h = harness();
  assert.equal(h.directionQuestionDotHits([{ source: 'A', target: 'B', ids: [1], direction_question: { ids: ['1'] } }]).size, 0);
  assert.equal(h.directionQuestionDotHits([{ source: 'A', target: 'B', ids: [1], kind: 'source_ledger' }]).size, 0);
});

test('a money edge holding a pair the strict pairing refused carries the dot at its first row', () => {
  const h = harness();
  const hits = h.directionQuestionDotHits([{ source: 'SYN-A', target: 'SYN-B', ids: [4, 5], possible_reversal: { count: 1, ids: ['5'] } },
    { source: 'SYN-B', target: 'SYN-A', kind: 'source_ledger', ids: [6], possible_reversal: { ids: ['6'] } }]);
  assert.deepEqual([...hits.keys()], ['SYN-A=>SYN-B']);
  assert.deepEqual(JSON.parse(JSON.stringify(hits.get('SYN-A=>SYN-B'))),
    [{ kind: 'possible_reversal', anchor: '5', ids: ['5'] }]);
});

test('the dot sits on the line midpoint of a label-less source relation and merges with other dots', () => {
  const h = harness();
  const merged = h.mergeDotHits(new Map([['SYN-B=>SYN-A', [{ group_key: 'g', anchor: '2' }]]]),
    h.directionQuestionDotHits([sourceEdge([7])]));
  assert.equal(merged.get('SYN-B=>SYN-A').length, 2);
  h.state.graphView.mirrorDotEdges = h.directionQuestionDotHits([sourceEdge([7])]);
  const shapes = [];
  const group = { get: () => shapes, addShape: (type, config) => { const shape = { ...config, get: key => config[key] }; shapes.push(shape); return shape; } };
  const item = { getContainer: () => group, getKeyShape: () => ({ getPoint: ratio => ({ x: 100 * ratio, y: 40 }) }) };
  h.syncMirrorDot(item, 'SYN-B=>SYN-A', { kind: 'source_ledger', label: '' }, { mode: 'none' });
  assert.deepEqual(shapes.map(shape => [shape.name, shape.attrs.x, shape.attrs.y, shape.attrs.fill]),
    [['funds-mirror-dot-target', 50, 40, 'rgba(0,0,0,0)'], ['funds-mirror-dot', 50, 40, '#ffb81c']]);
});

test('clicking the dot opens the row and its detail, never a direction choice', async () => {
  const h = harness();
  await h.openDirectionQuestion('7');
  assert.deepEqual(JSON.parse(JSON.stringify(h.opened)), [['context', '7'], ['record', '7']]);
});

test('a late dot cannot reuse a fresh review of the same flow ID', async () => {
  const h = harness();
  const pending = Promise.withResolvers();
  h.openContext = id => {
    h.state.ctx = {flowId:id, data:null};
    return pending.promise;
  };
  const late = h.openDirectionQuestion('7');
  h.state.ctx = {flowId:'7', data:{review:{token:'new'}}};
  pending.resolve();
  await late;
  assert.deepEqual(h.opened, []);
});

test('visible direction export keeps both question kinds without copying amounts or review links', () => {
  const record = {source_id:'a'.repeat(32), record_no:3, record_key:'b'.repeat(64), review_url:'not exported'};
  const source = {source:'A', target:'B', kind:'source_ledger', ids:[], cnt:0,
    direction_question:{count:1, ids:[], records:[record]}};
  const shared = {source:'A', target:'C', ids:[5,7], cnt:1, total:'3.00', source_ledger:{records:[{id:'7'}]},
    direction_question:{count:2, ids:['7'], records:[record]}};
  const h = harness();
  assert.equal(h.directionQuestionDotHits([source]).get('A=>B')[0].records[0].record_no, 3);
  const [hit] = h.directionQuestionDotHits([shared]).get('A=>C');
  assert.equal(hit.anchor, '7');
  assert.equal(hit.records.length, 1);
  const copy = slice('function graphExportDirectionEdges()', 'function newGraphView(');
  for (const [edges, count] of [[[source],0], [[shared],1], [[],0], [[{...shared,cnt:null}],null]]) {
    const state = { graph: {getEdges: () => edges.map(data => ({getModel: () => ({...data, data})}))} };
    const selected = vm.runInNewContext(copy + ';graphExportDirectionEdges()', {state});
    assert.equal(selected.length, edges.length);
    if (edges.length) {
      assert.deepEqual([...selected[0].ids], edges[0].direction_question.ids);
      assert.deepEqual(Object.keys(selected[0].records[0]).sort(), ['record_key', 'record_no', 'source_id']);
      assert.equal(selected[0].total, undefined);
    }
    const model = {transaction_count:23, funds:{observation_count:edges.length}, edges};
    const metadata = vm.runInNewContext(slice('    const projection = scope ===', '    const liveNodes = g.getNodes()')
      + ';projectionMetadata', {scope:'visible', state:{lastGraph:{}},
        metadata:(source, keys) => Object.fromEntries(keys.map(k => [k,source[k]])),
        window:{FundsInvestigation:{displayGraph: () => model, active: () => true}}});
    assert.equal(metadata.transaction_count, count);
  }
});
