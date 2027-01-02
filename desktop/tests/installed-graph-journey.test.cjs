'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { fixtureCsv, assertGraph, assertEdgeTypes, assertNoAnnotation, assertAnnotation, assertAnnotationFollow,
  assertWorkspaceRestored, assertAutomaticLeafLabel, assertPartialViewportLabels, assertVisibleAmounts, assertImportCompletion,
  assertAutomaticImportPreview, assertAutomaticImportCompletion, AUTOMATIC_IMPORT_PROBE,
  assertFinderResults, FINDER_PROBE,
  runInstalledGraphJourney, safeJourneyFailure, REQUIRED_CHECKS } = require('./installed-graph-journey.cjs');

function observed() {
  // Independent two-transfer observation with exact decimal strings. The
  // inspector must reject the original defect even if backend counts are right.
  return {
    ready: true,
    accounts: ['SYN-INST-C', 'SYN-INST-A', 'SYN-INST-B'], trackedIds: ['72', '71'],
    edges: [
      { source: 'SYN-INST-B', target: 'SYN-INST-C', ids: ['72'], total: '0.02', cnt: 1,
        amount_totals: [{ currency: 'CNY', amount: '0.02' }] },
      { source: 'SYN-INST-A', target: 'SYN-INST-B', ids: ['71'], total: '12345678901234.01', cnt: 1,
        amount_totals: [{ currency: 'CNY', amount: '12345678901234.01' }] },
    ],
    renderedNodes: ['SYN-INST-C', 'SYN-INST-B', 'SYN-INST-A'].map(id => ({ id, drawnInContainer: true })),
    renderedEdges: [
      { source: 'SYN-INST-A', target: 'SYN-INST-B', ids: ['71'], type: 'quadratic', drawn: true,
        amount_totals: [{ currency: 'CNY', amount: '12345678901234.01' }] },
      { source: 'SYN-INST-B', target: 'SYN-INST-C', ids: ['72'], type: 'quadratic', drawn: true,
        amount_totals: [{ currency: 'CNY', amount: '0.02' }] },
    ],
  };
}

test('installed fixture is three separate chain transfers with exact cents and recognized headers', () => {
  const csv = fixtureCsv();
  assert.ok(csv.startsWith('\uFEFF交易流水号,交易时间,付款户名,付款账号,收款户名,收款账号,交易金额,币种,摘要\r\n'));
  const rows = csv.slice(1).trimEnd().split('\r\n').slice(1).map(line => line.split(','));
  assert.equal(rows.length, 3);
  assert.deepEqual(rows.map(row => [row[3], row[5], row[6]]), [
    ['SYN-INST-A', 'SYN-INST-B', '12345678901234.01'],
    ['SYN-INST-B', 'SYN-INST-C', '0.02'], ['SYN-INST-C', 'SYN-INST-D', '345.67'],
  ]);
});

test('import acceptance requires the visible completed receipt with all three committed transfers', () => {
  const receipt = () => ({ open: true, busy: false, resultVisible: true, commitHidden: true,
    action: '完成', status: '导入完成', steps: ['complete', 'complete', 'complete'],
    summary: '新增 3 笔 · 重复 0 笔 · 跳过 0 行' });
  assert.doesNotThrow(() => assertImportCompletion(receipt()));
  for (const mutate of [
    value => { value.open = false; }, value => { value.busy = true; },
    value => { value.resultVisible = false; }, value => { value.commitHidden = false; },
    value => { value.action = '关闭'; }, value => { value.steps[2] = 'working'; },
    value => { value.summary = '新增 2 笔 · 重复 0 笔 · 跳过 1 行'; },
  ]) {
    const value = receipt(); mutate(value); assert.throws(() => assertImportCompletion(value));
  }
});

// The import opened from the ribbon is the React import: acceptance reads its receipt, source records and the
// visible completion status (see AUTOMATIC_IMPORT_PROBE).
function automaticObservation() {
  return {
    session: { filename: 'synthetic-installed-chain.csv', mode: 'A', stage: 'done',
      mapping: { trade_no: '交易流水号', trade_time: '交易时间', payer_name: '付款户名', payer_account: '付款账号',
        payee_name: '收款户名', payee_account: '收款账号', amount: '交易金额', currency: '币种', summary: '摘要' },
      total: 3, ok: 3, skipped: 0, duplicates: 0, currencyTotals: { CNY: '12345678901579.70' } },
    records: [
      ['SYN-INST-1', '2026-01-01 10:00:00', 'SYN sender 0', 'SYN-INST-A', 'SYN recipient 0', 'SYN-INST-B', '12345678901234.01', 'SYN installed chain first'],
      ['SYN-INST-2', '2026-01-01 10:01:00', 'SYN sender 1', 'SYN-INST-B', 'SYN recipient 1', 'SYN-INST-C', '0.02', 'SYN installed chain second'],
      ['SYN-INST-3', '2026-01-01 10:02:00', 'SYN sender 2', 'SYN-INST-C', 'SYN recipient 2', 'SYN-INST-D', '345.67', 'SYN installed chain third'],
    ].map(([trade_no, trade_time, payer_name, payer_account, payee_name, payee_account, amount, summary], i) => ({
      member: 'table.csv', row: i + 2, record: i + 1, disposition: 'imported', flow: String(71 + i),
      saved: { trade_no, trade_time, payer_name, payer_account, payee_name, payee_account, amount, currency: 'CNY', summary,
        source_member: 'table.csv', source_row: i + 2, source_record_no: i + 1 } })),
    receipt: { mounted: true, complete: true, title: '自动处理完成', done: true,
      summary: '已保存 3 条记录 · 新增流水记录 3 条 · 重复 0 条 · 未计入资金流水 0 条 · 导入时已配对冲正/撤销 0 条（双方均不计有效资金） · 无资金变动 0 条 · 非交易记录 0 条 · 辅助资料 0 条' },
  };
}

test('automatic acceptance checks the automatic reading, exact mapping, counts, total and every source record', () => {
  const value = automaticObservation(), before = structuredClone(value);
  assertAutomaticImportPreview(value); assertAutomaticImportCompletion(value.receipt);
  assert.deepEqual(value, before);
  assert.throws(() => assertImportCompletion(value.receipt));
});

for (const [name, mutate] of [
  ['no session', value => { value.session = null; }],
  ['another file', value => { value.session.filename = 'other.csv'; }],
  ['manual mode', value => { value.session.mode = 'B'; }],
  ['unfinished', value => { value.session.stage = 'preview'; }],
  ['wrong total', value => { value.session.total = 4; }],
  ['unaccepted record', value => { value.session.ok = 2; }],
  ['skipped record', value => { value.session.skipped = 1; }],
  ['duplicate', value => { value.session.duplicates = 1; }],
  ['lost total cents', value => { value.session.currencyTotals.CNY = '12345678901579.71'; }],
  ['numeric total', value => { value.session.currencyTotals.CNY = 12345678901579.7; }],
  ['extra currency', value => { value.session.currencyTotals.USD = '0.00'; }],
  ['missing record', value => { value.records.pop(); }],
  ['extra record', value => { value.records.push(structuredClone(value.records[0])); }],
]) test(`automatic preview rejects ${name}`, () => {
  const value = automaticObservation(); mutate(value);
  assert.throws(() => assertAutomaticImportPreview(value));
});

test('all nine automatic mappings must be exact and complete', () => {
  for (const field of Object.keys(automaticObservation().session.mapping)) {
    for (const remove of [false, true]) {
      const value = automaticObservation();
      if (remove) delete value.session.mapping[field]; else value.session.mapping[field] = 'Wrong source column';
      assert.throws(() => assertAutomaticImportPreview(value), `${field}: ${remove ? 'missing' : 'wrong'}`);
    }
  }
  const extra = automaticObservation(); extra.session.mapping.extra = '金额';
  assert.throws(() => assertAutomaticImportPreview(extra));
});

for (const [field, wrong] of [
  ['trade_no', 'SYN-INST-WRONG'], ['trade_time', '2026-01-02 10:00:00'],
  ['payer_name', 'Wrong payer'], ['payer_account', 'SYN-INST-Z'],
  ['payee_name', 'Wrong payee'], ['payee_account', 'SYN-INST-Z'],
  ['amount', '0.03'], ['currency', 'USD'], ['summary', 'Wrong summary'],
  ['source_member', 'other.csv'], ['source_row', 99], ['source_record_no', 99],
]) test(`automatic preview checks the saved ${field} of every transaction`, () => {
  for (let i = 0; i < 3; i++) {
    const value = automaticObservation(); value.records[i].saved[field] = wrong;
    assert.throws(() => assertAutomaticImportPreview(value), `record ${i + 1}`);
    const missing = automaticObservation(); delete missing.records[i].saved[field];
    assert.throws(() => assertAutomaticImportPreview(missing), `record ${i + 1} missing`);
  }
});

test('numeric amounts, string source indices, a missing transaction and reversed roles cannot pass automatic acceptance', () => {
  for (let i = 0; i < 3; i++) {
    for (const [field, wrong] of [['amount', [12345678901234.01, 0.02, 345.67][i]], ['source_row', String(i + 2)], ['source_record_no', String(i + 1)]]) {
      const value = automaticObservation(); value.records[i].saved[field] = wrong;
      assert.throws(() => assertAutomaticImportPreview(value), field);
    }
    for (const flow of [null, '0', 71 + i]) { const value = automaticObservation(); value.records[i].flow = flow; assert.throws(() => assertAutomaticImportPreview(value), String(flow)); }
    const unsaved = automaticObservation(); unsaved.records[i].saved = null; assert.throws(() => assertAutomaticImportPreview(unsaved));
    const value = automaticObservation(), row = value.records[i].saved;
    [row.payer_account, row.payee_account] = [row.payee_account, row.payer_account];
    [row.payer_name, row.payee_name] = [row.payee_name, row.payer_name];
    assert.throws(() => assertAutomaticImportPreview(value), 'reversed roles');
  }
});

for (const [field, wrong] of [['member', 'other.csv'], ['row', 99], ['record', 99], ['disposition', 'excluded']])
  test(`automatic preview traces ${field} on every saved record`, () => {
    for (let i = 0; i < 3; i++) {
      const value = automaticObservation(); value.records[i][field] = wrong;
      assert.throws(() => assertAutomaticImportPreview(value), `record ${i + 1}`);
      if (field === 'row' || field === 'record') {
        const text = automaticObservation(); text.records[i][field] = String(text.records[i][field]);
        assert.throws(() => assertAutomaticImportPreview(text), `string ${field}`);
      }
    }
  });

for (const [name, mutate] of [
  ['no import view', value => { value.mounted = false; }], ['not complete', value => { value.complete = false; }],
  ['wrong title', value => { value.title = '流水已写入当前案件'; }], ['missing title', value => { delete value.title; }],
  ['no 完成', value => { value.done = false; }],
  ['missing receipt summary', value => { delete value.summary; }],
  ['manual receipt summary', value => { value.summary = '新增 3 笔 · 重复 0 笔 · 跳过 0 行'; }],
]) test(`automatic completion rejects ${name}`, () => {
  const receipt = automaticObservation().receipt; mutate(receipt);
  assert.throws(() => assertAutomaticImportCompletion(receipt));
});

test('automatic completion requires every exact saved, added and disposition count', () => {
  for (const [from, to] of [['已保存 3 条记录', '已保存 2 条记录'], ['新增流水记录 3 条', '新增流水记录 2 条'],
    ['重复 0 条', '重复 1 条'], ['未计入资金流水 0 条', '未计入资金流水 1 条'],
    ['导入时已配对冲正/撤销 0 条', '导入时已配对冲正/撤销 1 条'], ['无资金变动 0 条', '无资金变动 1 条'],
    ['非交易记录 0 条', '非交易记录 1 条'], ['辅助资料 0 条', '辅助资料 1 条']]) {
    const receipt = automaticObservation().receipt; receipt.summary = receipt.summary.replace(from, to);
    assert.throws(() => assertAutomaticImportCompletion(receipt), from);
  }
});

