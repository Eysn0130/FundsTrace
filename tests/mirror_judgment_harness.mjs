import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';

// The real judgment queue from static/app.js with synthetic graph data, a fake
// modal and recorded openContext calls. No server, browser or business data.
const app = readFileSync(new URL('../static/app.js', import.meta.url), 'utf8');
const moneySource = readFileSync(new URL('../static/money.js', import.meta.url), 'utf8');
const start = app.indexOf('/* ---------------- 同笔待裁判');
const end = app.indexOf('function mirrorGroupBasis(', start);
const wait = (ms = 5) => new Promise(resolve => setTimeout(resolve, ms));

function harness(groups) {
  const modal = { style: { display: 'none' } }, opened = [], dialogs = [];
  const state = { caseId: 1, canvasId: 0, canvasGeneration: 1, graphLoading: false,
    lastGraph: { mirror_pending: groups }, ctx: null };
  const context = vm.createContext({ fmtTradeTime: row => row?.trade_time || '',
    state, layoutJob: null, window: {}, setTimeout, console, edgeKey: m => m.source + '=>' + m.target,
    $: selector => selector === '#ctxModal' ? modal : null,
    document: { querySelectorAll: () => dialogs },
    syncContextSelection() {}, $$: () => [],
    openContext: async anchor => { modal.style.display = 'flex'; opened.push(String(anchor)); state.ctx = { closed: false }; },
  });
  vm.runInContext(app.slice(start, end), context);
  return {
    state, opened, dialogs, modal, run: code => vm.runInContext(code, context),
    request: (trigger, ids) => context.requestMirrorJudgment(trigger, ids),
    close: () => { modal.style.display = 'none'; state.ctx = null; context.mirrorJudgmentClosed(); },
    decide: key => vm.runInContext(`mirrorJudgment.decided.add(${JSON.stringify(key)})`, context),
    dots: (edges, pending) => [...context.mirrorDotEdgeHits(edges, pending).keys()],
  };
}
const group = (key, payer, payee) => ({ group_key: key, payer_ids: [payer], payee_ids: [payee], member_ids: [payer, payee],
  facts: { pairs: [{ kept: payer, folded: payee }] }, score_same: 85 });

test('tracking asks only about groups with new records; closing without judging dismisses them', async () => {
  const h = harness([group('g1', '10', '13'), group('g2', '11', '14')]);
  h.request('track', ['13']); await wait();
  assert.deepEqual(h.opened, ['10']);
  h.close(); await wait();
  h.request('track', ['12']); await wait();
  assert.deepEqual(h.opened, ['10'], 'an unrelated record does not reopen');
  h.request('track', ['14']); await wait();
  assert.deepEqual(h.opened, ['10', '11'], 'a new group is asked about');
  h.close(); await wait();
  h.request('track', ['13']); await wait();
  assert.deepEqual(h.opened, ['10', '11', '10'], 'tracking a member again brings its group back');
});

test('an open modal or another dialog holds the request until it closes', async () => {
  const h = harness([group('g1', '10', '13')]);
  h.modal.style.display = 'flex';
  h.request('track', ['13']); await wait();
  assert.deepEqual(h.opened, []);
  h.modal.style.display = 'none'; h.run('mirrorJudgmentClosed()'); await wait();
  assert.deepEqual(h.opened, ['10']);
  // A shown fixed-position dialog (offsetParent null, as in a real browser)
  // holds the request; hidden dialogs in the page do not.
  const other = harness([group('g2', '11', '14')]);
  const hidden = { id: 'flowOverview', offsetParent: null, closest: () => null, getClientRects: () => [] };
  other.dialogs.push(hidden, { id: 'importDialog', offsetParent: null, closest: () => null, getClientRects: () => [{}] });
  other.request('track', ['14']); await wait(20);
  assert.deepEqual(other.opened, []);
  other.dialogs.length = 0; other.dialogs.push(hidden); await wait(600);
  assert.deepEqual(other.opened, ['11']);
});

test('thirty groups touched by one tracking ask once; closing undecided ends the round', async () => {
  const groups = Array.from({ length: 30 }, (_, n) => group('g' + n, String(100 + n), String(200 + n)));
  const h = harness(groups);
  h.request('track', groups.map(item => item.payee_ids[0])); await wait();
  assert.equal(h.opened.length, 1);
  h.close(); await wait();
  h.request('track', ['999']); await wait();
  assert.equal(h.opened.length, 1);
});

test('a decided group lets the round continue with the next one', async () => {
  const h = harness([group('g1', '10', '13'), group('g2', '11', '14')]);
  h.request('track', ['13', '14']); await wait();
  assert.deepEqual(h.opened, ['10']);
  h.decide('g1'); h.state.lastGraph.mirror_pending = [group('g2', '11', '14')];
  h.close(); await wait();
  assert.deepEqual(h.opened, ['10', '11']);
});

test('a group added by tracking inside an auto-opened modal is not dismissed with that modal', async () => {
  const h = harness([group('g1', '10', '13')]);
  h.request('track', ['13']); await wait();
  assert.deepEqual(h.opened, ['10']);
  h.state.lastGraph.mirror_pending = [group('g1', '10', '13'), group('g2', '11', '14')];
  h.request('track', ['14']); await wait();
  h.close(); await wait();
  assert.deepEqual(h.opened, ['10', '11']);
});

test('switching canvas (A-B-A) starts a fresh round', async () => {
  const h = harness([group('g1', '10', '13')]);
  h.request('track', ['13']); await wait(); h.close(); await wait();
  h.state.canvasId = 2; h.state.canvasGeneration += 1; h.request('track', ['13']); await wait(); h.close(); await wait();
  h.state.canvasId = 0; h.state.canvasGeneration += 1; h.request('track', ['13']); await wait();
  assert.deepEqual(h.opened, ['10', '10', '10']);
});

test('opening a case or canvas and a time window never ask (P0-3)', async () => {
  // Requirement change 12-02: only 流向追踪 asks; the canvas marks the edge instead.
  const h = harness([group('g1', '10', '13'), group('g2', '11', '14')]);
  h.request('open'); h.request('window', ['10', '11', '14']); h.request('track'); await wait();
  assert.deepEqual(h.opened, []);
});

test('only tracking sources/destinations and the dots of an edge or a subtotal line request a judgment (P0-3)', () => {
  const calls = [];
  for (const name of readdirSync(new URL('../static/', import.meta.url))) {
    if (!name.endsWith('.js')) continue;
    const text = readFileSync(new URL('../static/' + name, import.meta.url), 'utf8');
    for (const match of text.matchAll(/\brequestMirrorJudgment\s*(?:\?\.)?\s*\(([^)]*)\)/g)) {
      if (!/function\s+$/.test(text.slice(Math.max(0, match.index - 9), match.index))) calls.push([name, match[1]]);
    }
  }
  assert.deepEqual(calls, [['app.js', "'dot',hits"], ['app.js', "'dot', hits"], ['canvas-editor.js', "'track', revealedIds"]]);
});

test('a failed open is not retried in the same round', async () => {
  const h = harness([group('g1', '10', '13')]);
  h.run('openContext = async () => { throw new Error("synthetic failure"); }');
  h.request('track', ['13']); await wait();
  h.request('track', ['999']); await wait();
  assert.deepEqual(h.opened, []);
  assert.equal(h.run('mirrorJudgment.dismissed.has("g1")'), true);
});

// The real decision submit with a synthetic receipt: a judgment refreshes the
// graph and re-reads the transaction table page, whether or not the modal that
// asked is still open.
function submitHarness({ current = true } = {}) {
  const calls = [];
  const from = app.indexOf('async function refreshMirrorRows(');
  const to = app.indexOf('function closeContext(', from);
  const state = { caseId: 1, search: { page: 3 }, graphLoading: false, graphView: {}, lastGraph: {}, ctx: null };
  const selection = { context: { caseId: 1 }, flowId: '10', data: { analysis_revision: 'r1',
    mirror_groups: [{ group_key: 'g1', member_ids: ['10', '13'] }] } };
  state.ctx = selection;
  const context = vm.createContext({ fmtTradeTime: row => row?.trade_time || '',
    state, console, mirrorJudgment: { decided: new Set() },
    $: () => ({ scrollTop: 0 }), $$: () => [], syncContextSelection() {}, jsonOpts: body => ({ body }), toast() {},
    api: async (url, options) => { calls.push(['api', url, options.body.verdict]); return { group_key: 'g1' }; },
    contextIsCurrent: () => current, isCurrentCase: () => true,
    loadGraph: async () => { calls.push(['graph']); },
    doSearch: async (page, options) => { calls.push(['table', page, options?.refresh === true]); },
    loadContext: async () => { calls.push(['modal']); },
  });
  vm.runInContext(app.slice(from, to), context);
  return { calls, submit: () => context.submitMirrorDecision(selection, 'g1', 'same') };
}

