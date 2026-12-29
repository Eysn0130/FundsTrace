import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';

// The real label-mark code from static/app.js with synthetic nodes. No server, browser or business data.
const app = readFileSync(new URL('../static/app.js', import.meta.url), 'utf8');
const start = app.indexOf('const TRACE_NODE_DOT_SHAPES'), end = app.indexOf('// Commands retain their opening selection', start);
assert.ok(start >= 0 && end > start);

function node(data, label) {
  const children = [];
  const shape = (name, attrs) => ({ name, attrs: { ...attrs }, removed: false, get: key => key === 'name' ? name : undefined,
    attr(next) { if (typeof next === 'object') Object.assign(this.attrs, next); else return this.attrs[next]; },
    remove() { this.removed = true; children.splice(children.indexOf(this), 1); }, show() {} });
  const lines = label.split('\n');
  const text = { ...shape('text-shape', { text: label }), getBBox: () => ({ minX: -50, maxX: 50, minY: 20, maxY: 20 + 15 * lines.length }) };
  text.attr = key => key === 'text' ? label : undefined;
  children.push(text);
  const group = { get: key => key === 'children' ? children : undefined,
    addShape: (_kind, { name, attrs }) => { const s = shape(name, attrs); children.push(s); return s; } };
  return { children, getModel: () => ({ id: data.account, label, data }), getContainer: () => group };
}
function harness() {
  const context = vm.createContext({ shownName: (name, queried, none = '未提供户名') => name || (queried ? `${queried}（查询户名）` : none), state: { graphView: { traceDotNodes: new Set(), cardMarkNodes: new Set(), exportDepth: 0 } },
    graphTextSize: text => ({ width: String(text).length * 6 + 12 }), effectiveGraphLabelStyle: () => ({ fill: '#223344' }),
    indexNodeHit: () => ({ minX: 0, maxX: 1, minY: 0, maxY: 1 }) });
  // The dot's colour comes from the 2+1 queue state kept beside the edge dots.
  const asking = app.indexOf('const DOT_PAINT='), askingEnd = app.indexOf('/* P0-3: a small dot', asking);
  assert.ok(asking >= 0 && askingEnd > asking);
  vm.runInContext(app.slice(asking, askingEnd) + app.slice(start, end), context);
  return context;
}
const names = item => item.children.map(shape => shape.name).filter(name => name !== 'text-shape');

test('only cards other than the number the label shows count, and a name leaf has none', () => {
  const h = harness();
  assert.deepEqual([...h.otherCards({ account: 'SYN-A', display_account: '6222-NEW', cards: ['6222-OLD', '6222-NEW', '6222-OLD'] })], ['6222-OLD']);
  assert.deepEqual([...h.otherCards({ account: 'SYN-A', cards: ['SYN-A'] })], [], 'without a card label the account itself is shown');
  assert.deepEqual([...h.otherCards({ account: 'SYN-A', display_account: '6222-NEW', cards: ['6222-NEW'] })], []);
  assert.deepEqual([...h.otherCards({ account: 'fte_x', name_leaf: true, cards: ['6222-OLD'] })], []);
});