test('automatic probe only reads the import view and the case\'s own receipts, the newest for the fixture file', async () => {
  const value = automaticObservation(), requested = [];
  const session = (created, extra = {}) => ({ filename: 'synthetic-installed-chain.csv', mode: 'A', stage: 'done', created_at: created,
    mapping: value.session.mapping, result: { total: 3, ok: 3, skipped: 0, rows_dup: 0, source_id: 'SYN-SRC',
      table_summary: { currency_totals: { CNY: '12345678901579.70' } } }, ...extra });
  const fetch = async (url, init) => {
    requested.push(url); assert.equal(init?.method, undefined, 'reads only');
    const body = url.endsWith('/imports') ? { items: [session('2026-01-01T00:00:00Z', { mode: 'B' }), session('2026-01-02T00:00:00Z'),
      { ...session('2026-01-03T00:00:00Z'), filename: 'other.csv' }] }
      : { items: value.records.map(item => ({ member_path: item.member, source_row: item.row, record_no: item.record, disposition: item.disposition,
        flow_id: item.flow, preview: { ...item.saved, trade_time_basis: 'unqualified', balance: null } })) };
    return { ok: true, json: async () => body };
  };
  const status = { querySelector: selector => ({ textContent: selector === 'span' ? value.receipt.title : value.receipt.summary }) };
  const mount = { querySelector: selector => selector.includes('导入完成') ? status : null,
    querySelectorAll: () => [{ textContent: ' 完成 ', disabled: false }] };
  const document = { querySelector: selector => selector === '.ft-import-mount' ? mount : null };
  const probe = () => new Function('state', 'document', 'fetch', '"use strict"; return ' + AUTOMATIC_IMPORT_PROBE)({ caseId: 7 }, document, fetch);
  const result = await probe();
  assert.deepEqual(result, value);
  assert.deepEqual(requested, ['/api/v1/cases/7/imports', '/api/v1/cases/7/imports/SYN-SRC/records?page=1&include_preview=true']);
  mount.querySelector = () => null; assert.throws(() => assertAutomaticImportCompletion(null));
  const unfinished = await probe(); assert.throws(() => assertAutomaticImportCompletion(unfinished.receipt));
});

for (const pendingReads of [0, 2]) test(`automatic journey waits for completion with ${pendingReads} pending reads and never submits again`, async () => {
  const finished = automaticObservation(), stop = new Error('SYN stop before unchanged graph checks');
  const checks = [], waits = [], clicked = [], files = [], selectors = []; let remaining = pendingReads, closed = false, reachedStop = false;
  const evaluate = async expression => {
    if (expression === AUTOMATIC_IMPORT_PROBE) {
      const value = structuredClone(finished);
      if (remaining-- > 0) { value.receipt.complete = false; value.session = null; }
      return value;
    }
    if (expression.includes('return summaries.map')) return ['71', '72', '73'];
    if (expression.includes("!document.querySelector('.ft-import-mount')")) return closed;
    if (expression.includes('requestAnimationFrame') || expression.includes('typeof FundsGraphSelection')
        || expression.includes('input[aria-label="选择流水文件"]') || expression.includes('state.lastGraph.nodes.length')) return true;
    assert.fail('Unexpected CSV journey observation');
  };
  const cdp = { send: async (method, params) => {
    if (method === 'DOM.getDocument') return { root: { nodeId: 1 } };
    if (method === 'DOM.querySelector') { selectors.push(params.selector); return { nodeId: 2 }; }
    if (method === 'DOM.setFileInputFiles') { files.push(params.files[0]); assert.equal(fs.readFileSync(params.files[0], 'utf8'), fixtureCsv()); }
    else assert.equal(method, 'Emulation.setDeviceMetricsOverride');
    return {};
  } };
  await assert.rejects(runInstalledGraphJourney({ cdp, page: { sessionId: 'SYN' }, evaluate,
    clickElement: async expression => {
      clicked.push(expression);
      if (expression.includes("=== '完成'")) closed = true;
    }, until: async (predicate, timeout) => {
      waits.push({ timeout, closed });
      for (let attempt = 0; attempt < 5; attempt++) if (await predicate()) return true;
      assert.fail('CSV completion did not settle');
    }, check: async (name, action) => {
      if (name === 'installedQueryExact') { reachedStop = true; throw stop; }
      checks.push(name); await action();
    } }), error => reachedStop && error.message === 'INSTALLED_GRAPH_JOURNEY_FAILED'
      && safeJourneyFailure(error)?.step === 'csv-verify' && safeJourneyFailure(error)?.kind === 'runtime');
  assert.deepEqual(checks, ['installedGraphModulesLoaded', 'installedCsvPreviewMapping', 'installedCsvCommittedExact']);
  assert.equal(waits.filter(value => value.timeout === 45000 && !value.closed).length, 1);
  assert.deepEqual(selectors, ['.ft-import-mount input[aria-label="选择流水文件"]']);
  assert.equal(files.length, 1); assert.equal(fs.existsSync(path.dirname(files[0])), false);
  assert.equal(clicked.filter(value => value.includes("=== '完成'")).length, 1, 'closed once with 完成; nothing else submitted');
  assert.equal(clicked.length, 2, 'the ribbon import and 完成 only');
});

function finderObservation(accounts = ['SYN-INST-A', 'SYN-INST-B']) {
  return { finder: { open: true, searched: true, query: 'SYN-INST-', pending: false, error: '', busy: '',
    resultTotal: accounts.length, visibleCount: accounts.length, results: accounts.map(account => ({ account })) },
    open: true, inputValue: 'SYN-INST-', countVisible: true,
    countText: `匹配结果 · ${accounts.length} 个`, allEnabled: true };
}

test('finder accepts exact two, three, four and visible-subset accounts in any order without mutation', () => {
  for (const accounts of [['SYN-INST-A', 'SYN-INST-B'], ['SYN-INST-A', 'SYN-INST-B', 'SYN-INST-C'],
    ['SYN-INST-A', 'SYN-INST-B', 'SYN-INST-C', 'SYN-INST-D'], ['SYN-INST-A', 'SYN-INST-C']]) {
    const visible = Object.freeze([...accounts]), value = finderObservation([...accounts].reverse());
    const before = structuredClone(value);
    Object.freeze(value.finder.results); Object.freeze(value.finder); Object.freeze(value);
    assertFinderResults(value, visible);
    assert.deepEqual(value, before); assert.deepEqual(visible, accounts);
  }
});

for (const [name, change] of [
  ['closed DOM panel', value => { value.open = false; }],
  ['missing controller', value => { value.finder = null; }],
  ['closed controller', value => { value.finder.open = false; }],
  ['unsearched query', value => { value.finder.searched = false; }],
  ['stale controller query', value => { value.finder.query = 'SYN-INST-A'; }],
  ['stale input', value => { value.inputValue = 'SYN-INST-A'; }],
  ['pending query', value => { value.finder.pending = true; }],
  ['controller error', value => { value.finder.error = 'Synthetic error'; }],
  ['blocked controller', value => { value.finder.busy = 'Synthetic busy'; }],
  ['wrong total', value => { value.finder.resultTotal = 3; }],
  ['string total', value => { value.finder.resultTotal = '2'; }],
  ['wrong visible count', value => { value.finder.visibleCount = 1; }],
  ['missing results', value => { delete value.finder.results; }],
  ['nonarray results', value => { value.finder.results = { account: 'SYN-INST-A' }; }],
  ['same-count wrong account', value => { value.finder.results[1].account = 'SYN-INST-Z'; }],
  ['duplicate account', value => { value.finder.results[1].account = 'SYN-INST-A'; }],
  ['missing account', value => { delete value.finder.results[1].account; }],
  ['numeric account', value => { value.finder.results[1].account = 2; }],
  ['empty account', value => { value.finder.results[1].account = ''; }],
  ['null result', value => { value.finder.results[1] = null; }],
  ['fewer results', value => { value.finder.results.pop(); }],
  ['more results', value => { value.finder.results.push({ account: 'SYN-INST-C' }); }],
  ['hidden count', value => { value.countVisible = false; }],
  ['wrong count label', value => { value.countText = '匹配结果 · 3 个'; }],
  ['missing count label', value => { delete value.countText; }],
  ['disabled locate button', value => { value.allEnabled = false; }],
  ['missing locate button', value => { delete value.allEnabled; }],
]) test(`finder result acceptance rejects ${name}`, () => {
  const value = finderObservation(); change(value);
  assert.throws(() => assertFinderResults(value, ['SYN-INST-A', 'SYN-INST-B']));
});

test('finder does not normalize duplicated results or substitute the full tracked graph for the visible subset', () => {
  assert.throws(() => assertFinderResults(finderObservation(['SYN-INST-A', 'SYN-INST-A']), ['SYN-INST-A', 'SYN-INST-A']));
  assert.throws(() => assertFinderResults(finderObservation(['SYN-INST-A', 'SYN-INST-B', 'SYN-INST-C']), ['SYN-INST-A', 'SYN-INST-B']));
});

test('finder probe reads controller plus real panel, input, result count and locate button without requiring candidates', () => {
  const expected = finderObservation(), before = structuredClone(expected);
  const node = properties => ({ hidden: false, getClientRects: () => [{}],
    getBoundingClientRect: () => ({ width: 240, height: 24 }),
    style: { display: 'block', visibility: 'visible', opacity: '1' }, ...properties });
  const nodes = {
    '#findNodePopover': node({}), '#graphFindInput': node({ value: 'SYN-INST-', expanded: 'false' }),
    '#graphFindCount': node({ textContent: '匹配结果 · 2 个' }), '#btnGraphFindAll': node({ disabled: false }),
  };
  const window = { FundsNodeFinderActions: { getState: () => expected.finder } };
  const document = { querySelector: selector => nodes[selector] || null };
  const probe = () => new Function('window', 'document', 'getComputedStyle', '"use strict"; return ' + FINDER_PROBE)
    (window, document, value => value.style);
  const result = probe(); assert.deepEqual(result, expected);
  assertFinderResults(result, ['SYN-INST-B', 'SYN-INST-A']); assert.deepEqual(expected, before);
  for (const selector of Object.keys(nodes)) {
    const original = nodes[selector]; delete nodes[selector];
    assert.throws(() => assertFinderResults(probe(), ['SYN-INST-A', 'SYN-INST-B']), selector);
    nodes[selector] = original;
  }
  delete window.FundsNodeFinderActions;
  assert.throws(() => assertFinderResults(probe(), ['SYN-INST-A', 'SYN-INST-B']));
  window.FundsNodeFinderActions = { getState: () => expected.finder };
  for (const change of [value => { value.hidden = true; }, value => { value.getClientRects = () => []; },
    value => { value.getBoundingClientRect = () => ({ width: 0, height: 0 }); },
    value => { value.style.display = 'none'; }, value => { value.style.visibility = 'hidden'; },
    value => { value.style.opacity = '0'; }]) {
    const original = nodes['#graphFindCount']; nodes['#graphFindCount'] = node({ textContent: '匹配结果 · 2 个' });
    change(nodes['#graphFindCount']);
    assert.throws(() => assertFinderResults(probe(), ['SYN-INST-A', 'SYN-INST-B']));
    nodes['#graphFindCount'] = original;
  }
  nodes['#btnGraphFindAll'].disabled = true;
  assert.throws(() => assertFinderResults(probe(), ['SYN-INST-A', 'SYN-INST-B']));
});

test('graph acceptance compares IDs, endpoints and full decimal amounts', () => {
  assert.doesNotThrow(() => assertGraph(observed(), ['71', '72', '73'], 2));
  for (const mutate of [
    snapshot => { snapshot.edges[1].total = '12345678901234.00'; },
    snapshot => { snapshot.edges[0].amount_totals[0].amount = 0.02; },
    snapshot => { snapshot.edges[0].ids = ['71']; },
    snapshot => { snapshot.trackedIds = ['71', '71']; },
    snapshot => { snapshot.renderedEdges[1].amount_totals[0].currency = 'USD'; },
  ]) {
    const snapshot = observed(); mutate(snapshot);
    assert.throws(() => assertGraph(snapshot, ['71', '72', '73'], 2));
  }
});