test('a judgment re-reads the table page so the later row turns light and links', async () => {
  const open = submitHarness();
  await open.submit();
  assert.deepEqual(open.calls.map(call => call[0]), ['api', 'graph', 'table', 'modal']);
  assert.deepEqual(open.calls[2], ['table', 3, true]);
  const closed = submitHarness({ current: false });
  await closed.submit();
  assert.deepEqual(closed.calls.map(call => call[0]), ['api', 'graph', 'table']);
});

test('re-tracking a member of a group waiting in the open round keeps it asked after closing', async () => {
  const h = harness([group('g1', '10', '13'), group('g2', '11', '14')]);
  h.request('track', ['13', '14']); await wait();
  assert.deepEqual(h.opened, ['10']);
  h.request('track', ['14']); await wait();
  h.close(); await wait();
  assert.deepEqual(h.opened, ['10', '11']);
});

test('the canvas dot marks edges showing both sides of an undecided group (P0-3, open PR review 6)', () => {
  const h = harness([]);
  const pair = group('g1', '10', '13');
  const three = { group_key: 'g3', payer_ids: ['20', '21'], payee_ids: ['23'], member_ids: ['20', '21', '23'],
    facts: { pairs: [{ kept: '20', folded: '23' }] } };
  const edges = [
    { source: 'A', target: 'B', ids: [10, 13, 99] },        // both rows of the pair (numeric IDs compare as strings)
    { source: 'A', target: 'C', ids: ['10'] },              // a window showing one side only
    { source: 'D', target: 'E', ids: ['21', '23'] },        // a payer and a payee of the group, not its suggested pair
    { source: 'H', target: 'I', ids: ['20', '21'] },        // two payers, no payee
    { source: 'F', target: 'G', ids: ['10', '13'], kind: 'source_ledger' },
  ];
  assert.deepEqual(h.dots(edges, [pair, three]), ['A=>B', 'D=>E']);
  assert.deepEqual(h.dots(edges, []), [], 'a decided group is no longer pending');
  assert.deepEqual(h.dots(edges, undefined), []);
});

// The /api/graph response of tests/test_mirror_pair_naming.py (three rows,
// every pair carrying different references of one scope: no suggested pair).
const REVIEW6 = { edges: [{ source: 'fte_payer', target: 'fte_payee', ids: [1, 2, 3], cnt: 3, total: '300.00' }],
  mirror_pending: [{ group_key: '8a6ae15122001229edb8866f56e342af', score_same: 15, oversize: false,
    facts: { payer_count: 2, payee_count: 1, amount: '100.00', currency: 'CNY', pairs: [], pair_count: 0, least_count: 3,
      separate_count: 3, reference_conflict: true },
    payer_ids: ['2', '3'], payee_ids: ['1'], member_ids: ['1', '2', '3'] }] };

test('open PR review 6: a pending group without a suggested pair still draws its dot and opens', async () => {
  const graph = process.env.FT_REVIEW6_GRAPH ? JSON.parse(process.env.FT_REVIEW6_GRAPH) : REVIEW6;
  const [edge] = graph.edges, [pending] = graph.mirror_pending;
  assert.equal(pending.facts.pairs.length, 0);
  const h = harness(graph.mirror_pending);
  assert.deepEqual(h.dots(graph.edges, graph.mirror_pending), [`${edge.source}=>${edge.target}`]);
  clickDot(h, edge); await wait();
  assert.deepEqual(h.opened, [pending.payer_ids.find(id => edge.ids.map(String).includes(id))],
    'the modal opens at a payer-side row shown on the edge');
});

test("clicking an edge dot asks about that edge's undecided group (P0-3)", async () => {
  const h = harness([group('g1', '10', '13'), group('g2', '11', '14')]);
  clickDot(h, { source: 'A', target: 'B', ids: ['11', '14', '99'] }); await wait();
  assert.deepEqual(h.opened, ['11']);
  // An edge without a dot has nothing to ask.
  const none = harness([group('g1', '10', '13')]);
  clickDot(none, { source: 'A', target: 'B', ids: ['10', '99'] }); await wait();
  assert.deepEqual(none.opened, []);
});

// The real edge:click branch for the dot, run against the dots the canvas drew.
function clickDot(h, edge) {
  const from = app.indexOf("if (MIRROR_DOT_SHAPES.includes(ev.target?.get?.('name'))) {");
  const to = app.indexOf('return;', from);
  assert.ok(from > 0 && to > from);
  const pending = h.state.lastGraph.mirror_pending;
  h.run(`state.graphView = { mirrorDotEdges: mirrorDotEdgeHits(${JSON.stringify([edge])}, ${JSON.stringify(pending)}) };
    const MIRROR_DOT_SHAPES = ['funds-mirror-dot'];
    (ev => { ${app.slice(from, to)} return; } })({ target: { get: () => 'funds-mirror-dot' },
      item: { getModel: () => (${JSON.stringify({ ...edge, data: edge })}) } });`);
}

test('clicking a dot opens the group the dot was drawn for, at a row of that edge', async () => {
  // One A=>B edge under a 10:01-10:21 window: the 10.00 pair has only its
  // incoming row (2) inside; the 100.00 pair (3, 4) is whole and draws the dot.
  for (const pending of [[group('g10', '1', '2'), group('g100', '3', '4')], [group('g100', '3', '4'), group('g10', '1', '2')]]) {
    const h = harness(pending), edge = { source: 'A', target: 'B', ids: [2, 3, 4] };
    assert.deepEqual(h.dots([edge], pending), ['A=>B']);
    clickDot(h, edge); await wait();
    assert.deepEqual(h.opened, ['3'], 'the 100.00 pair, anchored inside the window');
    h.decide('g100'); h.state.lastGraph.mirror_pending = pending.filter(item => item.group_key !== 'g100');
    h.close(); await wait();
    assert.deepEqual(h.opened, ['3'], 'the half-shown 10.00 pair is not asked about');
  }
});

test('a dot covering two whole pairs asks about both, each at its own visible row', async () => {
  const pending = [group('g10', '1', '2'), group('g100', '3', '4'), group('other', '7', '8')];
  const h = harness(pending), edge = { source: 'A', target: 'B', ids: [1, 2, 3, 4] };
  clickDot(h, edge); await wait();
  assert.deepEqual(h.opened, ['1']);
  h.decide('g10'); h.state.lastGraph.mirror_pending = pending.slice(1);
  h.close(); await wait();
  assert.deepEqual(h.opened, ['1', '3']);
});

test('the dot anchors at the pair on the edge, not at a pair of the group left outside', async () => {
  // A 2+2 group whose first matched pair (20, 22) is outside the window.
  const four = { group_key: 'g4', payer_ids: ['20', '21'], payee_ids: ['22', '23'], member_ids: ['20', '21', '22', '23'],
    facts: { pairs: [{ kept: '20', folded: '22' }, { kept: '21', folded: '23' }] } };
  const h = harness([four]);
  clickDot(h, { source: 'A', target: 'B', ids: [21, 23] }); await wait();
  assert.deepEqual(h.opened, ['21']);
});

test('a queued dot group is re-anchored when the window changed before its turn', async () => {
  // A 2+2 group and a plain pair share the edge; the dot queues both.
  const four = { group_key: 'g4', payer_ids: ['20', '21'], payee_ids: ['22', '23'], member_ids: ['20', '21', '22', '23'],
    facts: { pairs: [{ kept: '20', folded: '22' }, { kept: '21', folded: '23' }] } };
  const pending = [group('g1', '10', '13'), four];
  const h = harness(pending);
  clickDot(h, { source: 'A', target: 'B', ids: [10, 13, 20, 21, 22, 23] }); await wait();
  assert.deepEqual(h.opened, ['10']);
  // While the first modal is open the window narrows: pair 20/22 leaves the edge, 21/23 stays.
  h.run(`state.graphView.mirrorDotEdges = mirrorDotEdgeHits(${JSON.stringify([{ source: 'A', target: 'B', ids: [10, 13, 21, 23] }])}, ${JSON.stringify(pending)})`);
  h.decide('g1'); h.state.lastGraph.mirror_pending = [four];
  h.close(); await wait();
  assert.deepEqual(h.opened, ['10', '21'], 'opened at the pair the current window still shows');
});

