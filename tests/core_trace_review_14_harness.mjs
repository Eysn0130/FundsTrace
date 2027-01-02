// Core trace review item 14: edge detail rows with explicit offsets follow the
// absolute instant, not the displayed source text.
//
// Runs the real static/app.js showEdgeDrawer -> loadEdgeWorkspace ->
// renderEdgeRows path. Three CNY rows on one SYN-A -> SYN-B edge carry
// 2026-01-02T09:00:00+08:00 (12.00, 01:00Z), 03:00:00+00:00 (8.00, 03:00Z)
// and 11:00:00+00:00 (4.00, 11:00Z). The expected order is written by hand.
//
// FT_REVIEW14_PAGE may supply the real /api/flows page for the same synthetic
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
  const page = process.env.FT_REVIEW14_PAGE ? JSON.parse(process.env.FT_REVIEW14_PAGE)
    : { case_id: 1, canvas_id: 0, page: 1, analysis_revision: 'synthetic', membership_digest: 'synthetic-members',
      total: embedded.length, rows: embedded };
  const { rows } = page;
  const amountOf = new Map(rows.map(row => [String(row.id), row.amount]));
  const ids = rows.map(row => row.id);
  const h = harness('app.js'), env = h.run('globalThis'), state = h.run('state');
  const classes = new Set();
  h.element('#drawer').classList = { add: (...names) => names.forEach(name => classes.add(name)),
    remove: name => classes.delete(name), contains: name => classes.has(name) };
  env.scheduleGraphLabels = () => {};
  state.caseId = page.case_id; state.canvasId = page.canvas_id; state.graphLoading = false;
  state.lastGraph = { analysis_revision: page.analysis_revision, membership_digest: page.membership_digest,
    nodes: [{ account: 'SYN-A' }, { account: 'SYN-B' }], edges: [] };
  state.graph = { setItemState() {} };
  const model = { source: 'SYN-A', target: 'SYN-B', ids, data: { source: 'SYN-A', target: 'SYN-B',
    source_name: '', target_name: '', cnt: rows.length, total: '24.00', currencies: ['CNY'],
    tmin: '2026-01-02 01:00:00Z', tmax: '2026-01-02 11:00:00Z' } };
  env.edgeR14 = { getModel: () => model };
  const requested = [];
  h.network(async path => {
    requested.push(path);
    const body = path.startsWith('/api/flows?') ? page : [];
    return { ok: true, status: 200, headers: { get: () => 'application/json' }, json: async () => body, text: async () => JSON.stringify(body) };
  });
  await h.run('showEdgeDrawer(edgeR14.getModel(), edgeR14)');
  for (let i = 0; i < 20; i += 1) await Promise.resolve();
  const calls = requested.filter(path => path.startsWith('/api/flows?'));
  assert.equal(calls.length, 1, 'edge detail reads exactly its own page');
  const params = new URL(calls[0], 'http://127.0.0.1').searchParams;
  assert.equal(params.size, 8);
  assert.deepEqual(Object.fromEntries(params), {
    case_id: String(page.case_id), canvas_id: String(page.canvas_id), size: '500', page: '1',
    tracked: '1', ids: ids.join(','), granularity: 'events', edge_order: 'true',
  });
  const shown = [...h.element('#edgeTbody').innerHTML.matchAll(/data-flow-id="([^"]+)"/g)].map(match => amountOf.get(match[1]));
  // 12.00 at 01:00Z, then 8.00 at 03:00Z, then 4.00 at 11:00Z.
  assert.deepEqual(shown, ['12.00', '8.00', '4.00']);
});

test('mixed clocks: the listing order is the Excel order and ignores display text and device zone', () => {
  const h = harness('app.js');
  const order = rows => h.run(`(${JSON.stringify(rows)}).sort(flowTimeOrder).map(row => row.amount)`);
  const wall = (id, stamp, amount) => ({ id, trade_time: stamp, trade_time_wall: stamp, trade_time_utc: null, trade_time_basis: 'unqualified', amount });
  const rows = process.env.FT_REVIEW14_MIXED ? JSON.parse(process.env.FT_REVIEW14_MIXED) : [
    zoned(1, '2026-01-02T03:00:00.000002+00:00', '2026-01-02T03:00:00.000002Z', '+00:00', '2026-01-02 03:00:00.000002', '2.00'),
    wall(2, '2026-01-02 02:00:00', '5.00'),
    zoned(3, '2026-01-02T11:00:00.000001+08:00', '2026-01-02T03:00:00.000001Z', '+08:00', '2026-01-02 11:00:00.000001', '1.00'),
    wall(4, '2026-01-02 01:30:00', '6.00')];
  assert.deepEqual([...order(rows)], ['1.00', '2.00', '6.00', '5.00']);
  // A whole second sorts before its fractions; undated rows come last; equal clocks follow the ID as the workbook orders it (shorter first, then by text; never Number).
  assert.deepEqual([...order([
    { id: '10', trade_time: null, amount: 'undated' },
    zoned('9', 'x', '2026-01-02T03:00:00.5Z', '+00:00', 'x', 'half'), zoned('8', 'x', '2026-01-02T03:00:00Z', '+00:00', 'x', 'whole'),
    zoned('10', 'x', '2026-01-02T03:00:00Z', '+00:00', 'x', 'whole-later-id')])], ['whole', 'whole-later-id', 'half', 'undated']);
});

test('mixed clocks: IDs beyond 2**53 at one instant keep their numeric order', () => {
  const h = harness('app.js');
  const at = id => zoned(id, 'x', '2026-01-02T03:00:00Z', '+00:00', 'x', id);
  const ids = ['9007199254740993', '9007199254740992', '10', '9', '9007199254740994'];
  assert.deepEqual([...h.run(`(${JSON.stringify(ids.map(at))}).sort(flowTimeOrder).map(row => row.amount)`)],
    ['9', '10', '9007199254740992', '9007199254740993', '9007199254740994']);
});