test('original false tracked state fails when new G6 node or edge is missing', () => {
  const missingNode = observed(); missingNode.renderedNodes.pop();
  assert.throws(() => assertGraph(missingNode, ['71', '72', '73'], 2));
  const missingEdge = observed(); missingEdge.renderedEdges.pop();
  assert.throws(() => assertGraph(missingEdge, ['71', '72', '73'], 2));
});

test('rendered item presence alone does not pass an offscreen or hidden drawing', () => {
  const offscreen = observed(); offscreen.renderedNodes[0].drawnInContainer = false;
  assert.throws(() => assertGraph(offscreen, ['71', '72', '73'], 2));
  const hidden = observed(); hidden.renderedEdges[0].drawn = false;
  assert.throws(() => assertGraph(hidden, ['71', '72', '73'], 2));
  const loading = observed(); loading.ready = false;
  assert.throws(() => assertGraph(loading, ['71', '72', '73'], 2));
});

test('automatic leaf label acceptance rejects missing, hidden, hovered and colliding labels', () => {
  function snapshot() {
    const value = observed();
    value.viewport = { width: 900, height: 600 };
    value.labelContext = { mode: 'auto', selectedIds: [], previewIds: [], selectedAccount: null,
      hoveredAccount: null, selectedEdge: null, exportDepth: 0 };
    Object.assign(value.renderedNodes[0], { fundsLabel: 'SYN recipient 1\nSYN-INST-C',
      label: 'SYN recipient 1\nSYN-INST-C', bodyBounds: { minX: 400, minY: 100, maxX: 440, maxY: 140 },
      labelShape: { text: 'SYN recipient 1\nSYN-INST-C', drawn: true,
        bounds: { minX: 390, minY: 150, maxX: 450, maxY: 180 } } });
    return value;
  }
  assert.doesNotThrow(() => assertAutomaticLeafLabel(snapshot(), 'SYN-INST-C'));
  for (const mutate of [
    value => { value.renderedNodes[0].label = undefined; },
    value => { value.renderedNodes[0].labelShape = null; },
    value => { value.renderedNodes[0].labelShape.drawn = false; },
    value => { value.renderedNodes[0].labelShape.text = 'truncated label'; },
    value => { value.renderedNodes[0].labelShape.bounds.maxX = 901; },
    value => { value.renderedNodes[0].bodyBounds.maxY = 160; },
    value => { value.renderedEdges[0].labelBounds = { minX: 430, minY: 150, maxX: 480, maxY: 170 }; },
    value => { value.labelContext.mode = 'all'; },
    value => { value.labelContext.hoveredAccount = 'SYN-INST-C'; },
    value => { value.labelContext.selectedIds = ['SYN-INST-C']; },
    value => { value.labelContext.previewIds = ['SYN-INST-C']; },
  ]) {
    const value = snapshot(); mutate(value);
    assert.throws(() => assertAutomaticLeafLabel(value, 'SYN-INST-C'));
  }
});

test('neighborhood may hide an endpoint while retaining the full graph and exact tracked facts', () => {
  const snapshot = observed();
  snapshot.renderedNodes = snapshot.renderedNodes.filter(node => node.id !== 'SYN-INST-C');
  snapshot.renderedEdges.pop();
  assert.doesNotThrow(() => assertGraph(snapshot, ['71', '72', '73'], 2, ['SYN-INST-A', 'SYN-INST-B']));
  snapshot.accounts.pop();
  assert.throws(() => assertGraph(snapshot, ['71', '72', '73'], 2, ['SYN-INST-A', 'SYN-INST-B']));
});

test('partial viewport acceptance requires settled unforced labels on every retained chain node', () => {
  function snapshot() {
    const value = observed();
    value.viewport = { width: 900, height: 600 };
    value.labelContext = { mode: 'auto', selectedIds: [], previewIds: [], selectedAccount: null,
      hoveredAccount: null, selectedEdge: null, exportDepth: 0 };
    value.labelsSettled = true; value.clipFull = false; value.clipNodeIds = ['SYN-INST-B','SYN-INST-C'];
    for (const [index,id] of ['SYN-INST-B','SYN-INST-C'].entries()) {
      const x = 100 + 300 * index, text = `SYN account ${id}`;
      Object.assign(value.renderedNodes.find(node => node.id === id), { fundsLabel: text, label: text,
        bodyBounds: { minX: x, minY: 100, maxX: x + 40, maxY: 140 },
        labelShape: { text, drawn: true, bounds: { minX: x - 20, minY: 150, maxX: x + 60, maxY: 180 } } });
    }
    const text = 'SYN sender 0\nSYN-INST-A';
    Object.assign(value.renderedNodes.find(node => node.id === 'SYN-INST-A'), {
      drawnInContainer: false, clipped: true, groupVisible: false, label: text, fundsLabel: text,
      labelShape: { text, drawn: false, bounds: { minX: -300, minY: 150, maxX: -140, maxY: 180 } },
      bodyBounds: { minX: -240, minY: 100, maxX: -200, maxY: 140 } });
    return value;
  }
  assert.doesNotThrow(() => assertPartialViewportLabels(snapshot(), ['71','72','73']));
  for (const mutate of [
    value => { for (const node of value.renderedNodes) { node.label = undefined; node.labelShape = null; } },
    value => { value.renderedNodes.find(node => node.id === 'SYN-INST-B').labelShape.drawn = false; },
    value => { value.clipNodeIds.push('SYN-INST-A'); },
    value => { value.clipFull = true; },
    value => { value.renderedNodes.find(node => node.id === 'SYN-INST-A').drawnInContainer = true; },
    value => { value.renderedNodes.find(node => node.id === 'SYN-INST-A').groupVisible = true; },
    value => { value.renderedNodes.find(node => node.id === 'SYN-INST-A').clipped = false; },
    value => { value.renderedNodes.find(node => node.id === 'SYN-INST-A').label = undefined; },
    value => { value.renderedNodes.find(node => node.id === 'SYN-INST-A').labelShape.drawn = true; },
    value => { value.renderedNodes.find(node => node.id === 'SYN-INST-A').labelShape.bounds.maxX = 8; },
    value => { value.renderedNodes.find(node => node.id === 'SYN-INST-A').labelShape.text = 'SYN-INST-A'; },
    value => { value.renderedNodes.find(node => node.id === 'SYN-INST-A').bodyBounds.maxX = 20; },
    value => { value.renderedNodes.find(node => node.id === 'SYN-INST-C').bodyBounds.minX = -1; },
    value => { value.labelsSettled = false; },
    value => { value.labelContext.hoveredAccount = 'SYN-INST-A'; },
    value => { value.edges[1].total = '12345678901234.00'; },
  ]) {
    const value = snapshot(); mutate(value);
    assert.throws(() => assertPartialViewportLabels(value, ['71','72','73']));
  }
});

test('an exact graph total cannot conceal a missing, clipped or rounded relationship label', () => {
  const snapshot = observed();
  snapshot.viewport = { width: 900, height: 600 };
  for (const [i, text] of ['¥12,345,678,901,234.01\n1笔', '¥0.02\n1笔'].entries()) {
    Object.assign(snapshot.renderedEdges[i], { fundsLabel: text, labelShape: { text, drawn: true },
      labelBounds: { minX: 100 + i * 360, maxX: 350 + i * 360, minY: 200, maxY: 260 } });
  }
  assert.doesNotThrow(() => assertVisibleAmounts(snapshot));
  assert.throws(() => assertVisibleAmounts(snapshot, true));
  const seeded = structuredClone(snapshot);
  for (const [i, text] of ['CNY 12,345,678,901,234.01\n1笔\nSYN installed chain first\n2026-01-01 10:00:00',
    'CNY 0.02\n1笔\nSYN installed chain second\n2026-01-01 10:01:00'].entries()) {
    seeded.renderedEdges[i].fundsLabel = seeded.renderedEdges[i].labelShape.text = text;
  }
  assert.doesNotThrow(() => assertVisibleAmounts(seeded, true));
  assert.throws(() => assertVisibleAmounts(seeded));
  for (const field of ['CNY ', '0.02', '1笔', 'SYN installed chain second', '10:01:00']) {
    const variant = structuredClone(seeded);
    const edge = variant.renderedEdges[1];
    edge.fundsLabel = edge.labelShape.text = edge.fundsLabel.replace(field, '');
    assert.throws(() => assertVisibleAmounts(variant, true));
  }
  for (const mutate of [
    value => { value.renderedEdges[0].labelShape.text = '¥12,345,678,901,234.00\n1笔'; },
    value => { value.renderedEdges[1].labelShape.text = '¥0.02'; },
    value => { value.renderedEdges[0].labelShape.drawn = false; },
    value => { value.renderedEdges[1].labelShape = null; },
    value => { value.renderedEdges[0].fundsLabel = ''; },
    value => { value.renderedEdges[1].labelBounds.maxX = 901; },
  ]) {
    const variant = structuredClone(snapshot);
    mutate(variant);
    assert.throws(() => assertVisibleAmounts(variant));
  }
});

test('per-relationship styling rejects changes to another relationship or a missing saved edge', () => {
  const snapshot = observed(); snapshot.renderedEdges[0].type = 'polyline';
  const expected = { 'SYN-INST-A=>SYN-INST-B': 'polyline', 'SYN-INST-B=>SYN-INST-C': 'quadratic' };
  assert.doesNotThrow(() => assertEdgeTypes(snapshot, expected));
  snapshot.renderedEdges[1].type = 'polyline';
  assert.throws(() => assertEdgeTypes(snapshot, expected), 'an old global style change must fail the selected-edge check');
  snapshot.renderedEdges[1].type = 'quadratic'; snapshot.renderedEdges.pop();
  assert.throws(() => assertEdgeTypes(snapshot, expected));
});

function annotationObserved() {
  const value = observed();
  value.viewport = { width: 900, height: 600 };
  value.camera = [1.5,0,0,0,1.5,0,100,50,1];
  for (const [id,x] of [['SYN-INST-A',-60], ['SYN-INST-B',120], ['SYN-INST-C',280]]) {
    Object.assign(value.renderedNodes.find(node => node.id === id), { x, y: 30 });
  }
  value.annotations = [{ id: 'SYN-INST-C', text: 'SYN installed note\nVerified exact cents',
    anchor: 'above', dx: 24, dy: -12, size: 16, fontFamily: 'Microsoft YaHei', color: '#e3a12b' }];
  value.renderedAnnotations = [{ id: 'SYN-INST-C', type: 'text', text: 'SYN installed note\nVerified exact cents',
    fill: '#e3a12b', fontSize: 16, fontFamily: 'Microsoft YaHei', textAlign: 'center', textBaseline: 'bottom',
    x: 24, y: -42, drawn: true, bounds: { minX: 430, minY: 25, maxX: 610, maxY: 70 } }];
  return value;
}
const expectedAnnotation = Object.freeze({ id: 'SYN-INST-C', text: 'SYN installed note\nVerified exact cents',
  anchor: 'above', dx: 24, dy: -12, size: 16, fontFamily: 'Microsoft YaHei', color: '#e3a12b' });