test('a queued dot group whose dot left the display opens at a member row still shown', async () => {
  const pending = [group('g1', '10', '13'), group('g2', '11', '14')];
  const h = harness(pending);
  clickDot(h, { source: 'A', target: 'B', ids: [10, 11, 13, 14] }); await wait();
  assert.deepEqual(h.opened, ['10']);
  // The window now shows only the incoming row of g2: no dot for it any more.
  h.state.graphView.mirrorDotEdges = new Map();
  h.state.graph = { getEdges: () => [{ getModel: () => ({ source: 'A', target: 'B', data: { ids: [10, 13, 14] } }) }] };
  h.decide('g1'); h.state.lastGraph.mirror_pending = [pending[1]];
  h.close(); await wait();
  assert.deepEqual(h.opened, ['10', '14']);
});

// The real 同笔 column markup and the real api() error reading.
function markup(groups) {
  const from = app.indexOf('function mirrorGroupBasis('), to = app.indexOf('// A judgment changes which transaction-table rows', from);
  const context = vm.createContext({ fmtTradeTime: row => row?.trade_time || '', esc: value => String(value).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c])),
    moneyHtml: (amount, currency) => `${currency} ${amount}`, fmtCount: String });
  vm.runInContext(moneySource, context);
  vm.runInContext(app.slice(from, to), context);
  const visible = new Set(groups.flatMap(item => item.member_ids.map(String)));
  const html = context.mirrorGroupMarkup({ data: { mirror_groups: groups } }, visible);
  return [...html.matchAll(/<button[^>]*data-mirror-verdict="(\w+)"[^>]*?( disabled)?>[\s\S]*?<b>([^<]*)<\/b>[\s\S]*?<b>([^<]*)<\/b>[\s\S]*?<span class="sg-basis">([\s\S]*?)<\/span><\/button>/g)]
    .map(([, verdict, disabled, label, score, basis]) => ({ verdict, disabled: !!disabled, label, score, basis }));
}

test('a batch whose every pair contradicts by reference does not offer "same batch"', () => {
  const blocked = { group_key: 'g', payer_ids: ['1', '2'], payee_ids: ['3'], member_ids: ['1', '2', '3'], score_same: 15, verdict: null,
    facts: { payer_count: 2, payee_count: 1, amount: '100.00', currency: 'CNY', pairs: [], pair_count: 0, reference_conflict: true } };
  const [same, separate] = markup([blocked]);
  assert.deepEqual([same.verdict, same.label, same.disabled, same.score], ['same', '同一批', true, '15/100']);
  assert.equal(same.basis, '两侧参考号同域不同号，无法配成同一批；可答各自独立或逐对认定');
  assert.deepEqual([separate.verdict, separate.label, separate.disabled, separate.score], ['separate', '各自独立', false, '85/100']);
  assert.match(separate.basis, /付款方 2 条 · 收款方 1 条/);
  // Two payers against one payee leave a payer unpaired: which one is the
  // counterpart is the user's to name pair by pair (open PR review 7).
  const open = { ...blocked, facts: { ...blocked.facts, pairs: [{ kept: '2', folded: '3', gap_seconds: 600, dates: ['2026-01-01'] }], pair_count: 1 } };
  const [unequal] = markup([open]);
  assert.equal(unequal.disabled, true); assert.equal(unequal.basis, '两侧条数不同或有记录配不上，请在下方逐对指定哪一对是同一笔');
  // A batch whose pairs pair every member stays offered and says what it states.
  const even = { ...open, payer_ids: ['1', '2'], payee_ids: ['3', '4'], member_ids: ['1', '2', '3', '4'],
    facts: { ...open.facts, payee_count: 2, pair_count: 2, pairs: [{ kept: '1', folded: '3', gap_seconds: 600, dates: ['2026-01-01'] },
      { kept: '2', folded: '4', gap_seconds: 600, dates: ['2026-01-01'] }] } };
  const [offered] = markup([even]);
  assert.equal(offered.disabled, false); assert.match(offered.basis, /含同域不同号的参考号 · 按下列建议配对 2 对$/);
  // One payer against one payee keeps its pair and is always the user's to answer.
  const single = { group_key: 's', payer_ids: ['1'], payee_ids: ['3'], member_ids: ['1', '3'], score_same: 15, verdict: null,
    facts: { payer_count: 1, payee_count: 1, amount: '100.00', currency: 'CNY', pair_count: 1, reference_conflict: true,
      pairs: [{ kept: '1', folded: '3', gap_seconds: 1, dates: ['2026-01-01'] }] } };
  assert.deepEqual(markup([single]).map(item => [item.label, item.disabled]), [['同一笔', false], ['两笔', false]]);
});

test('different summary order numbers lower the score and name the reason, but never disable "same"', () => {
  // v1 rewrites a 409 into a generic message, so the modal itself must show
  // the reason: the basis names the differing summary order numbers.
  const single = { group_key: 's', payer_ids: ['1'], payee_ids: ['3'], member_ids: ['1', '3'], score_same: 15, verdict: null,
    facts: { payer_count: 1, payee_count: 1, amount: '100.00', currency: 'CNY', pair_count: 1, order_conflict: true,
      pairs: [{ kept: '1', folded: '3', gap_seconds: 30, dates: ['2026-01-02'] }] } };
  const [same, separate] = markup([single]);
  assert.deepEqual([same.label, same.disabled, same.score, separate.score], ['同一笔', false, '15/100', '85/100']);
  assert.equal(same.basis, '两侧相差 30 秒 · CNY 100.00 · 两侧摘要单号不同');
  // Two against two, every pair naming different orders: the batch keeps its
  // complete matching and "same batch" stays the user's to answer.
  const batch = { group_key: 'b', payer_ids: ['1', '2'], payee_ids: ['3', '4'], member_ids: ['1', '2', '3', '4'], score_same: 15, verdict: null,
    facts: { payer_count: 2, payee_count: 2, amount: '100.00', currency: 'CNY', pair_count: 2, order_conflict: true,
      pairs: [{ kept: '1', folded: '3', gap_seconds: 30, dates: ['2026-01-02'] }, { kept: '2', folded: '4', gap_seconds: 20, dates: ['2026-01-02'] }] } };
  const [together, apart] = markup([batch]);
  assert.deepEqual([together.label, together.disabled, apart.label, apart.disabled], ['同一批', false, '各自独立', false]);
  assert.equal(together.basis, '付款方 2 条 · 收款方 2 条 · 每条 CNY 100.00 · 含摘要单号不同的记录 · 按下列建议配对 2 对');
  // Only the user's own earlier answers can leave such a group without a pair; the reason says so.
  const answered = { ...batch, facts: { ...batch.facts, pairs: [], pair_count: 0 } };
  assert.equal(markup([answered])[0].basis, '各对此前均已认定不是同一笔，无可合并的配对');
});

test('the modal keeps an unavailable "same" disabled when it re-syncs its controls', () => {
  // syncContextSelection re-enables the options once the modal is ready; the same rule must hold there.
  const marker = "filter(button => button.dataset.mirrorVerdict).forEach(button => {";
  const sync = app.slice(app.indexOf(marker), app.indexOf(marker) + 700);
  assert.ok(sync.includes("button.dataset.mirrorVerdict === 'same' && mirrorSameUnavailable(group)"));
});

