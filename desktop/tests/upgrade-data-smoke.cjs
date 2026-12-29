'use strict';
// CI-only compatibility fixture created by the actual prior installed backend.
// Tokens and HTTP bodies remain in memory; stdout contains fixed check names only.
const assert = require('node:assert/strict');
const { spawn, execFile } = require('node:child_process');
const { promisify } = require('node:util');
const { createHash } = require('node:crypto');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const { launchConfig, HEADER } = require('../host-policy.cjs');
const { startBackend } = require('../backend.cjs');
const { fixtureCsv: installedCsv, ACCOUNTS: INSTALLED_ACCOUNTS } = require('./installed-graph-journey.cjs');

const SENTINEL = 'FundsTrace synthetic installer lifecycle v1\n';
const EMPTY_CASE = 'SYN prior installer lifecycle case';
const CASE = 'SYN prior compatibility populated case';
const OTHER_CASE = 'SYN prior compatibility isolated case';
const WORKBENCH_CASE = 'SYN current installer lifecycle case';
const WORKBENCH_FILE = 'synthetic-installed-chain.csv';
const CSV_NAME = 'synthetic-prior-compatibility.csv';
// Both pinned readers register this plain CSV under v69 (including P5).
const CSV_PROFILE = 'funds-trace-table-v69';
const CANVAS = 'SYN prior compatibility saved canvas';
const ACCOUNTS = ['SYN-UP-A', 'SYN-UP-B', 'SYN-UP-C'];
const NAMES = ['合成兼容甲', '合成兼容乙', '合成兼容丙'];
const MONEY = ['9999999999999999.99', '0.01', '0.02', '20.10', '30.20'];
const TOTALS = [{ currency: 'CNY', amount: '10000000000000000.02' }, { currency: 'USD', amount: '50.30' }];
const PYTHON = path.resolve(__dirname, '../../.venv', path.sep === '\\' ? 'Scripts/python.exe' : 'bin/python');
const FIELDS = ['trade_no', 'trade_time', 'payer_name', 'payer_account', 'payer_bank', 'payee_name',
  'payee_account', 'payee_bank', 'amount', 'balance', 'currency', 'summary', 'channel', 'self_account', 'self_name'];
