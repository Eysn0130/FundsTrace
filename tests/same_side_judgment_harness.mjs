process.env.TZ = 'Asia/Shanghai';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';

// The real same-side dot and 同侧 column code from static/app.js, with
// synthetic graph data and pair pages. No server, browser or business data.
const app = readFileSync(new URL('../static/app.js', import.meta.url), 'utf8');
const money = readFileSync(new URL('../static/money.js', import.meta.url), 'utf8');
const slice = (from, to) => {
  const start = app.indexOf(from), end = app.indexOf(to, start);
  assert.ok(start >= 0 && end > start, `${from} not found`);
  return app.slice(start, end);
};
const code = slice('function fmtLocalStamp(', 'function toast(') + slice('function sameSideDotEdgeHits(', 'function mirrorJudgmentBinding(')
  + slice('const SAME_SIDE_RELATIONS', 'async function submitSameSideDecision(')
  + slice('function countedElsewhereText(', 'function openEdgeMenu(');

function harness() {
  const escape = value => String(value).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  const context = vm.createContext({ fmtTradeTime: row => row?.trade_time || '',
    edgeKey: m => m.source + '=>' + m.target, esc: escape, fmtCount: value => String(value),
    moneyHtml: (value, currency) => escape(context.FundsMoney.currency(value, currency)),
    moneyLabel: (value, currency) => context.FundsMoney.currency(value, currency),
  });
  // Amounts as the page writes them.
  vm.runInContext(money, context, { filename: 'money.js' });
  vm.runInContext(code, context);
  return context;
}
const edge = (ids, source = 'SYN-A', target = 'SYN-B') => ({ source, target, ids });

test('an edge holding both records of an open pair carries the dot, anchored at the first', () => {
  const h = harness();
  const pending = [{ group_key: 'g1', member_ids: ['3', '5', '8'], open_pairs: [['3', '8']] }];
  const hits = h.sameSideDotEdgeHits([edge([3, 8]), edge([5], 'SYN-A', 'SYN-C'), edge([5, 9], 'SYN-C', 'SYN-D')], pending);
  assert.deepEqual([...hits.keys()], ['SYN-A=>SYN-B']);
  assert.deepEqual(JSON.parse(JSON.stringify(hits.get('SYN-A=>SYN-B'))), [{ group_key: 'g1', anchor: '3', kind: 'same_side' }]);
  assert.equal(h.sameSideDotEdgeHits([edge([3, 5])], pending).size, 0, 'two records of no open pair: no dot');
});

test('a pair whose records sit on two edges marks both, each opening at its own record', () => {
  // An evidence record's endpoints resolve to typed entities; a table row of the same facts stays on
  // the raw accounts (final review of d95b76e, mid 1).
  const h = harness();
  const pending = [{ group_key: 'g1', member_ids: ['1', '2'], open_pairs: [['1', '2']] }];
  const hits = h.sameSideDotEdgeHits([edge([1], 'fte_a', 'fte_b'), edge([2]), edge([7], 'SYN-X', 'SYN-Y')], pending);
  assert.deepEqual([...hits.keys()].sort(), ['SYN-A=>SYN-B', 'fte_a=>fte_b']);
  assert.equal(hits.get('fte_a=>fte_b')[0].anchor, '1');
  assert.equal(hits.get('SYN-A=>SYN-B')[0].anchor, '2');
  assert.equal(h.sameSideDotEdgeHits([edge([1], 'fte_a', 'fte_b')], pending).size, 0, 'the other record off the canvas: no dot');
  const oversize = [{ group_key: 'big', member_ids: ['1', '2', '3'], open_pairs: null, oversize: true }];
  assert.deepEqual([...h.sameSideDotEdgeHits([edge([1], 'fte_a', 'fte_b'), edge([3])], oversize).keys()].sort(),
    ['SYN-A=>SYN-B', 'fte_a=>fte_b']);
  const merged = h.mergeDotHits(new Map(), hits);
  assert.equal(merged.get('SYN-A=>SYN-B').length, 1, 'one dot per edge');
});