test('the circled ! sits after the number line, the subtotal dot keeps its place, and both go with the label', () => {
  const h = harness(), data = { account: 'SYN-A', display_account: '6222-NEW', cards: ['6222-OLD', '6222-NEW'],
    terminal_subtotals: [{ label: '现金收入', trace_anchors: ['9'] }] };
  const item = node(data, '合成户名\n6222-NEW\n现金收入 1笔·1.00');
  h.state.graphView.cardMarkNodes.add('SYN-A'); h.state.graphView.traceDotNodes.add('SYN-A');
  h.syncTraceNodeDot(item);
  assert.deepEqual(names(item), ['funds-card-mark-target', 'funds-card-mark', 'funds-card-mark-text', 'funds-trace-node-dot-target', 'funds-trace-node-dot']);
  const mark = item.children.find(shape => shape.name === 'funds-card-mark').attrs, dot = item.children.find(shape => shape.name === 'funds-trace-node-dot').attrs;
  // Line 1 is "6222-NEW" (8 characters, 48 wide): its right end is at 24.
  assert.ok(mark.y < 20 + 15 * 1.5 && mark.y >= 20 + 15 * 1.5 - 5, 'raised to the top right of the number'); assert.ok(mark.x - mark.r >= 24, 'right of the number');
  assert.equal(item.children.find(shape => shape.name === 'funds-card-mark-text').attrs.text, '!');
  assert.equal(dot.y, 20 + 15 * 2.5); assert.equal(dot.x, ('现金收入 1笔·1.00'.length * 6) / 2 + 5, 'the subtotal dot keeps its former place');
  h.state.graphView.exportDepth = 1; h.syncTraceNodeDot(item);
  assert.deepEqual(names(item), [], 'never in an exported image');
  h.state.graphView.exportDepth = 0; h.state.graphView.cardMarkNodes.clear(); h.syncTraceNodeDot(item);
  assert.deepEqual(names(item), ['funds-trace-node-dot-target', 'funds-trace-node-dot']);
});

test('a later mark on the same line takes the next free place instead of covering the first', () => {
  const h = harness(), item = node({ account: 'SYN-B' }, '户名\n6222-NEW');
  const marks = h.labelLineMarks(item), first = marks.place(1, 12), second = marks.place(1, 5);
  assert.ok(second.x - 2.5 >= first.x + 6, 'side by side, not stacked');
  assert.equal(first.y, second.y);
});

test('a pair question marks its own subtotal line before a traced step does', () => {
  const h = harness(), data = { account: 'SYN-A', terminal_subtotals: [{ label: '现金收入', trace_anchors: ['9'] }, { label: '无对手方支出' }] };
  const item = node(data, '合成户名\n现金收入 1笔·1.00\n无对手方支出 1笔·43.00'), y = () => item.children.find(shape => shape.name === 'funds-trace-node-dot').attrs.y;
  h.state.graphView.traceDotNodes.add('SYN-A'); h.syncTraceNodeDot(item);
  assert.equal(y(), 20 + 15 * 1.5);
  h.state.graphView.mirrorDotNodes = new Map([['SYN-A', new Map([['无对手方支出', [{ group_key: 'g1', anchor: '10' }]]])]]);
  h.syncTraceNodeDot(item);
  assert.equal(y(), 20 + 15 * 2.5);
});

test('rows whose direction is open have a line of their own under the subtotals, with the dot when no subtotal asks', () => {
  const h = harness(), from = app.indexOf('function nodeLabel(n) {');
  Object.assign(h, { FundsMoney: { count: String }, totalLabel: totals => totals.map(item => item.amount + item.currency).join('，') });
  vm.runInContext(app.slice(from, app.indexOf('/* ----------', from)), h);
  const fee = { label: '费用', cnt: 2, amount_totals: [{ currency: 'CNY', amount: '3.00' }] };
  const data = { account: 'SYN-A', name: '合成户名', terminal_subtotals: [fee],
    open_rows: { cnt: 2, amount_totals: [{ currency: 'CNY', amount: '80.00' }], source_id: 'a'.repeat(32) } };
  const label = h.nodeLabel(data);
  assert.equal(label, '合成户名\nSYN-A\n费用 2笔·3.00CNY\n收付待定 2条·80.00CNY');
  assert.ok(!h.nodeLabel({ ...data, open_rows: undefined }).includes('收付待定'));
  const item = node(data, label);
  h.state.graphView.traceDotNodes.add('SYN-A'); h.syncTraceNodeDot(item);
  const at = () => item.children.find(shape => shape.name === 'funds-trace-node-dot').attrs.y;
  assert.equal(at(), 20 + 15 * 3.5, 'on its own line');
  assert.equal(h.traceNodeDotLine({ data }), 1);
  fee.trace_anchors = ['9']; h.syncTraceNodeDot(item);
  assert.equal(at(), 20 + 15 * 2.5, 'a subtotal that asks comes first');
});