const digest = bytes => createHash('sha256').update(bytes).digest('hex');
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
const post = body => ({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
let stage = 'ciGuard';

function within(root, target) {
  const relative = path.relative(root, target);
  return relative === '' || (!relative.startsWith(`..${path.sep}`) && relative !== '..' && !path.isAbsolute(relative));
}
function argumentsOf(args) {
  assert.equal(args.length, 5);
  const installRoot = args.shift(), values = {};
  while (args.length) {
    const key = args.shift(), value = args.shift();
    assert.ok(['--mode', '--fixture'].includes(key) && !values[key] && value); values[key] = value;
  }
  assert.ok(path.isAbsolute(installRoot) && path.isAbsolute(values['--fixture']));
  assert.ok(['seed', 'seed-current', 'verify', 'verify-upgrade', 'freeze-prior', 'freeze-relaunch', 'check-prior'].includes(values['--mode']));
  return { installRoot: path.resolve(installRoot), fixture: path.resolve(values['--fixture']), mode: values['--mode'] };
}
function fixtureCsv(isolated = false) {
  const header = ['交易流水号', '交易时间', '付款户名', '付款账号', '收款户名', '收款账号', '交易金额', '交易后余额', '币种', '摘要'];
  const rows = isolated ? [['SYN-UP-OTHER1', '2026-01-01 10:00:00', NAMES[0], ACCOUNTS[0], NAMES[1], ACCOUNTS[1], '777.77', '-0.01', 'CNY', 'SYN isolated only']]
    : MONEY.map((amount, i) => {
      const start = i < 3 ? i : i - 3, end = (start + 1) % 3;
      return [`SYN-UP-${i + 1}`, `2026-01-01 10:0${i}:00`, NAMES[start], ACCOUNTS[start], NAMES[end], ACCOUNTS[end], amount,
        i === 0 ? '-0.01' : '', i < 3 ? 'CNY' : 'USD', `SYN prior compatibility leg ${i + 1}`];
    });
  return Buffer.from(`\uFEFF${[header, ...rows].map(row => row.join(',')).join('\r\n')}\r\n`, 'utf8');
}
function facts(rows, keepIds = true) {
  return rows.map(row => Object.fromEntries([...(keepIds ? ['id', 'case_id', 'batch_id'] : []), ...FIELDS]
    .map(key => [key, row[key]]))).sort((a, b) => a.trade_no.localeCompare(b.trade_no));
}
function normalizeSnapshot(snapshot, rows) {
  const tradeById = new Map(rows.map(row => [String(row.id), row.trade_no]));
  const value = structuredClone(snapshot);
  for (const edge of value.edges || []) if (edge.data?.ids) {
    edge.data.ids = edge.data.ids.map(id => {
      assert.ok(tradeById.has(String(id))); return tradeById.get(String(id));
    }).sort();
  }
  return value;
}
// After an upgrade the backend re-reads retained originals as a new revision (P5, app/services/upgrade_reread.py): the
// same rows get new flow and batch ids, and tracking and canvas edges follow them. Compare every fact through each
// row's transaction number instead: rows keep their case and facts, rows that shared a batch still share one,
// tracking and edges name the same rows. Only the allocated numbers themselves may change.
function byTradeNumber(value) {
  const trade = new Map(value.rows.map(row => [String(row.id), row.trade_no]));
  assert.equal(trade.size, value.rows.length); assert.equal(new Set(trade.values()).size, value.rows.length);
  const batches = new Map();
  const rows = value.rows.map(({ id, batch_id, ...row }) => {
    const key = batch_id == null ? null : String(batch_id);
    if (key !== null && !batches.has(key)) batches.set(key, `batch-${batches.size + 1}`);
    return { ...row, batch: key === null ? null : batches.get(key) };
  });
  const named = ids => ids.map(id => { assert.ok(trade.has(String(id))); return trade.get(String(id)); }).sort();
  return { ...value, rows, defaultTrackedIds: named(value.defaultTrackedIds),
    canvases: value.canvases.map(canvas => ({ ...canvas, trackedIds: named(canvas.trackedIds),
      snapshot: canvas.snapshot && typeof canvas.snapshot === 'object' ? normalizeSnapshot(canvas.snapshot, value.rows) : canvas.snapshot })) };
}
function canvasSnapshot(rows) {
  return { case_name: CASE, w: 1200, h: 800,
    nodes: ACCOUNTS.map((id, i) => ({ id, x: 140 + i * 240, y: 180 + (i % 2) * 100, label: NAMES[i],
      size: 32, style: { fill: '#ffffff', stroke: '#0969da' }, labelStyle: { fontFamily: 'Arial', fontSize: 13 },
      labelOffset: { x: 0, y: 0 }, labelVisible: true, data: {} })),
    edges: rows.filter(row => row.currency === 'CNY').map((row, i) => ({ source: row.payer_account, target: row.payee_account,
      type: i === 0 ? 'polyline' : 'line', controlPoints: i === 0 ? [{ x: 240, y: 130 }] : [],
      routeManual: true, routeAutoEligible: true, curvePolicy: null, labelPlacement: 'inline',
      style: { stroke: '#0969da', lineWidth: 2 }, labelStyle: { fontFamily: 'Arial', fontSize: 13 },
      labelRatio: 0.35, labelManual: true, labelOffset: { x: 0, y: 0 }, labelVisible: true,
      lx: null, ly: null, bw: null, bh: null, label: `CNY ${row.amount}`, data: { ids: [row.id], cnt: 1, total: row.amount,
        currencies: ['CNY'], amount_totals: [{ currency: 'CNY', amount: row.amount }] } })),
    display: { layout: 'dagre', edgeType: 'line', edgeLabels: ['money'], showIds: false, showPhotos: false,
      labelMode: 'all', labelRenderPolicy: 'clean-midpoint-v1' },
    presentation: { version: 1, relationFilter: { currency: null, min: '', max: '', active: false },
      amountWidth: { enabled: false, currency: null }, nodeLabels: {}, nodeStyles: {}, edgeLabels: {},
      edgeStyles: { 'SYN-UP-A=>SYN-UP-B': { stroke: '#0969da', lineWidth: 2 } }, hiddenAccounts: [], onlyAccounts: null },
    view: { scope: 'all', mode: 'overview', total_nodes: 3, total_edges: 3, visible_nodes: 3, visible_edges: 3, label_mode: 'all' } };
}
async function response(ready, endpoint, options = {}, status = 200) {
  // In the live workbench only the renderer can read its case. Never obtain
  // its bootstrap header or give the renderer the helper's filesystem paths.
  if (ready.read) assert.deepEqual(options, {});
  const value = ready.read ? await ready.read(endpoint) : await fetch(`${ready.origin}${endpoint}`, { ...options, redirect: 'manual',
    headers: { [HEADER]: ready.token, ...options.headers }, signal: AbortSignal.timeout(120000) });
  assert.equal(value.status, status); return value;
}
async function json(ready, endpoint, options, status) { return (await response(ready, endpoint, options, status)).json(); }
async function bytes(ready, endpoint, options) { return Buffer.from(await (await response(ready, endpoint, options)).arrayBuffer()); }
async function upload(ready, caseId, isolated = false) {
  const body = new FormData(), csv = fixtureCsv(isolated);
  body.append('file', new Blob([csv], { type: 'text/csv' }), CSV_NAME);
  const base = `/api/v1/cases/${caseId}`, preview = await json(ready, `${base}/imports/preview`, { method: 'POST', body });
  assert.equal(preview.stats.ok, isolated ? 1 : 5); assert.equal(preview.stats.skipped, 0);
  const endpoint = `${base}/imports/${preview.import_id}`;
  assert.equal((await json(ready, `${endpoint}/commit`, post({ mode: preview.mode, mapping: preview.mapping,
    self_accounts: [], mark_accounts: [] }))).started, true);
  const deadline = Date.now() + 120000;
  while (true) {
    const job = await json(ready, endpoint);
    if (job.stage === 'done') break;
    assert.notEqual(job.stage, 'error'); assert.ok(Date.now() < deadline); await delay(100);
  }
  return { sourceId: preview.import_id, sha256: digest(csv), relative: `uploads/${preview.import_id}.csv` };
}
async function verifyCaseNames(ready, stored, workbenchId = stored.workbench?.value.caseId) {
  const { items } = await json(ready, '/api/v1/cases');
  if (workbenchId) assertCase(items, workbenchId, WORKBENCH_CASE);
  else assert.ok(!items.some(item => item.name === WORKBENCH_CASE));
  for (const [id, name] of [[stored.emptyCaseId, EMPTY_CASE], [stored.original.caseId, CASE], [stored.isolated.caseId, OTHER_CASE]]) {
    assertCase(items, id, name);
  }
  return items;
}
function assertCase(items, id, name) {
  assert.match(id, /^[1-9]\d*$/);
  assert.deepEqual(items.filter(item => item.id === id || item.name === name)
    .map(item => [item.id, item.name]), [[id, name]]);
}
async function capture(ready, caseId, checkGraph) {
  const base = `/api/v1/cases/${caseId}`;
  const page = await json(ready, `${base}/flows?page_size=200`);
  assert.deepEqual([page.case_id, page.total], [caseId, page.items.length]);
  const rows = facts(page.items);
  const canvases = await json(ready, `/api/canvases?case_id=${caseId}`);
  const saved = [];
  for (const canvas of canvases) {
    const value = await json(ready, `/api/canvases/${canvas.id}?case_id=${caseId}`);
    const graph = await json(ready, `/api/graph?case_id=${caseId}&canvas_id=${canvas.id}`);
    assert.deepEqual([value.id, value.name], [canvas.id, canvas.name]);
    checkGraph?.(graph.edges, rows);
    saved.push({ id: String(canvas.id), name: canvas.name, snapshot: value.snapshot,
      trackedIds: graph.tracked_ids.map(String).sort() });
  }
  const graph = await json(ready, `/api/graph?case_id=${caseId}`);
  checkGraph?.(graph.edges, rows);
  return { caseId: String(caseId), rows, stats: await json(ready, `${base}/stats`),
    canvases: saved.sort((a, b) => a.id.localeCompare(b.id)), defaultTrackedIds: graph.tracked_ids.map(String).sort(),
    mains: (await json(ready, `/api/main-accounts?case_id=${caseId}`)).map(({ account, name, source }) => ({ account, name, source })),
    identities: (await json(ready, `/api/account-ids/list?case_id=${caseId}`)).map(({ account, id_no }) => ({ account, id_no })) };
}
async function verifyEmptyCase(ready, caseId) {
  const { stats, rows, canvases, defaultTrackedIds, mains, identities } = await capture(ready, caseId);
  assert.deepEqual([stats.case_id, stats.flows, stats.accounts, stats.batches, stats.amount_total, stats.currency,
    stats.amount_totals], [caseId, 0, 0, 0, '0.00', null, []]);
  assert.deepEqual(stats.funds, { policy:'evidence-bounded-funds-v1', status:'exact', observation_count:0,
    confirmed_event_count:0, unresolved_observation_count:0, count:{lower:0, upper:0}, totals:[] });
  assert.deepEqual(stats.source_ledger, { count:0, unknown_effect_count:0, zero_count:0, paired_count:0 });
  assert.deepEqual(stats.import_coverage, { scope:'source_reported_flows', unresolved_records:0, non_monetary_records:0,
    cancelled_records:0, excluded_flows:0, financial_interpretation_complete:true });
  // The prior client writes this case too and has none of the added fields; the current one has all of them.
  const added = Object.keys(addedStats([])).filter(key => Object.hasOwn(stats, key));
  if (added.length) assert.deepEqual(Object.fromEntries(added.map(key => [key, stats[key]])), addedStats([]));
  assert.deepEqual([rows, canvases, defaultTrackedIds, mains, identities], [[], [], [], [], []]);
  assert.deepEqual(await json(ready, '/api/batches?case_id=' + caseId), []);
  assert.deepEqual(await json(ready, '/api/v1/cases/' + caseId + '/imports'), { case_id:caseId, items:[] });
}

// The automatically created case and the separate empty installer case must
// both stay empty. Each library owns its own original case 1, even on reopen.
async function verifyEmptyCases(ready, stored, workbenchId) {
  const items = await verifyCaseNames(ready, stored, workbenchId);
  assertCase(items, '1', '默认案件');
  assert.ok(stored.defaultCase?.created_at);
  assert.deepEqual(items.find(item => item.id === '1'), stored.defaultCase);
  await verifyEmptyCase(ready, '1');
  await verifyEmptyCase(ready, stored.emptyCaseId);
}
async function assertSources(ready, dataDir, sources) {
  for (const entry of sources) {
    assert.match(entry.sourceId, /^[0-9a-f]{32}$/);
    assert.equal(entry.relative, `uploads/${entry.sourceId}.csv`);
    assert.equal(digest(await bytes(ready, `/api/v1/cases/${entry.caseId}/sources/${entry.sourceId}/file`)), entry.sha256);
    const file = path.join(dataDir, entry.relative); assert.equal((await fs.lstat(file)).isSymbolicLink(), false);
    assert.equal(digest(await fs.readFile(file)), entry.sha256);
  }
}
// The two pinned v69 readers excerpt the same two cells from these plain
// CSVs. Do not compare newer optional raw columns or unrelated detail keys.
function assertExcerpts(details, [number, time]) {
  assert.deepEqual(JSON.parse(details.source_field_evidence ?? 'null'), [
    { field:'trade_no', role:'trade_no', column:'交易流水号', column_index:1, raw:number },
  ]);
  assert.deepEqual(JSON.parse(details.source_time_evidence ?? 'null'), {
    policy:'source-time-roles-v1', ordinary_time_role:'transaction', values:[
      { role:'transaction', column:'交易时间', column_index:2, raw:time, wall_clock:time,
        offset:null, utc:null, basis:'source_wall_clock' },
    ],
  });
  assert.ok(!details.source_field_evidence_limited && !details.source_time_evidence_limited);
}
function fixtureTable(kind) {
  const workbench = kind === 'workbench', filename = workbench ? WORKBENCH_FILE : CSV_NAME;
  const csv = workbench ? Buffer.from(installedCsv()) : fixtureCsv(kind === 'isolated'), sha256 = digest(csv);
  // These fixed fixtures have no quoted cells or embedded delimiters.
  const [header, ...records] = csv.toString('utf8').slice(1).split('\r\n').slice(0, -1).map(line => line.split(','));
  const fields = ['trade_no', 'trade_time', 'payer_name', 'payer_account', 'payee_name', 'payee_account',
    'amount', ...(workbench ? [] : ['balance']), 'currency', 'summary'];
  const totals = workbench ? { CNY:'12345678901579.70' } : kind === 'isolated' ? { CNY:'777.77' }
    : Object.fromEntries(TOTALS.map(({currency, amount}) => [currency, amount]));
  return { workbench, filename, csv, sha256, header, records, fields, totals };
}

// The three fixed CSVs contain only accepted rows. Freeze their receipt
// independently of the ledger, the upgrade snapshot and the active batch.
function assertReceipt(result, count, totals) {
  const summary = result.table_summary;
  assert.ok(result.feedback == null);
  assert.deepEqual([result.total, result.ok, result.skipped, result.rows_dup], [count, count, 0, 0]);
  assert.deepEqual([summary.record_total, summary.accepted, summary.effective_added, summary.cancelled,
    summary.excluded_flows, summary.unresolved, summary.non_monetary, summary.non_transaction, summary.auxiliary,
    summary.reason_counts, summary.currency_totals], [count, count, count, 0, 0, 0, 0, 0, 0, {transaction_valid:count}, totals]);
}

function assertUploadReceipt(session, table) {
  assert.equal(session.mode, 'A');
  assertReceipt(session.result, table.records.length, table.totals);
  // Neither pinned CSV header declares a scale. Both v69 readers record
  // the default unit independently of the conversion factor.
  assert.deepEqual(session.result.table_summary.mapping_evidence.map(item => [item.member_path, item.header_row,
    item.column_index, item.column, item.field, item.unit, item.unit_factor]),
    table.fields.map((field, i) => ['table.csv', '1', String(i + 1), table.header[i], field, '元/默认基础单位', '1']));
}

// v69 stores the amount as part of the immutable row digest, even when
// P5 has removed the flow link. Build that digest from the fixture cells.
function assertJournalFacts(report, session, table, retired) {
  if (session) assertUploadReceipt(session, table);
  for (const [i, item] of report.items.entries()) {
    const cells = table.records[i];
    const facts = [...cells.slice(0, 4), '', ...cells.slice(4, 6), '', cells[6],
      table.workbench ? null : cells[7] || null, ...cells.slice(-2), ''];
    assert.deepEqual([item.reason_code, item.details.financial_effect, item.details.flow_sha256],
      [retired ? 'flow_deleted' : 'transaction_valid', 'source_reported', digest(JSON.stringify(facts))]);
  }
}

// Each synthetic case has one CSV. Its journal starts at 1, its physical rows
// at 2 (header). P5 and package restore may allocate all three IDs anew.
async function verifyFlowSources(ready, { caseId, rows }, origin, kind = 'original', checkJournal) {
  const table = fixtureTable(kind);
  const { workbench, filename, csv, sha256, records } = table;
  const base = `/api/v1/cases/${caseId}`;
  assert.equal(rows.length, records.length);
  const batchId = rows[0].batch_id;
  assert.match(batchId, /^[1-9]\d*$/);
  const sources = new Set();
  for (const [index, row] of rows.entries()) {
    const cells = records[index];
    assert.match(row.id, /^[1-9]\d*$/);
    assert.deepEqual([row.case_id, row.batch_id, row.trade_no, row.trade_time, row.payer_name, row.payer_account,
      row.payee_name, row.payee_account, row.amount, row.balance, row.currency, row.summary],
      [caseId, batchId, ...cells.slice(0, 7), workbench ? null : cells[7] || null, ...cells.slice(-2)]);
    const result = await json(ready, `${base}/flows/${row.id}/sources`);
    assert.deepEqual([result.case_id, result.flow_id, result.total, result.items.length], [caseId, row.id, 1, 1]);
    const [source] = result.items;
    assert.deepEqual([source.row_kind, source.parser_version, source.sheet, source.filename, source.size_bytes,
      source.record_details?.sheet, source.record_details?.source_row],
      ['table_record', CSV_PROFILE, '', filename, csv.length, '', String(index + 2)]);
    assertExcerpts(source.record_details, cells);
    assert.deepEqual([source.origin, source.source_available, source.sha256, source.source_row, source.disposition,
      source.member_path, source.member_row], [origin, origin === 'upload', sha256, index + 1, 'imported', 'table.csv', index + 2]);
    assert.deepEqual([source.observation_flow_id, source.observation_amount, source.observation_balance, source.observation_currency],
      [row.id, row.amount, row.balance, row.currency]);
    assert.match(source.source_id, /^[a-f0-9]{32}$/);
    sources.add(source.source_id);
  }
  assert.equal(sources.size, 1);
  const [sourceId] = sources;
  const link = { caseId, sourceId, batchId, sha256 };
  await verifyJournal(ready, link, origin, table, rows, checkJournal);
  return link;
}

async function verifyJournal(ready, {caseId, sourceId, batchId, sha256}, origin, table, rows, checkJournal) {
  const base = `/api/v1/cases/${caseId}`, retired = rows === null;
  const { filename, csv, records } = table;
  const members = [{ member_path:'table.csv', role:'table', sha256, size_bytes:csv.length, encoding:'utf-8-sig', row_count:records.length }];
  const report = await json(ready, `${base}/sources/${sourceId}/report`);
  assert.deepEqual([report.case_id, report.source_id, report.filename, report.sha256, report.profile,
    report.source_available, report.source_files, report.members, report.items.length],
    [caseId, sourceId, filename, sha256, CSV_PROFILE, origin === 'upload', 'not_included', members, records.length]);
  for (const [i, record] of report.items.entries()) {
    const physical = i + 2;
    // The occurrence key uses the stable table identity profile, independent of the reader version.
    const key = digest(JSON.stringify(['funds-trace-table-v5', 'table.csv', sha256, physical]));
    assert.deepEqual([record.record_no, record.flow_id, record.member_path, record.source_row, record.record_key,
      record.disposition, record.details?.sheet, record.details?.source_row],
      [i + 1, retired ? null : rows[i].id, 'table.csv', physical, key, retired ? 'removed' : 'imported', '', String(physical)]);
    assertExcerpts(record.details, records[i]);
  }
  const sessions = await json(ready, `${base}/imports?import_id=${sourceId}`);
  assert.equal(sessions.case_id, caseId);
  if (origin === 'package') {
    assert.deepEqual(sessions.items, []);
  } else {
    assert.equal(sessions.items.length, 1);
    const [session] = sessions.items;
    assert.deepEqual([session.case_id, session.import_id, session.surface, session.filename, session.stage,
      session.source_state, session.source_available, session.result?.source_id, session.result?.batch_id,
      session.result?.table_summary?.profile, session.result?.table_summary?.members],
      [caseId, sourceId, 'v1', filename, 'done', 'retained', true, sourceId, batchId, CSV_PROFILE, members]);
  }
  checkJournal?.(report, sessions.items[0], table, retired);
}

async function verifyCaseImport(ready, current, origin, kind = 'original') {
  const link = await verifyFlowSources(ready, current, origin, kind, assertJournalFacts);
  const batches = await json(ready, `/api/batches?case_id=${link.caseId}`);
  const count = current.rows.length;
  assert.deepEqual(batches.map(batch => [String(batch.case_id), String(batch.id), batch.filename, batch.mode,
    batch.rows_total, batch.rows_imported, batch.rows_skipped, batch.rows_dup]),
    [[link.caseId, link.batchId, kind === 'workbench' ? WORKBENCH_FILE : CSV_NAME, 'A', count, count, 0, 0]]);
  return link;
}

// Package sources have no upload metadata endpoint, nor does the prior
// client. After EOF, bind the public readback to its active operation.
async function verifyClosedOperations(database, links) {
  await promisify(execFile)(PYTHON, ['-I', '-B', '-c', `
import duckdb, json, sys
with duckdb.connect(sys.argv[1], read_only=True, config={'disabled_optimizers': 'statistics_propagation'}) as db:
    for link in json.loads(sys.argv[2]):
        rows = db.execute("""select o.source_id, cast(o.batch_id as varchar) from import_source_operations o
            join batches b on b.case_id=o.case_id and b.id=o.batch_id
            where o.case_id=? and o.active""", [int(link["caseId"])]).fetchall()
        assert rows == [(link["sourceId"], link["batchId"])]
`, database, JSON.stringify(links)], { windowsHide:true, timeout:30000, maxBuffer:4096 });
}
// Case statistics that prior clients do not answer, worked out from the rows
// the prior client itself recorded. The fixtures' times carry no zone, and
// none of their records is a possible same payment of another.
function addedStats(rows) {
  const counts = new Map(), sums = new Map();
  for (const { currency, amount, trade_time: time } of rows) {
    assert.match(amount, /^\d+\.\d\d$/);
    sums.set(currency, (sums.get(currency) || 0n) + BigInt(amount.replace('.', '')));
    assert.match(time, /^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$/);
    counts.set(currency, (counts.get(currency) || 0) + 1);
  }
  const times = rows.map(row => row.trade_time).sort();
  const byCurrency = [...counts].sort(([a], [b]) => a < b ? -1 : 1).map(([currency, count]) => ({ currency, count }));
  // No record waits for an answer, so every payment stands and nothing is open.
  const totals = byCurrency.map(({ currency, count }) => {
    const cents = String(sums.get(currency)).padStart(3, '0');
    return { currency, count, amount: `${cents.slice(0, -2)}.${cents.slice(-2)}` };
  });
  return { currency_counts: byCurrency,
    tmin: times[0] ?? null, tmax: times.at(-1) ?? null, time_basis: 'unqualified', undecided_groups: [],
    certainty: { state: 'settled', confirmed: { cnt: rows.length, amount_totals: totals }, open: { cnt: 0, amount_totals: [] } } };
}
function assertOriginalSnapshot(current, original, allowCoverageAddition = false, upgradedRevisions) {
  let comparable = current;
  if (allowCoverageAddition === true && !Object.hasOwn(original.stats, 'import_coverage')) {
    assert.ok(Object.hasOwn(current.stats, 'import_coverage'));
    assert.deepEqual(current.stats.import_coverage, { scope: 'source_reported_flows',
      unresolved_records: 0, non_monetary_records: 0, cancelled_records: 0, excluded_flows: 0,
      financial_interpretation_complete: true });
    comparable = { ...current, stats: { ...current.stats } };
    delete comparable.stats.import_coverage;
  }
  if (allowCoverageAddition === true) {
    for (const [key, value] of Object.entries(addedStats(original.rows))) {
      if (Object.hasOwn(original.stats, key)) continue;
      assert.ok(Object.hasOwn(current.stats, key), key);
      assert.deepEqual(current.stats[key], value, key);
      const { [key]: _, ...stats } = comparable.stats;
      comparable = { ...comparable, stats };
    }
  }
  if (allowCoverageAddition === true && upgradedRevisions && original.stats.analysis_revision !== undefined) {
    // A new analysis policy invalidates cached revisions without changing facts.
    // Freeze each case's first upgraded revision and require it across all reopens.
    assert.match(original.stats.analysis_revision, /^[0-9a-f]{32}$/);
    assert.match(current.stats.analysis_revision, /^[0-9a-f]{32}$/);
    const key = String(original.caseId);
    if (!upgradedRevisions.has(key)) upgradedRevisions.set(key, current.stats.analysis_revision);
    assert.equal(current.stats.analysis_revision, upgradedRevisions.get(key));
    comparable = { ...comparable, stats: { ...comparable.stats, analysis_revision: original.stats.analysis_revision } };
  }
  assert.deepEqual(byTradeNumber(comparable), byTradeNumber(original));
}
// The re-read starts once the workbench's first screen has been answered (or 60 s after start). Answer those requests
// and wait, so each verification reads one settled revision instead of racing it. One budget bounds every request
// here and stays well inside the lifecycle script's limit for the whole helper, so a slow re-read fails at this
// stage's own name instead of the outer timeout.
const REREAD_SETTLED = new Set(['none', 'current']), REREAD_ACTIVE = new Set(['pending', 'running']);
async function settledRereads(ready, stored, { budgetMs = 90000, pollMs = 250 } = {}) {
  const deadline = Date.now() + budgetMs;
  // A request the budget cuts off (while connecting or reading its body) is this stage's timeout, under its own name.
  const read = async (route, body) => {
    const remaining = deadline - Date.now(); assert.ok(remaining > 0, 'REREAD_SETTLE_TIMEOUT');
    try {
      const answer = await fetch(`${ready.origin}${route}`, { redirect: 'manual', headers: { [HEADER]: ready.token },
        signal: AbortSignal.timeout(remaining) });
      return { status: answer.status, value: await body(answer) };
    } catch (error) {
      if (error?.name === 'TimeoutError' || error?.name === 'AbortError') throw new assert.AssertionError({ message: 'REREAD_SETTLE_TIMEOUT' });
      throw error;
    }
  };
  for (const route of ['/', '/api/cases', `/api/stats?case_id=${stored.original.caseId}`]) await read(route, answer => answer.arrayBuffer());
  const cases = [stored.original, stored.isolated, ...(stored.restored || [])];
  if (stored.workbench) cases.push(stored.workbench.value);
  for (const { caseId } of cases) {
    while (true) {
      const { status, value } = await read(`/api/v1/cases/${caseId}/reread`, answer => answer.json()); assert.equal(status, 200);
      if (REREAD_SETTLED.has(value.state)) break;
      assert.ok(REREAD_ACTIVE.has(value.state), 'REREAD_NOT_SETTLED'); assert.ok(Date.now() + pollMs < deadline, 'REREAD_SETTLE_TIMEOUT');
      await delay(pollMs);
    }
  }
}
// Only the newer backend exposes metadata and the original-cell review.
// A retired upload has no active batch or accepted rows in this view, but
// its historical receipt, all the original cells and their positions remain.
async function verifyOriginalCells(ready, {caseId, sourceId, batchId, sha256}, table, rows) {
  const base = `/api/v1/cases/${caseId}`, retired = rows === null;
  const metadata = await json(ready, `${base}/sources/${sourceId}/metadata`);
  assert.deepEqual([metadata.case_id, metadata.source_id, metadata.active_batch_id, metadata.sha256,
    metadata.filename, metadata.size_bytes, metadata.source_available, metadata.withdrawn],
    [caseId, sourceId, retired ? null : batchId, sha256, table.filename, table.csv.length, true, retired]);
  const review = await json(ready, `${base}/imports/${sourceId}/review?member_path=table.csv`);
  const count = table.records.length;
  assert.deepEqual([review.case_id, review.source_id, review.member_path, review.original_error, review.counts,
    review.total, review.items.length], [caseId, sourceId, 'table.csv', null,
    {all:count, review:0, accepted:retired ? 0 : count}, count, count]);
  for (const [i, row] of review.items.entries()) {
    assert.deepEqual([row.record_no, row.source_row, row.member_path, row.flow_id, row.disposition],
      [i + 1, i + 2, 'table.csv', retired ? null : rows[i].id, retired ? 'removed' : 'imported']);
    assertExcerpts(row.details, table.records[i]);
    assert.deepEqual(row.original?.map(cell => [cell.column, cell.header_row, cell.header, cell.value, cell.fields, cell.present]),
      table.records[i].map((value, j) => [j + 1, 1, table.header[j], value, [table.fields[j]], true]));
  }
}

async function verifyUpload(ready, current, kind, entry, originalBatchId) {
  const link = await verifyCaseImport(ready, current, 'upload', kind);
  if (entry) assert.deepEqual([link.caseId, link.sha256], [entry.caseId, entry.sha256]);
  const table = fixtureTable(kind);
  await verifyOriginalCells(ready, link, table, current.rows);
  // A reverted P5 session still has a receipt but no longer has an
  // operation or a journal reachable through the active flow.
  const history = await json(ready, '/api/v1/cases/' + link.caseId + '/imports');
  assert.equal(history.case_id, link.caseId);
  for (const session of history.items) if (session.upgrade_reverted) {
    assert.deepEqual([session.case_id, session.filename, session.stage, session.upgrade_reread, session.result?.source_id],
      [link.caseId, table.filename, 'done', true, session.import_id]);
    assert.notEqual(session.import_id, link.sourceId);
    assert.notEqual(session.result.batch_id, link.batchId);
    assertUploadReceipt(session, table);
  }
  if (entry && link.sourceId !== entry.sourceId) {
    assert.match(originalBatchId, /^[1-9]\d*$/);
    assert.notEqual(link.batchId, originalBatchId);
    const retired = { ...entry, batchId:originalBatchId };
    await verifyJournal(ready, retired, 'upload', table, null, assertJournalFacts);
    await verifyOriginalCells(ready, retired, table, null);
    assert.equal(digest(await bytes(ready, `/api/v1/cases/${link.caseId}/sources/${link.sourceId}/file`)), link.sha256);
  }
  return link;
}

function assertWorkbenchEdges(edges, rows) {
  assert.deepEqual(edges.map(({source, target, ids, cnt, total, amount_totals}) =>
    [source, target, ids.map(String), cnt, total, amount_totals]).sort((a, b) => a[0].localeCompare(b[0])),
    rows.map(row => [row.payer_account, row.payee_account, [row.id], 1, row.amount,
      [{ currency:'CNY', amount:row.amount }]]));
}

// The graph journey tracks all three rows on the default canvas, then clones
// that selection and saves it. Check the stored drawing before freezing even
// its first layout: a correct live draft alone does not prove a correct save.
function assertWorkbench(value) {
  const { caseId, rows, stats, canvases, defaultTrackedIds } = value;
  assert.deepEqual([stats.case_id, stats.flows, stats.batches, stats.accounts, stats.amount_total, stats.amount_totals],
    [caseId, 3, 1, 4, '12345678901579.70', [{currency:'CNY', amount:'12345678901579.70'}]]);
  const ids = rows.map(row => row.id).sort();
  assert.equal(new Set(ids).size, 3);
  for (const row of rows) assert.deepEqual([row.payer_bank, row.payee_bank, row.channel, row.self_account, row.self_name],
    ['', '', '', '', '']);
  assert.deepEqual(defaultTrackedIds, ids);
  assert.equal(canvases.length, 1);
  const [{id, name, trackedIds, snapshot}] = canvases;
  assert.match(id, /^[1-9]\d*$/);
  assert.deepEqual([name, trackedIds, String(snapshot.case_id), snapshot.case_name],
    ['SYN installed saved graph', ids, caseId, WORKBENCH_CASE]);
  assert.deepEqual(snapshot.nodes.map(node => node.id).sort(), INSTALLED_ACCOUNTS);
  assert.deepEqual(snapshot.presentation.annotations.map(note => [note.id, note.text]),
    [[INSTALLED_ACCOUNTS[3], 'SYN installed note\nVerified exact cents']]);
  assertWorkbenchEdges(snapshot.edges.map(({source, target, data}) => ({...data, source, target})), rows);
}

async function readWorkbench(ready, dataDir, caseId, expected, revisions = new Map()) {
  const value = await capture(ready, caseId, assertWorkbenchEdges);
  const link = await verifyUpload(ready, value, 'workbench', expected?.source, expected?.value.rows[0].batch_id);
  assertWorkbench(value);
  if (expected) assertOriginalSnapshot(value, expected.value, true, revisions);
  const source = expected?.source ?? { ...link, relative:`uploads/${link.sourceId}.csv` };
  await assertSources(ready, dataDir, [source]);
  return { value, source, link };
}

// Keep the expectation in the existing private current-library snapshot.
// Only the active journey can add it, exactly once and before any update.
async function workbenchCheckpoint(ready, dataDir, fixture, binding) {
  const file = path.join(fixture, 'snapshot.json');
  assert.ok((await fs.lstat(fixture)).isDirectory() && (await fs.lstat(file)).isFile());
  const stored = JSON.parse(await fs.readFile(file, 'utf8'));
  assert.equal(stored.schemaVersion, 1);
  await verifyEmptyCases(ready, stored, binding?.caseId);
  if (!binding) {
    await readWorkbench(ready, dataDir, stored.workbench.value.caseId, stored.workbench);
    return;
  }
  assert.ok(!Object.hasOwn(stored, 'workbench'));
  const { value, source } = await readWorkbench(ready, dataDir, binding.caseId);
  assert.equal(value.canvases[0].id, binding.canvasId);
  stored.workbench = { value, source };
  await fs.writeFile(file, `${JSON.stringify(stored, null, 2)}\n`);
}

async function verifyOriginal(ready, stored, dataDir, allowCoverageAddition = false) {
  await verifyEmptyCases(ready, stored);
  const links = [];
  for (const original of [stored.original, stored.isolated]) {
    const current = await capture(ready, original.caseId);
    let expected = original;
    if (allowCoverageAddition && !Object.hasOwn(original.stats, 'funds')) {
      // The prior fixture records observations but no confirmed event or ledger evidence.
      const observations = original.rows.length;
      assert.match(current.stats.analysis_revision, /^[0-9a-f]{32}$/);
      expected = { ...original, stats: { ...original.stats,
        analysis_revision: current.stats.analysis_revision, statistics_policy: 'selected-transactions-v1',
        resolution: null, resolution_revision: null, event_summary: null,
        source_ledger: { count: 0, unknown_effect_count: 0, zero_count: 0, paired_count: 0 },
        funds: { policy: 'evidence-bounded-funds-v1', status: 'bounded', observation_count: observations,
          unresolved_observation_count: observations, confirmed_event_count: 0, count: { lower: 0, upper: observations },
          totals: original.stats.amount_totals.map(({ currency, amount }) => ({ currency, amount: null, lower: '0.00', upper: amount })) }
      } };
    }
    if (allowCoverageAddition) stored.upgradedAnalysisRevisions ||= new Map();
    assertOriginalSnapshot(current, expected, allowCoverageAddition, stored.upgradedAnalysisRevisions);
    const kind = original === stored.isolated ? 'isolated' : 'original';
    const entry = stored.sources.find(item => item.caseId === current.caseId);
    assert.ok(entry);
    if (allowCoverageAddition) links.push(await verifyUpload(ready, current, kind, entry, original.rows[0].batch_id));
    else {
      const link = await verifyCaseImport(ready, current, 'upload', kind);
      assert.deepEqual([link.sourceId, link.sha256], [entry.sourceId, entry.sha256]);
      links.push(link);
    }
  }
  if (stored.workbench) links.push((await readWorkbench(ready, dataDir, stored.workbench.value.caseId,
    stored.workbench, stored.upgradedAnalysisRevisions)).link);
  await assertSources(ready, dataDir, stored.sources);
  return links;
}
// Only allocated identities come from the import. Keep the prior export's facts,
// including the first canvas, and the separate analysis request's exact effect.
function restoredExpectation(original, imported, analysisId) {
  const { caseId, stats:{ analysis_revision } } = imported;
  assert.match(analysis_revision, /^[0-9a-f]{32}$/);
  assert.match(caseId, /^[1-9]\d*$/);
  assert.equal(original.canvases.length, 1);
  assert.equal(imported.canvases.length, 1);
  const canvasId = imported.canvases[0].id;
  assert.match(canvasId, /^[1-9]\d*$/);
  const canvases = [{ ...original.canvases[0], id:canvasId }];
  if (analysisId !== undefined) {
    assert.match(analysisId, /^[1-9]\d*$/);
    assert.notEqual(analysisId, canvasId);
    canvases.push({ id:analysisId, name:CANVAS,
      snapshot:{ ...canvasSnapshot(original.rows), analysisOrigin:'cycle.v1' },
      trackedIds:original.rows.filter(row => row.currency === 'CNY').map(row => row.id) });
  }
  return { ...original, caseId, rows:original.rows.map(row => ({ ...row, case_id:caseId })),
    stats:{ ...original.stats, case_id:caseId, analysis_revision }, canvases:canvases.sort((a, b) => a.id.localeCompare(b.id)) };
}
function assertRestored(actual, expected) {
  assert.deepEqual(actual.stats.amount_totals, TOTALS);
  assertOriginalSnapshot(actual, expected, true);
}
async function verifyRestored(ready, restored) {
  const links = [];
  const cases = (await json(ready, '/api/v1/cases')).items.filter(item => item.name.startsWith(CASE + '(导入'));
  assert.deepEqual(cases.map(({id,name}) => ({id,name})), restored.map(({caseId}, index) =>
    ({ id:caseId, name:`${CASE}(导入${index + 1})` })));
  for (const expected of restored) {
    const current = await capture(ready, expected.caseId);
    assertRestored(current, expected);
    links.push(await verifyCaseImport(ready, current, 'package'));
  }
  return links;
}
async function analysis(ready, imported) {
  const caseId = Number(imported.caseId), checks = {};
  stage = 'upgradedAnalysisPaths';
  const paths = await json(ready, '/api/analysis/paths', post({ case_id: caseId, src: NAMES[0], dst: NAMES[2], order: 'time' }));
  assert.deepEqual(paths.src_accounts, [ACCOUNTS[0]]); assert.deepEqual(paths.dst_accounts, [ACCOUNTS[2]]);
  assert.equal(paths.paths.length, 2);
  function assertObservationPath(item, edges, currency, amounts, total) {
    assert.equal(item.currency, currency); assert.equal(item.continuous, true);
    assert.equal(item.total, total); assert.equal(item.undecided_groups, 0); assert.equal(item.metric_basis, 'observation_clue');
    assert.deepEqual(item.funds.count, { lower: 0, upper: amounts.length });
    assert.deepEqual(item.funds.totals, [{ currency, amount: null, lower: '0.00', upper: total }]);
    assert.deepEqual(edges.map(edge => edge.observation_amount), amounts);
    assert.deepEqual(edges.map(edge => edge.amount), amounts);
    assert.ok(edges.every(edge => edge.currency === currency));
  }
  assertObservationPath(paths.paths[0], paths.paths[0].path, 'CNY', MONEY.slice(0, 2), '10000000000000000.00');
  assertObservationPath(paths.paths[1], paths.paths[1].path, 'USD', MONEY.slice(3), '50.30');
  checks.upgradedAnalysisPaths = true;
  stage = 'upgradedAnalysisCycles';
  const result = await json(ready, '/api/analysis/run', post({ case_id: caseId,
    params: { algorithms: ['cycles'], subjects: [NAMES[1]], cycle_max_len: 3 } }));
  assert.equal(result.cycles.count, 1);
  const cycle = result.cycles.cycles[0]; assert.deepEqual(cycle.accounts, ACCOUNTS);
  assertObservationPath(cycle, cycle.edges, 'CNY', MONEY.slice(0, 3), '10000000000000000.02');
  checks.upgradedAnalysisCycles = true;
  stage = 'upgradedAtomicCanvas';
  const before = imported.canvases.length, flowIds = cycle.edges.map(edge => edge.id);
  const request = { case_id: caseId, name: CANVAS, flow_ids: flowIds, snapshot: canvasSnapshot(imported.rows) };
  const created = await json(ready, '/api/canvases/from-flows', post(request)); assert.equal(created.added, 3);
  assert.ok(!imported.canvases.some(canvas => canvas.id === String(created.canvas_id)));
  const repeated = await json(ready, '/api/canvases/from-flows', post(request));
  assert.equal(repeated.canvas_id, created.canvas_id); assert.equal(repeated.added, 0);
  assert.equal((await json(ready, `/api/canvases?case_id=${caseId}`)).length, before + 1);
  const graph = await json(ready, `/api/graph?case_id=${caseId}&canvas_id=${created.canvas_id}`);
  assert.deepEqual(graph.tracked_ids.map(String).sort(), flowIds.map(String).sort());
  checks.upgradedAtomicCanvas = true; return { checks, canvasId:String(created.canvas_id) };
}

// A prior library is never the new client's default. Only the disposable compatibility
// copy is opened with the newer reader. The installed client creates its own data-v2.
function fixtureRuns(userRoot, fixture, mode) {
  const prior = path.join(userRoot, 'data'), current = path.join(userRoot, 'data-v2');
  switch (mode) {
    case 'seed': return [{ mode:'seed', fixture, dataDir:prior, prior:true }];
    case 'seed-current': return [{ mode:'seed', fixture, dataDir:current }];
    case 'verify': return [{ mode, fixture, dataDir:current }];
    case 'verify-upgrade': return [
      { mode:'verify', fixture, dataDir:path.join(fixture, 'prior-copy') },
      { mode:'verify', fixture:path.join(fixture, 'current'), dataDir:current, packageFixture:fixture },
    ];
    default: assert.fail('UNKNOWN_FIXTURE_MODE');
  }
}

// Old DuckDB advances sequence cursors and checkpoints even on an idle launch.
// Bind every persisted table (including case timestamps) before the first old
// GUI. Inspect closed copies only, using the lifecycle's locked Python.
async function priorContents(database) {
  const { stdout } = await promisify(execFile)(PYTHON, ['-I', '-B', '-c', `
import duckdb, hashlib, sys
digest = hashlib.sha256()
with duckdb.connect(sys.argv[1], read_only=True, config={'disabled_optimizers': 'statistics_propagation'}) as db:
    tables = db.execute("select table_name,sql from duckdb_tables() where not internal order by table_name").fetchall()
    assert tables
    for name, ddl in tables:
        rows = db.execute('select * from "' + name.replace('"','""') + '" order by all').fetchall()
        digest.update(repr((name, ddl, rows)).encode())
print(digest.hexdigest())
`, database], { windowsHide:true, timeout:30000, maxBuffer:4096 });
  assert.match(stdout.trim(), /^[a-f0-9]{64}$/);
  return stdout.trim();
}
async function priorLibrary(userRoot, fixture, freeze, relaunch = false) {
  const prior = path.join(userRoot, 'data'), copy = path.join(fixture, 'prior-copy');
  const closed = path.join(fixture, 'closed-prior.sha256');
  for (const dir of [fixture, prior, path.join(prior, 'uploads')]) assert.ok((await fs.lstat(dir)).isDirectory());
  await assert.rejects(fs.lstat(path.join(prior, 'fund.duckdb.wal')), { code:'ENOENT' });
  const stored = JSON.parse(await fs.readFile(path.join(fixture, 'snapshot.json'), 'utf8'));
  assert.equal(digest(await fs.readFile(path.join(fixture, 'legacy.fundcase'))), stored.packageSha256);
  assert.equal(stored.sources.length, 2);
  assert.equal(new Set(stored.sources.map(item => item.sourceId)).size, 2);
  const files = ['fund.duckdb'];
  for (const entry of stored.sources) {
    assert.match(entry.sourceId, /^[0-9a-f]{32}$/);
    assert.equal(entry.relative, `uploads/${entry.sourceId}.csv`);
    files.push(entry.relative);
  }
  if (freeze) {
    if (!relaunch) await assert.rejects(fs.lstat(path.join(userRoot, 'data-v2')), { code:'ENOENT' });
    await fs.mkdir(copy); await fs.mkdir(path.join(copy, 'uploads'));
  }
  for (const [i, relative] of files.entries()) {
    const file = path.join(prior, relative);
    assert.ok((await fs.lstat(file)).isFile());
    const bytes = await fs.readFile(file);
    if (i) assert.equal(digest(bytes), stored.sources[i - 1].sha256);
    else if (!freeze) assert.equal(digest(bytes), await fs.readFile(closed, 'utf8'));
    if (freeze) await fs.writeFile(path.join(copy, relative), bytes, { flag:'wx' });
  }
  if (freeze) {
    const database = path.join(copy, 'fund.duckdb');
    const sha = digest(await fs.readFile(database));
    if (sha !== stored.priorDatabaseSha256) {
      assert.equal(await priorContents(database), stored.priorContentsSha256, 'PRIOR_TABLES_CHANGED');
    }
    if (!relaunch) await assert.rejects(fs.lstat(path.join(userRoot, 'data-v2')), { code:'ENOENT' });
    await fs.writeFile(closed, sha, { flag:'wx' });
  }
}

async function main() {
  assert.equal(process.platform, 'win32'); assert.equal(process.arch, 'x64');
  assert.equal(process.env.GITHUB_ACTIONS, 'true'); assert.ok(Number(process.versions.node.split('.')[0]) >= 22);
  const args = argumentsOf(process.argv.slice(2));
  assert.ok(process.env.APPDATA && path.isAbsolute(process.env.APPDATA));
  const userRoot = path.join(process.env.APPDATA, 'FundsTrace');
  assert.equal(await fs.readFile(path.join(userRoot, 'installer-lifecycle-sentinel.txt'), 'utf8'), SENTINEL);
  assert.equal((await fs.lstat(userRoot)).isSymbolicLink(), false);
  assert.ok(within(os.tmpdir(), args.fixture) && !within(userRoot, args.fixture) && !within(args.installRoot, args.fixture));
  if (['freeze-prior', 'freeze-relaunch', 'check-prior'].includes(args.mode)) {
    stage = 'priorLibraryFiles';
    await priorLibrary(userRoot, args.fixture, args.mode !== 'check-prior', args.mode === 'freeze-relaunch');
    process.stdout.write('{"priorLibraryFiles":true}\n');
    return;
  }
  const results = [];
  for (const run of fixtureRuns(userRoot, args.fixture, args.mode)) {
    results.push(await exercise({ ...run, installRoot:args.installRoot }));
  }
  const [checks, current] = results;
  if (current) {
    assert.deepEqual(current, checks);
    checks.upgradedDefaultLibraryVerified = true;
  }
  process.stdout.write(`${JSON.stringify(checks)}\n`);
}

async function exercise(args) {
  const { dataDir } = args;
  if (args.mode === 'seed') await fs.mkdir(args.fixture);
  assert.equal((await fs.lstat(args.fixture)).isSymbolicLink(), false);
  assert.equal((await fs.lstat(dataDir)).isDirectory(), true);
  if (args.prior) await assert.rejects(fs.lstat(path.join(path.dirname(dataDir), 'data-v2')), { code:'ENOENT' });
  else assert.ok((await fs.lstat(path.join(dataDir, 'fund.duckdb'))).isFile());
  const snapshotFile = path.join(args.fixture, 'snapshot.json');
  const restoredFile = path.join(args.fixture, 'restored.json');
  const packageFile = path.join(args.packageFixture || args.fixture, 'legacy.fundcase');
  const env = Object.fromEntries(Object.entries(process.env).filter(([name]) => !/^(FUND_|FUNDS_TRACE_|PYTHON|NODE_OPTIONS$)/i.test(name)));
  const config = launchConfig({ packaged: true, resourcesPath: path.join(args.installRoot, 'resources'), dataDir, env });
  // Seeding drives the prior release's backend as its own Main did: its bootstrap takes exactly protocol, token,
  // dataDir and synthetic, so the knowledge base's optional paths (added in 0.2.1) stay out of it.
  if (args.prior) delete config.knowledge;
  const owned = []; let current;
  const boot = async () => {
    const instance = {};
    instance.backend = startBackend(config, { spawnProcess: (...values) => {
      const child = spawn(...values);
      instance.exited = new Promise(resolve => {
        child.once('exit', (code, signal) => resolve({ code, signal }));
        child.once('error', () => resolve({ code: null, signal: null }));
      });
      return child;
    } });
    current = instance; owned.push(instance); return instance.backend.ready;
  };
  const stop = async () => {
    await current.backend.stop();
    let timer;
    try {
      const exit = await Promise.race([current.exited, new Promise((_, reject) => {
        timer = setTimeout(() => reject(new Error('EOF_TIMEOUT')), 15000);
      })]);
      assert.deepEqual(exit, { code: 0, signal: null });
    } finally { clearTimeout(timer); }
    await assert.rejects(fetch(`${(await current.backend.ready).origin}/__desktop/health`, { signal: AbortSignal.timeout(10000) }));
  };
  const checks = {};
  try {
    stage = `${args.mode}BackendReady`; let ready = await boot();
    if (args.mode === 'seed') {
      const cases = (await json(ready, '/api/v1/cases')).items;
      assert.deepEqual(cases.map(({ id, name }) => ({ id, name })), [{ id:'1', name:'默认案件' }]);
      await verifyEmptyCase(ready, '1');
      const create = async name => (await json(ready, '/api/v1/cases', post({ name }), 201)).id;
      const emptyCaseId = await create(EMPTY_CASE), caseId = await create(CASE), otherId = await create(OTHER_CASE);
      stage = 'priorPublicImport';
      const source = await upload(ready, caseId), otherSource = await upload(ready, otherId, true);
      const rows = (await json(ready, `/api/v1/cases/${caseId}/flows`)).items;
      assert.deepEqual(facts(rows).map(row => row.amount), MONEY);
      assert.deepEqual((await json(ready, `/api/v1/cases/${caseId}/stats`)).amount_totals, TOTALS);
      checks.priorBackendSeeded = true; checks.priorExactMoneyAndCurrency = true;
      stage = 'priorPublicCanvas';
      await json(ready, '/api/main-accounts', post({ case_id: Number(caseId), account: ACCOUNTS[0], name: NAMES[0] }));
      await json(ready, '/api/account-ids/set', post({ case_id: Number(caseId), account: ACCOUNTS[0], id_no: '000000000000000000' }));
      const canvas = await json(ready, '/api/canvases/save', post({ case_id: Number(caseId), name: CANVAS, snapshot: canvasSnapshot(rows) }));
      const cnyIds = rows.filter(row => row.currency === 'CNY').map(row => row.id);
      for (const canvasId of [0, canvas.canvas_id]) await json(ready, '/api/track', post({ case_id: Number(caseId), canvas_id: canvasId, flow_ids: cnyIds }));
      const stored = { schemaVersion: 1, defaultCase: cases[0], emptyCaseId,
        original: await capture(ready, caseId), isolated: await capture(ready, otherId),
        sources: [{ ...source, caseId }, { ...otherSource, caseId: otherId }] };
      await verifyEmptyCases(ready, stored);
      assert.equal(stored.original.canvases.length, 1); assert.deepEqual(stored.original.defaultTrackedIds, cnyIds.map(String).sort());
      checks.priorCanvasAndTracking = true;
      stage = 'priorPackageExport'; const exported = await bytes(ready, `/api/cases/${caseId}/export`);
      await fs.writeFile(packageFile, exported, { flag: 'wx' }); stored.packageSha256 = digest(exported); checks.priorPackageExported = true;
      await stop();
      stage = 'priorEofReopen'; ready = await boot();
      const links = await verifyOriginal(ready, stored, dataDir);
      await stop();
      stored.priorDatabaseSha256 = digest(await fs.readFile(path.join(dataDir, 'fund.duckdb')));
      if (args.prior) {
        const initial = path.join(args.fixture, 'seed-prior.duckdb');
        await fs.copyFile(path.join(dataDir, 'fund.duckdb'), initial, fs.constants.COPYFILE_EXCL);
        assert.equal(digest(await fs.readFile(initial)), stored.priorDatabaseSha256);
        stored.priorContentsSha256 = await priorContents(initial);
        await verifyClosedOperations(initial, links);
      } else await verifyClosedOperations(path.join(dataDir, 'fund.duckdb'), links);
      checks.priorEofReopened = true;
      await fs.writeFile(snapshotFile, `${JSON.stringify(stored, null, 2)}\n`, { flag: 'wx' });
      await fs.writeFile(restoredFile, '[]\n', { flag:'wx' });
    } else {
      const stored = JSON.parse(await fs.readFile(snapshotFile, 'utf8')); assert.equal(stored.schemaVersion, 1);
      stored.restored = JSON.parse(await fs.readFile(restoredFile, 'utf8'));
      stage = 'upgradedRereadSettled'; await settledRereads(ready, stored); checks.upgradedRereadSettled = true;
      stage = 'upgradedOriginalFacts'; await verifyOriginal(ready, stored, dataDir, true);
      stage = 'previousPackageRestores'; await verifyRestored(ready, stored.restored);
      checks.upgradedFactsUnchanged = true; checks.upgradedCanvasAndTracking = true; checks.upgradedSourceFilesUnchanged = true;
      // Even in the independently seeded current library, import the actual prior export.
      stage = 'legacyPackageImport';
      const legacy = args.packageFixture ? JSON.parse(await fs.readFile(path.join(args.packageFixture, 'snapshot.json'), 'utf8')) : stored;
      const exported = await fs.readFile(packageFile); assert.equal(digest(exported), legacy.packageSha256);
      const body = new FormData(); body.append('file', new Blob([exported]), 'synthetic-prior.fundcase');
      const importedResult = await json(ready, '/api/cases/import', { method: 'POST', body });
      const caseId = String(importedResult.case_id);
      const imported = await capture(ready, caseId);
      assertRestored(imported, restoredExpectation(legacy.original, imported));
      stage = 'upgradedAnalysis';
      const result = await analysis(ready, imported);
      Object.assign(checks, result.checks);
      stored.restored.push(restoredExpectation(legacy.original, imported, result.canvasId));
      await fs.writeFile(restoredFile, `${JSON.stringify(stored.restored)}\n`);
      await verifyRestored(ready, stored.restored);
      await verifyOriginal(ready, stored, dataDir, true); await stop();
      stage = 'upgradedEofReopen'; ready = await boot(); await settledRereads(ready, stored);
      const links = await verifyOriginal(ready, stored, dataDir, true);
      links.push(...await verifyRestored(ready, stored.restored));
      await stop();
      await verifyClosedOperations(path.join(dataDir, 'fund.duckdb'), links);
      checks.legacyPackageRoundTrip = true; checks.upgradedEofReopened = true;
    }
  } finally { for (const instance of owned) await instance.backend.stop(); }
  return checks;
}
if (require.main === module) main().catch(error => {
  // Keep assertion bodies, process diagnostics and local paths out of CI logs.
  const line = String(error.stack || '').match(/upgrade-data-smoke\.cjs:(\d+):/)?.[1] || '0';
  process.stderr.write(`Upgrade data smoke failed at ${stage} line ${line}.\n`); process.exitCode = 1;
});
module.exports = { fixtureCsv, facts, normalizeSnapshot, canvasSnapshot, assertOriginalSnapshot, byTradeNumber, settledRereads,
  fixtureRuns, priorLibrary, priorContents, restoredExpectation, assertRestored, verifyCaseNames, verifyFlowSources,
  assertReceipt, verifyEmptyCases, workbenchCheckpoint, exercise, currentStage: () => stage };
