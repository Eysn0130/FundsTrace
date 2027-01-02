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
  + slice('const DOT_PAINT=', '/* P0-3: a small dot')
  + slice('const MIRROR_DOT_SHAPES', 'function syncGraphEdgeLabels(');

function harness() {
  const opened = [];
  const context = vm.createContext({
    edgeKey: m => m.source + '=>' + m.target, opened,
    state: { graphView: {}, ctx: null, caseId: 3 }, told: [], caseContext: () => ({ caseId: context.state.caseId }),
    isCurrentCase: bound => bound.caseId === context.state.caseId, toast: words => { context.told.push(words); }, graphTextSize: () => ({ width: 10 }), effectiveGraphLabelStyle: () => ({}),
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

test('a money edge holding a counted row with an open question carries the dot; one without a question none', () => {
  const h = harness();
  const hits = h.directionQuestionDotHits([{ source: 'A', target: 'B', ids: [1, 2], direction_question: { count: 1, ids: ['2'] } }]);
  assert.deepEqual(JSON.parse(JSON.stringify(hits.get('A=>B'))), [{ kind: 'direction_question', anchor: '2', ids: ['2'] }]);
  assert.equal(h.directionQuestionDotHits([{ source: 'A', target: 'B', ids: [1] }]).size, 0);
  assert.equal(h.directionQuestionDotHits([{ source: 'A', target: 'B', ids: [1], kind: 'source_ledger' }]).size, 0);
});

test('one dot stands for a row with an open question and a possible reversal, the question first', () => {
  const h = harness();
  const [question, suspect] = h.directionQuestionDotHits([{ source: 'A', target: 'B', ids: [1, 2],
    direction_question: { count: 1, ids: ['2'] }, possible_reversal: { count: 1, ids: ['1'] } }]).get('A=>B');
  assert.deepEqual([question.kind, question.anchor, suspect.kind, suspect.anchor], ['direction_question', '2', 'possible_reversal', '1']);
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

test('clicking the dot opens the row and its detail, where its answer is given', async () => {
  const h = harness();
  await h.openDirectionQuestion('7');
  assert.deepEqual(JSON.parse(JSON.stringify(h.opened)), [['context', '7'], ['record', '7']]);
});

test('a place in an answer opens that record as the canvas does, and says so when it cannot', async () => {
  const h = harness(), claimed = [];
  const click = (href, extra = {}) => h.locateFlowRecord('3', { isTrusted: true, button: 0, ...extra,
    preventDefault: () => claimed.push(href), stopImmediatePropagation() {},
    target: { closest: () => href.startsWith('ftrow:') ? { getAttribute: () => href } : null } });
  click('ftrow:41'); await new Promise(setImmediate);
  assert.deepEqual(JSON.parse(JSON.stringify(h.opened)), [['context', '41'], ['record', '41']]);
  assert.deepEqual(h.told, []);
  // Another case, a click no person made, no such number, any other link: nothing opens, and only the last is left alone.
  h.state.caseId = 4; click('ftrow:41'); h.state.caseId = 3;
  click('ftrow:41', { isTrusted: false }); click('ftrow:0'); click('ftrow:4/1'); click('ftkb:x');
  await new Promise(setImmediate);
  assert.equal(h.opened.length, 2); assert.equal(claimed.length, 5);
  h.openContext = async () => { throw Error('gone'); };
  click('ftrow:42'); await new Promise(setImmediate);
  assert.equal(h.told.length, 1);
});

// The answer given where the dot opens (rowQuestionMarkup, answerRowQuestion), against a stubbed interface.
function answering(reply) {
  const calls = [], choice = { value: 'out', disabled: false, isConnected: true }, status = { textContent: '暂按收入计入' };
  const context = vm.createContext({ calls, encodeURIComponent, setTimeout, esc: value => String(value), fmtCount: String,
    $: id => (id === '#ctxRowAnswer' ? choice : status), jsonOpts: body => ({ body }),
    beginMirrorSubmission: () => ({ current: () => true, canRefresh: () => true, release: () => calls.push('release') }),
    api: async (path, options) => { calls.push([path, options?.body]); return reply(path); },
    closeContext: () => calls.push('close'), loadGraph: async () => calls.push('graph'), refreshMirrorRows: async () => calls.push('rows'),
    failedMirrorAnswer: (_, error) => calls.push(['failed', error.message]) });
  vm.runInContext(slice('const ROW_ANSWERS', 'function contextFieldReviewLabel('), context);
  return { context, calls, choice, status };
}
const asks = { source_id: 's1', member_path: 'table.csv', source_row: 4, field: 'direction', value: null, candidates: ['in', 'out'],
  counted_as: 'in', covers: 1, currency: 'USD' };

test('the question takes an answer that names its row, its currency and the rows that go by it', () => {
  const { context } = answering();
  const markup = context.rowQuestionMarkup(asks);
  for (const words of ['原第 4 行 · USD 记录收付方向', '暂按收入计入，同表另有 1 行 USD 记录随本行认定', '>收入<', '>支出<']) assert.ok(markup.includes(words), markup);
  assert.ok(!context.rowQuestionMarkup({ ...asks, currency: null }).includes('USD'));
  assert.ok(context.rowQuestionMarkup({ ...asks, value: 'out' }).includes('value="out" selected'));
  assert.equal(context.rowQuestionMarkup(undefined), '');
});

test('two files that date a payment a day apart leave the day to be chosen, which waits for no import', async () => {
  const date = { source_id: 's1', member_path: 'table.csv', source_row: 4, field: 'date', value: null, candidates: ['2024-03-22', '2024-03-23'],
    counted_as: '2024-03-22', covers: 0, currency: null, days: [{ day: '2024-03-22', filename: '甲.csv', source_row: 4 }, { day: '2024-03-23', filename: '乙.csv', source_row: 9 }] };
  const done = answering(path => (path.endsWith('/answers') ? { import_id: 's1', started: false } : { stage: 'gone' }));
  const markup = done.context.rowQuestionMarkup(date);
  for (const words of ['原第 4 行交易日期', '>2024-03-22<', '>2024-03-23<', '2024-03-22：甲.csv 原第 4 行；2024-03-23：乙.csv 原第 9 行']) assert.ok(markup.includes(words), markup);
  done.choice.value = '2024-03-23';
  await done.context.answerRowQuestion({ context: { caseId: 3 } }, date, done.choice);
  assert.deepEqual(JSON.parse(JSON.stringify(done.calls)), [['/api/v1/cases/3/imports/s1/answers', { answers: [
    { member_path: 'table.csv', source_row: 4, field: 'date', value: '2024-03-23' }] }], 'close', 'graph', 'rows', 'release']);
});

test('an answer is written, waited for and redrawn; one the server refuses leaves the question as it stood', async () => {
  const done = answering(path => (path.endsWith('/answers') ? { import_id: 'n1' } : { stage: 'done' }));
  await done.context.answerRowQuestion({ context: { caseId: 3 } }, asks, done.choice);
  assert.deepEqual(JSON.parse(JSON.stringify(done.calls)), [['/api/v1/cases/3/imports/s1/answers', { answers: [
    { member_path: 'table.csv', source_row: 4, field: 'direction', value: 'out' }] }], ['/api/v1/cases/3/imports/n1', null],
    'close', 'graph', 'rows', 'release']);
  const refused = answering(path => (path.endsWith('/answers') ? { import_id: 'n1' } : { stage: 'error', error: '原记录未改动' }));
  await refused.context.answerRowQuestion({ context: { caseId: 3 } }, asks, refused.choice);
  assert.deepEqual(JSON.parse(JSON.stringify(refused.calls.slice(-2))), [['failed', '原记录未改动'], 'release']);
  assert.deepEqual([refused.choice.value, refused.choice.disabled, refused.status.textContent], ['', false, '暂按收入计入']);
});

test('a payment whose amount the user gave shows it, and takes it back', async () => {
  const given = { source_id: 's1', member_path: 'table.csv', source_row: 3, field: 'amount', value: 'out:2500.00', candidates: ['out:2500.00'],
    counted_as: 'out', covers: 0, currency: null };
  const done = answering(() => ({ started: false }));
  assert.match(done.context.rowQuestionMarkup(given), /原第 3 行交易金额.*<option value="out:2500.00" selected>支出 2500.00<\/option>/s);
  done.choice.value = '';
  await done.context.answerRowQuestion({ context: { caseId: 3 } }, given, done.choice);
  assert.deepEqual(JSON.parse(JSON.stringify(done.calls[0][1])), { answers: [{ member_path: 'table.csv', source_row: 3, field: 'amount', value: null }] });
});
