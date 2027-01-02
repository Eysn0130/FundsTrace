// The window of the pairs nobody is asked about: what it sends, and what a late answer may not do.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';

const source = readFileSync(new URL('../static/possible-pairs.js', import.meta.url), 'utf8');
const settle = async () => { for (let i = 0; i < 40; i += 1) await Promise.resolve(); };
const row = (id, extra = {}) => ({ id, trade_time: '2041-03-05 10:00:00', amount: '40.00', currency: 'CNY', source_file: 'a.csv', source_row: 3, ...extra });
const pair = n => ({ payer: row(`${n}1`), payee: row(`${n}2`), payer_account: 'SYN-A', payee_account: 'SYN-B' });
const list = (pairs, more = {}) => ({ analysis_revision: 'r1', total: pairs.length, couples: 1,
  items: pairs.length ? [{ books: [{ account: 'SYN-A', holder: '<甲>' }, { account: 'SYN-B', holder: '' }], total: pairs.length, pairs }] : [], ...more });

function page(reply) {
  const nodes = {}, sent = [], events = [];
  const node = id => nodes[id] ??= { id, hidden: true, disabled: false, textContent: '', innerHTML: '', open: false, on: {}, classList: { toggle() {} },
    addEventListener(name, call) { this.on[name] = call; }, querySelectorAll: () => [],
    showModal() { this.open = true; }, close() { this.open = false; this.on.close?.(); } };
  const window = { FundsMoney: { count: String, currency: (amount, currency) => `${currency} ${amount}` }, dispatchEvent: event => events.push(event) };
  const fetch = async (path, options) => {
    const body = options?.body ? JSON.parse(options.body) : null;
    sent.push({ path, body });
    const [value, status = 200] = await reply(path, body);
    return { ok: status < 400, status, json: async () => value };
  };
  vm.runInNewContext(source, { window, document: { getElementById: node }, fetch, URLSearchParams,
    CustomEvent: class { constructor(type, more) { Object.assign(this, { type, ...more }); } } });
  const pick = (key, checked = true) => node('possiblePairsList').on.change({ target: { closest: () => ({ checked, dataset: { pair: key } }) } });
  return { node, sent, events, pick, pairs: window.FundsPossiblePairs };
}

test('the line stands only where there are such pairs, and for the case shown', async () => {
  let current = true, total = 2;
  const ui = page(async () => [list([pair(1), pair(2)].slice(0, total))]);
  await ui.pairs.refresh({ caseId: 7 }, () => current);
  assert.equal(ui.node('possiblePairs').hidden, false);
  assert.equal(ui.node('possiblePairs').textContent, '可能为同一笔、未核对 2 对');
  total = 0;
  await ui.pairs.refresh({ caseId: 7 }, () => current);
  assert.equal(ui.node('possiblePairs').hidden, true);
  total = 1; current = false;
  await ui.pairs.refresh({ caseId: 7 }, () => current);
  assert.equal(ui.node('possiblePairs').hidden, true, 'an answer for a case that is gone shows nothing');
});

test('only the pairs marked are sent, once, with the revision they were read at', async () => {
  let left = [pair(1), pair(2), pair(3)], release;
  const ui = page(async (path, body) => {
    if (!body) return [list(left)];
    await new Promise(resolve => { release = resolve; });
    left = [pair(3)];
    return [{ decisions: 2 }];
  });
  await ui.pairs.refresh({ caseId: 7 }, () => true);
  ui.node('possiblePairs').onclick(); await settle();
  assert.match(ui.node('possiblePairsList').innerHTML, /&lt;甲&gt; SYN-A/);
  assert.match(ui.node('possiblePairsList').innerHTML, /a\.csv · 原行 3/);
  assert.equal(ui.node('possiblePairsSame').disabled, true);
  ui.pick('11:12'); ui.pick('21:22'); ui.pick('31:32'); ui.pick('31:32', false);
  ui.node('possiblePairsSame').onclick(); ui.node('possiblePairsSeparate').onclick(); await settle();
  assert.equal(ui.node('possiblePairsSeparate').disabled, true);
  release(); await settle();
  const posts = ui.sent.filter(item => item.body);
  assert.deepEqual(posts.map(item => item.body), [{ verdict: 'same', analysis_revision: 'r1',
    pairs: [{ payer_id: '11', payee_id: '12' }, { payer_id: '21', payee_id: '22' }] }]);
  assert.equal(ui.node('possiblePairsStatus').textContent, '已认定 2 对为同一笔，各只计一次');
  assert.deepEqual(ui.events.map(event => [event.type, event.detail.caseId]), [['funds:possible-pairs-answered', 7]]);
});

test('a refused answer says why and shows the list as it stands', async () => {
  let reads = 0;
  const ui = page(async (path, body) => body ? [{ error: { message: '分析已更新' } }, 409] : (reads += 1, [list([pair(1)])]));
  await ui.pairs.refresh({ caseId: 7 }, () => true);
  ui.node('possiblePairs').onclick(); await settle();
  ui.pick('11:12'); ui.node('possiblePairsSeparate').onclick(); await settle();
  assert.deepEqual([ui.node('possiblePairsStatus').textContent, reads, ui.events.length, ui.node('possiblePairsSame').disabled], ['分析已更新', 3, 0, true]);
});

test('an answer that comes back after another case is shown changes nothing there', async () => {
  let shown = 7, release;
  const ui = page(async (path, body) => {
    if (body) { await new Promise(resolve => { release = resolve; }); return [{ decisions: 1 }]; }
    return [list([pair(path.includes('/8/') ? 8 : 1)])];
  });
  const current = context => context.caseId === shown;
  await ui.pairs.refresh({ caseId: 7 }, current);
  ui.node('possiblePairs').onclick(); await settle();
  ui.pick('11:12'); ui.node('possiblePairsSame').onclick(); await settle();
  shown = 8;
  await ui.pairs.refresh({ caseId: 8 }, current);
  assert.equal(ui.node('possiblePairsDialog').open, false);
  const reads = ui.sent.length;
  release(); await settle();
  assert.deepEqual([ui.sent.length, ui.events.length], [reads, 0]);
});