test('annotation acceptance requires the complete saved note and its actual visible G6 text shape', () => {
  assert.doesNotThrow(() => assertAnnotation(annotationObserved(), expectedAnnotation));
  for (const mutate of [
    value => { value.annotations[0].text = 'SYN installed note'; },
    value => { value.annotations[0].anchor = 'below'; },
    value => { value.annotations[0].dx = 0; }, value => { value.annotations[0].dy = 0; },
    value => { value.annotations[0].color = '#000000'; }, value => { value.annotations[0].size = 13; },
    value => { value.annotations[0].fontFamily = 'Arial'; },
    value => { value.renderedAnnotations = []; },
    value => { value.renderedAnnotations.push({ ...value.renderedAnnotations[0] }); },
    value => { value.renderedAnnotations[0].id = 'SYN-INST-B'; },
    value => { value.renderedAnnotations[0].type = 'rect'; },
    value => { value.renderedAnnotations[0].text = 'SYN installed note'; },
    value => { value.renderedAnnotations[0].fill = '#000000'; },
    value => { value.renderedAnnotations[0].fontSize = 13; },
    value => { value.renderedAnnotations[0].fontFamily = 'Arial'; },
    value => { value.renderedAnnotations[0].textBaseline = 'top'; },
    value => { value.renderedAnnotations[0].x = 0; },
    value => { value.renderedAnnotations[0].drawn = false; },
    value => { value.renderedAnnotations[0].bounds = null; },
    value => { value.renderedAnnotations[0].bounds.maxY = 25; },
    value => { value.renderedAnnotations[0].bounds.minX = 1000; value.renderedAnnotations[0].bounds.maxX = 1200; },
    value => { value.ready = false; },
  ]) {
    const value = annotationObserved(); mutate(value);
    assert.throws(() => assertAnnotation(value, expectedAnnotation));
  }
});

test('annotation undo or an empty isolated case must clear both presentation data and rendered text', () => {
  const cleared = { ready: true, annotations: [], renderedAnnotations: [] };
  assert.doesNotThrow(() => assertNoAnnotation(cleared));
  assert.throws(() => assertNoAnnotation({ ...cleared, annotations: annotationObserved().annotations }));
  assert.throws(() => assertNoAnnotation({ ...cleared, renderedAnnotations: annotationObserved().renderedAnnotations }));
  assert.throws(() => assertNoAnnotation({ ...cleared, ready: false }));
});

test('returning to a default or named canvas requires its retained scope, annotation, geometry, style and exact facts', () => {
  for (const canvas of [{ canvasId: '0', canvasName: '默认画布' },
    { canvasId: '9', canvasName: 'SYN named canvas' }]) {
    const before = annotationObserved();
    before.binding = { caseId: '7', caseName: 'SYN retained case', ...canvas };
    before.renderedEdges[0].type = 'line';
    assert.doesNotThrow(() => assertWorkspaceRestored(structuredClone(before), before,
      ['71', '72', '73'], 2, expectedAnnotation));
    for (const mutate of [
      value => { value.binding.caseId = '8'; },
      value => { value.binding.caseName = 'SYN other case'; },
      value => { value.binding.canvasId = canvas.canvasId === '0' ? '9' : '0'; },
      value => { value.binding.canvasName = 'SYN other canvas'; },
      value => { delete value.binding; },
      value => { value.annotations = []; value.renderedAnnotations = []; },
      value => { value.annotations[0].dx = 0; },
      value => { value.renderedNodes[0].x += 1; },
      value => { value.renderedEdges[0].type = 'polyline'; },
      value => { value.edges[1].total = '12345678901234.00'; },
      value => { value.trackedIds.pop(); },
      value => { value.renderedNodes.pop(); },
    ]) {
      const after = structuredClone(before); mutate(after);
      assert.throws(() => assertWorkspaceRestored(after, before, ['71', '72', '73'], 2, expectedAnnotation));
    }
  }
});

test('moving one annotated node translates its actual shape without changing offset, siblings or exact facts', () => {
  function moved() {
    const value = annotationObserved();
    Object.assign(value.renderedNodes.find(node => node.id === 'SYN-INST-C'), { x: 312, y: 54 });
    value.renderedAnnotations[0].bounds = { minX: 478, minY: 61, maxX: 658, maxY: 106 };
    return value;
  }
  assert.doesNotThrow(() => assertAnnotationFollow(annotationObserved(), moved(), expectedAnnotation));
  assertGraph(moved(), ['71','72','73'], 2);
  for (const mutate of [
    value => { Object.assign(value.renderedNodes.find(node => node.id === 'SYN-INST-C'), { x: 280, y: 30 }); },
    value => { value.renderedNodes.find(node => node.id === 'SYN-INST-B').x += 32; },
    value => { value.camera[6] += 48; },
    value => { value.renderedAnnotations[0].y += 24; },
    value => { value.renderedAnnotations[0].bounds = { minX: 430, minY: 25, maxX: 610, maxY: 70 }; },
    value => { value.renderedAnnotations[0].bounds.maxX += 3; },
  ]) {
    const value = moved(); mutate(value);
    assert.throws(() => assertAnnotationFollow(annotationObserved(), value, expectedAnnotation));
  }
  const lostCents = moved(); lostCents.edges[1].total = '12345678901234.00';
  assert.throws(() => assertGraph(lostCents, ['71','72','73'], 2));
});

test('installed journey reports fixed, distinct mandatory behavior checks', () => {
  assert.equal(new Set(REQUIRED_CHECKS).size, 20);
  assert.ok(REQUIRED_CHECKS.includes('installedKeyboardUndoRedoOutsideGraph'));
  assert.ok(REQUIRED_CHECKS.includes('installedSecondTrackVisible'));
  assert.ok(REQUIRED_CHECKS.includes('installedAutomaticNodeLabelRecovery'));
  assert.ok(REQUIRED_CHECKS.includes('installedPartialViewportNodeLabels'));
  assert.ok(REQUIRED_CHECKS.includes('installedNeighborhoodTrackVisible'));
  assert.ok(REQUIRED_CHECKS.includes('installedCanvasSaveRestoreTypes'));
  for (const name of ['installedAnnotationDialogSave', 'installedAnnotationUndoRedo', 'installedAnnotationOffsetDrag',
    'installedAnnotationNodeFollow', 'installedCanvasSaveRestoreAnnotation']) assert.ok(REQUIRED_CHECKS.includes(name));
  assert.ok(REQUIRED_CHECKS.every(name => /^installed[A-Z][A-Za-z]+$/.test(name)));
});

test('failure diagnostics retain only known step and failure enums', () => {
  const error = new Error('private URL and business content must not leave the helper');
  error.installedGraphDiagnostic = { step: 'canvas-submit', kind: 'timeout', payload: error.message };
  assert.deepEqual(safeJourneyFailure(error), { step: 'canvas-submit', kind: 'timeout' });
  assert.deepEqual(safeJourneyFailure({ installedGraphDiagnostic: { step: 'node-label-pan-return', kind: 'assertion' } }),
    { step: 'node-label-pan-return', kind: 'assertion' });
  assert.deepEqual(safeJourneyFailure({ installedGraphDiagnostic: { step: 'node-label-partial-leave', kind: 'assertion' } }),
    { step: 'node-label-partial-leave', kind: 'assertion' });
  for (const step of ['canvas-clear-notices','canvas-save-feedback','canvas-saved-annotation','canvas-form-error',
    'annotation-node','annotation-open','annotation-fill','annotation-save','annotation-rendered',
    'annotation-undo','annotation-redo','annotation-style-reset','annotation-offset','annotation-follow','annotation-restored']) {
    assert.deepEqual(safeJourneyFailure({ installedGraphDiagnostic: { step, kind: 'runtime', payload: error.message } }), { step, kind: 'runtime' });
  }
  for (const detail of [{ step: error.message, kind: 'timeout' }, { step: 'canvas-submit', kind: error.message }]) {
    assert.equal(safeJourneyFailure({ installedGraphDiagnostic: detail }), null);
  }
  assert.equal(safeJourneyFailure(error.message), null);
});

const graphHelperPath = path.join(__dirname, 'installed-graph-journey.cjs');
const graphHelperSource = () => fs.readFileSync(graphHelperPath, 'utf8').replace(/\r\n/g, '\n');
const locationValue = (line, column) => ({ helper: 'installed-graph-journey', line, column });
function assertionLocationReader(filename = graphHelperPath, newline = 'LF') {
  const source = graphHelperSource(), start = source.indexOf('function readAssertionLocation('), end = source.indexOf('function safeJourneyFailure(', start);
  assert.ok(start >= 0 && end > start, 'W09 must provide the internal assertion location reader');
  const reader = source.slice(start, end);
  return vm.runInNewContext(`${newline === 'CRLF' ? reader.replace(/\n/g, '\r\n') : reader};readAssertionLocation`, { __filename: filename });
}
function assertionFrom(action) {
  try { action(); } catch (error) { assert.equal(error.code, 'ERR_ASSERTION'); return error; }
  assert.fail('the independent negative observation must fail its existing assertion');
}

test('real visibility, annotation and restored-coordinate assertions locate their actual helper call sites', () => {
  const read = assertionLocationReader(), source = graphHelperSource().split('\n');
  const invisible = observed(); invisible.renderedNodes[0].drawnInContainer = false;
  const note = annotationObserved(); note.renderedAnnotations[0].text = 'SYN wrong shape';
  const before = annotationObserved(); before.binding = { caseId: '7', caseName: 'SYN case', canvasId: '0', canvasName: '默认画布' };
  const after = structuredClone(before); after.renderedNodes[0].x += 1;
  for (const [action, statement] of [
    [() => assertGraph(invisible, ['71', '72', '73'], 2), 'for (const node of snapshot.renderedNodes) assert.equal(node.drawnInContainer, true);'],
    [() => assertAnnotation(note, expectedAnnotation), 'assert.equal(shape.text, expected.text);'],
    [() => assertWorkspaceRestored(after, before, ['71', '72', '73'], 2, expectedAnnotation), 'assert.deepEqual(nodePositions(snapshot), nodePositions(before));'],
  ]) {
    const error = assertionFrom(action), line = source.findIndex(value => value.includes(statement));
    assert.ok(line >= 0);
    assert.deepEqual(JSON.parse(JSON.stringify(read(error))), locationValue(line + 1, source[line].indexOf('assert.') + 8));
    assert.doesNotMatch(JSON.stringify(read(error)), /SYN|\.cjs|stack|actual|expected|message/);
  }
});

test('the actual location reader accepts exact Posix and Windows frames and rejects forged, ambiguous and unsafe stacks', () => {
  for (const newline of ['LF', 'CRLF']) for (const filename of ['/SYN private folder/installed-graph-journey.cjs', 'C:\\SYN private folder\\installed-graph-journey.cjs']) {
    const read = assertionLocationReader(filename, newline), plain = value => value === null ? null : JSON.parse(JSON.stringify(value));
    const error = (frames, message = 'SYN_PRIVATE_MESSAGE') => {
      const stack = `AssertionError [ERR_ASSERTION]: ${message}\n${frames.join('\n')}`;
      return { message: newline === 'CRLF' ? message.replace(/\n/g, '\r\n') : message,
        stack: newline === 'CRLF' ? stack.replace(/\n/g, '\r\n') : stack };
    };
    for (const [frame, line, column] of [[`    at ${filename}:1:1`, 1, 1], [`    at helper (${filename}:100000:10000)`, 100000, 10000],
      [`    at async ${filename}:42:7`, 42, 7], [`    at async helper (${filename}:12:3)`, 12, 3]]) {
      assert.deepEqual(plain(read(error([frame]))), locationValue(line, column));
    }
    const fakeMessage = `SYN_PRIVATE_NAME_AMOUNT_URL\n    at forged (${filename}:9:9)\nSYN_PRIVATE_END`;
    assert.deepEqual(plain(read(error([`    at real (${filename}:31:8)`], fakeMessage))), locationValue(31, 8));
    assert.deepEqual(plain(read(error([`    at first (${filename}:4:5)`, `    at second (${filename}:6:7)`]))), locationValue(4, 5));
    const capped = error([`    at exact (${filename}:6:7)`]);
    capped.stack += '\n' + 'x'.repeat(65536 - capped.stack.length - 1);
    assert.equal(capped.stack.length, 65536); assert.deepEqual(plain(read(capped)), locationValue(6, 7));
    for (const frames of [[`    at first (${filename}:0:1)`, `    at second (${filename}:6:7)`],
      [`    at first (${filename}:100001:1)`], [`    at first (${filename}:1:10001)`], [`    at first (${filename}:1:0)`],
      [`    at first (${filename}:1.5:2)`], [`    at first (${filename}:-1:2)`],
      [`    at other (/different/installed-graph-journey.cjs:4:5)`], [`    at other (${filename}.bak:4:5)`],
      [`SYN_PRIVATE ${filename}:4:5`], [`    at ${filename}:4:5 trailing`],
      [...Array(20).fill('    at other (/different/helper.cjs:1:1)'), `    at late (${filename}:6:7)`]]) assert.equal(read(error(frames)), null);
    for (const value of [{}, { message: 1, stack: 'SYN_PRIVATE' }, { message: 'SYN_PRIVATE', stack: {} },
      { message: 'SYN_PRIVATE', stack: 'x'.repeat(65537) }, { message: 'SYN_PRIVATE', stack: `Error: SYN_PRIVATE\n    at ${filename}:1:1` },
      { message: 'different', stack: error([`    at ${filename}:1:1`]).stack },
      { get message() { throw new Error('SYN_PRIVATE_GETTER'); }, stack: 'SYN_PRIVATE' },
      { message: 'SYN_PRIVATE', get stack() { throw new Error('SYN_PRIVATE_GETTER'); } }]) assert.equal(read(value), null);
  }
});