test('a refused request shows its message, never the raw error body', async () => {
  const from = app.indexOf('async function api('), to = app.indexOf('const jsonOpts', from);
  assert.ok(from > 0 && to > from);
  const failing = body => { const context = vm.createContext({ fmtTradeTime: row => row?.trade_time || '', caseContext: () => ({}), fetch: async () => ({ ok: false, status: 409, text: async () => body }) });
    vm.runInContext(app.slice(from, to), context); return context.api('/synthetic').then(() => 'resolved', error => error.message); };
  assert.equal(await failing('{"error":{"code":"http_409","message":"请求失败，请检查输入后重试"}}'), '请求失败，请检查输入后重试');
  assert.equal(await failing('{"detail":"同笔分组已变化，请重新打开追踪核对"}'), '同笔分组已变化，请重新打开追踪核对');
  // A coded v1 refusal keeps its reason for the modal's notice.
  assert.equal(await failing('{"error":{"code":"mirror_group_changed","message":"同笔分组已变化，请重新打开追踪核对"}}'),
    '同笔分组已变化，请重新打开追踪核对');
  assert.equal(await failing('{"unexpected":true}'), '请求失败，请稍后重试');
  assert.equal(await failing('纯文本提示'), '纯文本提示');
});

// Open PR review 7: the 同笔 column lists each candidate pair with its two
// original records, and a pair can be answered on its own.
function markupHtml(groups) {
  const from = app.indexOf('function mirrorGroupBasis('), to = app.indexOf('// A judgment changes which transaction-table rows', from);
  const context = vm.createContext({ fmtTradeTime: row => row?.trade_time || '', esc: value => String(value).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c])),
    moneyHtml: (amount, currency) => `${currency} ${amount}`, fmtCount: String });
  vm.runInContext(moneySource, context);
  vm.runInContext(app.slice(from, to), context);
  const visible = new Set(groups.flatMap(item => item.member_ids.map(String)));
  return context.mirrorGroupMarkup({ data: { mirror_groups: groups } }, visible);
}
const record = (id, time, summary) => ({ id, trade_time: `2026-01-02 ${time}`, amount: '100.00', currency: 'CNY', summary });
const voucherGroup = { group_key: 'v', payer_ids: ['1', '2'], payee_ids: ['3'], member_ids: ['1', '2', '3'], score_same: 30, verdict: null,
  oversize: false, facts: { payer_count: 2, payee_count: 1, amount: '100.00', currency: 'CNY', pair_count: 1,
    pairs: [{ kept: '1', folded: '3', gap_seconds: 3600, dates: ['2026-01-02'] }] },
  pair_page: { group_key: 'v', anchor: null, total: 2, offset: 0, limit: 20, analysis_revision: 'r1', items: [
    { payer: record('1', '09:00:00', '采购物料'), payee: record('3', '10:00:00', '设备检修'), suggested: true, gap_seconds: 3600,
      reference_conflict: false, order_conflict: false, judged: null },
    { payer: record('2', '09:30:00', '设备检修'), payee: record('3', '10:00:00', '设备检修'), suggested: false, gap_seconds: 1800,
      reference_conflict: false, order_conflict: false, judged: 'separate' }] } };

test('open PR review 7: each candidate pair shows its two records and its own answer', () => {
  const html = markupHtml([voucherGroup]);
  const pairs = [...html.matchAll(/<li class="sg-pair( suggested)?">([\s\S]*?)<\/li>/g)];
  assert.equal(pairs.length, 2);
  const text = item => item[2].replace(/<[^>]+>/g, '').replace(/\s+/g, ' ').trim();
  assert.equal(text(pairs[0]), '付 2026-01-02 09:00:00 · CNY 100.00 · 采购物料收 2026-01-02 10:00:00 · CNY 100.00 · 设备检修 建议配对 · 相差 1 小时 同一笔两笔');
  assert.equal(pairs[0][1], ' suggested');
  assert.match(text(pairs[1]), /付 2026-01-02 09:30:00 · CNY 100\.00 · 设备检修收 2026-01-02 10:00:00 .* 相差 30 分钟 · 已认定两笔/);
  const buttons = [...pairs[1][2].matchAll(/<button[^>]*data-mirror-pair="(\w+)"[^>]*data-payer="(\d+)" data-payee="(\d+)"([^>]*)>/g)]
    .map(([, verdict, payer, payee, rest]) => [verdict, payer, payee, / disabled/.test(rest)]);
  assert.deepEqual(buttons, [['same', '2', '3', false], ['open', '2', '3', false]], 'a pair told apart can still be named the same, or be left open again');
  // Two payers for one payee: "same batch" would pick the counterpart, so it is not offered.
  const [same] = markup([voucherGroup]);
  assert.equal(same.disabled, true);
  assert.doesNotMatch(html, /data-mirror-page/, 'one page needs no pager');
});

test('open PR review 7: a group over the limit is answered pair by pair, a page at a time', () => {
  const members = Array.from({ length: 65 }, (_, n) => String(n + 1));
  const big = { group_key: 'big', payer_ids: members.slice(0, 33), payee_ids: members.slice(33), member_ids: members, score_same: 60,
    verdict: null, oversize: true, facts: { payer_count: 33, payee_count: 32, amount: '100.00', currency: 'CNY', pair_count: 32, pairs: [] },
    pair_page: { group_key: 'big', anchor: '1', total: 1056, offset: 20, limit: 20, analysis_revision: 'r1',
      items: Array.from({ length: 20 }, (_, n) => ({ payer: record('1', '10:00:00', '转账'), payee: record(String(34 + n), '10:10:00', '转账'),
        suggested: false, gap_seconds: 600, reference_conflict: false, order_conflict: false, judged: null })) } };
  const [same, separate] = markup([big]);
  assert.deepEqual([same.label, same.disabled, same.basis], ['同一批', true, '记录过多（65 条），请在下方逐对认定']);
  assert.deepEqual([separate.label, separate.disabled, separate.basis], ['各自独立', true, '记录过多，请在下方逐对认定']);
  const html = markupHtml([big]);
  assert.equal([...html.matchAll(/data-mirror-pair="same"/g)].length, 20);
  assert.match(html, /逐对认定 · 候选 1056 对/);
  assert.doesNotMatch(html, /筛选后只显示部分相关流水/);
  const pager = [...html.matchAll(/data-mirror-page="(\d+)"[^>]*?( data-locked="true" disabled)?>([^<]+)</g)].map(([, offset, locked, label]) => [label, offset, !!locked]);
  assert.deepEqual(pager, [['上一页', '0', false], ['下一页', '40', false]]);
  assert.match(html, /第 21–40 对/);
});

test('open PR review 7: naming a pair posts that pair only, within the request limit', async () => {
  const sent = [];
  const from = app.indexOf('async function refreshMirrorRows('), to = app.indexOf('function closeContext(', from);
  const state = { caseId: 1, search: { page: 1 }, graphLoading: false, graphView: {}, lastGraph: {}, ctx: null };
  const selection = { context: { caseId: 1 }, flowId: '2', data: { analysis_revision: 'r1', mirror_groups: [voucherGroup] } };
  state.ctx = selection;
  const context = vm.createContext({ fmtTradeTime: row => row?.trade_time || '', state, console, mirrorJudgment: { decided: new Set() },
    $: () => ({ scrollTop: 0 }), $$: () => [], syncContextSelection() {}, jsonOpts: body => ({ body }), toast() {},
    api: async (url, options) => { sent.push(JSON.parse(JSON.stringify([url, options.body]))); return { group_key: 'v' }; },
    contextIsCurrent: () => true, isCurrentCase: () => true, loadGraph: async () => {}, doSearch: async () => {}, loadContext: async () => {} });
  vm.runInContext(app.slice(from, to), context);
  await context.submitMirrorDecision(selection, 'v', 'same', ['2', '3']);
  assert.deepEqual(sent, [['/api/v1/cases/1/mirror-decisions',
    { group_key: 'v', member_ids: ['2', '3'], verdict: 'same', scope: 'pair', analysis_revision: 'r1' }]]);
  await context.submitMirrorDecision(selection, 'v', 'separate');
  assert.deepEqual(sent[1][1], { group_key: 'v', member_ids: ['1', '2', '3'], verdict: 'separate', analysis_revision: 'r1' });
});

// Second recheck, item 4: a dot needs a pair on the edge that is still open
// (adjacent, without the user's answer), not merely a member of each side.
test('the dot needs an open pair on the edge, not just a member of each side', () => {
  const h = harness([]);
  const told = { group_key: 'g', payer_ids: ['1', '2'], payee_ids: ['3'], member_ids: ['1', '2', '3'],
    facts: { pairs: [] }, open_pairs: [['2', '3']] };
  assert.deepEqual(h.dots([{ source: 'A', target: 'B', ids: [1, 3] }], [told]), [], 'P1-Q was told apart');
  const hits = h.run(`[...mirrorDotEdgeHits(${JSON.stringify([{ source: 'A', target: 'B', ids: [1, 2, 3] }])}, ${JSON.stringify([told])}).values()]`);
  assert.deepEqual(JSON.parse(JSON.stringify(hits)), [[{ group_key: 'g', anchor: '2' }]], 'opened at the open pair');
});

