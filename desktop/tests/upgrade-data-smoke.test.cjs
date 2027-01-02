'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const { fixtureCsv, facts, normalizeSnapshot, canvasSnapshot, assertOriginalSnapshot, assertReceipt } = require('./upgrade-data-smoke.cjs');

test('the default case keeps its original identity and both empty cases stay empty alongside new cases', async () => {
  const { verifyEmptyCases } = require('./upgrade-data-smoke.cjs');
  const stored = { defaultCase:{id:'1', name:'默认案件', created_at:'2026-01-01 10:00:00'},
    emptyCaseId:'3', original:{caseId:'4'}, isolated:{caseId:'5'}, workbench:{value:{caseId:'9'}} };
  const responses = { '/api/v1/cases':{ items:[
    {id:'3', name:'SYN prior installer lifecycle case'}, {id:'4', name:'SYN prior compatibility populated case'},
    {id:'5', name:'SYN prior compatibility isolated case'}, {id:'8', name:'SYN prior compatibility populated case(导入1)'},
    {id:'9', name:'SYN current installer lifecycle case'}, {...stored.defaultCase},
  ] } };
  for (const id of ['1','3']) {
    const base = '/api/v1/cases/' + id;
    responses[base + '/stats'] = { case_id:id, flows:0, accounts:0, batches:0, amount_total:'0.00', currency:null,
      amount_totals:[], ...emptyAdded(), import_coverage:emptyCoverage(), source_ledger:{count:0, unknown_effect_count:0, zero_count:0, paired_count:0},
      funds:{policy:'evidence-bounded-funds-v1', status:'exact', observation_count:0, confirmed_event_count:0,
        unresolved_observation_count:0, count:{lower:0, upper:0}, totals:[]} };
    responses[base + '/flows?page_size=200'] = { case_id:id, total:0, items:[] };
    responses[base + '/imports'] = { case_id:id, items:[] };
    responses['/api/graph?case_id=' + id] = { tracked_ids:[] };
    for (const route of ['canvases', 'main-accounts', 'account-ids/list', 'batches']) responses['/api/' + route + '?case_id=' + id] = [];
  }
  const check = data => verifyEmptyCases({read:async route => Response.json(data[route])}, stored);
  await check(responses);
  for (const change of [
    items => { items.pop(); }, items => { items.at(-1).id = '7'; }, items => { items.at(-1).name = 'other'; },
    items => { items.at(-1).created_at = '2026-01-01 10:00:01'; }, items => { items.push({...stored.defaultCase, id:'7'}); },
  ]) {
    const wrong = structuredClone(responses);
    change(wrong['/api/v1/cases'].items);
    await assert.rejects(check(wrong), {code:'ERR_ASSERTION'});
  }
  for (const id of ['1','3']) {
    for (const [key, value] of Object.entries({case_id:'9', flows:1, accounts:2, batches:1, amount_total:'777.77',
      currency:'CNY', amount_totals:[{currency:'CNY', amount:'777.77'}], funds:{observation_count:1},
      import_coverage:{...emptyCoverage(), excluded_flows:1}, source_ledger:{count:1},
      currency_counts:[{currency:'CNY', count:1}], tmin:'2026-01-01 10:00:00', tmax:'2026-01-01 10:00:00',
      time_basis:'mixed', undecided_groups:[{currency:'CNY', count:1}]})) {
      const wrong = structuredClone(responses);
      wrong['/api/v1/cases/' + id + '/stats'][key] = value;
      await assert.rejects(check(wrong), {code:'ERR_ASSERTION'});
    }
    // A client answers all of the added statistics or, before they existed, none.
    for (const key of Object.keys(emptyAdded())) {
      const partial = structuredClone(responses);
      delete partial['/api/v1/cases/' + id + '/stats'][key];
      await assert.rejects(check(partial), {code:'ERR_ASSERTION'});
    }
    const prior = structuredClone(responses);
    for (const key of Object.keys(emptyAdded())) delete prior['/api/v1/cases/' + id + '/stats'][key];
    await check(prior);
  }
});

