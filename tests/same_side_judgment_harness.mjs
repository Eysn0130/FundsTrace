import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';

// The real same-side dot and 同侧 column code from static/app.js, with
// synthetic graph data and pair pages. No server, browser or business data.
const app = readFileSync(new URL('../static/app.js', import.meta.url), 'utf8');
const slice = (from, to) => {
  const start = app.indexOf(from), end = app.indexOf(to, start);
  assert.ok(start >= 0 && end > start, `${from} not found`);
  return app.slice(start, end);
};
const code = slice('function sameSideDotEdgeHits(', 'function mirrorJudgmentBinding(')
  + slice('const SAME_SIDE_RELATIONS', 'async function submitSameSideDecision(');

function harness() {
  const escape = value => String(value).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  const context = vm.createContext({
    edgeKey: m => m.source + '=>' + m.target, esc: escape, fmtCount: value => String(value),
    moneyHtml: (value, currency) => escape(`${currency} ${value}`),
  });
  vm.runInContext(code, context);
  return context;
}
const edge = (ids, source = 'SYN-A', target = 'SYN-B') => ({ source, target, ids });

test('an edge holding both records of an open pair carries the dot, anchored at the first', () => {
  const h = harness();
  const pending = [{ group_key: 'g1', member_ids: ['3', '5', '8'], open_pairs: [['3', '8'], ['5', '8']] }];
  const hits = h.sameSideDotEdgeHits([edge([3, 8]), edge([5], 'SYN-A', 'SYN-C'), edge([5, 9], 'SYN-C', 'SYN-D')], pending);
  assert.deepEqual([...hits.keys()], ['SYN-A=>SYN-B']);
  assert.deepEqual(JSON.parse(JSON.stringify(hits.get('SYN-A=>SYN-B'))), [{ group_key: 'g1', anchor: '3', kind: 'same_side' }]);
  assert.equal(h.sameSideDotEdgeHits([edge([3, 5])], pending).size, 0, 'two records of no open pair: no dot');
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
      { left: row('3', 'A.csv', 'SYN-1-23'), right: row('5', 'B.csv', 'SYN-12-3'), relation: 'same_number', judged: 'same' }] } }] } };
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
