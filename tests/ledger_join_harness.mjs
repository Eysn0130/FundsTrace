import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';

// The real ledger status line and the wait for a background ledger join from static/app.js. Synthetic graphs only.
const app = readFileSync(new URL('../static/app.js', import.meta.url), 'utf8');
const slice = (from, to) => { const a = app.indexOf(from), b = app.indexOf(to, a); assert.ok(a >= 0 && b > a, from); return app.slice(a, b); };
const summary = slice('function updateGraphLedgerSummary', 'function graphMetric');
const wait = slice('const LEDGER_JOIN_POLL', '\n}\n') + '\n}\n';

function harness(answers = []) {
  const node = { textContent: '' }, timers = [], loads = [], asked = [];
  const clock = { now: 0 };
  const context = vm.createContext({ state: { traceRefreshFailures: 0 }, $: () => node, fmtCount: String,
    totalLabel: () => '¥0', setTimeout: (fn, ms) => timers.push({ fn, ms }), isCurrentCase: () => true,
    loadGraph: (...args) => loads.push(args), Date: { now: () => clock.now }, encodeURIComponent,
    api: async url => { asked.push(url); const next = answers.shift(); if (next instanceof Error) throw next; return next; } });
  vm.runInContext(summary + wait, context);
  // Runs the next timer after its interval, as the browser would.
  const tick = async () => { const timer = timers.shift(); clock.now += timer.ms; await timer.fn(); return timer.ms; };
  return { context, node, timers, loads, asked, tick };
}
const pending = (revision = 'r1') => ({ ledgers_unread: 'pending', analysis_revision: revision });

test('a case still joining its exports says so, and the note is gone once it is done', () => {
  const h = harness();
  h.context.updateGraphLedgerSummary(null, false, null, false, 'pending');
  assert.equal(h.node.textContent, '正在核对重复导出，完成后自动更新');
  h.context.updateGraphLedgerSummary(null, false, null, false, null);
  assert.equal(h.node.textContent, '');
  h.context.updateGraphLedgerSummary(null, false, null, false, 'memory');
  assert.match(h.node.textContent, /内存不足/);
});

test('the canvas asks the small status every 10 seconds and reads the graph only once it changes', async () => {
  const h = harness([pending(), pending(), { ledgers_unread: null, analysis_revision: 'r2' }]);
  const context = { caseId: 7, generation: 1 };
  h.context.awaitLedgerJoin(pending(), context);
  h.context.awaitLedgerJoin(pending(), context);
  assert.equal(h.timers.length, 1, 'one wait at a time');
  assert.equal(await h.tick(), 10000);
  assert.equal(await h.tick(), 10000);
  assert.equal(h.loads.length, 0, 'an unchanged status does not read the graph');
  await h.tick();
  assert.deepEqual(h.asked, Array(3).fill('/api/graph/ledgers-unread?case_id=7'));
  assert.deepEqual(h.loads, [[true, context]]);
  assert.equal(h.timers.length, 0);
});

test('a new revision while still pending reads the graph too, and a failed ask is asked again', async () => {
  const h = harness([new Error('offline'), pending('r2')]);
  const context = { caseId: 7, generation: 1 };
  h.context.awaitLedgerJoin(pending('r1'), context);
  await h.tick();
  assert.equal(h.loads.length, 0);
  await h.tick();
  assert.equal(h.loads.length, 1);
});

test('after 90 seconds still pending the canvas asks every 30 seconds', async () => {
  const h = harness(Array(12).fill(pending()));
  h.context.awaitLedgerJoin(pending(), { caseId: 7, generation: 1 });
  const intervals = [];
  for (let i = 0; i < 11; i += 1) intervals.push(await h.tick());
  assert.deepEqual(intervals, [10000, 10000, 10000, 10000, 10000, 10000, 10000, 10000, 10000, 30000, 30000]);
  assert.equal(h.loads.length, 0);
});

test('a finished, failed or trace-refreshing graph does not wait', () => {
  const h = harness();
  const context = { caseId: 7, generation: 1 };
  h.context.awaitLedgerJoin({ ledgers_unread: 'memory' }, context);
  h.context.awaitLedgerJoin({ ...pending(), trace_stale: true }, context);
  h.context.awaitLedgerJoin(null, context);
  assert.equal(h.timers.length, 0);
});

test('a graph read elsewhere that finds the check done ends a wait under way without an error', async () => {
  const h = harness([new Error('offline')]);
  const context = { caseId: 7, generation: 1 };
  h.context.awaitLedgerJoin(pending(), context);
  h.context.awaitLedgerJoin({ ledgers_unread: null, analysis_revision: 'r2' }, context);
  await h.tick();
  assert.equal(h.timers.length, 0, 'no further wait');
  assert.equal(h.loads.length, 0, 'no graph read');
});