test('safe journey diagnostics clone only valid assertion coordinates and omit unsafe getters or extra fields', () => {
  const base = { step: 'graph-visible', kind: 'assertion' }, valid = locationValue(1, 10000);
  const detail = { ...base, assertionLocation: { ...valid, raw: 'SYN_PRIVATE_PATH_STACK_MESSAGE' } };
  const projected = safeJourneyFailure({ installedGraphDiagnostic: detail });
  assert.deepEqual(projected, { ...base, assertionLocation: valid }); assert.notEqual(projected.assertionLocation, detail.assertionLocation);
  for (const location of [null, {}, { ...valid, helper: 'SYN_PRIVATE' }, { ...valid, line: 0 }, { ...valid, line: 100001 },
    { ...valid, column: 0 }, { ...valid, column: 10001 }, { ...valid, line: 1.5 }, { ...valid, column: '1' },
    { ...valid, get line() { throw new Error('SYN_PRIVATE_GETTER'); } }]) {
    assert.deepEqual(safeJourneyFailure({ installedGraphDiagnostic: { ...base, assertionLocation: location } }), base);
  }
  const getter = { ...base, get assertionLocation() { throw new Error('SYN_PRIVATE_GETTER'); } };
  assert.deepEqual(safeJourneyFailure({ installedGraphDiagnostic: getter }), base);
  for (const kind of ['timeout', 'runtime']) assert.deepEqual(safeJourneyFailure({ installedGraphDiagnostic: { ...base, kind, assertionLocation: valid } }), { ...base, kind });
  assert.deepEqual(safeJourneyFailure({ installedGraphDiagnostic: { ...base, assertionLocation: locationValue(100000, 1) } }),
    { ...base, assertionLocation: locationValue(100000, 1) });
  assert.doesNotMatch(JSON.stringify(projected), /SYN_PRIVATE|raw|stack|message|actual|expected/);
});

test('the real journey catch preserves assertion failure and its sole CSV cleanup even when location reading is unavailable', async () => {
  const invisible = observed(); invisible.renderedNodes[0].drawnInContainer = false;
  const actual = assertionFrom(() => assertGraph(invisible, ['71', '72', '73'], 2));
  const lines = graphHelperSource().split('\n'), line = lines.findIndex(value => value.includes('for (const node of snapshot.renderedNodes) assert.equal(node.drawnInContainer, true);'));
  const expectedLocation = locationValue(line + 1, lines[line].indexOf('assert.') + 8);
  let runtimeStackReads = 0;
  const unavailable = { code: 'ERR_ASSERTION', message: 'SYN_PRIVATE', get stack() { throw new Error('SYN_PRIVATE_GETTER'); } };
  const timeout = { message: 'TIMEOUT', get stack() { runtimeStackReads++; throw new Error('SYN_PRIVATE_GETTER'); } };
  for (const original of [actual, unavailable, timeout]) {
    const files = [], finished = automaticObservation();
    const evaluate = async expression => expression === AUTOMATIC_IMPORT_PROBE ? structuredClone(finished)
      : expression.includes('return summaries.map') ? ['71', '72', '73'] : true;
    const cdp = { send: async (method, params) => {
      if (method === 'DOM.getDocument') return { root: { nodeId: 1 } };
      if (method === 'DOM.querySelector') return { nodeId: 2 };
      if (method === 'DOM.setFileInputFiles') files.push(params.files[0]);
      return {};
    } };
    await assert.rejects(runInstalledGraphJourney({ cdp, page: { sessionId: 'SYN' }, evaluate, clickElement: async () => {},
      until: async predicate => assert.equal(await predicate(), true),
      check: async (name, action) => { if (name === 'installedQueryExact') throw original; await action(); } }), failure => {
      assert.equal(failure.message, 'INSTALLED_GRAPH_JOURNEY_FAILED');
      const detail = safeJourneyFailure(failure);
      assert.equal(detail.step, 'csv-verify'); assert.equal(detail.kind, original === timeout ? 'timeout' : 'assertion');
      if (original === actual) assert.deepEqual(detail.assertionLocation, expectedLocation);
      else assert.equal(detail.assertionLocation, undefined);
      assert.doesNotMatch(JSON.stringify(detail), /SYN_PRIVATE|\.cjs|stack|message|actual|expected/); return true;
    });
    assert.equal(files.length, 1); assert.equal(fs.existsSync(path.dirname(files[0])), false);
  }
  assert.equal(runtimeStackReads, 0, 'non-assertion failures never inspect their stack');
});

test('the actual restore sequence restores each parent step only after its graph substep succeeds', async () => {
  const source = graphHelperSource(), start = source.indexOf("        step = 'canvas-default';"), end = source.indexOf("        step = 'annotation-restored';", start);
  assert.ok(start >= 0 && end > start);
  for (const stop of ['default', 'named', 'graph']) {
    const events = [], stopError = new Error('SYN stop after the unchanged restore action');
    const context = vm.createContext({ flowIds: ['71', '72', '73'], savedAnnotation: {}, defaultWorkspace: {}, savedWorkspace: {}, savedTypes: {}, editedEdge: 'SYN edge', CANVAS: 'SYN canvas', GRAPH_PROBE: 'SYN graph probe', assert,
      select: async (...args) => events.push(['select', ...args]), graph: async () => { context.step = 'graph-visible'; if (stop === 'graph') throw stopError; },
      annotation: async () => ({}), evaluate: async () => true, until: async () => {}, waitForWorkspaceRecovered: async () => {},
      assertWorkspaceRestored: () => { events.push(['default', context.step]); if (stop === 'default') throw stopError; },
      assertEdgeTypes: () => { events.push(['named', context.step]); throw stopError; } });
    await assert.rejects(vm.runInContext(`(async()=>{${source.slice(start, end)}})()`, context), error => error === stopError);
    assert.equal(context.step, stop === 'graph' ? 'graph-visible' : stop === 'default' ? 'canvas-default' : 'canvas-restored');
    if (stop !== 'graph') assert.deepEqual(events.find(event => event[0] === 'default'), ['default', 'canvas-default']);
    if (stop === 'named') assert.deepEqual(events.find(event => event[0] === 'named'), ['named', 'canvas-restored']);
  }
});

const cloneAccounts = ['SYN-INST-A', 'SYN-INST-B', 'SYN-INST-C', 'SYN-INST-D'];
const cloneKeys = cloneAccounts.slice(0, 3).map((id, index) => `${id}=>${cloneAccounts[index + 1]}`);
const cloneBinding = { caseId: '7', canvasId: '9', caseGeneration: 11, canvasGeneration: 3,
  origin: 'http://127.0.0.1:12345', timeOrigin: 812345 };
const cloneCase = 'SYN current installer lifecycle case', cloneCanvas = 'SYN installed saved graph';
const cloneSummary = types => ({ types, exactKeySet: true });
const clonePlain = value => JSON.parse(JSON.stringify(value));
function clonePrefixContext(extras = {}, newline = 'LF') {
  const source = graphHelperSource(), end = source.indexOf('const REQUIRED_CHECKS =');
  const context = vm.createContext({ require, __filename: graphHelperPath, ...extras });
  vm.runInContext(newline === 'CRLF' ? source.slice(0, end).replace(/\n/g, '\r\n') : source.slice(0, end), context);
  for (const name of ['cloneShapeTypes', 'cloneShapePreClone', 'readCloneShapeProbe', 'readCloneShapeObservation', 'safeCloneShape']) {
    assert.equal(typeof context[name], 'function', `W11 must provide ${name}`);
  }
  return context;
}
function cloneRendererFixture(newline = 'LF') {
  const models = cloneKeys.map((_, index) => ({ source: cloneAccounts[index], target: cloneAccounts[index + 1],
    type: ['quadratic', 'line', 'loop'][index], controlPoints: [{ x: 'SYN_PRIVATE_COORDINATE' }], curvePolicy: 'compact-arc' }));
  const timers = [], requests = [], document = {}, graph = { getEdges: () => models.map(model => ({ getModel: () => model })),
    getNodes: () => cloneAccounts.map(id => ({ getModel: () => ({ id }) })) };
  const status = { pending: true, unknown: false, context: { caseId: '7', canvasId: '0', generation: 11, canvasGeneration: 0 } };
  const state = { caseId: 7, canvasId: 9, caseGeneration: 11, canvasGeneration: 3, canvasName: cloneCanvas,
    cases: [{ id: 7, name: cloneCase }], graph, graphLoading: false, graphInited: true, edgeType: 'quadratic',
    edgeTypes: { [cloneKeys[0]]: 'line' }, edgeBendPos: { [cloneKeys[0]]: [{}, {}] },
    graphView: { autoRoutes: { [cloneKeys[0]]: {} }, exportDepth: 0 },
    lastGraph: { nodes: cloneAccounts.map(account => ({ account })), edges: models.map(model => ({ ...model })) } };
  const response = { id: 9, name: cloneCanvas, snapshot: { display: { edgeType: 'polyline' },
    edges: models.map(model => ({ ...model, type: 'polyline', routeManual: true, controlPoints: [{}, {}], curvePolicy: 'obstacle-aware' })) } };
  const actions = { status: () => status }, context = clonePrefixContext({ document, location: { origin: cloneBinding.origin }, performance: { timeOrigin: cloneBinding.timeOrigin }, state,
    window: { FundsCanvasActions: actions, FundsCanvasEditor: { history: { status: () => ({ busy: false }) } } }, FundsCanvasActions: actions,
    layoutJob: null, AbortController,
    setTimeout(callback, ms) { const timer = { callback, ms, cleared: false }; timers.push(timer); return timer; },
    clearTimeout(timer) { timer.cleared = true; } }, newline);
  const fixture = { context, state, models, status, response, timers, requests, mutate: null, mode: null,
    run: expression => vm.runInContext(expression, context),
    probe: () => context.readCloneShapeProbe({ ...cloneBinding }, cloneCase, cloneCanvas, [...cloneAccounts]) };
  context.fetch = async (url, options) => {
    requests.push({ url, options }); assert.equal(url, '/api/canvases/9?case_id=7'); assert.equal(options.method || 'GET', 'GET');
    assert.ok(options.signal); assert.equal(requests.length, 1, 'diagnostics never retry');
    if (fixture.mode === 'network') throw new Error('SYN_PRIVATE_NETWORK');
    if (fixture.mode === 'timeout') return new Promise((_, reject) => options.signal.addEventListener('abort', () => reject(Object.assign(new Error('SYN_PRIVATE_ABORT'), { name: 'AbortError' }))));
    fixture.mutate?.();
    return { ok: fixture.mode !== 'http', json: async () => { if (fixture.mode === 'parse') throw new Error('SYN_PRIVATE_PARSE'); return response; } };
  };
  return fixture;
}
async function cloneBlockFixture({ newline = 'LF', mode = 'type' } = {}) {
  const renderer = cloneRendererFixture(newline), cleanup = [], timers = [];
  const expected = Object.fromEntries(cloneKeys.map(key => [key, 'line']));
  const snapshot = { diagnosticBinding: { ...cloneBinding }, renderedEdges: cloneKeys.map((_, index) => ({ source: cloneAccounts[index],
    target: cloneAccounts[index + 1], type: mode === 'type' && index === 0 ? 'polyline' : 'line' })) };
  if (mode === 'duplicate') snapshot.renderedEdges[2] = { ...snapshot.renderedEdges[0] };
  const preClone = { binding: { caseName: cloneCase, canvasId: '0', canvasName: '默认画布' },
    renderedEdges: snapshot.renderedEdges.map((edge, index) => ({ ...edge, type: ['polyline', 'quadratic', 'loop'][index] })) };
  let graphReads = 0, probeReads = 0, annotations = 0;
  const otherError = assertionFrom(() => assert.equal('SYN_PRIVATE_OTHER_ASSERTION', 'other'));
  const context = clonePrefixContext({ require: name => name === 'node:fs/promises' ? { rm: async (...args) => cleanup.push(args) } : require(name),
    GRAPH_PROBE: 'SYN_GRAPH_PROBE', editedEdge: cloneKeys[0], createdCase: cloneCase, savedAnnotation: {}, flowIds: ['71', '72', '73'], directory: 'SYN_OWNED_DIRECTORY',
    assertEdgeTypes, check: async (name, action) => { assert.equal(name, 'installedCanvasCloneExact'); await action(); },
    type: async () => expected, annotation: async () => { if (++annotations > 1 && mode === 'other') throw otherError; return preClone; },
    clickElement: async () => {}, prompt: async () => {}, graph: async () => {}, until: async predicate => assert.equal(await predicate(), true),
    evaluate: async expression => { if (expression === 'SYN_GRAPH_PROBE') { graphReads++; return snapshot; }
      if (expression.includes('readCloneShapeProbe')) { probeReads++;
        assert.ok(expression.includes(JSON.stringify(cloneBinding.origin)), 'the wrapper serializes the frozen origin');
        assert.ok(expression.includes(JSON.stringify(cloneBinding.timeOrigin)), 'the wrapper serializes the frozen timeOrigin');
        return renderer.run(expression); } return true; },
    setTimeout(callback, ms) { const timer = { callback, ms, cleared: false }; timers.push(timer); return timer; },
    clearTimeout(timer) { timer.cleared = true; } }, newline);
  const source = graphHelperSource(), start = source.indexOf("    await check('installedCanvasCloneExact'"), end = source.indexOf("    await check('installedCanvasSaveRestoreTypes'", start);
  const tailStart = source.lastIndexOf('  } catch (error) {'), tailEnd = source.indexOf('\n}\n\nmodule.exports', tailStart);
  assert.ok(start >= 0 && end > start && tailStart >= 0 && tailEnd > tailStart);
  return { renderer, context, cleanup, timers, snapshot, expected, preClone,
    get graphReads() { return graphReads; }, get probeReads() { return probeReads; },
    run: () => vm.runInContext(`(async()=>{let step=null,cloneTypeFailure=null,cloneFailureSnapshot=null,clonePreClone=null;
      let clonedTypes,defaultWorkspace;try{${source.slice(start, end)}${source.slice(tailStart + 2, tailEnd)}})()`, context) };
}