// F34: a payment written to a card on one ledger and booked on its owner's
// account on the other, linked by name only, sits on two edges: both carry the
// dot, each opening at its own record. A pair whose other record is off the
// canvas marks nothing.
test('an open pair across two edges marks both', () => {
  const h = harness([]);
  const linked = { group_key: 'n', payer_ids: ['1'], payee_ids: ['2'], member_ids: ['1', '2'],
    facts: { pairs: [] }, open_pairs: [['1', '2']] };
  const edges = [{ source: 'A', target: 'CARD', ids: [1] }, { source: 'A', target: 'ACCOUNT', ids: [2] }];
  assert.deepEqual(h.dots(edges, [linked]), ['A=>CARD', 'A=>ACCOUNT']);
  const hits = h.run(`[...mirrorDotEdgeHits(${JSON.stringify(edges)}, ${JSON.stringify([linked])}).values()]`);
  assert.deepEqual(JSON.parse(JSON.stringify(hits)), [[{ group_key: 'n', anchor: '1' }], [{ group_key: 'n', anchor: '2' }]]);
  assert.deepEqual(h.dots(edges.slice(0, 1), [linked]), [], 'the other record is not on the canvas');
});

// Second recheck, item 6: a listed pair names each original row by its local
// serial, balance and source line, so a voucher can be matched to it.
test('each listed pair shows the serial, balance and source line of its two rows', () => {
  const row = (id, serial, balance, file, line) => ({ ...record(id, '10:00:00', '转账'), trade_no: serial, balance,
    source_file: file, source_sheet: null, source_row: line });
  const group = { ...voucherGroup, pair_page: { ...voucherGroup.pair_page, total: 1, items: [
    { payer: row('1', 'SYN-A-LOCAL-0001', '9900.00', 'payer.csv', 2), payee: { ...record('3', '10:10:00', '转账'),
      trade_no: null, balance: null, source_file: null, source_sheet: null, source_row: null },
      suggested: false, gap_seconds: 600, reference_conflict: false, order_conflict: false, judged: null }] } };
  const html = markupHtml([group]);
  const [item] = [...html.matchAll(/<li class="sg-pair">([\s\S]*?)<\/li>/g)];
  const text = item[1].replace(/<[^>]+>/g, '').replace(/\s+/g, ' ').trim();
  assert.equal(text, '付 2026-01-02 10:00:00 · CNY 100.00 · 转账 · 流水号 SYN-A-LOCAL-0001 · 余额 CNY 9900.00 · payer.csv · 原行 2'
    + '收 2026-01-02 10:10:00 · CNY 100.00 · 转账 相差 10 分钟 同一笔两笔');
});

// Second recheck, item 2: the pair a rule folded shows as answered "same" by
// the rule, and the user may answer "two transfers".
test('a folded pair shows the same verdict and editable controls regardless of its source', () => {
  const rule = { group_key: 'r', payer_ids: ['1'], payee_ids: ['2'], member_ids: ['1', '2'], score_same: 85, verdict: 'same',
    oversize: false, facts: { payer_count: 1, payee_count: 1, amount: '100.00', currency: 'CNY', pair_count: 1, rule: '120s',
      pairs: [{ kept: '1', folded: '2', gap_seconds: 30, dates: ['2026-01-02'] }] } };
  const [same, separate] = markup([rule]);
  assert.deepEqual([same.label, same.disabled, separate.label, separate.disabled], ['同一笔', false, '两笔', false]);
  assert.equal(same.basis, '已认定同一笔 · 两侧相差 30 秒 · CNY 100.00');
  assert.equal(separate.basis, '两侧相差 30 秒 · CNY 100.00');
  const adopted = { ...rule, facts: { ...rule.facts, rule: undefined, decided: true } };
  // A given answer can be taken back; a rule's fold cannot.
  assert.equal(markupHtml([adopted]), markupHtml([rule]).replace('已认定同一笔 · ', '已认定，再点撤回 · '));
  for (const verdict of [null, 'separate']) {
    assert.doesNotMatch(markupHtml([{ ...rule, verdict }]), /已认定同一笔/);
  }
  assert.match(markupHtml([rule]), /data-mirror-verdict="same"[^>]*aria-pressed="true"/);
});

// Review of 143a228, item 5: the rule's new pair and the user's earlier
// "two transfers" answer hold the same anchor; their clocks tell them apart.
test('pairs listed for one anchor name the clocks of their two records', () => {
  const pair = (key, payee, clock, gap, verdict, extra) => ({ group_key: key, payer_ids: ['1'], payee_ids: [payee], member_ids: ['1', payee],
    score_same: 85, verdict, oversize: false, facts: { payer_count: 1, payee_count: 1, amount: '100.00', currency: 'CNY', pair_count: 1,
      pairs: [{ kept: '1', folded: payee, gap_seconds: gap, dates: ['2026-01-02'] }], times: ['2026-01-02 10:00:00', clock], ...extra } });
  const [ruleSame, , toldSame, toldApart] = markup([pair('r', '3', '2026-01-02 10:01:00', 60, 'same', { rule: '120s' }),
    pair('d', '2', '2026-01-02 10:00:30', 30, 'separate', { decided: true })]);
  assert.equal(ruleSame.basis, '已认定同一笔 · 付 10:00:00 · 收 10:01:00 · 两侧相差 1 分钟 · CNY 100.00');
  assert.equal(toldApart.basis, '已认定，再点撤回 · 付 10:00:00 · 收 10:00:30 · 两侧相差 30 秒 · CNY 100.00');
  assert.equal(toldSame.basis, '付 10:00:00 · 收 10:00:30 · 两侧相差 30 秒 · CNY 100.00');
  // A clock not known is its day alone, never 00:00:00.
  assert.equal(markup([pair('u', '2', '2026-01-02 00:00:00', null, 'same', {})])[0].basis, '已认定，再点撤回 · 付 2026-01-02 10:00:00 · 收 2026-01-02 · CNY 100.00');
  // The midnight one record writes out stands beside the day of the other.
  assert.equal(markup([pair('w', '2', '2026-01-02 00:00:00', null, 'same', { times: ['2026-01-02 00:00:00', '2026-01-02 00:00:00'], written_midnights: [['2026-01-02'], []] })])[0].basis,
    '已认定，再点撤回 · 付 2026-01-02 00:00:00 · 收 2026-01-02 · CNY 100.00');
  for (const [seconds, gap] of [[0, '不足 1 秒'], [8, '8 秒'], [119, '1 分钟 59 秒'],
      [120, '2 分钟'], [121, '2 分钟 1 秒'], [3661, '1 小时 1 分钟 1 秒']]) {
    const entry = pair('gap', '2', '', seconds, null, {});
    delete entry.facts.times;
    assert.equal(markup([entry])[0].basis, `两侧相差 ${gap} · CNY 100.00`);
  }
  assert.equal(toldApart.disabled, false);
  const [other] = markup([pair('n', '4', '2026-01-03 09:00:00', null, 'separate', { decided: true })]);
  assert.equal(other.basis, '付 2026-01-02 10:00:00 · 收 2026-01-03 09:00:00 · CNY 100.00');
});

// Ruling on 479c9dd, Q4: an answer the payment cannot hold now says so in the 同笔 column.
test('a dormant same-pair answer reads as such in the column', () => {
  const dormant = { group_key: 'd', payer_ids: ['1'], payee_ids: ['2'], member_ids: ['1', '2'], score_same: 90, verdict: 'same',
    oversize: false, facts: { payer_count: 1, payee_count: 1, amount: '100.00', currency: 'CNY', pair_count: 1, decided: true,
      pairs: [{ kept: '1', folded: '2', gap_seconds: 20, dates: ['2026-01-02'] }], times: ['2026-01-02 10:00:00', '2026-01-02 10:00:20'],
      dormant: '这项认定暂不生效：示例原因' } };
  assert.doesNotMatch(markupHtml([dormant]), /已认定/);
  for (const verdict of ['same', 'separate']) {
    const html = markupHtml([{ ...dormant, verdict }]);
    assert.equal(html.match(/aria-pressed="false"/g)?.length, 2);
    const [note, id] = html.match(/<p class="sg-judgment" id="([^"]+)">原答：(.+?)。这项认定暂不生效：示例原因<\/p>/);
    assert.ok(note.includes(verdict === 'same' ? '原答：同一笔' : '原答：两笔'));
    assert.equal(html.split('aria-describedby="' + id + '"').length, 3);
    assert.ok(markup([{ ...dormant, verdict }]).every(item => !item.disabled));
  }
  assert.doesNotMatch(markupHtml([{ ...dormant, facts: { ...dormant.facts, dormant: undefined } }]), /暂不生效/);
});