test('old-version fixture has a chronological CNY cycle and a separate exact USD path', () => {
  const [header, ...rows] = fixtureCsv().toString('utf8').trimEnd().split('\r\n').map(line => line.split(','));
  assert.equal(header[0], '\uFEFF交易流水号');
  assert.deepEqual(rows.map(row => [row[3], row[5], row[6], row[8]]), [
    ['SYN-UP-A', 'SYN-UP-B', '9999999999999999.99', 'CNY'],
    ['SYN-UP-B', 'SYN-UP-C', '0.01', 'CNY'],
    ['SYN-UP-C', 'SYN-UP-A', '0.02', 'CNY'],
    ['SYN-UP-A', 'SYN-UP-B', '20.10', 'USD'],
    ['SYN-UP-B', 'SYN-UP-C', '30.20', 'USD'],
  ]);
  assert.equal(rows[0][7], '-0.01'); assert.equal(rows[1][7], '');
  assert.deepEqual(rows.map(row => row[1]), ['2026-01-01 10:00:00', '2026-01-01 10:01:00',
    '2026-01-01 10:02:00', '2026-01-01 10:03:00', '2026-01-01 10:04:00']);
  assert.equal(fixtureCsv(true).toString('utf8').trim().split('\r\n').length, 2);
});

test('the original receipt keeps exact native currencies and all five accepted rows', () => {
  const totals = { CNY:'10000000000000000.02', USD:'50.30' };
  const receipt = {total:5, ok:5, skipped:0, rows_dup:0, table_summary:{
    record_total:5, accepted:5, effective_added:5, cancelled:0, excluded_flows:0, unresolved:0,
    non_monetary:0, non_transaction:0, auxiliary:0, reason_counts:{transaction_valid:5},
    currency_totals:{...totals},
  }};
  const check = value => assertReceipt(value, 5, totals);
  check(receipt);
  for (const change of [
    result => { result.table_summary.currency_totals.USD = '950.30'; },
    result => { result.table_summary.currency_totals.CNY = '10000000000000000.01'; },
    result => { result.table_summary.currency_totals = {CNY:'10000000000000050.32'}; },
    result => { result.table_summary.currency_totals.USD = 50.3; },
    result => { delete result.table_summary.effective_added; },
    ...['total', 'ok', 'skipped', 'rows_dup'].map(key => result => { result[key]++; }),
    ...['record_total', 'accepted', 'effective_added', 'cancelled', 'excluded_flows', 'unresolved',
      'non_monetary', 'non_transaction', 'auxiliary'].map(key => result => { result.table_summary[key]++; }),
  ]) {
    const wrong = structuredClone(receipt);
    change(wrong);
    assert.throws(() => check(wrong), {code:'ERR_ASSERTION'});
  }
});

test('package comparison remaps only flow identities while preserving saved geometry and money', () => {
  const rows = [{ id: '9007199254740993', trade_no: 'SYN-UP-1', currency: 'CNY',
    payer_account: 'SYN-UP-A', payee_account: 'SYN-UP-B', amount: '9999999999999999.99' }];
  const snapshot = canvasSnapshot(rows), before = structuredClone(snapshot);
  const normalized = normalizeSnapshot(snapshot, rows);
  assert.deepEqual(normalized.edges[0].data.ids, ['SYN-UP-1']);
  assert.deepEqual(normalized.edges[0].controlPoints, [{ x: 240, y: 130 }]);
  assert.equal(normalized.edges[0].data.total, '9999999999999999.99');
  assert.equal(normalized.edges[0].labelRatio, 0.35); assert.equal(normalized.display.labelMode, 'all');
  assert.deepEqual(snapshot, before);
  assert.throws(() => normalizeSnapshot(snapshot, [{ ...rows[0], id: '9007199254740992' }]));
  const replacement = structuredClone(snapshot); replacement.edges[0].data.ids = ['17'];
  assert.deepEqual(normalizeSnapshot(replacement, [{ ...rows[0], id: '17' }]), normalized);
});