for (const newline of ['LF', 'CRLF']) test(`the exact clone assertion retains its original failure, snapshot read and cleanup with ${newline} helpers`, async () => {
  const failed = await cloneBlockFixture({ newline });
  await assert.rejects(failed.run(), error => {
    assert.equal(error.message, 'INSTALLED_GRAPH_JOURNEY_FAILED'); const detail = safeJourneyFailure(error);
    assert.equal(detail.step, 'canvas-clone-verify'); assert.equal(detail.kind, 'assertion'); assert.ok(detail.assertionLocation);
    assert.deepEqual(detail.cloneShape.expected, cloneSummary(['line', 'line', 'line']));
    assert.deepEqual(detail.cloneShape.actual, cloneSummary(['polyline', 'line', 'line']));
    assert.deepEqual(detail.cloneShape.preClone, cloneSummary(['polyline', 'quadratic', 'loop'])); return true;
  });
  assert.equal(failed.graphReads, 1); assert.equal(failed.probeReads, 1); assert.equal(failed.renderer.requests.length, 1);
  assert.deepEqual(clonePlain(failed.cleanup), [['SYN_OWNED_DIRECTORY', { recursive: true, force: true }]]);
  assert.ok(failed.timers.some(timer => timer.ms === 4000)); assert.ok(failed.timers.every(timer => timer.cleared));
  for (const mode of ['success', 'duplicate', 'other']) {
    const f = await cloneBlockFixture({ newline, mode });
    if (mode === 'success') await f.run();
    else await assert.rejects(f.run(), error => { assert.equal(error.message, 'INSTALLED_GRAPH_JOURNEY_FAILED'); assert.equal(safeJourneyFailure(error).cloneShape, undefined); return true; });
    assert.equal(f.graphReads, 1); assert.equal(f.probeReads, 0); assert.equal(f.renderer.requests.length, 0); assert.equal(f.cleanup.length, 1);
  }
});

for (const newline of ['LF', 'CRLF']) test(`the one clone probe admits only stable owned snapshots and clears its Abort timer with ${newline} helpers`, async () => {
  const f = cloneRendererFixture(newline); f.mutate = () => { f.status.pending = false; f.models[0].type = 'line'; };
  const value = clonePlain(await f.probe()); assert.equal(value.state, 'available'); assert.equal(value.sourceCaseMatches, true);
  assert.equal(value.pending, true); assert.equal(value.afterRead.pending, false); assert.equal(value.live[0].type, 'quadratic');
  assert.equal(value.afterRead.liveTypes[0], 'line'); assert.equal(value.live[0].manualType, 'line'); assert.equal(value.live[0].bendCount, 2);
  assert.equal(value.saved.state, 'available'); assert.equal(value.saved.edgeType, 'polyline'); assert.equal(value.saved.edges.length, 3);
  assert.equal(f.timers[0].ms, 3000); assert.ok(f.timers.every(timer => timer.cleared)); assert.doesNotMatch(JSON.stringify(value), /SYN_PRIVATE|caseId|canvasId|coordinate|origin|timeOrigin/);
  for (const mutate of [g => { g.context.location.origin = 'https://invalid.example'; }, g => { g.context.performance.timeOrigin++; }]) {
    const g = cloneRendererFixture(newline); mutate(g); const result = await g.probe();
    assert.equal(result.state, 'unavailable'); assert.equal(result.reason, 'binding'); assert.equal(g.requests.length, 0);
  }
  for (const mutate of [g => { g.state.caseGeneration += 2; }, g => { g.state.canvasGeneration++; }, g => { g.context.document = {}; },
    g => { g.context.location.origin = 'https://invalid.example'; }, g => { g.context.performance.timeOrigin++; }, g => { g.state.graph = { ...g.state.graph }; }]) {
    const g = cloneRendererFixture(newline); g.mutate = () => mutate(g); const result = await g.probe();
    assert.equal(result.state, 'unavailable'); assert.equal(result.reason, 'binding'); assert.equal(result.saved.state, 'unavailable');
    assert.ok(g.timers.every(timer => timer.cleared));
  }
  for (const mutate of [g => { g.state.canvasName = 'SYN wrong canvas'; }, g => { g.state.cases[0].name = 'SYN wrong case'; },
    g => { g.models.pop(); }, g => { g.models[2] = { ...g.models[0] }; }, g => { g.state.lastGraph.edges[0].target = 'SYN_PRIVATE_OTHER'; }]) {
    const g = cloneRendererFixture(newline); mutate(g); const result = await g.probe(); assert.equal(result.state, 'unavailable');
    assert.equal(result.reason, 'ownership'); assert.equal(g.requests.length, 0);
  }
  for (const mode of ['network', 'http', 'parse', 'timeout', 'response-id']) {
    const g = cloneRendererFixture(newline); g.mode = mode; if (mode === 'response-id') g.response.id = 10;
    const pending = g.probe(); if (mode === 'timeout') g.timers.find(timer => timer.ms === 3000).callback();
    const result = await pending; assert.equal(result.state, 'unavailable'); assert.equal(result.reason, mode);
    assert.equal(result.saved.state, 'unavailable'); assert.equal(g.requests.length, 1); assert.ok(g.timers.every(timer => timer.cleared));
  }
  const wrong = cloneRendererFixture(newline); wrong.response.snapshot.edges[2] = { ...wrong.response.snapshot.edges[0] };
  const rejected = await wrong.probe(); assert.equal(rejected.saved.state, 'unavailable');
  const missingApi = cloneRendererFixture(newline); delete missingApi.context.fetch;
  const unavailable = await missingApi.probe(); assert.equal(unavailable.state, 'unavailable'); assert.equal(unavailable.reason, 'api');
  const nodeTimers = [], node = clonePrefixContext({ setTimeout(callback, ms) { const timer = { callback, ms, cleared: false }; nodeTimers.push(timer); return timer; }, clearTimeout(timer) { timer.cleared = true; } }, newline);
  let calls = 0; await node.readCloneShapeObservation(async () => { calls++; }, null, cloneCase); assert.equal(calls, 0);
  const pending = node.readCloneShapeObservation(() => new Promise(() => {}), { ...cloneBinding }, cloneCase);
  nodeTimers.find(timer => timer.ms === 4000).callback(); const timedOut = await pending;
  assert.equal(timedOut.state, 'unknown'); assert.equal(timedOut.reason, 'cdp'); assert.ok(nodeTimers.every(timer => timer.cleared));
});

for (const newline of ['LF', 'CRLF']) test(`clone summaries and the final whitelist preserve three slots without private values with ${newline} helpers`, async () => {
  const api = clonePrefixContext({}, newline), exact = Object.fromEntries(cloneKeys.map((key, index) => [key, ['line', 'polyline', 'loop'][index]]));
  assert.deepEqual(clonePlain(api.cloneShapeTypes(exact)), cloneSummary(['line', 'polyline', 'loop']));
  const extra = { ...exact, SYN_PRIVATE_KEY: 'SYN_PRIVATE_VALUE' }; assert.equal(api.cloneShapeTypes(extra).exactKeySet, false);
  const absent = { ...exact }; delete absent[cloneKeys[1]]; assert.deepEqual(clonePlain(api.cloneShapeTypes(absent)), { types: ['line', null, 'loop'], exactKeySet: false });
  const duplicate = { renderedEdges: cloneKeys.map((_, index) => ({ source: cloneAccounts[index], target: cloneAccounts[index + 1], type: 'line' })) };
  duplicate.renderedEdges[2] = { ...duplicate.renderedEdges[0] };
  assert.deepEqual(clonePlain(api.cloneShapePreClone(duplicate)), { types: [null, 'line', null], exactKeySet: false });
  const probe = clonePlain(await cloneRendererFixture(newline).probe());
  const raw = { expected: cloneSummary(['line', 'line', 'line']), actual: cloneSummary(['polyline', 'line', 'line']), preClone: cloneSummary(['quadratic', 'loop', 'line']), probe, private: 'SYN_PRIVATE_PATH' };
  const projected = clonePlain(api.safeCloneShape(raw)); assert.deepEqual(projected.actual, raw.actual); assert.equal(projected.private, undefined);
  const malformed = { ...raw, probe: { private: 'SYN_PRIVATE' } }, degraded = clonePlain(api.safeCloneShape(malformed));
  assert.deepEqual(degraded.actual, raw.actual); assert.equal(degraded.probe.state, 'unavailable'); assert.equal(degraded.probe.reason, 'malformed');
  for (const field of ['expected', 'actual', 'preClone']) assert.ok(!api.safeCloneShape({ ...raw, [field]: { types: ['line', 'line', 'line', 'loop'], exactKeySet: true } }));
  const dirty = structuredClone(raw); dirty.probe.live[0].type = 'SYN_PRIVATE'; dirty.probe.live[0].bendCount = 65;
  dirty.probe.saved.edges[0].curvePolicy = 'SYN_PRIVATE'; dirty.probe.saved.edges[0].controlPointCount = -1;
  const clean = clonePlain(api.safeCloneShape(dirty)); assert.equal(clean.probe.live[0].type, null); assert.equal(clean.probe.live[0].bendCount, null);
  assert.equal(clean.probe.saved.edges[0].curvePolicy, null); assert.equal(clean.probe.saved.edges[0].controlPointCount, null);
  const boundary = structuredClone(raw); boundary.probe.live[0].bendCount = 0; boundary.probe.live[1].controlPointCount = 64;
  boundary.probe.live[2].curvePolicy = 'screen-right'; const admitted = clonePlain(api.safeCloneShape(boundary));
  assert.equal(admitted.probe.live[0].bendCount, 0); assert.equal(admitted.probe.live[1].controlPointCount, 64); assert.equal(admitted.probe.live[2].curvePolicy, 'screen-right');
  const getter = { ...raw, get probe() { throw new Error('SYN_PRIVATE_GETTER'); } }; assert.deepEqual(clonePlain(api.safeCloneShape(getter)).actual, raw.actual);
  assert.ok(!api.safeCloneShape({ ...raw, get actual() { throw new Error('SYN_PRIVATE_GETTER'); } }));
  assert.doesNotMatch(JSON.stringify([projected, clean, degraded]), /SYN_PRIVATE|requestId|caseId|canvasId|controlPoints/);
  for (const [step, kind] of [['canvas-clone-verify', 'assertion'], ['canvas-restored', 'assertion'], ['canvas-clone-verify', 'runtime']]) {
    const detail = safeJourneyFailure({ installedGraphDiagnostic: { step, kind, cloneShape: raw } });
    assert.equal(!!detail.cloneShape, step === 'canvas-clone-verify' && kind === 'assertion');
  }
});

