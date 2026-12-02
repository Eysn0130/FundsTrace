// Core trace review item 14: edge detail rows with explicit offsets follow the
// absolute instant, not the displayed source text.
//
// Runs the real static/app.js showEdgeDrawer -> loadEdgeWorkspace ->
// renderEdgeRows path. Three CNY rows on one SYN-A -> SYN-B edge carry
// 2026-01-02T09:00:00+08:00 (12.00, 01:00Z), 03:00:00+00:00 (8.00, 03:00Z)
// and 11:00:00+00:00 (4.00, 11:00Z). The expected order is written by hand.
//
// FT_REVIEW14_ROWS may supply the real /api/flows rows for the same synthetic
// case (tests/test_core_trace_review_14.py); otherwise the embedded rows below,
// copied from that response shape, are used.
import assert from 'node:assert/strict';
import test from 'node:test';
import { harness } from './legacy_navigation_harness.mjs';

const zoned = (id, original, utc, offset, wall, amount) => ({ id, trade_time: original, trade_time_original: original,
  trade_time_utc: utc, trade_time_offset: offset, trade_time_wall: wall, trade_time_basis: 'utc', fact_time_pending: null,
  payer_account: 'SYN-A', payee_account: 'SYN-B', amount, currency: 'CNY', summary: '' });
const embedded = [
  zoned(3, '2026-01-02T11:00:00+00:00', '2026-01-02T11:00:00Z', '+00:00', '2026-01-02 11:00:00', '4.00'),
  zoned(2, '2026-01-02T03:00:00+00:00', '2026-01-02T03:00:00Z', '+00:00', '2026-01-02 03:00:00', '8.00'),
  zoned(1, '2026-01-02T09:00:00+08:00', '2026-01-02T01:00:00Z', '+08:00', '2026-01-02 09:00:00', '12.00'),
];

test('core trace review 14: edge detail lists explicit-offset rows by absolute instant', async () => {
  const rows = process.env.FT_REVIEW14_ROWS ? JSON.parse(process.env.FT_REVIEW14_ROWS) : embedded;
  const amountOf = new Map(rows.map(row => [String(row.id), row.amount]));
  const ids = rows.map(row => row.id);
  const h = harness('app.js'), env = h.run('globalThis'), state = h.run('state');
  const classes = new Set();
  h.element('#drawer').classList = { add: (...names) => names.forEach(name => classes.add(name)),
    remove: name => classes.delete(name), contains: name => classes.has(name) };
  env.scheduleGraphLabels = () => {};
  state.caseId = 1; state.graphLoading = false;
  state.lastGraph = { nodes: [{ account: 'SYN-A' }, { account: 'SYN-B' }], edges: [] };
  state.graph = { setItemState() {} };
  const model = { source: 'SYN-A', target: 'SYN-B', ids, data: { source: 'SYN-A', target: 'SYN-B',
    source_name: '', target_name: '', cnt: rows.length, total: '24.00', currencies: ['CNY'],
    tmin: '2026-01-02 01:00:00Z', tmax: '2026-01-02 11:00:00Z' } };
  env.edgeR14 = { getModel: () => model };
  const requested = [];
  h.network(async path => {
    requested.push(path);
    const body = path.startsWith('/api/flows?') ? { rows, total: rows.length } : [];
    return { ok: true, status: 200, headers: { get: () => 'application/json' }, json: async () => body, text: async () => JSON.stringify(body) };
  });
  await h.run('showEdgeDrawer(edgeR14.getModel(), edgeR14)');
  for (let i = 0; i < 20; i += 1) await Promise.resolve();
  assert.ok(requested.some(path => path.startsWith('/api/flows?case_id=1&ids=')), 'edge detail reads its own rows');
  const shown = [...h.element('#edgeTbody').innerHTML.matchAll(/data-flow-id="([^"]+)"/g)].map(match => amountOf.get(match[1]));
  // 12.00 at 01:00Z, then 8.00 at 03:00Z, then 4.00 at 11:00Z.
  assert.deepEqual(shown, ['12.00', '8.00', '4.00']);
});