test('original fact comparison detects exact amount changes and package comparison ignores allocated IDs', () => {
  const original = { id: '9007199254740993', case_id: '2', batch_id: '3', trade_no: 'SYN-UP-1',
    amount: '9999999999999999.99', balance: null, currency: 'CNY' };
  const imported = { ...original, id: '11', case_id: '12', batch_id: '13' };
  assert.notDeepEqual(facts([original]), facts([imported]));
  assert.deepEqual(facts([original], false), facts([imported], false));
  assert.notDeepEqual(facts([original], false), facts([{ ...imported, amount: '9999999999999999.98' }], false));
});

function emptyCoverage() {
  return { scope: 'source_reported_flows', unresolved_records: 0, non_monetary_records: 0,
    cancelled_records: 0, excluded_flows: 0, financial_interpretation_complete: true };
}
// Every payment stands: [currency, count, amount] of each currency.
function settled(...totals) {
  return { state: 'settled', confirmed: { cnt: totals.reduce((sum, [, count]) => sum + count, 0),
    amount_totals: totals.map(([currency, count, amount]) => ({ currency, count, amount })) }, open: { cnt: 0, amount_totals: [] } };
}
function emptyAdded() {
  return { currency_counts: [], tmin: null, tmax: null, time_basis: 'unqualified', undecided_groups: [], certainty: settled() };
}
function originalSnapshot() {
  const row = { id: '9007199254740993', case_id: '2', batch_id: '3', trade_no: 'SYN-UP-1',
    trade_time: '2026-01-01 10:00:00', payer_account: 'SYN-UP-A', payee_account: 'SYN-UP-B',
    amount: '9999999999999999.99', balance: '-0.01', currency: 'CNY' };
  return { caseId: '2', rows: [row], stats: { case_id: '2', flows: 1, accounts: 2, batches: 1,
    amount_total: '9999999999999999.99', currency: 'CNY',
    amount_totals: [{ currency: 'CNY', amount: '9999999999999999.99' }] },
    canvases: [{ id: '7', name: 'SYN saved canvas', snapshot: canvasSnapshot([row]), trackedIds: [row.id] }],
    defaultTrackedIds: [row.id], mains: [{ account: 'SYN-UP-A', name: 'Synthetic main', source: 'manual' }],
    identities: [{ account: 'SYN-UP-A', id_no: '000000000000000000' }] };
}
function upgradedSnapshot() {
  const value = originalSnapshot(); value.stats.import_coverage = emptyCoverage();
  Object.assign(value.stats, { currency_counts: [{ currency: 'CNY', count: 1 }], tmin: '2026-01-01 10:00:00',
    tmax: '2026-01-01 10:00:00', time_basis: 'unqualified', undecided_groups: [],
    certainty: settled(['CNY', 1, '9999999999999999.99']) });
  return value;
}