function recoverySnapshot(canvasId = '0') {
  const value = annotationObserved(), amount_totals = [{ currency: 'CNY', amount: '345.67' }];
  value.accounts.push('SYN-INST-D'); value.trackedIds.push('73');
  value.edges.push({ source: 'SYN-INST-C', target: 'SYN-INST-D', ids: ['73'], total: '345.67', cnt: 1, amount_totals });
  value.renderedNodes.push({ id: 'SYN-INST-D', x: 420, y: 30, drawnInContainer: true });
  value.renderedEdges.push({ source: 'SYN-INST-C', target: 'SYN-INST-D', ids: ['73'], type: 'quadratic', drawn: true, amount_totals });
  value.binding = { caseId: '7', caseName: cloneCase, canvasId, canvasName: canvasId === '0' ? '默认画布' : cloneCanvas };
  value.labelContext = { selectedIds: ['SYN-INST-C'], selectedEdge: cloneKeys[0], hoveredAccount: null, previewIds: [] };
  value.diagnosticBinding = { ...cloneBinding, canvasId }; return value;
}
function workspaceRecoveryApi(newline = 'LF', required = true, probe = 'SYN_WORKSPACE_PROBE') {
  const source = graphHelperSource(), end = source.indexOf('const GRAPH_PROBE ='), errors = [];
  const observedAssert = new Proxy(assert, { get(target, key) {
    const value = Reflect.get(target, key);
    if (!['ok', 'equal', 'deepEqual', 'strictEqual', 'deepStrictEqual'].includes(key)) return value;
    return (...args) => { try { return value(...args); } catch (error) { errors.push(error); throw error; } };
  } });
  const prefix = source.slice(0, end), compiled = vm.runInThisContext(`(function(require,__filename,GRAPH_PROBE){\n${newline === 'CRLF' ? prefix.replace(/\n/g, '\r\n') : prefix}
    return {assertWorkspaceRecovered:typeof assertWorkspaceRecovered==='function'?assertWorkspaceRecovered:undefined,
      waitForWorkspaceRecovered:typeof waitForWorkspaceRecovered==='function'?waitForWorkspaceRecovered:undefined,readAssertionLocation};})`,
    { filename: graphHelperPath, lineOffset: -1 });
  const api = compiled(name => name === 'node:assert/strict' ? observedAssert : require(name), graphHelperPath, probe);
  if (required) for (const name of ['assertWorkspaceRecovered', 'waitForWorkspaceRecovered']) assert.equal(typeof api[name], 'function', `W12 must provide ${name}`);
  return { ...api, errors };
}
function recoverySentinel(expression, snapshot) {
  return vm.runInNewContext(expression, { state: { graphLoading: false, graphInited: true, graph: {}, graphSelection: {} }, SYN_WORKSPACE_PROBE: snapshot });
}

for (const newline of ['LF', 'CRLF']) test(`logical workspace recovery admits offscreen state but rejects permanent persisted differences with ${newline} helpers`, async () => {
  const api = workspaceRecoveryApi(newline), ids = ['71', '72', '73'];
  for (const canvasId of ['0', '9']) {
    const expected = recoverySnapshot(canvasId), original = JSON.stringify(expected), outside = structuredClone(expected);
    outside.renderedNodes[0].drawnInContainer = false; outside.renderedAnnotations[0].bounds = { minX: 1000, minY: 1000, maxX: 1100, maxY: 1100 };
    outside.labelContext.hoveredAccount = 'SYN-INST-D'; outside.labelContext.previewIds = ['SYN-INST-A']; outside.camera[6] += 300;
    outside.diagnosticBinding.caseGeneration++; outside.diagnosticBinding.canvasGeneration++;
    assert.doesNotThrow(() => api.assertWorkspaceRecovered(outside, expected, ids, 3));
    assert.throws(() => assertWorkspaceRestored(outside, expected, ids, 3, expectedAnnotation), { code: 'ERR_ASSERTION' });
    for (const mutate of [value => { value.ready = false; }, value => { value.binding.caseId = '8'; }, value => { value.binding.caseName = 'SYN other'; },
      value => { value.binding.canvasId = '10'; }, value => { value.binding.canvasName = 'SYN other'; }, value => { value.accounts.pop(); },
      value => { value.trackedIds.pop(); }, value => { value.edges[0].total = '0.03'; }, value => { value.renderedEdges[0].type = 'line'; },
      value => { value.renderedNodes[0].x += 1; }, value => { value.annotations[0].text = 'SYN different note'; },
      value => { value.labelContext.selectedIds = []; }, value => { value.labelContext.selectedEdge = null; }]) {
      const actual = structuredClone(expected); mutate(actual); let reads = 0;
      await assert.rejects(api.waitForWorkspaceRecovered(async expression => { reads++; return recoverySentinel(expression, actual); },
        async (predicate, ms) => { assert.equal(ms, 15000); for (let round = 0; round < 3; round++) assert.equal(Boolean(await predicate()), false); throw new Error('TIMEOUT'); }, expected, ids, 3), error => {
        assert.equal(error, api.errors.at(-1), 'the cutoff rethrows the last original synchronous assertion');
        const location = api.readAssertionLocation(error); assert.ok(location); assert.match(graphHelperSource().split('\n')[location.line - 1], /assert\./); return true;
      });
      assert.equal(reads, 3); assert.equal(JSON.stringify(expected), original);
    }
  }
  const statement = 'assert.deepEqual(await evaluate(selectionProbe), selection);'; assert.ok(graphHelperSource().includes(statement));
  await assert.rejects(vm.runInNewContext(`(async()=>{${statement}})()`, { assert, selectionProbe: 'SYN selection',
    selection: { nodes: ['SYN-INST-C'], edge: cloneKeys[0] }, evaluate: async () => ({ nodes: [], edge: null }) }), { code: 'ERR_ASSERTION' });
});

for (const newline of ['LF', 'CRLF']) test(`workspace recovery preserves evaluate and CDP rejection identity after an earlier mismatch with ${newline} helpers`, async () => {
  const api = workspaceRecoveryApi(newline), expected = recoverySnapshot(), pending = structuredClone(expected); pending.labelContext.selectedEdge = null;
  for (const failure of [Object.assign(new Error('SYN runtime assertion'), { code: 'ERR_ASSERTION' }), new Error('TIMEOUT'), new Error('CDP_TIMEOUT')]) {
    let reads = 0;
    await assert.rejects(api.waitForWorkspaceRecovered(async expression => { if (++reads === 1) return recoverySentinel(expression, pending); throw failure; },
      async (predicate, ms) => { assert.equal(ms, 15000); assert.equal(Boolean(await predicate()), false); await predicate(); }, expected, ['71', '72', '73'], 3), error => error === failure);
    assert.equal(reads, 2);
  }
  const cutoff = new Error('TIMEOUT');
  await assert.rejects(api.waitForWorkspaceRecovered(async () => expected, async () => { throw cutoff; }, expected, ['71', '72', '73'], 3), error => error === cutoff);
});

for (const newline of ['LF', 'CRLF']) test(`the exact clone and save predicates require explicit idle status with ${newline} source`, async () => {
  const source = graphHelperSource(), waits = [
    ["    await check('installedCanvasCloneExact'", "    await check('installedCanvasSaveRestoreTypes'", 15000],
    ["      await check('installedCanvasSaveRestoreAnnotation'", "        step = 'canvas-default';", 10000],
  ];
  for (const [from, to, deadline] of waits) {
    const start = source.indexOf(from), block = source.slice(start, source.indexOf(to, start + from.length));
    const match = /await until\(\(\) => evaluate\((`[\s\S]*?`)\), (15000|10000)\);/.exec(block); assert.ok(match);
    for (const action of [{ pending: true, unknown: false }, { pending: false, unknown: true }, {}, null, { pending: 'false', unknown: false }, { pending: false, unknown: false }]) {
      let admitted, statusReads = 0;
      const context = vm.createContext({ CANVAS: cloneCanvas, state: { canvasId: 9, canvasName: cloneCanvas, graphLoading: false },
        window: { FundsCanvasActions: { status: () => { statusReads++; return action; } } },
        document: { querySelectorAll: selector => selector === '.ff-toast-stack:not([hidden]) .ff-toast[data-status=success] .ff-title' ? [{ textContent: '画布形态已保存' }] : [] },
        until: async (predicate, ms) => { assert.equal(ms, deadline); admitted = await predicate(); } });
      context.evaluate = expression => vm.runInContext(expression, context);
      const statement = newline === 'CRLF' ? match[0].replace(/\n/g, '\r\n') : match[0];
      await vm.runInContext(`(async()=>{${statement}})()`, context);
      assert.equal(admitted, action?.pending === false && action?.unknown === false, 'pending/unknown cannot cross the actual action wait');
      assert.equal(statusReads, 1, 'the status is read once per actual wait predicate');
    }
  }
});

