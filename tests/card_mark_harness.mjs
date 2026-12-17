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
  const context = vm.createContext({ state: { graphView: { traceDotNodes: new Set(), cardMarkNodes: new Set(), exportDepth: 0 } },
    graphTextSize: text => ({ width: String(text).length * 6 + 12 }), effectiveGraphLabelStyle: () => ({ fill: '#223344' }),
    indexNodeHit: () => ({ minX: 0, maxX: 1, minY: 0, maxY: 1 }) });
  vm.runInContext(app.slice(start, end), context);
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

test('a possible repeat puts a yellow dot outside the circled ! on the number line', () => {
  const h = harness(), data = { account: 'SYN-A', display_account: '6222-NEW', cards: ['6222-OLD', '6222-NEW'],
    possible_repeats: { accounts: [{ account: 'SYN-B', records: 30 }], legs: 0 } };
  const item = node(data, '合成户名\n6222-NEW');
  h.state.graphView.cardMarkNodes.add('SYN-A'); h.state.graphView.repeatDotNodes = new Set(['SYN-A']);
  h.syncTraceNodeDot(item);
  const mark = item.children.find(shape => shape.name === 'funds-card-mark').attrs, dot = item.children.find(shape => shape.name === 'funds-repeat-dot').attrs;
  assert.ok(dot.x - dot.r >= mark.x + mark.r, 'outside the circle, not over it'); assert.equal(dot.y, mark.y);
  assert.equal(dot.fill, '#ffb81c', 'the same yellow dot');
  assert.equal(h.possibleRepeat({ possible_repeats: { accounts: [], legs: 2 } }), true);
  assert.equal(h.possibleRepeat({ possible_repeats: { accounts: [], legs: 0 } }), false);
  assert.equal(h.possibleRepeat({ name_leaf: true, possible_repeats: { accounts: [{}], legs: 0 } }), false);
  h.state.graphView.repeatDotNodes.clear(); h.syncTraceNodeDot(item);
  assert.ok(!item.children.some(shape => shape.name.startsWith('funds-repeat-dot')));
});