test('added case statistics are the counts and first and last times of the five prior rows', () => {
  const [, ...cells] = fixtureCsv().toString('utf8').trimEnd().split('\r\n').map(line => line.split(','));
  const rows = cells.map(([trade_no, trade_time, , , , , amount, , currency], i) => ({ id: String(i + 1), case_id: '2', batch_id: '3',
    trade_no, trade_time, amount, currency })).reverse();
  const old = { ...originalSnapshot(), rows, canvases: [], defaultTrackedIds: [] };
  const added = { currency_counts: [{ currency: 'CNY', count: 3 }, { currency: 'USD', count: 2 }], tmin: '2026-01-01 10:00:00',
    tmax: '2026-01-01 10:04:00', time_basis: 'unqualified', undecided_groups: [],
    certainty: settled(['CNY', 3, '10000000000000000.02'], ['USD', 2, '50.30']) };
  const current = { ...structuredClone(old), stats: { ...old.stats, import_coverage: emptyCoverage(), ...added } };
  assertOriginalSnapshot(current, old, true);
  assert.throws(() => assertOriginalSnapshot(current, old));
  for (const [key, wrong] of [
    ['currency_counts', [{ currency: 'CNY', count: 5 }]], ['currency_counts', [...added.currency_counts].reverse()],
    ['currency_counts', [{ currency: 'CNY', count: '3' }, { currency: 'USD', count: 2 }]],
    ['tmin', '2026-01-01 10:01:00'], ['tmin', null], ['tmax', '2026-01-01 10:03:00'], ['tmax', undefined],
    ['time_basis', 'utc'], ['time_basis', null], ['undecided_groups', null], ['undecided_groups', [{ currency: 'CNY', count: 1 }]],
    ['certainty', { ...added.certainty, state: 'comparing' }], ['certainty', settled(['CNY', 3, '10000000000000000.01'], ['USD', 2, '50.30'])],
    ['certainty', settled(['CNY', 3, '10000000000000000.02'])], ['certainty', { ...added.certainty, open: { cnt: 1, amount_totals: [] } }],
  ]) {
    const changed = structuredClone(current); changed.stats[key] = wrong;
    assert.throws(() => assertOriginalSnapshot(changed, old, true), { code: 'ERR_ASSERTION' }, key);
    // Once a snapshot holds the field, only the final whole comparison answers for it.
    assert.throws(() => assertOriginalSnapshot(changed, current, true), { code: 'ERR_ASSERTION' }, key);
  }
  for (const key of Object.keys(added)) {
    const changed = structuredClone(current); delete changed.stats[key];
    assert.throws(() => assertOriginalSnapshot(changed, old, true), { code: 'ERR_ASSERTION' }, key);
  }
});

test('old same-version reopen and current-seeded snapshots retain strict complete comparison', () => {
  const old = originalSnapshot(), current = upgradedSnapshot();
  assertOriginalSnapshot(structuredClone(old), old);
  assertOriginalSnapshot(structuredClone(current), current);
  assertOriginalSnapshot(structuredClone(current), current, true);
  assert.throws(() => assertOriginalSnapshot(current, old));
  assert.throws(() => assertOriginalSnapshot(current, old, false));
  assert.throws(() => assertOriginalSnapshot(current, old, 'true'));
});

test('explicit upgrade accepts only the exact new coverage and never modifies either input', () => {
  const old = originalSnapshot(), current = upgradedSnapshot();
  const oldBefore = structuredClone(old), currentBefore = structuredClone(current);
  Object.freeze(old.stats); Object.freeze(old); Object.freeze(current.stats); Object.freeze(current);
  assertOriginalSnapshot(current, old, true);
  assert.deepEqual(old, oldBefore); assert.deepEqual(current, currentBefore);
});

test('an explicit policy upgrade freezes each new analysis revision while preserving every fact', () => {
  const old = upgradedSnapshot(); old.stats.analysis_revision = 'a'.repeat(32);
  const current = structuredClone(old); current.stats.analysis_revision = 'b'.repeat(32);
  const before = structuredClone(current), revisions = new Map();
  assert.throws(() => assertOriginalSnapshot(current, old, true));
  assertOriginalSnapshot(current, old, true, revisions);
  assert.equal(revisions.get(old.caseId), 'b'.repeat(32));
  assertOriginalSnapshot(structuredClone(current), old, true, revisions);
  for (const mutate of [
    value => { value.stats.analysis_revision = 'c'.repeat(32); },
    value => { value.stats.analysis_revision = 'invalid'; },
    value => { value.rows[0].amount = '0.00'; },
    value => { value.canvases[0].trackedIds = []; },
    value => { value.stats.flows++; },
  ]) {
    const changed = structuredClone(current); mutate(changed);
    assert.throws(() => assertOriginalSnapshot(changed, old, true, revisions));
  }
  const otherOld = structuredClone(old); otherOld.caseId = '3';
  const other = structuredClone(otherOld); other.stats.analysis_revision = 'c'.repeat(32);
  assertOriginalSnapshot(other, otherOld, true, revisions);
  assert.equal(revisions.get('3'), 'c'.repeat(32));
  assert.deepEqual(current, before);
  assert.equal(old.stats.analysis_revision, 'a'.repeat(32));
});