test('a reopened separate group still exposes pair corrections without suggesting an already rejected pair', () => {
  const group = { ...voucherGroup, verdict: 'separate', pair_page: { ...voucherGroup.pair_page,
    items: voucherGroup.pair_page.items.map(item => ({ ...item, judged: 'separate' })) } };
  const html = markupHtml([group]);
  assert.equal([...html.matchAll(/data-mirror-pair="same"/g)].length, 2);
  assert.equal([...html.matchAll(/data-mirror-pair="open"[^>]*>撤回认定</g)].length, 2);
  assert.doesNotMatch(html, /data-mirror-pair="separate"/);
  assert.doesNotMatch(html, /建议配对|sg-pair suggested/);
  assert.doesNotMatch(markupHtml([{ ...group, verdict: 'same' }]), /data-mirror-pair/);
});

for (const side of ['mirror', 'same-side']) for (const succeeds of [false, true]) for (const rebound of [true, false]) {
  test(`${side} ${rebound ? "A-B-A" : "new modal"}: a late ${succeeds ? 'success' : 'failure'} cannot settle the new judgment`, async () => {
    const calls = [], pending = [], refreshed = [];
    const state = { caseId: 1, canvasId: 0, canvasGeneration: 1, search: {}, lastGraph: { nodes: [], edges: [], tracked_ids: [] } };
    const mirrorJudgment = { decided: new Set() };
    const context = vm.createContext({ fmtTradeTime: row => row?.trade_time || '',
      state, mirrorJudgment, jsonOpts: body => ({ body }), $: () => ({ scrollTop: 0 }), $$: () => [],
      isCurrentCase: binding => binding.canvasGeneration === state.canvasGeneration,
      contextIsCurrent: (item, binding) => state.ctx === item && binding.canvasGeneration === state.canvasGeneration,
      toast: text => refreshed.push(text), syncContextSelection() {},
      loadGraph: async () => refreshed.push('graph'), doSearch: async () => refreshed.push('rows'),
      loadContext: async () => refreshed.push('modal'),
      api: url => { calls.push(url); const request = Promise.withResolvers(); pending.push(request); return request.promise; },
    });
    vm.runInContext(app.slice(app.indexOf('async function submitSameSideDecision('), app.indexOf('function closeContext(')), context);
    const open = () => {
      const groups = [group('g1', '10', '13')];
      state.ctx = { context: { caseId: 1, canvasGeneration: state.canvasGeneration },
        flowId: '10', data: { analysis_revision: 'r1', mirror_groups: groups, same_side_groups: groups } };
    };
    const submit = () => side === 'mirror' ? context.submitMirrorDecision(state.ctx, 'g1', 'same')
      : context.submitSameSideDecision(state.ctx, 'g1', 'same', ['10', '13']);
    open();
    const first = submit();
    state.ctx = null;
    if (rebound) {
      state.canvasId = 2; state.canvasGeneration++;
      state.canvasId = 0; state.canvasGeneration++;
    }
    mirrorJudgment.decided = new Set();
    open();
    if (!rebound) {
      const next = state.ctx;
      next.flowId = '99';
      next.keepPicks = ['99'];
      if (succeeds) pending[0].resolve({ group_key: 'g1' });
      else pending[0].reject(new Error('synthetic'));
      await first;
      assert.equal(calls.length, 1);
      assert.deepEqual(refreshed, succeeds ? ['graph', 'rows'] : ['上一次认定是否完成未知，请重新打开追踪核对']);
      assert.equal(state.ctx, next);
      assert.deepEqual(next.keepPicks, ['99']);
      assert.equal(next.mirrorSubmitting, undefined);
      assert.equal(mirrorJudgment.decided.size, 0);
      return;
    }
    const second = submit();
    if (succeeds) pending[0].resolve({ group_key: 'g1' });
    else pending[0].reject(new Error('synthetic'));
    await first;
    void submit();
    assert.equal(calls.length, 2, 'the second submit must stay locked');
    assert.equal(mirrorJudgment.decided.size, 0);
    assert.deepEqual(refreshed, []);
    pending[1].resolve({ group_key: 'g1' });
    await second;
    assert.ok(!state.ctx.mirrorSubmitting);
    assert.deepEqual(refreshed, ['graph', 'rows', 'modal']);
  });
}

// workflow-ui.js replaces state.ctx with a copy each time the modal reloads, so the
// submit lock is carried onto the new object. The real wrapper is run here.
const workflow = readFileSync(new URL('../static/workflow-ui.js', import.meta.url), 'utf8');
const wrapperStart = workflow.indexOf('const originalContext = loadContext;');
const reloadWrapper = workflow.slice(wrapperStart, workflow.indexOf("const status = $('#ctxTrackStatus');", wrapperStart));
for (const side of ['mirror', 'same-side']) {
  test(`${side}: the reloaded modal accepts the next answer after one is committed`, async () => {
    const calls = [], locked = [], table = { scrollTop: 40 };
    const groups = [group('g1', '10', '13')];
    const lastGraph = { analysis_revision: 'r1', nodes: [], edges: [], tracked_ids: [] };
    const state = { caseId: 1, canvasGeneration: 1, search: {}, lastGraph,
      ctx: { phase: 'ready', context: { caseId: 1, canvasGeneration: 1 }, data: { analysis_revision: 'r1', mirror_groups: groups, same_side_groups: groups } } };
    const context = vm.createContext({ fmtTradeTime: row => row?.trade_time || '',
      state, mirrorJudgment: { decided: new Set() }, jsonOpts: body => ({ body }), $: () => table, $$: () => [],
      caseContext: () => ({ caseId: 1, canvasGeneration: 1 }), isCurrentCase: () => true,
      contextIsCurrent: item => !!item && state.ctx === item && !item.closed, toast: message => assert.fail(message),
      syncContextSelection: () => locked.push(!!state.ctx.mirrorSubmitting),
      loadGraph: async () => {}, refreshStats: async () => {}, doSearch: async () => {},
      loadContext: async () => { table.scrollTop = 0; Object.assign(state.ctx, { phase: 'ready' }); },
      api: async (url, options) => { calls.push(options.body.verdict); return { group_key: 'g1' }; },
    });
    vm.runInContext(app.slice(app.indexOf('async function submitSameSideDecision('), app.indexOf('function closeContext(')), context);
    vm.runInContext(reloadWrapper, context);
    const submit = verdict => side === 'mirror' ? context.submitMirrorDecision(state.ctx, 'g1', verdict)
      : context.submitSameSideDecision(state.ctx, 'g1', verdict, ['10', '13']);
    const opened = state.ctx;
    await submit('same');
    assert.notEqual(state.ctx, opened, 'the reload replaces the modal state');
    assert.ok(!state.ctx.mirrorSubmitting);
    assert.equal(locked.at(-1), false, 'the controls are rendered unlocked');
    assert.equal(table.scrollTop, 40);
    await submit('separate');
    assert.deepEqual(calls, ['same', 'separate']);
  });
}

// A decision can move a payment to another relation. The open review takes its records from the canvas as redrawn.
const reviewCode = app.slice(app.indexOf('function drawnRelation('), app.indexOf('function bindEdgeWorkspaceUI('))
  + app.slice(app.indexOf('async function redrawnContextEdge('), app.indexOf('/* One answer about two flows of a same-side group'))
  + app.slice(app.indexOf('async function submitSameSideDecision('), app.indexOf('function mirrorGroupMarkup('))
  + app.slice(app.indexOf('async function refreshMirrorRows('), app.indexOf('function closeContext('));