test('the 同侧 column names where a pair record is when this review does not list it', () => {
  const h = harness();
  vm.runInContext(`var state = { lastGraph: { nodes: [{ account: 'fte_a', name: '合成甲' }, { account: 'fte_b', name: '合成乙' }],
    edges: [{ source: 'fte_a', target: 'fte_b', ids: [1] }, { source: 'SYN-A', target: 'SYN-B', ids: [2] }] } };`, h);
  const row = id => ({ id, trade_time: '2026-03-04 09:10:11', amount: '100.00', currency: 'CNY', number_cells: [] });
  const selection = { data: { same_side_groups: [{ group_key: 'g', member_ids: ['1', '2', '9'], open: true,
    pair_page: { total: 2, offset: 0, limit: 20, items: [
      { left: row('1'), right: row('2'), relation: 'possible', judged: null },
      { left: row('2'), right: row('9'), relation: 'possible', judged: null }] } }] } };
  const html = h.sameSideGroupMarkup(selection, new Set(['2']));
  const pairs = html.split('<li class="sg-pair">').slice(1);
  assert.match(pairs[0], /在画布另一条连线上（合成甲 → 合成乙，证据解析的账户）/);
  assert.match(pairs[1], /不在当前画布上/);
  assert.doesNotMatch(h.sameSideGroupMarkup(selection, new Set(['1', '2', '9'])), /sg-place/, 'every record listed: no hint');
  // Browser walk: unnamed typed entities read as their numbers, never as internal IDs.
  vm.runInContext(`state.lastGraph.nodes = [{ account: 'fte_a', name: '', display_account: 'SYN-PAY-A' },
    { account: 'fte_b', name: '', account_number: 'SYN-PAY-B' }];`, h);
  const numbered = h.sameSideGroupMarkup(selection, new Set(['2'])).split('<li class="sg-pair">')[1];
  assert.match(numbered, /在画布另一条连线上（SYN-PAY-A → SYN-PAY-B，证据解析的账户）/);
  vm.runInContext(`state.lastGraph.nodes = [];`, h);
  assert.match(h.sameSideGroupMarkup(selection, new Set(['2'])), /在画布另一条连线上（— → —，证据解析的账户）/);
  assert.doesNotMatch(h.sameSideGroupMarkup(selection, new Set(['2'])), /fte_/);
  // Review of 4e3a1a2, low 2: the raw relation of the same numbers reads apart from the resolved one.
  const raw = h.sameSideGroupMarkup(selection, new Set(['1'])).split('<li class="sg-pair">')[1];
  assert.match(raw, /在画布另一条连线上（SYN-A → SYN-B，原始账号）/);
});

test('an edge whose records count on another edge names that edge in the side panel', () => {
  const h = harness();
  vm.runInContext(`var state = { lastGraph: { nodes: [{ account: 'fte_a', name: '', display_account: 'SYN-PAY-A' },
    { account: 'fte_b', name: '', display_account: 'SYN-PAY-B' }], edges: [] } };`, h);
  assert.equal(h.countedElsewhereText({ counted_elsewhere: 2, counted_on: [{ source: 'fte_a', target: 'fte_b' }] }),
    '本连线有 2 条记录计入另一连线「SYN-PAY-A → SYN-PAY-B，证据解析的账户」，此处不重复计。');
});

test('a pair whose numbers may be one reads as such, and no other relation is named', () => {
  // same-side-pending-v6 (ruling D3): the former "historical", "ordinal" and "same_number" pairs are
  // decided by rule (one payment, or multisets aligned) and never reach this column.
  const h = harness();
  const row = id => ({ id, trade_time: '2026-03-04 09:10:11', amount: '100.00', currency: 'CNY', number_cells: [] });
  const html = h.sameSideGroupMarkup({ data: { same_side_groups: [{ group_key: 'g', member_ids: ['1', '2'], open: true,
    pair_page: { total: 1, offset: 0, limit: 20, items: [{ left: row('1'), right: row('2'), relation: 'possible', judged: null }] } }] } });
  assert.match(html, /编号写法可能相同/);
  assert.doesNotMatch(html, /旧版导入时各自成笔|只差逐行编号|分列于两份清单/);
  assert.deepEqual([...html.matchAll(/data-same-side="(\w+)"/g)].map(match => match[1]), ['same', 'separate']);
});

test('an oversized group without listed pairs is marked by two of its records on an edge', () => {
  const h = harness();
  const pending = [{ group_key: 'big', member_ids: ['1', '2', '3'], open_pairs: null, oversize: true }];
  assert.equal(h.sameSideDotEdgeHits([edge([1])], pending).size, 0);
  assert.equal(h.sameSideDotEdgeHits([edge([1, 3])], pending).get('SYN-A=>SYN-B')[0].anchor, '1');
});

