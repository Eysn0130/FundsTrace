import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';

// The real judgment queue from static/app.js with synthetic graph data, a fake
// modal and recorded openContext calls. No server, browser or business data.
const app = readFileSync(new URL('../static/app.js', import.meta.url), 'utf8');
const start = app.indexOf('/* ---------------- 同笔待裁判');
const end = app.indexOf('function mirrorGroupBasis(', start);
const wait = (ms = 5) => new Promise(resolve => setTimeout(resolve, ms));

function harness(groups) {
  const modal = { style: { display: 'none' } }, opened = [], dialogs = [];
  const state = { caseId: 1, canvasId: 0, canvasGeneration: 1, graphLoading: false,
    lastGraph: { mirror_pending: groups }, ctx: null };
  const context = vm.createContext({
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
    dots: (edges, pending) => [...context.mirrorDotEdgeKeys(edges, pending)],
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

test('only tracking sources/destinations and the edge dot request a judgment (P0-3)', () => {
  const calls = [];
  for (const name of readdirSync(new URL('../static/', import.meta.url))) {
    if (!name.endsWith('.js')) continue;
    const text = readFileSync(new URL('../static/' + name, import.meta.url), 'utf8');
    for (const match of text.matchAll(/\brequestMirrorJudgment\s*(?:\?\.)?\s*\(([^)]*)\)/g)) {
      if (!/function\s+$/.test(text.slice(Math.max(0, match.index - 9), match.index))) calls.push([name, match[1]]);
    }
  }
  assert.deepEqual(calls, [['app.js', "'dot', model.data?.ids ?? model.ids ?? []"], ['canvas-editor.js', "'track', revealedIds"]]);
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
  const context = vm.createContext({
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

test('the canvas dot marks only edges holding both rows of an undecided pair (P0-3)', () => {
  const h = harness([]);
  const pair = group('g1', '10', '13');
  const three = { group_key: 'g3', payer_ids: ['20', '21'], payee_ids: ['23'], member_ids: ['20', '21', '23'],
    facts: { pairs: [{ kept: '20', folded: '23' }] } };
  const edges = [
    { source: 'A', target: 'B', ids: [10, 13, 99] },        // both rows of the pair (numeric IDs compare as strings)
    { source: 'A', target: 'C', ids: ['10'] },              // a window showing one side only
    { source: 'D', target: 'E', ids: ['21', '23'] },        // two members that are not a matched pair
    { source: 'F', target: 'G', ids: ['10', '13'], kind: 'source_ledger' },
  ];
  assert.deepEqual(h.dots(edges, [pair, three]), ['A=>B']);
  assert.deepEqual(h.dots(edges, []), [], 'a decided group is no longer pending');
  assert.deepEqual(h.dots(edges, undefined), []);
});

test("clicking an edge dot asks about that edge's undecided group (P0-3)", async () => {
  const h = harness([group('g1', '10', '13'), group('g2', '11', '14')]);
  h.request('dot', ['11', '14', '99']); await wait();
  assert.deepEqual(h.opened, ['11']);
});