for (const [name, change] of [
  ['missing', value => { delete value.stats.import_coverage; }],
  ['null', value => { value.stats.import_coverage = null; }],
  ['undefined', value => { value.stats.import_coverage = undefined; }],
  ['scope', value => { value.stats.import_coverage.scope = 'all_flows'; }],
  ...['unresolved_records', 'non_monetary_records', 'cancelled_records', 'excluded_flows']
    .map(field => [field, value => { value.stats.import_coverage[field] = 1; }]),
  ['count type', value => { value.stats.import_coverage.unresolved_records = '0'; }],
  ['incomplete', value => { value.stats.import_coverage.financial_interpretation_complete = false; }],
  ['extra field', value => { value.stats.import_coverage.extra = 0; }],
  ['inherited', value => {
    delete value.stats.import_coverage; Object.setPrototypeOf(value.stats, { import_coverage: emptyCoverage() });
  }],
]) test(`upgrade coverage addition rejects ${name}`, () => {
  const old = originalSnapshot(), current = upgradedSnapshot(); change(current);
  assert.throws(() => assertOriginalSnapshot(current, old, true));
  assert.equal(Object.hasOwn(old.stats, 'import_coverage'), false);
});

for (const field of Object.keys(emptyCoverage())) test(`upgrade coverage requires ${field}`, () => {
  const current = upgradedSnapshot(); delete current.stats.import_coverage[field];
  assert.throws(() => assertOriginalSnapshot(current, originalSnapshot(), true));
});

for (const [name, change] of [
  ['case identity', value => { value.caseId = '3'; }],
  ['amount total', value => { value.stats.amount_total = '9999999999999999.98'; }],
  ['currency total', value => { value.stats.amount_totals[0].amount = '9999999999999999.98'; }],
  ['flow count', value => { value.stats.flows = 2; }],
  ['account count', value => { value.stats.accounts = 3; }],
  ['batch count', value => { value.stats.batches = 2; }],
  ['flow amount', value => { value.rows[0].amount = '9999999999999999.98'; }],
  ['balance', value => { value.rows[0].balance = '0.01'; }],
  ['currency', value => { value.rows[0].currency = 'USD'; }],
  ['time', value => { value.rows[0].trade_time = '2026-01-01 10:00:01'; }],
  ['payer account', value => { value.rows[0].payer_account = 'SYN-UP-C'; }],
  ['canvas geometry', value => { value.canvases[0].snapshot.nodes[0].x += 1; }],
  ['canvas tracking', value => { value.canvases[0].trackedIds = []; }],
  ['default tracking', value => { value.defaultTrackedIds = []; }],
  ['main account', value => { value.mains[0].account = 'SYN-UP-C'; }],
  ['identity', value => { value.identities[0].id_no = '111111111111111111'; }],
  ['deleted old field', value => { delete value.identities; }],
  ['other added field', value => { value.stats.extra = 0; }],
]) test(`coverage compatibility does not hide changed ${name}`, () => {
  const old = originalSnapshot(), current = upgradedSnapshot(); change(current);
  const oldBefore = structuredClone(old), currentBefore = structuredClone(current);
  assert.throws(() => assertOriginalSnapshot(current, old, true));
  assert.deepEqual(old, oldBefore); assert.deepEqual(current, currentBefore);
});