test('one edge keeps one dot for same-pair and same-side groups together', () => {
  const h = harness();
  const merged = h.mergeDotHits(new Map([['SYN-A=>SYN-B', [{ group_key: 'm', anchor: '1' }]]]),
    new Map([['SYN-A=>SYN-B', [{ group_key: 's', anchor: '2', kind: 'same_side' }]], ['X=>Y', [{ group_key: 't', anchor: '4', kind: 'same_side' }]]]));
  assert.deepEqual(JSON.parse(JSON.stringify([...merged.keys()])), ['SYN-A=>SYN-B', 'X=>Y']);
  assert.deepEqual(JSON.parse(JSON.stringify(merged.get('SYN-A=>SYN-B').map(hit => hit.group_key))), ['m', 's']);
});

test('the 同侧 column names both original rows, their numbers and the answers each pair allows', () => {
  const h = harness();
  const row = (id, file, number) => ({ id, trade_time: '2026-03-04 09:10:11', amount: '100.00', currency: 'CNY',
    source_file: file, source_sheet: null, source_row: 2, number_cells: [{ heading: '支付唯一编号', column: 6, value: number }] });
  const selection = { data: { same_side_groups: [{ group_key: 'g1', member_ids: ['3', '5', '8'], dormant: [
    { decision_id: 'd', verdict: 'same', reason: 'event', message: '参考号已确认为事件，按事件计' }],
    pair_page: { total: 3, items: [
      { left: row('3', 'A.csv', 'SYN-1-23'), right: row('8', 'C.csv', 'SYN123'), relation: 'possible', judged: null },
      { left: row('5', 'B.csv', 'SYN-12-3'), right: row('8', 'C.csv', 'SYN123'), relation: 'possible', judged: 'excluded' },
      { left: row('3', 'A.csv', 'SYN-1-23'), right: row('5', 'B.csv', 'SYN-12-3'), relation: 'possible', judged: 'same',
        withdrawable: true }] } }] } };
  const html = h.sameSideGroupMarkup(selection);
  assert.match(html, /<h3 class="sg-title">同侧<\/h3>/);
  assert.match(html, /A\.csv · 原行 2/);
  assert.match(html, /支付唯一编号 SYN123/);
  assert.match(html, /编号写法可能相同/);
  const pairs = html.split('<li class="sg-pair">').slice(1);
  const answers = item => [...item.matchAll(/data-same-side="(\w+)"/g)].map(match => match[1]);
  assert.deepEqual(answers(pairs[0]), ['same', 'separate'], 'an open pair: same or separate');
  assert.deepEqual(answers(pairs[1]), [], 'an excluded pair asks nothing');
  assert.match(pairs[1], /不能再是同一笔/);
  assert.deepEqual(answers(pairs[2]), ['separate', 'open'], 'a pair judged same: separate or withdraw');
  assert.match(html, /认定暂不生效：参考号已确认为事件，按事件计/);
  assert.equal(h.sameSideGroupMarkup({ data: {} }), '', 'no group, no column');
});

test('a pair judged through other answers or a group answer offers no withdrawal of its own', () => {
  const h = harness();
  const row = id => ({ id, trade_time: '2026-03-04 09:10:11', amount: '100.00', currency: 'CNY', number_cells: [] });
  const html = h.sameSideGroupMarkup({ data: { same_side_groups: [{ group_key: 'g', member_ids: ['1', '2', '3'], open: false,
    group_verdicts: [{ decision_id: 'd', seq: 4, created_at: '2026-12-03 10:00' }],
    pair_page: { total: 2, offset: 0, limit: 20, items: [
      { left: row('1'), right: row('3'), relation: 'possible', judged: 'same', withdrawable: false },
      { left: row('2'), right: row('3'), relation: 'possible', judged: 'separate', withdrawable: false }] } }] } });
  const pairs = html.split('<li class="sg-pair">').slice(1);
  const answers = item => [...item.matchAll(/data-same-side="(\w+)"/g)].map(match => match[1]);
  assert.deepEqual(answers(pairs[0]), ['separate']);
  assert.match(pairs[0], /由其他认定连带/);
  assert.deepEqual(answers(pairs[1]), ['same']);
  const whole = [...html.matchAll(/data-same-side-group-verdict="(\w+)"/g)].map(match => match[1]);
  assert.deepEqual(whole, ['open'], 'no open pair left: only the group answer can be withdrawn');
  // Kept in UTC by the service, shown in this computer's time zone (the harness runs in Asia/Shanghai).
  assert.match(html, /整组认定（第 4 项，2026-12-03 18:00）/);
  assert.match(html, /均已认定/);
  assert.doesNotMatch(html, /无法证明|暂.*分别计/);
});