for (const side of ['mirror', 'same-side']) for (const verdict of ['same', 'separate', 'gone', 'window failed']) {
  test(`${side} ${verdict}: a relation under review is read again as the redrawn canvas counts it`, async () => {
    const drawing = (edges, revision) => ({ revision, index: { edgeByKey: new Map(edges.map(edge => [`${edge.source}>${edge.target}`, edge])) } });
    const apart = [{ source: 'A', target: 'B', ids: ['10'] }, { source: 'B', target: 'A', ids: ['12'] }];
    const folded = [{ ...apart[0], elsewhere_ids: ['10'], counted_elsewhere: 1 }, apart[1]];
    const [before, after] = { same: [apart, folded], separate: [folded, apart], gone: [apart, [apart[1]]], 'window failed': [apart, folded] }[verdict];
    const groups = [group('g1', '10', '13')], opened = [], said = [], projection = Promise.withResolvers();
    const state = { caseId: 1, canvasGeneration: 1, search: {}, graphView: drawing(before, 1),
      lastGraph: { analysis_revision: 'r1', membership_digest: 'm1', tracked_ids: [] } };
    let ready = true, closed = 0;
    const context = vm.createContext({ fmtTradeTime: row => row?.trade_time || '',
      state, mirrorJudgment: { decided: new Set() }, jsonOpts: body => ({ body }), $: () => ({ scrollTop: 0 }), $$: () => [],
      edgeKey: edge => `${edge.source}>${edge.target}`, isCurrentCase: () => true,
      contextIsCurrent: item => state.ctx === item, toast: text => said.push(text), syncContextSelection() {},
      window: { FundsInvestigation: { waitForOpeningProjection: () => projection.promise, projectionReady: () => ready } },
      // The whole canvas arrives first; the open window's own drawing replaces it once that is read.
      loadGraph: async () => { ready = false; state.lastGraph = { analysis_revision: 'r2', membership_digest: 'm2', tracked_ids: [] };
        state.graphView = drawing([], 2);
        setTimeout(() => { if (verdict === 'window failed') return projection.reject(new Error('synthetic'));
          ready = true; state.graphView = drawing(after, 3); projection.resolve(); }); },
      refreshStats: async () => {}, doSearch: async () => {}, closeContext: () => { closed += 1; }, api: async () => ({ group_key: 'g1' }),
      loadContext: async () => opened.push({ ...state.ctx.edge }),
    });
    vm.runInContext(reviewCode, context);
    const edge = context.drawnRelation(state.graphView, 'A', 'B');
    assert.deepEqual([...edge.elsewhere_ids], verdict === 'separate' ? ['10'] : []);
    state.ctx = { edge, context: { caseId: 1, canvasGeneration: 1 }, data: { analysis_revision: 'r1', mirror_groups: groups, same_side_groups: groups } };
    await (side === 'mirror' ? context.submitMirrorDecision(state.ctx, 'g1', 'same')
      : context.submitSameSideDecision(state.ctx, 'g1', 'same', ['10', '13']));
    if (verdict === 'gone' || verdict === 'window failed') {
      assert.deepEqual([opened.length, closed, said.length], [0, 1, 1], 'a relation no longer drawn has nothing to review');
      return;
    }
    assert.deepEqual(said, []);
    assert.equal(opened.length, 1);
    assert.deepEqual([[...opened[0].forward_ids], [...opened[0].reverse_ids], [...opened[0].elsewhere_ids]],
      [['10'], ['12'], verdict === 'same' ? ['10'] : []]);
    assert.deepEqual([opened[0].revision, opened[0].analysis_revision, opened[0].membership_digest], [3, 'r2', 'm2']);
  });
}

test('a pair with a record that names nobody is marked on its account\'s subtotal line, and on the edge of the other', () => {
  const h = harness([]), open = more => ({ ...group('g1', '10', '13'), open_pairs: [['10', '13']], ...more });
  const node = (account, label, ...members) => ({ account, terminal_subtotals: [{ label: '取现' }, { label, pair_members: members }] });
  const marks = (nodes, edges, pending) => [...h.run('mirrorDotNodeHits')(nodes, edges, pending)].map(([account, lines]) =>
    [account, ...[...lines].map(([label, hits]) => [label, ...hits.map(hit => `${hit.group_key}@${hit.anchor}`)])]);
  const dots = (nodes, edges, pending) => [...h.run('mirrorDotEdgeHits')(edges, pending, nodes).keys()];
  const payer = node('A', '无对手方支出', '10'), payee = node('B', '无对手方收入', '13');
  const edge = [{ source: 'A', target: 'B', ids: ['10'] }];
  assert.deepEqual(dots([payee], edge, [open()]), ['A=>B']);
  assert.deepEqual(marks([payee], edge, [open()]), [['B', ['无对手方收入', 'g1@13']]]);
  assert.deepEqual(dots([payer, payee], [], [open()]), []);
  assert.deepEqual(marks([payer, payee], [], [open()]), [['A', ['无对手方支出', 'g1@10']], ['B', ['无对手方收入', 'g1@13']]]);
  // The other record is outside the window, its account is hidden, or the pair was told apart: no dot on either.
  assert.deepEqual(marks([payee], [], [open()]), []);
  assert.deepEqual(marks([payer, node('B', '无对手方收入')], [], [open()]), []);
  assert.deepEqual(dots([node('B', '无对手方收入')], edge, [open()]), []);
  assert.deepEqual(marks([payee], edge, [open({ open_pairs: [] })]), []);
  assert.deepEqual(marks([payee], edge, []), []);
  // A group too large to list its pairs.
  assert.deepEqual(marks([payee], edge, [open({ open_pairs: null })]), [['B', ['无对手方收入', 'g1@13']]]);
});

test('a dot on a subtotal line opens its group at that line\'s record, even after waiting', async () => {
  const pending = { ...group('g1', '10', '13'), open_pairs: [['10', '13']] };
  const h = harness([pending]);
  h.state.graphView = { mirrorDotEdges: new Map([['A=>B', [{ group_key: 'g1', anchor: '10' }]]]),
    mirrorDotNodes: h.run('mirrorDotNodeHits')([{ account: 'B', terminal_subtotals: [{ label: '无对手方收入', pair_members: ['13'] }] }],
      [{ source: 'A', target: 'B', ids: ['10'] }], [pending]) };
  h.request('dot', h.state.graphView.mirrorDotNodes.get('B').get('无对手方收入')); await wait();
  assert.deepEqual(h.opened, ['13']);
});

test('an answer taken whose redrawing fails once its card is closed is not called unfinished', async () => {
  const state = { caseId: 1 };
  const context = vm.createContext({ fmtTradeTime: row => row?.trade_time || '',
    state, mirrorJudgment: { decided: new Set(), round: 1 }, jsonOpts: body => ({ body }), $: () => ({ scrollTop: 0 }), $$: () => [],
    isCurrentCase: () => true, contextIsCurrent: item => !!item && state.ctx === item, toast: text => assert.fail(text), syncContextSelection() {},
    loadGraph: async () => { state.ctx = null; throw new Error('synthetic'); }, api: async () => ({ group_key: 'g1' }) });
  vm.runInContext(reviewCode, context);
  state.ctx = { context: { caseId: 1 }, data: { analysis_revision: 'r1', mirror_groups: [{ group_key: 'g1', member_ids: ['1', '2'] }] } };
  await context.submitMirrorDecision(state.ctx, 'g1', 'same');
});

for (const [where, open, sameCase, shown] of [['card open', true, true, true], ['card closed', false, true, true], ['another case', false, false, false]]) {
  test(`${where}: a refused answer says so and is not kept as given`, async () => {
    const said = [], decided = new Set(), state = { caseId: 1 };
    let here = true;
    const context = vm.createContext({ fmtTradeTime: row => row?.trade_time || '',
      state, mirrorJudgment: { decided, round: 1 }, jsonOpts: body => ({ body }), $: () => ({ scrollTop: 0 }), $$: () => [],
      isCurrentCase: () => here, contextIsCurrent: item => !!item && state.ctx === item && !item.closed,
      toast: (text, kind) => said.push([text, kind]), syncContextSelection() {},
      loadGraph: () => assert.fail('nothing changed'), api: async () => {
        if (!open) state.ctx = null;
        here = sameCase;
        throw Object.assign(new Error('分析已更新，请重新打开追踪核对后再认定'), { status: 409 });
      } });
    vm.runInContext(reviewCode, context);
    const selection = state.ctx = { context: { caseId: 1 }, data: { analysis_revision: 'r1', mirror_groups: [{ group_key: 'g1', member_ids: ['1', '2'] }] } };
    await context.submitMirrorDecision(selection, 'g1', 'same');
    assert.deepEqual(said, shown ? [[`${open ? '' : '上一次认定未完成：'}分析已更新，请重新打开追踪核对后再认定`, 'err']] : []);
    assert.equal(decided.size, 0);
    assert.equal(selection.mirrorSubmitting, false);
  });
}