function rereadSnapshot() {
  // The same two rows after an upgrade re-read (P5): new flow and batch ids, tracking and canvas edges remapped.
  const rows = [
    { id: '11', case_id: '2', batch_id: '3', trade_no: 'SYN-UP-1', currency: 'CNY', trade_time: '2026-01-01 10:00:00',
      payer_account: 'SYN-UP-A', payee_account: 'SYN-UP-B', amount: '9999999999999999.99', balance: '-0.01' },
    { id: '12', case_id: '2', batch_id: '3', trade_no: 'SYN-UP-2', currency: 'CNY', trade_time: '2026-01-01 10:01:00',
      payer_account: 'SYN-UP-B', payee_account: 'SYN-UP-C', amount: '0.01', balance: null }];
  const value = { caseId: '2', rows, stats: { case_id: '2', flows: 2, batches: 1, import_coverage: emptyCoverage(),
    currency_counts: [{ currency: 'CNY', count: 2 }], tmin: '2026-01-01 10:00:00', tmax: '2026-01-01 10:01:00',
    time_basis: 'unqualified', undecided_groups: [], certainty: settled(['CNY', 2, '10000000000000000.00']) },
    canvases: [{ id: '7', name: 'SYN saved canvas', snapshot: canvasSnapshot(rows), trackedIds: ['11', '12'] }],
    defaultTrackedIds: ['11'], mains: [], identities: [] };
  const reread = structuredClone(value), renumber = { 11: '21', 12: '22' };
  for (const row of reread.rows) { row.id = renumber[row.id]; row.batch_id = '5'; }
  reread.defaultTrackedIds = ['21']; reread.canvases[0].trackedIds = ['22', '21'];
  for (const edge of reread.canvases[0].snapshot.edges) edge.data.ids = edge.data.ids.map(id => renumber[id]);
  return { value, reread };
}

test('a re-read revision with new flow and batch numbers keeps every compared fact', () => {
  const { value, reread } = rereadSnapshot(), before = structuredClone(reread);
  assertOriginalSnapshot(reread, value);
  assertOriginalSnapshot(reread, value, true);
  assert.deepEqual(reread, before);
});

for (const [name, change] of [
  ['tracking moved to another row', value => { value.defaultTrackedIds = ['22']; }],
  ['canvas tracking lost', value => { value.canvases[0].trackedIds = ['21']; }],
  ['canvas edge moved to another row', value => { value.canvases[0].snapshot.edges[0].data.ids = ['22']; }],
  ['tracking names no row', value => { value.defaultTrackedIds = ['99']; }],
  ['batch split', value => { value.rows[1].batch_id = '6'; }],
  ['batch lost', value => { value.rows[1].batch_id = null; }],
  ['row moved case', value => { value.rows[1].case_id = '9'; }],
  ['amount', value => { value.rows[1].amount = '0.02'; }],
  ['row lost', value => { value.rows.pop(); }],
  ['repeated transaction number', value => { value.rows[1].trade_no = 'SYN-UP-1'; }],
  ['canvas geometry', value => { value.canvases[0].snapshot.nodes[0].x += 1; }],
]) test(`a re-read revision does not hide ${name}`, () => {
  const { value, reread } = rereadSnapshot(); change(reread);
  assert.throws(() => assertOriginalSnapshot(reread, value, true));
});

test('existing coverage cannot be deleted, replaced or normalized by the upgrade comparison', () => {
  const current = upgradedSnapshot();
  for (const change of [value => { delete value.stats.import_coverage; },
    value => { value.stats.import_coverage = null; },
    value => { value.stats.import_coverage.excluded_flows = 1; }]) {
    const changed = structuredClone(current); change(changed);
    assert.throws(() => assertOriginalSnapshot(changed, current, true));
  }
  const existing = upgradedSnapshot(); existing.stats.import_coverage.unresolved_records = 1;
  existing.stats.import_coverage.financial_interpretation_complete = false;
  assertOriginalSnapshot(structuredClone(existing), existing, true);
  assert.throws(() => assertOriginalSnapshot(current, existing, true));
});

test('coverage compatibility is opt-in only at the three upgraded verification calls', () => {
  const source = fs.readFileSync(path.join(__dirname, 'upgrade-data-smoke.cjs'), 'utf8').replace(/\r\n/g, '\n');
  assert.match(source, /async function verifyOriginal\(ready, stored, dataDir, allowCoverageAddition = false\)/);
  const [seed, verify] = source.split("if (args.mode === 'seed') {")[1].split('\n    } else {\n');
  assert.equal((seed.match(/verifyOriginal\(ready, stored, dataDir\)/g) || []).length, 1);
  assert.doesNotMatch(seed, /verifyOriginal\(ready, stored, dataDir, true\)/);
  assert.equal((verify.match(/verifyOriginal\(ready, stored, dataDir, true\)/g) || []).length, 3);
  assert.doesNotMatch(verify, /verifyOriginal\(ready, stored, dataDir\)/);
});