for (const newline of ['LF', 'CRLF']) test(`the real default and named restore sequence waits for the original selection before Finder with ${newline} helpers`, async () => {
  const api = workspaceRecoveryApi(newline, false), source = graphHelperSource();
  const start = source.indexOf("    await check('installedCanvasSaveRestoreTypes'"), end = source.indexOf("    await check('installedCanvasUndoRedoTypes'", start);
  assert.ok(start >= 0 && end > start);
  const defaultWorkspace = recoverySnapshot('0'), savedWorkspace = recoverySnapshot('9');
  for (const edge of defaultWorkspace.renderedEdges) edge.type = 'line';
  for (const edge of savedWorkspace.renderedEdges) edge.type = 'polyline';
  const original = JSON.stringify([defaultWorkspace, savedWorkspace]), events = []; let current = savedWorkspace, target, reads = 0, savedReads = 0;
  const context = vm.createContext({ assert, GRAPH_PROBE: 'SYN_WORKSPACE_PROBE', CANVAS: cloneCanvas, editedEdge: cloneKeys[0],
    defaultWorkspace, savedAnnotation: expectedAnnotation, flowIds: ['71', '72', '73'],
    state: { edgeTypes: { [cloneKeys[0]]: 'polyline' }, graphLoading: false, graphInited: true, graph: {}, graphSelection: {} }, window: { FundsCanvasActions: { status: () => ({ pending: false, unknown: false }) } },
    document: { querySelectorAll: selector => selector === '.ff-toast-stack:not([hidden]) .ff-toast[data-status=success] .ff-title' ? [{ textContent: '画布形态已保存' }] : [] },
    check: async (_name, action) => action(), type: async () => Object.fromEntries(cloneKeys.map(key => [key, 'polyline'])), prompt: async () => {},
    annotation: async () => { if (!target) savedReads++; return current; },
    positions: value => value.renderedNodes.map(node => [node.id, node.x, node.y]).sort((a, b) => a[0].localeCompare(b[0])),
    select: async (_selector, value) => { target = value === '0' ? defaultWorkspace : savedWorkspace; events.push(['select', target.binding.canvasId]);
      current = structuredClone(target); current.labelContext.selectedIds = []; current.labelContext.selectedEdge = null; current.renderedNodes[0].drawnInContainer = false; },
    graph: async () => {
      assert.deepEqual({ nodes: current.labelContext.selectedIds, edge: current.labelContext.selectedEdge },
        { nodes: target.labelContext.selectedIds, edge: target.labelContext.selectedEdge }, 'Finder cannot start before the exact restored selection');
      events.push(['finder', target.binding.canvasId]); current.renderedNodes[0].drawnInContainer = true;
    },
    assertWorkspaceRestored, assertEdgeTypes,
    waitForWorkspaceRecovered: async (evaluate, until, expected, ids, count) => {
      assert.equal(expected, target, 'the wait uses the original actual snapshot'); await api.waitForWorkspaceRecovered(evaluate, until, expected, ids, count);
    },
    until: async (predicate, ms) => {
      if (ms === 10000) { assert.equal(await predicate(), true); return; }
      assert.equal(ms, 15000); assert.equal(current.ready, true); const finders = events.filter(event => event[0] === 'finder').length;
      assert.equal(Boolean(await predicate()), false); assert.equal(events.filter(event => event[0] === 'finder').length, finders);
      current.labelContext.selectedIds = [...target.labelContext.selectedIds]; current.labelContext.selectedEdge = target.labelContext.selectedEdge;
      assert.equal(Boolean(await predicate()), true);
    } });
  Object.defineProperty(context, 'SYN_WORKSPACE_PROBE', { get() { reads++; return current; } });
  context.evaluate = async expression => vm.runInContext(expression, context);
  const block = newline === 'CRLF' ? source.slice(start, end).replace(/\n/g, '\r\n') : source.slice(start, end);
  await vm.runInContext(`(async()=>{let savedTypes,savedPositions,savedWorkspace;${block}})()`, context);
  assert.deepEqual(events, [['select', '0'], ['finder', '0'], ['select', '9'], ['finder', '9']]);
  assert.equal(savedReads, 1, 'saving captures annotation once and derives positions from that same snapshot');
  assert.equal(reads, 5, 'two polls per restore plus the original named edge-type read');
  assert.equal(JSON.stringify([defaultWorkspace, savedWorkspace]), original);
});

function workspaceTransitionFixture(newline = 'LF') {
  const source = graphHelperSource(), start = source.indexOf('const GRAPH_PROBE ='), end = source.indexOf('\nasync function runInstalledGraphJourney(', start);
  assert.ok(start >= 0 && end > start);
  const probe = vm.runInNewContext(`${source.slice(start, end)};GRAPH_PROBE`), snapshot = recoverySnapshot();
  const shape = (name, attrs = {}, bounds = { minX: 1, minY: 1, maxX: 20, maxY: 20 }) => ({
    get: key => key === 'name' ? name : key === 'type' ? 'text' : key === 'destroyed' ? false : key === 'visible' ? true : null,
    attr: key => attrs[key], getCanvasBBox: () => ({ ...bounds, width: bounds.maxX - bounds.minX, height: bounds.maxY - bounds.minY }),
  });
  const item = (model, children = []) => ({ getModel: () => model, getKeyShape: () => shape('key'),
    getContainer: () => ({ get: key => key === 'children' ? children : key === 'visible' ? true : null }) });
  const nodes = snapshot.renderedNodes.map(model => item({ ...model, fundsLabel: 'SYN label', label: 'SYN label' },
    model.id === expectedAnnotation.id ? [shape('funds-node-annotation', snapshot.renderedAnnotations[0], snapshot.renderedAnnotations[0].bounds)] : []));
  const edges = snapshot.renderedEdges.map(model => item({ ...model, data: { ids: model.ids, amount_totals: model.amount_totals } }));
  const graph = { getNodes: () => nodes, getEdges: () => edges, getZoom: () => 1.5,
    getClientByPoint: (x, y) => ({ x: x * 1.5 + 100, y: y * 1.5 + 50 }), get: key => key === 'group' ? { getMatrix: () => snapshot.camera } : null };
  const selection = { ids: new Set(snapshot.labelContext.selectedIds) }, state = { graphLoading: false, graphInited: true, graph, graphSelection: selection,
    caseId: 7, canvasId: 0, caseGeneration: 11, canvasGeneration: 3, canvasName: '默认画布', cases: [{ id: 7, name: cloneCase }],
    lastGraph: { nodes: snapshot.accounts.map(account => ({ account })), edges: snapshot.edges }, tracked: new Set(snapshot.trackedIds),
    presentation: { annotations: snapshot.annotations }, graphView: { labelMode: 'auto', previewAccounts: new Set(), selectedAccount: null,
      hoveredAccount: null, selectedEdge: snapshot.labelContext.selectedEdge, exportDepth: 0, viewportFrame: null, labelTimer: null, zoomSettling: false } };
  const context = vm.createContext({ state, layoutJob: null, location: { origin: cloneBinding.origin }, performance: { timeOrigin: cloneBinding.timeOrigin },
    window: { FundsCanvasEditor: { history: { status: () => ({ busy: false }) } } } });
  let touches = 0, failure = null, evaluations = 0;
  const document = { get querySelector() { touches++; if (failure) throw failure;
    return selector => { assert.equal(selector, '#graphContainer'); return { getBoundingClientRect: () => ({ left: 0, top: 0, right: 900, bottom: 600, width: 900, height: 600 }) }; }; } };
  context.document = document;
  const expected = clonePlain(vm.runInContext(probe, context)); touches = 0;
  return { api: workspaceRecoveryApi(newline, true, probe), context, state, graph, selection, expected,
    get touches() { return touches; }, get evaluations() { return evaluations; }, set failure(error) { failure = error; },
    evaluate: async expression => { evaluations++; return clonePlain(vm.runInContext(expression, context)); } };
}

for (const newline of ['LF', 'CRLF']) test(`the real recovery expression avoids the full probe during normal loading transitions with ${newline} helpers`, async () => {
  for (const field of ['graphSelection', 'graph', 'graphLoading', 'graphInited']) {
    const f = workspaceTransitionFixture(newline), original = f.state[field]; f.state[field] = field === 'graphLoading' ? true : field === 'graphInited' ? false : null;
    f.failure = new Error('SYN full probe DOM getter must not run during a normal transition');
    await f.api.waitForWorkspaceRecovered(f.evaluate, async (predicate, ms) => {
      assert.equal(ms, 15000); assert.equal(Boolean(await predicate()), false); assert.equal(f.touches, 0);
      f.state[field] = original; f.failure = null; assert.equal(Boolean(await predicate()), true); assert.equal(f.touches, 1);
    }, f.expected, ['71', '72', '73'], 3);
    assert.equal(f.evaluations, 2, 'each poll executes exactly one real JavaScript expression');
  }
});

for (const newline of ['LF', 'CRLF']) test(`the real full probe still enforces restored selection and permanent unready cutoff with ${newline} helpers`, async () => {
  const f = workspaceTransitionFixture(newline); f.state.graphView.selectedEdge = null;
  await f.api.waitForWorkspaceRecovered(f.evaluate, async (predicate, ms) => {
    assert.equal(ms, 15000); assert.equal(Boolean(await predicate()), false);
    f.state.graphView.selectedEdge = f.expected.labelContext.selectedEdge; assert.equal(Boolean(await predicate()), true);
  }, f.expected, ['71', '72', '73'], 3);
  assert.equal(f.evaluations, 2); assert.equal(f.touches, 2);
  const blocked = workspaceTransitionFixture(newline); blocked.state.graphSelection = null;
  blocked.failure = new Error('SYN full probe DOM must remain untouched');
  await assert.rejects(blocked.api.waitForWorkspaceRecovered(blocked.evaluate, async (predicate, ms) => {
    assert.equal(ms, 15000); for (let poll = 0; poll < 3; poll++) assert.equal(Boolean(await predicate()), false); throw new Error('TIMEOUT');
  }, blocked.expected, ['71', '72', '73'], 3), error => {
    assert.equal(error, blocked.api.errors.at(-1)); assert.equal(error.code, 'ERR_ASSERTION'); assert.ok(blocked.api.readAssertionLocation(error)); return true;
  });
  assert.equal(blocked.evaluations, 3); assert.equal(blocked.touches, 0);
});

for (const newline of ['LF', 'CRLF']) test(`ready full-probe exceptions and CDP failures retain identity after a mismatch with ${newline} helpers`, async () => {
  for (const transport of ['expression', 'cdp']) for (const error of [Object.assign(new Error('SYN ready DOM getter'), { code: 'ERR_ASSERTION' }), new Error('TIMEOUT')]) {
    const f = workspaceTransitionFixture(newline); f.state.graphView.selectedEdge = null; let calls = 0;
    const evaluate = async expression => {
      if (++calls === 2) { if (transport === 'cdp') throw error; f.failure = error; }
      return f.evaluate(expression);
    };
    await assert.rejects(f.api.waitForWorkspaceRecovered(evaluate, async (predicate, ms) => {
      assert.equal(ms, 15000); assert.equal(Boolean(await predicate()), false); await predicate();
    }, f.expected, ['71', '72', '73'], 3), failure => failure === error);
    assert.equal(calls, 2); assert.equal(f.touches, transport === 'expression' ? 2 : 1);
  }
});

for (const [layout, selector, expected] of [
  ['narrow', '#btnCanvasClone', ['#btnCanvasActions', '#btnCanvasMenuClone']],
  ['stacked', '#btnCanvasClone', ['#btnCanvasActions', '#btnCanvasMenuClone']],
  ['wide', '#btnCanvasClone', ['#btnCanvasClone']],
  ['narrow', '#btnCanvasSave', ['#btnCanvasSave']],
]) test(`installed canvas prompt uses the visible command in ${layout} for ${selector}`, async () => {
  const source = fs.readFileSync(path.join(__dirname, 'installed-graph-journey.cjs'), 'utf8');
  const fragment = source.slice(source.indexOf('  async function prompt('), source.indexOf('  async function rowAction('));
  const clicks = [], stop = new Error('stop at dialog');
  const context = vm.createContext({
    step: null, cdp: { send: async () => {} }, page: { sessionId: 'synthetic' },
    until: async read => assert.equal(await read(), true),
    evaluate: async expression => vm.runInNewContext(expression, { document: { querySelector(id) {
      if (id === '#editorToolbar') return { dataset: { ribbonLayout: layout } };
      if (id === '#canvasActions') return { hidden: clicks.length !== 1, inert: clicks.length !== 1 };
      if (id.includes('.ff-toast-stack')) return null;
      throw Error('unexpected observation');
    } } }),
    clickElement: async expression => {
      clicks.push(vm.runInNewContext(expression, { document: { querySelector: id => id } }));
      if (clicks.at(-1) !== '#btnCanvasActions') throw stop;
    },
  });
  vm.runInContext(fragment, context);
  await assert.rejects(context.prompt(selector, 'SYN'), error => error === stop);
  assert.deepEqual(clicks, expected);
});
