import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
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
    state, layoutJob: null, window: {}, setTimeout, console,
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
  other.request('open'); await wait(20);
  assert.deepEqual(other.opened, []);
  other.dialogs.length = 0; other.dialogs.push(hidden); await wait(600);
  assert.deepEqual(other.opened, ['11']);
});

test('thirty groups on opening a canvas ask once; closing undecided ends the round', async () => {
  const groups = Array.from({ length: 30 }, (_, n) => group('g' + n, String(100 + n), String(200 + n)));
  const h = harness(groups);
  h.request('open'); await wait();
  assert.equal(h.opened.length, 1);
  h.close(); await wait();
  h.request('track', ['999']); await wait();
  assert.equal(h.opened.length, 1);
});

test('a decided group lets the round continue with the next one', async () => {
  const h = harness([group('g1', '10', '13'), group('g2', '11', '14')]);
  h.request('open'); await wait();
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
  h.request('open'); await wait(); h.close(); await wait();
  h.state.canvasId = 2; h.state.canvasGeneration += 1; h.request('open'); await wait(); h.close(); await wait();
  h.state.canvasId = 0; h.state.canvasGeneration += 1; h.request('open'); await wait();
  assert.deepEqual(h.opened, ['10', '10', '10']);
});

test('a time window asks only about groups with both sides inside it', async () => {
  const h = harness([group('g1', '10', '13'), group('g2', '11', '14')]);
  h.request('window', ['10', '11', '14']); await wait();
  assert.deepEqual(h.opened, ['11']);
});

test('a failed open is not retried in the same round', async () => {
  const h = harness([group('g1', '10', '13')]);
  h.run('openContext = async () => { throw new Error("synthetic failure"); }');
  h.request('open'); await wait();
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
  h.request('open'); await wait();
  assert.deepEqual(h.opened, ['10']);
  h.request('track', ['14']); await wait();
  h.close(); await wait();
  assert.deepEqual(h.opened, ['10', '11']);
});
