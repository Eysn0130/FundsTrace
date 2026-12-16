import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';

// The real ledger status line and the wait for a background ledger join from static/app.js. Synthetic graphs only.
const app = readFileSync(new URL('../static/app.js', import.meta.url), 'utf8');
const slice = (from, to) => { const a = app.indexOf(from), b = app.indexOf(to, a); assert.ok(a >= 0 && b > a, from); return app.slice(a, b); };
const summary = slice('function updateGraphLedgerSummary', 'function graphMetric');
const wait = slice('function awaitLedgerJoin', '\n}\n') + '\n}\n';

function harness() {
  const node = { textContent: '' }, timers = [], loads = [];
  const context = vm.createContext({ state: { traceRefreshFailures: 0 }, $: () => node, fmtCount: String,
    totalLabel: () => '¥0', setTimeout: (fn, ms) => timers.push({ fn, ms }), isCurrentCase: () => true,
    loadGraph: (...args) => loads.push(args) });
  vm.runInContext(summary + wait, context);
  return { context, node, timers, loads };
}

test('a case still joining its exports says so, and the note is gone once it is done', () => {
  const h = harness();
  h.context.updateGraphLedgerSummary(null, false, null, false, 'pending');
  assert.equal(h.node.textContent, '正在核对重复导出，完成后自动更新');
  h.context.updateGraphLedgerSummary(null, false, null, false, null);
  assert.equal(h.node.textContent, '');
  h.context.updateGraphLedgerSummary(null, false, null, false, 'memory');
  assert.match(h.node.textContent, /内存不足/);
});

test('the canvas reads again after 10 seconds while the join is pending, one wait at a time', () => {
  const h = harness(), context = { caseId: 'SYN', generation: 1 };
  h.context.awaitLedgerJoin({ ledgers_unread: 'pending' }, context);
  h.context.awaitLedgerJoin({ ledgers_unread: 'pending' }, context);
  assert.equal(h.timers.length, 1);
  assert.equal(h.timers[0].ms, 10000);
  h.timers[0].fn();
  assert.deepEqual(h.loads, [[true, context]]);
  h.context.awaitLedgerJoin({ ledgers_unread: 'memory' }, context);
  h.context.awaitLedgerJoin({ ledgers_unread: 'pending', trace_stale: true }, context);
  assert.equal(h.timers.length, 1, 'a finished, failed or trace-refreshing read does not wait');
});