test('a group of 28 pairs pages twenty at a time and offers every open pair one answer', () => {
  const h = harness();
  const row = id => ({ id, trade_time: '2026-03-04 09:10:11', amount: '100.00', currency: 'CNY', number_cells: [] });
  const items = Array.from({ length: 20 }, (_, index) => ({ left: row('1'), right: row(String(index + 2)), relation: 'possible', judged: null }));
  const group = { group_key: 'g8', member_ids: ['1', '2', '3', '4', '5', '6', '7', '8'], open: true, group_verdicts: [],
    pair_page: { total: 28, offset: 0, limit: 20, items } };
  let html = h.sameSideGroupMarkup({ data: { same_side_groups: [group] } });
  const pages = html => [...html.matchAll(/data-same-side-page="(\d+)"[^>]*?(data-locked="true" disabled)?>([^<]+)</g)]
    .map(match => [match[3], match[1], !match[2]]);
  assert.deepEqual(pages(html), [['上一页', '0', false], ['下一页', '20', true]]);
  assert.match(html, /第 1–20 对/);
  assert.deepEqual([...html.matchAll(/data-same-side-group-verdict="(\w+)"/g)].map(match => match[1]), ['separate']);
  assert.match(html, /其余全部不是同一笔/);
  html = h.sameSideGroupMarkup({ data: { same_side_groups: [{ ...group,
    pair_page: { ...group.pair_page, offset: 20, items: items.slice(0, 8) } }] } });
  assert.deepEqual(pages(html), [['上一页', '0', true], ['下一页', '40', false]]);
  assert.match(html, /第 21–28 对/);
});

test('a pair whose amounts differ says which amount counts once judged one payment (F47, item 3)', () => {
  const h = harness();
  const row = (id, amount) => ({ id, trade_time: '2026-03-04 09:10:11', amount, currency: 'CNY', number_cells: [] });
  const group = items => ({ data: { same_side_groups: [{ group_key: 'g', member_ids: ['1', '2'], open: true,
    pair_page: { total: items.length, offset: 0, limit: 20, items } }] } });
  const open = h.sameSideGroupMarkup(group([{ left: row('1', '100.00'), right: row('2', '90.00'), relation: 'related',
    judged: null, kept: 'right', amount_difference: '10.00' }]));
  assert.match(open, /两条金额不同，相差 ¥10\.00；认定同一笔时计“二”的 ¥90\.00（按原行稳定顺序保留），另一条不计/);
  assert.match(open, /未认定的记录暂分别计/);
  assert.match(open, /同一账本、同对手的 2 条记录/, 'a related pair is not one of equal amounts');
  assert.doesNotMatch(open, /同时同额/);
  const third = h.sameSideGroupMarkup(group([{ left: row('1', '100.00'), right: row('2', '90.00'), relation: 'related',
    judged: 'same', kept: 'other', amount_difference: '10.00' }]));
  assert.match(third, /已认定同一笔，计组内另一条保留记录的金额，这两条均不计/);
  const equal = h.sameSideGroupMarkup(group([{ left: row('1', '100.00'), right: row('2', '100.00'), relation: 'possible',
    judged: null, kept: null, amount_difference: null }]));
  assert.doesNotMatch(equal, /sg-pair-amounts/, 'equal amounts: no line');
  assert.match(equal, /同一账本、同时同额同对手的 2 条记录/);
  const whole = h.sameSideGroupMarkup(group([{ left: row('1', '100.00'), right: row('2', '100.00'), relation: 'possible',
    judged: null, kept: null, amount_difference: null, covers_rows: 253, covers_accounts: ['6000990000000001', '6000990000000002'] }]));
  assert.match(whole, /6000990000000001、6000990000000002 在同一张表里逐行相同，认定或撤回都用于这 253 行/, 'one answer says how much it decides');
  const files = h.sameSideGroupMarkup(group([{ left: row('1', '100.00'), right: row('2', '100.00'), relation: 'unproved',
    judged: null, kept: null, amount_difference: null, covers_rows: 40, covers_accounts: null, covers_amounts: { CNY: '4000.00' } }]));
  assert.match(files, /两份文件写的编号种类或对方不同，其余逐行对应，认定或撤回都用于这 40 行，共 [^<]*4,000\.00/);
  assert.doesNotMatch(equal, /相差 1 天/);
  const booked = h.sameSideGroupMarkup(group([{ left: row('1', '100.00'), right: { ...row('2', '100.00'), trade_time: '2026-03-05 09:10:11' },
    relation: 'unproved', judged: null, kept: null, amount_difference: null }]));
  assert.match(booked, /相差 1 天/, 'one file gives the day of the payment, the other the day it was booked');
});