// A loopback stand-in for the backend: answers the first-screen routes and a scripted re-read state per case.
async function rereadServer(states) {
  const http = require('node:http');
  const seen = [];
  const server = http.createServer((request, response) => {
    seen.push(`${request.headers[require('../host-policy.cjs').HEADER.toLowerCase()] || ''} ${request.url}`);
    const match = request.url.match(/^\/api\/v1\/cases\/(\d+)\/reread$/);
    if (!match) { response.end('ok'); return; }
    const queue = states[match[1]], state = queue.length > 1 ? queue.shift() : queue[0];
    response.setHeader('Content-Type', 'application/json'); response.end(JSON.stringify({ state }));
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  return { ready: { origin: `http://127.0.0.1:${server.address().port}`, token: 'synthetic' }, seen,
    close: () => new Promise(resolve => server.close(resolve)) };
}
const STORED = { original: { caseId: '3' }, isolated: { caseId: '4' } };

test('re-read settling answers the first screen, then waits until both prior cases settle', async () => {
  const { settledRereads } = require('./upgrade-data-smoke.cjs');
  const server = await rereadServer({ 3: ['pending', 'running', 'current'], 4: ['none'] });
  try {
    await settledRereads(server.ready, STORED, { budgetMs: 5000, pollMs: 5 });
    assert.ok(server.seen.every(line => line.startsWith('synthetic ')));
    const routes = server.seen.map(line => line.split(' ')[1]);
    assert.deepEqual(routes.slice(0, 3), ['/', '/api/cases', '/api/stats?case_id=3']);
    assert.deepEqual(routes.slice(3), ['/api/v1/cases/3/reread', '/api/v1/cases/3/reread', '/api/v1/cases/3/reread',
      '/api/v1/cases/4/reread']);
  } finally { await server.close(); }
});

for (const [name, states, message] of [
  ['a re-read that needs review', { 3: ['running', 'review'], 4: ['none'] }, 'REREAD_NOT_SETTLED'],
  ['a failed re-read', { 3: ['current'], 4: ['failed'] }, 'REREAD_NOT_SETTLED'],
  ['a re-read that never settles', { 3: ['running'], 4: ['none'] }, 'REREAD_SETTLE_TIMEOUT'],
]) test(`re-read settling rejects ${name}`, async () => {
  const { settledRereads } = require('./upgrade-data-smoke.cjs');
  const server = await rereadServer(states);
  try {
    await assert.rejects(settledRereads(server.ready, STORED, { budgetMs: 300, pollMs: 5 }), { message });
  } finally { await server.close(); }
});

for (const [name, hangs] of [['the first screen', route => route === '/'], ['the re-read state', route => route.endsWith('/reread')]]) {
  test(`re-read settling names its own timeout when the backend never answers ${name}`, async () => {
    const http = require('node:http');
    const { settledRereads } = require('./upgrade-data-smoke.cjs');
    const held = new Set();
    const server = http.createServer((request, response) => {
      if (hangs(request.url)) { held.add(response); return; }
      response.setHeader('Content-Type', 'application/json'); response.end(JSON.stringify({ state: 'running' }));
    });
    await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
    const started = Date.now();
    try {
      await assert.rejects(settledRereads({ origin: `http://127.0.0.1:${server.address().port}`, token: 'synthetic' }, STORED,
        { budgetMs: 400, pollMs: 5 }), { message: 'REREAD_SETTLE_TIMEOUT' });
      assert.ok(Date.now() - started < 3000, 'within its budget, not the request default');
    } finally {
      for (const response of held) response.destroy();
      server.closeAllConnections(); await new Promise(resolve => server.close(resolve));
    }
  });
}