// Everything open between two books is one entry with one answer, beside the single questions.
const coupled = (key, couple, more = {}) => ({ ...group(key, `${key}1`, `${key}2`), verdict: null, ...more, couple });
const COUPLE = { id: 'c', questions: 7, payments: 8, sums: [{ currency: 'CNY', amount: '900.00' }], uneven: 1, oversize: 0 };
const coupleButtons = groups => [...markupHtml(groups).matchAll(/<button[^>]*data-mirror-verdict="(\w+)"\s+data-mirror-couple="couple"[^>]*data-locked="(\w+)"[\s\S]*?<\/button>/g)]
  .map(([html, verdict, locked]) => ({ html, verdict, locked: locked === 'true' }));

test('the questions of two books are answered together once, and each stays by itself', () => {
  const [same, apart, ...more] = coupleButtons([coupled('g1', COUPLE), coupled('g2', COUPLE)]);
  assert.deepEqual([same.verdict, same.locked, apart.verdict, apart.locked, more.length], ['same', false, 'separate', false, 0]);
  for (const text of ['待定 7 处', '可能重复 8 笔', 'CNY 900.00', '1 处两侧条数不同，仍须逐笔认定']) assert.ok(same.html.includes(text), text);
  assert.ok(markupHtml([coupled('g1', COUPLE), coupled('g2', COUPLE)]).match(/data-group="g2"/), 'the single questions are still listed');
  assert.deepEqual(coupleButtons([coupled('g1', { ...COUPLE, uneven: 7, payments: 0, sums: [] })]).map(one => one.verdict), ['separate']);
  assert.deepEqual(coupleButtons([coupled('g1', { answered: 7 }, { verdict: 'separate' })]).map(one => one.verdict), ['open']);
  assert.equal(coupleButtons([coupled('g1', undefined)]).length, 0);
  const kept = coupleButtons([coupled('g1', { ...COUPLE, uneven: 2, unpaired: 3, disputed: 1 })])[0].html;
  assert.ok(kept.includes('2 处两侧条数不同、3 处时间或号码对不上、1 处号码归属有争议，仍须逐笔认定'));
  const vague = coupleButtons([coupled('g1', { ...COUPLE, uneven: 0, beside: 3, leaning: false })])[0].html;
  assert.ok(vague.includes('除金额和时间外没有别的依据') && vague.includes('另有 3 行同额流水') && !vague.includes('按建议配对'));
});

test('the answer about two books can be given though the other questions are not in view', () => {
  const marker = "  $$('#ctxSuggest .sg-item').filter(button => button.dataset.mirrorVerdict)", from = app.indexOf(marker);
  const buttons = [['same', true, false], ['same', true, true], ['same', false, false]].map(([mirrorVerdict, couple, locked]) =>
    ({ dataset: { mirrorVerdict, group: 'g1', locked: String(locked), ...(couple ? { mirrorCouple: 'couple' } : {}) } }));
  const context = vm.createContext({ $$: () => buttons, ready: true, visibleContextRows: () => [], mirrorSameUnavailable: () => false,
    selection: { data: { mirror_groups: [group('g1', '1', '2')] } } });
  vm.runInContext(app.slice(from, app.indexOf('\n  });\n', from) + 6), context);
  assert.deepEqual(buttons.map(button => button.disabled), [false, true, true]);
});

test('an answer about two books says so in the request, also to take it back', async () => {
  const sent = [], state = { caseId: 1 };
  const context = vm.createContext({ fmtTradeTime: row => row?.trade_time || '',
    state, mirrorJudgment: { decided: new Set(), round: 1 }, jsonOpts: body => ({ body }), $: () => ({ scrollTop: 0 }), $$: () => [],
    isCurrentCase: () => true, contextIsCurrent: item => state.ctx === item, toast() {}, syncContextSelection() {},
    loadGraph: async () => { state.ctx = null; }, api: async (_, options) => { sent.push(options.body); return { group_key: 'g1' }; } });
  vm.runInContext(reviewCode, context);
  for (const [stands, verdict] of [[null, 'same'], ['separate', 'open'], ['separate', 'separate']]) {
    state.ctx = { context: { caseId: 1 }, data: { analysis_revision: 'r1', mirror_groups: [{ group_key: 'g1', verdict: stands, member_ids: ['1', '2'] }] } };
    await context.submitMirrorDecision(state.ctx, 'g1', verdict, null, 'couple').catch(() => {});
  }
  assert.deepEqual(sent.map(body => [body.scope, body.verdict]), [['couple', 'same'], ['couple', 'open'], ['couple', 'separate']]);
});

// The pairs of the whole case that only an amount and a time bring together stand in one list.
const listed = { ...coupled('g1', undefined), look_alikes: { questions: 23, sums: [{ currency: 'CNY', amount: '900.00' }], shown: 'f'.repeat(32) } };

test('the list of the case shows number and sum, a page of pairs on demand, and no answer that they are transfers', () => {
  const context = vm.createContext({ state: {}, mirrorJudgment: {}, esc: String, fmtCount: String, moneyHtml: (amount, currency) => `${currency} ${amount}`,
    fmtTradeTime: row => row.trade_time });
  vm.runInContext(reviewCode, context);
  const plain = context.mirrorLookAlikesMarkup({}, [listed, { ...listed, group_key: 'g2' }]);
  for (const text of ['23 对', 'CNY 900.00', '列出', '都不是同一笔']) assert.ok(plain.includes(text), text);
  assert.ok(!plain.includes('data-mirror-verdict="same"') && !plain.includes('<li'));
  const side = (id, account) => ({ id, account, holder: null, trade_time: '2041-03-05 10:00:00', amount: '40.00', currency: 'CNY' });
  const open = context.mirrorLookAlikesMarkup({ lookAlikes: { offset: 20, limit: 20,
    items: [{ group_key: 'g3', payer: side('7', 'SYN-A'), payee: side('8', 'SYN-B') }] } }, [listed]);
  for (const text of ['data-look-alike="7"', 'SYN-A', 'SYN-B', '第 21–21 对', 'data-look-alike-page="0"']) assert.ok(open.includes(text), text);
  assert.equal(context.mirrorLookAlikesMarkup({}, [coupled('g1', COUPLE)]), '');
});

test('the answer about the list names the list as shown, and a refusal for another list reads it again', async () => {
  const sent = [], reads = [], state = { caseId: 1 };
  const context = vm.createContext({ fmtTradeTime: row => row?.trade_time || '',
    state, mirrorJudgment: { decided: new Set(), round: 1 }, jsonOpts: body => ({ body }), $: () => ({ scrollTop: 0 }), $$: () => [],
    isCurrentCase: () => true, contextIsCurrent: item => state.ctx === item, contextEdgeIsCurrent: () => true, toast: text => reads.push(text), syncContextSelection() {},
    // A new graph closes a dialog that is not being read again.
    loadGraph: async () => { reads.push('graph'); if (!state.ctx.reloadingDecision) state.ctx = null; }, loadContext: async () => { reads.push('dialog'); },
    api: async (_, options) => { sent.push(options.body); throw Object.assign(new Error('changed'), { status: 409, code: 'mirror_look_alikes_changed' }); } });
  vm.runInContext(reviewCode, context);
  state.ctx = { context: { caseId: 1 }, data: { analysis_revision: 'r1', mirror_groups: [listed] } };
  await context.submitMirrorDecision(state.ctx, 'g1', 'separate', null, 'look_alikes');
  assert.deepEqual([sent[0].scope, sent[0].verdict, sent[0].shown], ['look_alikes', 'separate', 'f'.repeat(32)]);
  assert.deepEqual(reads, ['changed', 'graph', 'dialog']);
});
