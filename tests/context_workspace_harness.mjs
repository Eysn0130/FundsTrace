import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';

const app = readFileSync(new URL('../static/app.js', import.meta.url), 'utf8');
const workflow = readFileSync(new URL('../static/workflow-ui.js', import.meta.url), 'utf8');
const money = readFileSync(new URL('../static/money.js', import.meta.url), 'utf8');
const section = (start, end) => {
  const offset = app.indexOf(start), finish = app.indexOf(end, offset);
  assert.ok(offset >= 0 && finish > offset, `missing public source section ${start}`);
  return app.slice(offset, finish);
};
const flush = async () => { for (let i = 0; i < 20; i += 1) await Promise.resolve(); };
function deferred() { let resolve, reject; const promise = new Promise((yes, no) => { resolve = yes; reject = no; }); return { promise, resolve, reject }; }
const decode = value => value.replace(/&(amp|lt|gt|quot|#39);/g, (_match, key) => ({ amp: '&', lt: '<', gt: '>', quot: '"', '#39': "'" }[key]));

// The DOM preserves real ancestry, detached-control identity and event order.
// Rendering, selection, recommendations and workflow orchestration are real.
function harness() {
  let document;
  const matches = (node, selector) => {
    if (!node || node.tagName === '#TEXT') return false;
    if (selector === ':focus') return document.activeElement === node;
    if (selector.includes(':checked')) { if (!node.checked) return false; selector = selector.replace(':checked', ''); }
    if (selector.includes(':not(:disabled)')) { if (node.disabled) return false; selector = selector.replace(':not(:disabled)', ''); }
    const attrs = [...selector.matchAll(/\[([\w-]+)(?:=["']?([^"'\]]*)["']?)?\]/g)];
    selector = selector.replace(/\[[^\]]*\]/g, '');
    for (const [, name, value] of attrs) {
      const actual = node.getAttribute(name);
      if (actual === null || value !== undefined && actual !== value) return false;
    }
    const id = selector.match(/#([\w-]+)/)?.[1];
    if (id && node.id !== id) return false;
    for (const [, name] of selector.matchAll(/\.([\w-]+)/g)) if (!node.classList.contains(name)) return false;
    const tag = selector.match(/^[\w-]+/)?.[0];
    return !tag || node.tagName === tag.toUpperCase();
  };
  class Element {
    constructor(tag = 'div') {
      this.tagName = tag.toUpperCase(); this.children = []; this.parentElement = null; this.attributes = new Map();
      this.listeners = new Map(); this.style = {}; this.value = ''; this.disabled = false; this.hidden = false;
      this.checked = false; this.tabIndex = 0; this.scrollLeft = this.scrollTop = 0; this.clientWidth = 320;
      this.offsetWidth = 160; this.offsetHeight = 40; this._text = ''; this._html = '';
      this.dataset = new Proxy({}, { set: (object, key, value) => {
        object[key] = String(value); this.attributes.set('data-' + key.replace(/[A-Z]/g, letter => '-' + letter.toLowerCase()), String(value)); return true;
      } });
      const classes = new Set();
      this.classList = { contains: name => classes.has(name),
        add: (...names) => names.forEach(name => classes.add(name)), remove: (...names) => names.forEach(name => classes.delete(name)),
        toggle(name, force) { const on = force ?? !classes.has(name); if (on) classes.add(name); else classes.delete(name); return on; } };
    }
    get id() { return this.attributes.get('id') || ''; }
    set id(value) { this.attributes.set('id', String(value)); }
    get open() { return this.attributes.has('open'); }
    set open(value) { if (value) this.setAttribute('open', ''); else this.removeAttribute('open'); }
    get name() { return this.attributes.get('name') || ''; }
    set name(value) { this.attributes.set('name', String(value)); }
    get className() { return this.attributes.get('class') || ''; }
    set className(value) { for (const name of this.className.split(/\s+/)) this.classList.remove(name); this.attributes.set('class', value); this.classList.add(...value.split(/\s+/).filter(Boolean)); }
    get isConnected() { return this === document?.root || !!this.parentElement?.isConnected; }
    get textContent() { return this._text + this.children.map(child => child.textContent).join(''); }
    set textContent(value) { this.replaceChildren(); this._text = String(value ?? ''); this._html = ''; }
    get innerHTML() { return this._html; }
    set innerHTML(value) {
      this.replaceChildren(); this._text = ''; this._html = String(value);
      const stack = [this], voids = new Set(['INPUT', 'IMG', 'BR', 'HR', 'META', 'LINK']);
      for (const token of String(value).matchAll(/<\/?([a-z][\w:-]*)\b([^>]*?)>|([^<]+)/gi)) {
        if (token[3]) { const text = new Element('#text'); text._text = decode(token[3]); stack.at(-1).appendChild(text); continue; }
        if (token[0].startsWith('</')) { if (stack.length > 1) stack.pop(); continue; }
        const child = new Element(token[1]);
        for (const [, name, quoted, single, bare] of token[2].matchAll(/([\w-]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g)) child.setAttribute(name, decode(quoted ?? single ?? bare ?? ''));
        stack.at(-1).appendChild(child);
        if (!voids.has(child.tagName) && !token[0].endsWith('/>')) stack.push(child);
      }
    }
    setAttribute(name, value) {
      value = String(value);
      if (name === 'class') { this.className = value; return; }
      this.attributes.set(name, value);
      if (name.startsWith('data-')) this.dataset[name.slice(5).replace(/-([a-z])/g, (_match, letter) => letter.toUpperCase())] = value;
      else if (['hidden', 'disabled', 'checked'].includes(name)) this[name] = true;
      else if (name === 'tabindex') this.tabIndex = Number(value);
      else if (name === 'value') this.value = value;
      else if (name === 'style') for (const declaration of value.split(';')) { const [key, val] = declaration.split(':'); if (val) this.style[key.trim()] = val.trim(); }
    }
    getAttribute(name) { return this.attributes.get(name) ?? null; }
    removeAttribute(name) { this.attributes.delete(name); if (['hidden', 'disabled'].includes(name)) this[name] = false; }
    appendChild(child) { child.remove(); child.parentElement = this; this.children.push(child); return child; }
    append(...children) {
      for (const child of children) {
        if (typeof child !== 'string') { this.appendChild(child); continue; }
        const text = new Element('#text');
        text.textContent = child;
        this.appendChild(text);
      }
    }
    after(child) { const parent = this.parentElement; child.remove(); parent.children.splice(parent.children.indexOf(this) + 1, 0, child); child.parentElement = parent; }
    remove() {
      if (document?.activeElement && this.contains(document.activeElement)) document.activeElement = document.body;
      if (this.parentElement) this.parentElement.children.splice(this.parentElement.children.indexOf(this), 1);
      this.parentElement = null;
    }
    replaceChildren(...children) { for (const child of [...this.children]) child.remove(); this._text = ''; this.append(...children); }
    contains(node) { return node === this || this.children.some(child => child.contains(node)); }
    matches(selector) { return selector.split(',').some(part => matches(this, part.trim())); }
    closest(selector) { for (let node = this; node; node = node.parentElement) if (node.matches(selector)) return node; return null; }
    querySelectorAll(selector) {
      const all = this.children.flatMap(child => [child, ...child.querySelectorAll('*')]);
      return all.filter(node => selector.split(',').some(part => {
        const tokens = part.trim().split(/\s+/), leaf = tokens.pop();
        if (!matches(node, leaf)) return false;
        let parent = node.parentElement;
        for (const token of tokens.reverse()) { while (parent && !matches(parent, token)) parent = parent.parentElement; if (!parent) return false; parent = parent.parentElement; }
        return true;
      }));
    }
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
    addEventListener(type, handler, options = false) {
      const list = this.listeners.get(type) || []; list.push({ handler, capture: options === true || !!options.capture }); this.listeners.set(type, list);
    }
    removeEventListener(type, handler) { this.listeners.set(type, (this.listeners.get(type) || []).filter(item => item.handler !== handler)); }
    fire(type, options = {}) {
      const event = { type, target: this, key: '', relatedTarget: null, bubbles: !['scroll', 'resize'].includes(type), defaultPrevented: false, stopped: false,
        preventDefault() { this.defaultPrevented = true; }, stopPropagation() { this.stopped = true; }, ...options };
      const path = []; for (let node = this; node; node = node.parentElement) path.push(node);
      const results = [], invoke = (node, capture) => {
        event.currentTarget = node;
        for (const item of node.listeners.get(type) || []) if (item.capture === capture) results.push(item.handler(event));
        if (!capture) results.push(node['on' + type]?.(event));
      };
      for (const node of [...path].reverse()) { invoke(node, true); if (event.stopped) break; }
      if (!event.stopped) for (const node of event.bubbles ? path : [this]) { invoke(node, false); if (event.stopped) break; }
      event.completion = Promise.all(results); return event;
    }
    click() { return this.disabled ? Promise.resolve() : this.fire('click').completion; }
    dispatchEvent(event) { return !this.fire(event.type, event).defaultPrevented; }
    focus() {
      if (!this.isConnected || this.disabled) return;
      const previous = document.activeElement; document.activeElement = this;
      if (previous !== this) previous?.fire('focusout', { relatedTarget: this });
      this.fire('focusin', { relatedTarget: previous });
    }
    getBoundingClientRect() { return { left: 20, right: 180, top: 20, bottom: 60, width: 160, height: 40 }; }
  }
  document = { root: new Element('#document'), body: new Element('body'), documentElement: new Element('html'), activeElement: null,
    createElement: tag => new Element(tag), getElementById: id => document.root.querySelector('#' + id),
    querySelector: selector => document.root.querySelector(selector), querySelectorAll: selector => document.root.querySelectorAll(selector),
    addEventListener: (...args) => document.root.addEventListener(...args), removeEventListener: (...args) => document.root.removeEventListener(...args) };
  document.root.appendChild(document.body); document.activeElement = document.body;
  const add = (parent, id, tag = 'div') => { const node = new Element(tag); node.id = id; parent.appendChild(node); return node; };
  const modal = add(document.body, 'ctxModal'); modal.style.display = 'none';
  for (const id of ['ctxCaseName', 'ctxAnchor', 'ctxPos', 'ctxTotal', 'ctxSelected', 'ctxTrackedCount', 'ctxTrackStatus', 'ctxAnswerStatus', 'ctxSuggest', 'ctxBody', 'ctxDetail', 'ctxDetailContent']) add(modal, id);
  add(modal, 'ctxDetailBack', 'button'); add(modal, 'ctxTraceThis', 'button');
  const tabs = add(modal, 'ctxTabs');
  for (const mode of ['all', 'source', 'target']) { const tab = add(tabs, `ctxMode-${mode}`, 'button'); tab.className = 'stab'; tab.dataset.mode = mode; }
  add(modal, 'ctxX', 'input').value = '5'; add(modal, 'ctxStart', 'input'); add(modal, 'ctxEnd', 'input');
  const track = add(modal, 'ctxTrack', 'button'); add(track, 'ctxTrackLabel'); add(modal, 'ctxClose', 'button'); add(modal, 'ctxCancel', 'button');
  const viewport = add(modal, 'ctxTableScroll'); const table = add(viewport, 'ctxTable', 'table'); add(table, 'ctxTbody', 'tbody');
  for (const id of ['ctxScrollLeft', 'ctxScrollRight', 'ctxHorizontalPosition']) add(modal, id, id === 'ctxHorizontalPosition' ? 'input' : 'button');
  for (const id of ['btnCloseDrawer', 'drawer', 'drawerBody', 'btnImport', 'btnImport2', 'importModal', 'impPbar', 'impClose', 'impCancel', 'impQueue', 'impQueueStop',
    'impFile', 'impRe', 'impCommit', 'impChangeFile', 'impMapping', 'impPreviewScroll', 'impHorizontalPosition', 'impScrollLeft', 'impScrollRight', 'impPreviewTable',
    'flowTbody', 'canvasSel', 'flowCkAll', 'caseSelect', 'analysisLink', 'batchList']) add(document.body, id);
  const requests = [], trackCalls = [], reviewWrites = [], notices = [];
  let network = async () => { throw new Error('Unexpected request'); }, tracker = async () => true;
  const state = { caseId: 1, caseGeneration: 1, canvasId: 0, canvasGeneration: 1, ctx: null, tracked: new Set([12]),
    lastGraph: { nodes: [], edges: [], analysis_revision: 'b'.repeat(32), membership_digest: 'b'.repeat(64) }, graphView: { revision: 0 }, search: { page: 1 }, cases: [{ id: 1, name: '合成甲案' }, { id: 2, name: '合成乙案' }] };
  const window = new Element('#window'); window.appendChild(document.root);
  window.location = { href: 'http://synthetic.invalid/?case_id=1' }; window.history = { replaceState(_state, _title, url) { window.location.href = String(url); } };
  const fetch = async (path, options) => {
    requests.push({ path, options });
    const value = options?.method === 'DELETE' ? { ok: true } : await network(path, options);
    return { ok: true, status: 200, json: async () => value, text: async () => JSON.stringify(value) };
  };
  const context = vm.createContext({ state, document, window, exportWorkspace: null, caseWorkspace: null, URL, Set, Map, Event, AbortController, crypto, fetch,
    $: selector => document.querySelector(selector), $$: selector => document.querySelectorAll(selector),
    api: async (path, options) => (await fetch(path, options)).json(),
    jsonOpts: body => ({ headers: {'Content-Type':'application/json'}, body: JSON.stringify(body) }),
    trackFlows: (ids, guard) => { trackCalls.push([...ids]); reviewWrites.push(guard); return tracker(ids); },
    toast: (message, type) => notices.push({ message, type }),
    preferenceStorage: { setItem() {} }, cancelGraphLayout() {}, resetGraphView() {}, newGraphPresentation: () => ({}),
    revokePhotoCrop() {}, resetNodeWorkspace() {}, syncEdgeTypeControl() {}, closeDrawer() {}, syncFlowCkCount() {}, updateHeader() {}, resetBatchView() {},
    showNodeDrawer: async () => {}, showEdgeDrawer: async () => {}, loadGraph: async () => {}, renderGraph() {},
    bindTableHorizontalScroll(parts) { for (const node of Object.values(parts)) assert.ok(node); return { sync() {} }; },
    setTimeout: callback => { callback(); return 0; }, clearTimeout() {}, requestAnimationFrame: callback => { callback(); return 0; },
  });
  vm.runInContext(money, context);
  vm.runInContext(readFileSync(new URL('../static/principal-analysis.js', import.meta.url), 'utf8'), context);
  window.FundsFacts = context.FundsFacts;
  vm.runInContext(section('function esc(', 'function toast('), context);
  vm.runInContext(section('function mirrorRowNote(', '/* ---------------- 追踪上图'), context);
  vm.runInContext(section('let pendingCanvasId = 0;', 'async function loadCases()'), context);
  vm.runInContext(section('function caseContext()', '/* ---------------- 初始化'), context);
  vm.runInContext(section('async function reconcileCanvasError(', 'function bindCanvases('), context);
  vm.runInContext(section('let contextTableScroll = null;', 'async function loadBatches()'), context);
  vm.runInContext(section('function mirrorRowNote(', '/* ---------------- 追踪上图'), context);
  vm.runInContext('bindContextUI()', context);
  vm.runInContext(workflow, context);
  window.fire('DOMContentLoaded');
  return { state, document, requests, trackCalls, reviewWrites, notices, element: id => document.getElementById(id),
    network(handler) { network = handler; }, track(handler) { tracker = handler; }, run(code) { return vm.runInContext(code, context); },
    open(id = 12) { return vm.runInContext(`openContext(${id})`, context); }, load() { return vm.runInContext('loadContext()', context); },
    close() { return document.getElementById('ctxClose').click(); }, selectCase(id) { return vm.runInContext(`selectCase(${id})`, context); },
    rows() { return document.querySelectorAll('#ctxTbody tr').filter(row => row.querySelectorAll('td').length === 14); },
    box(id) { return document.querySelector(`#ctxTbody .ctx-ck[data-id="${id}"]`); }, cards() { return document.querySelectorAll('#ctxSuggest .sg-item').filter(card => {
      for (let node = card; node; node = node.parentElement) if (node.hidden || node.style.display === 'none') return false;
      return true;
    }); },
    check(id, checked) { const box = this.box(id); assert.ok(box, `missing visible checkbox ${id}`); box.checked = checked; return box.fire('change').completion; },
    change(id, value) { const node = document.getElementById(id); node.value = value; return node.fire('change').completion; },
    mode(value) { return document.getElementById(`ctxMode-${value}`).click(); },
    submit() { return document.getElementById('ctxTrack').click(); },
  };
}

function result(account = 'SYN-CURRENT') {
  const flow = (id, rn, dir, book, extra = {}) => ({ id, rn, dir, book, trade_time: '2026-10-17 12:34:56',
    payer_name: '合成来款方', payer_account: 'SYN-PAYER', payee_name: '合成收款方', payee_account: 'SYN-PAYEE',
    self_account: book === 'self' ? (dir === 'in' ? 'SYN-PAYEE' : 'SYN-PAYER') : (dir === 'in' ? 'SYN-PAYER' : 'SYN-PAYEE'),
    amount: '9007199254740993.07', currency: 'CNY', balance: null, summary: '合成交易摘要',
    review_fields: { account: 'SYN-PAYEE', name: '合成收款方', direction: dir === 'in' ? '贷' : '借',
      book_direction: dir, book_direction_basis: 'source_marker' },
    review_roles: [], ...extra });
  const anchor = flow(12, 3, 'out', 'self', { context_relation: 'anchor', payee_name: account });
  return { account, anchor, total: 9, pos: 3, analysis_revision: 'b'.repeat(32), rows: [
    flow(11, 2, 'in', 'self', { trade_time: '2026-10-17 12:33:56', context_relation: 'before', review_roles: ['source'] }), anchor,
    flow(13, 4, 'out', 'counter', { balance: '-10000000000000.01', trade_time: '2026-10-17 12:35:56', context_relation: 'after', review_roles: ['target'] }),
    flow(14, 5, 'out', 'self', { trade_time: '2026-10-18 12:36:56', context_relation: 'after', review_roles: ['target'] })],
    review: { token: 'a'.repeat(32), pair: { status: 'unknown', candidate_ids: [] }, principal: { source: {
      status: 'unknown', assessment: [{ status: 'unknown', message: `合成来源证据-${account}` }],
      targets: [{ amount: '100.00', min: '0.00', max: '100.00', fifo: null }], currency: 'CNY' } } },
    suggestions: { sources: [{ ids: ['11'], account: 'SYN-SOURCE', name: '合成来源', score: 88, currency: 'CNY', evidence: {
      conditional_group_share: { min: '0.00', max: '0.40' }, basis: '12:33:56 的 1 条流水是锚点前的候选入账。' } }],
      targets: [{ ids: ['13'], account: 'SYN-TARGET', name: '合成去向', score: 62 }] } };
}
async function opened(h, data = result()) {
  // A case switch clears graph authority. Complete the new binding's read
  // before acting on its table, just as the workbench does.
  if (h.state.graphLoading) {
    h.state.lastGraph = { nodes: [], edges: [], analysis_revision: 'b'.repeat(32), membership_digest: 'b'.repeat(64) };
    h.state.graphLoading = false;
  }
  h.network(async () => data); await h.open();
}

test('bounded unknown posting windows disclose omitted ties in the existing detail', async () => {
  const h = harness(), data = result();
  data.ordering = {status:'partial', reasons:['neighbor_boundary_order_unknown', 'posting_order_unknown']};
  await opened(h, data);
  assert.deepEqual(h.element('ctxSuggest').querySelectorAll('h3').map(heading => heading.textContent), ['来源', '去向']);
  assert.match(h.element('ctxPos').textContent, /边界同刻记录无法排序，未任意截取/);
  assert.match(h.element('ctxPos').textContent, /同刻记录先后未确定/);
});
const cells = row => row.querySelectorAll('td');
const picked = card => card.getAttribute('aria-pressed') === 'true' || card.classList.contains('picked');
const sourceCard = h => h.cards().find(card => (card.dataset.ids || '').split(',').includes('11'));
const cardJudgment = card => card.parentElement.querySelector('.sg-judgment').textContent;

test('context rows display proved directions and maintain original order, exact money and tracking', async () => {
  const h = harness(), data = result(); data.rows[0].summary = '<img src=x onerror="SYN"> & "合成"';
  Object.assign(data.rows[0].review_fields, { direction: null, book_direction_basis: 'source_own_endpoint' });
  data.rows[0].payer_name = '<b>合成来款方</b>'; await opened(h, data);
  const rows = h.rows(); assert.equal(rows.length, 4);
  for (const row of rows) assert.equal(cells(row).length, 14);
  assert.match(cells(rows[0])[4].textContent, /之前/); assert.match(cells(rows[1])[4].textContent, /本笔/);
  assert.match(cells(rows[2])[4].textContent, /之后/);
  assert.equal(cells(rows[0])[2].textContent, 'SYN-PAYEE');
  assert.equal(cells(rows[0])[5].textContent, '入账据收款方'); assert.equal(cells(rows[2])[5].textContent, '出账');
  for (const [basis, label] of [['user_word', '据您指定'], ['balances', '据余额'], ['amount_sign', '据金额正负'], ['source_words', '']]) {
    const again = harness(), shown = result();
    shown.rows[2].review_fields.book_direction_basis = basis; await opened(again, shown);
    assert.equal(cells(again.rows()[2])[5].textContent, '出账' + label);
  }
  assert.match(cells(rows[0])[6].textContent, /9,007,199,254,740,993\.07/);
  assert.equal(cells(rows[0])[7].textContent.trim(), '—'); assert.match(cells(rows[2])[7].textContent, /-10,000,000,000,000\.01/);
  assert.equal(cells(rows[0])[12].textContent, data.rows[0].summary); assert.equal(h.element('ctxTbody').innerHTML.includes('<img src=x'), false);
  assert.equal(h.element('ctxTbody').innerHTML.includes('<b>合成来款方</b>'), false);
  assert.equal(h.box(12), null); assert.match(rows[1].textContent, /已上图/); assert.equal(h.element('ctxTrackedCount').textContent, '已上图 1 条记录');
});

test('a record whose amount cannot be read says so beside its currency', async () => {
  const h = harness(), data = result(); Object.assign(data.rows[2], { amount: null, currency: 'USD' }); await opened(h, data);
  assert.equal(cells(h.rows()[2])[6].textContent, 'USD 金额待定');
});

test('score click only highlights rows and shows evidence; checking manually controls the CTA', async () => {
  const h = harness(); await opened(h);
  assert.equal(h.element('ctxTrack').disabled, true); assert.equal(h.element('ctxSelected').textContent, '已选 0 条');
  const card = sourceCard(h); assert.ok(card); assert.equal(card.tagName, 'BUTTON');
  assert.match(card.querySelector('.sg-score').textContent, /88/);
  assert.equal(cardJudgment(card), '');
  assert.equal(card.querySelector('.sg-evidence').hidden, true);
  await card.click(); assert.equal(h.box(11).checked, false); assert.equal(h.box(13).checked, false);
  assert.equal(h.rows()[0].classList.contains('clue-row'), true);
  assert.equal(picked(card), true); assert.equal(h.element('ctxSelected').textContent, '已选 0 条'); assert.equal(h.element('ctxTrack').disabled, true);
  assert.equal(card.querySelector('.sg-evidence').hidden, false);
  assert.match(card.querySelector('.sg-evidence').textContent, /12:33:56/);
  await h.check(11, true); assert.equal(picked(card), true);
  await card.click(); assert.equal(h.box(11).checked, true); assert.equal(h.box(12), null);
  assert.equal(picked(card), false); assert.equal(h.element('ctxTrack').disabled, false);
  await h.check(11, false);
  assert.equal(h.element('ctxTrack').disabled, true);
  assert.equal(h.requests.length, 1);
});

// Independent answers for result()'s Oct 17/18 rows. No timestamp is
// interpreted by this DOM fixture. The real server is exercised via pytest.
function answerWindow(h, ids) {
  h.network(async (path, options) => {
    const request = JSON.parse(options.body);
    if (path === '/api/context/window') {
      assert.deepEqual(request.flow_ids, ['11', '12', '13', '14']);
      return { state: 'resolved', flow_ids: ids };
    }
    assert.equal(path, '/api/context/summary');
    assert.deepEqual(request.flow_ids, ids);
    return h.state.ctx.data.review.directional_funds || {};
  });
}

test('a filter that leaves only part of an existing clue hides its complete score and judgment', async () => {
  const h = harness(), data = result();
  data.suggestions.targets[0].ids = ['13', '14'];
  data.suggestions.targets[0].currency = 'CNY';
  data.suggestions.targets[0].evidence = { conditional_group_share: { min: '0.20', max: '0.60' }, basis: '完整组合原行。', judgment: '所选入账可解释出账中的 0.20–0.60。' };
  data.review.trace_steps = [{direction:'target',status:'proven',row_ids:['13','14'],proof:{
    grade:'balance_partial',score:70,sentence:'所选入账可解释出账中的 0.20–0.60。'}}];
  await opened(h, data);
  assert.equal(h.cards().length, 2);
  const target = () => h.cards().find(card => card.dataset.key === 'target-0');
  assert.match(target().querySelector('.sg-allocation').textContent, /0.20–0.60/);
  assert.match(h.element('ctxSuggest').innerHTML, /部分对应 70 分/);
  assert.match(target().querySelector('.sg-score').textContent, /62/);
  assert.equal(cardJudgment(target()), '');
  answerWindow(h, ['11', '12', '13']);
  await h.change('ctxEnd', '2026-10-17');
  assert.equal(target().querySelector('.sg-allocation'), null);
  assert.doesNotMatch(h.element('ctxSuggest').innerHTML, /部分对应 70 分|0.20–0.60/);
  assert.match(target().querySelector('.sg-score').textContent, /—/);
  assert.equal(cardJudgment(target()), '筛选后只显示部分相关流水。');
  await target().click();
  assert.equal(h.rows().filter(row => row.classList.contains('clue-row')).length, 1);
  assert.equal(h.box(13).checked, false);
  assert.equal(h.trackCalls.length, 0);
});

test('screening out an anchor hides the aggregate judgment while source mode alone keeps it', async () => {
  const h = harness(), data = result();
  data.suggestions.sources[0].anchor_ids = ['12', '14'];
  await opened(h, data);
  await h.mode('source');
  assert.match(sourceCard(h).querySelector('.sg-score').textContent, /88/);
  answerWindow(h, ['11', '12', '13']);
  await h.change('ctxEnd', '2026-10-17');
  const clue = sourceCard(h);
  assert.match(clue.querySelector('.sg-score').textContent, /—/);
  assert.doesNotMatch(cardJudgment(clue), /覆盖/);
  await clue.click();
  assert.equal(h.rows().filter(row => row.classList.contains('clue-row')).length, 1);
  assert.equal(h.box(11).checked, false);
  assert.equal(h.trackCalls.length, 0);
});

test('proved same-transaction sources stay together with their own balances and individual tracking IDs', async () => {
  const h = harness(), data = result();
  const first = {...data.anchor, amount:'100.00', balance:'50.00', self_account:'SYN-PAYER',
    event_id:'SYN-PROVED', event_state:'confirmed', context_group:'event:SYN-PROVED', context_relation:'anchor'};
  const second = {...data.rows[2], trade_time:first.trade_time, amount:'100.00', balance:'200.00', self_account:'SYN-PAYEE',
    event_id:'SYN-PROVED', event_state:'confirmed', context_group:'event:SYN-PROVED', context_relation:'same_transaction'};
  data.anchor=first; data.rows=[first,second]; data.total=2;
  await opened(h,data);
  assert.match(h.element('ctxPos').textContent,/当前 2 条来源记录/);
  assert.doesNotMatch(h.element('ctxPos').textContent,/共 2 笔|第/);
  assert.deepEqual(h.rows().map(row=>cells(row)[4].querySelector('.context-ownership').textContent),['本笔','本笔']);
  assert.equal(cells(h.rows()[0])[7].textContent,'¥50.00');
  assert.equal(cells(h.rows()[1])[7].textContent,'¥200.00');
  assert.equal(h.box(12),null); assert.equal(h.box(13).dataset.id,'13');
  assert.equal(h.requests.length,1);
});

test('same-time unresolved sources never acquire a previous or next relation from their IDs', async () => {
  const h=harness(), data=result();
  data.rows.forEach(row=>{row.trade_time=data.anchor.trade_time; if (row !== data.anchor) row.context_relation = 'same_time';});
  await opened(h,data);
  assert.deepEqual(h.rows().map(row=>cells(row)[4].querySelector('.context-ownership').textContent),['同时间','本笔','同时间','同时间']);
  assert.equal(h.rows().length,4);
  assert.equal(h.requests.length,1);
});

test('direction filters locally and time resolves the bound rows before projecting money', async () => {
  const h = harness(); await opened(h); const reads = h.requests.length;
  await h.mode('source');
  assert.equal(h.requests.length, reads); assert.equal(h.rows().length, 1); assert.equal(h.box(13), null);
  await sourceCard(h).click(); assert.equal(h.box(11).checked, false);
  await h.check(11, true);
  await h.mode('target');
  assert.equal(h.rows().length, 2); assert.equal(h.box(11), null); assert.equal(sourceCard(h), undefined);
  assert.equal(h.element('ctxTrack').disabled, true);
  answerWindow(h, ['14']);
  await h.change('ctxStart', '2026-10-18');
  await h.change('ctxEnd', '2026-10-18');
  assert.equal(h.rows().length, 1); assert.ok(h.box(14));
  await h.change('ctxEnd', '2026-10-17');
  assert.equal(h.rows().length, 0); assert.match(h.element('ctxPos').textContent, /起始时间不能晚于结束时间/);
  const filtered = h.requests.slice(reads);
  assert.deepEqual(filtered.map(item => item.path), [
    '/api/context/window', '/api/context/summary', '/api/context/window', '/api/context/summary',
  ]);
  for (const item of filtered) {
    assert.equal(item.options.headers['X-FundsTrace-Review'], h.state.ctx.data.review.token);
    assert.deepEqual(JSON.parse(item.options.body).flow_ids,
      item.path.endsWith('/summary') ? ['14'] : ['11', '12', '13', '14']);
  }
  assert.equal(JSON.parse(filtered[2].options.body).end, '2026-10-18T23:59:59.999999');
  assert.equal(h.trackCalls.length, 0);
});

test('aggregate review starts with no anchor and disables direction modes until a row is chosen', async () => {
  const h = harness(), data = result();
  data.anchor = { ...data.anchor, id: null };
  data.review.kind = 'edge';
  h.network(async () => data);
  await h.run("openContext(null, {view: state.graphView, revision: 0, source: 'SYN-A', target: 'SYN-B', forward_ids: ['12'], reverse_ids: [], analysis_revision: state.lastGraph.analysis_revision, membership_digest: state.lastGraph.membership_digest})");
  assert.equal(h.requests[0].path, '/api/context/edge');
  assert.equal(h.state.ctx.flowId, null);
  assert.equal(h.element('ctxMode-source').disabled, true);
  assert.equal(h.element('ctxMode-target').disabled, true);
  assert.equal(h.element('ctxTotal').textContent, '共 4 条记录，');
  await sourceCard(h).click();
  assert.equal(h.box(11).checked, false);
  assert.equal(h.element('ctxTrack').disabled, true);
});

test('GET failure clears stale rows and offers a wide-table retry with tracking disabled', async () => {
  const h = harness(); await opened(h); h.network(async () => { throw new Error('合成读取故障'); }); await h.load();
  assert.equal(h.state.ctx.phase, 'error'); assert.equal(h.box(11), null); assert.equal(h.cards().length, 0);
  assert.equal(h.element('ctxTrack').disabled, true);
  const cell = h.element('ctxTbody').querySelector('td'); assert.ok(cell);
  assert.equal(cell.colSpan || Number(cell.getAttribute('colspan')), 14); assert.match(cell.textContent, /加载失败/);
  const retry = cell.querySelector('button'); assert.ok(retry);
  const empty = result('SYN-RETRY'); empty.rows = []; empty.suggestions = { sources: [], targets: [] };
  h.network(async () => empty); await retry.click(); await flush();
  assert.equal(h.state.ctx.phase, 'ready'); assert.equal(h.element('ctxTrack').disabled, true); assert.match(h.element('ctxAnchor').textContent, /SYN-RETRY/);
});

test('overlapping window requests publish only the latest response', async () => {
  const h = harness(); await opened(h); const older = deferred(), newer = deferred(); let reads = 0;
  h.network(() => ++reads === 1 ? older.promise : newer.promise);
  const first = h.change('ctxX', '7'), second = h.change('ctxX', '9');
  newer.resolve(result('SYN-NEW')); await second; older.resolve(result('SYN-OLD')); await first;
  assert.match(h.element('ctxAnchor').textContent, /SYN-NEW/); assert.equal(h.element('ctxAnchor').textContent.includes('SYN-OLD'), false);
  assert.equal(h.state.ctx.x, 9);
});

test('ordinary review rejects a different analysis revision and a replaced membership, returning the ticket', async () => {
  for (const cut of ['revision', 'membership', 'response']) {
    const h = harness(), reply = deferred(), card = result();
    h.run('let refreshes = 0; const refreshChangedScreen = async () => { refreshes++; };');
    h.network(() => reply.promise);
    const opening = h.open();
    if (cut === 'revision') h.state.lastGraph.analysis_revision = 'a'.repeat(32);
    if (cut === 'membership') h.state.lastGraph.membership_digest = 'c'.repeat(64);
    if (cut === 'response') card.analysis_revision = 'a'.repeat(32);
    reply.resolve(card); await opening;
    assert.equal(h.run('refreshes'), cut === 'response' ? 1 : 0);
    assert.equal(h.element('ctxModal').style.display, 'none');
    assert.equal(h.rows().length, 0);
    assert.equal(h.element('ctxTrack').disabled, true);
    assert.equal(h.requests.at(-1).options.method, 'DELETE');
    assert.equal(h.requests.at(-1).options.headers['X-FundsTrace-Review'], card.review.token);
  }
});

test('a raw detail cannot publish after the same canvas changes its membership', async () => {
  const h = harness(), reply = deferred();
  await opened(h);
  h.network(() => reply.promise);
  const pending = h.element('ctxTbody').querySelector('.ctx-record[data-id="11"]').click();
  h.state.lastGraph.membership_digest = 'd'.repeat(64);
  reply.resolve({ originals: [{ filename: 'SYN-WITHDRAWN', cells: [] }] });
  await pending;
  assert.doesNotMatch(h.element('ctxDetailContent').textContent, /SYN-WITHDRAWN/);
  await h.submit();
  assert.deepEqual(h.trackCalls, []);
});

test('close and reopen revoke both old GET responses and retained recommendation controls', async () => {
  const h = harness(); await opened(h); const oldCard = sourceCard(h), older = deferred(); h.network(() => older.promise);
  const pending = h.load(); await h.close(); await opened(h, result('SYN-REOPENED'));
  const heading = h.element('ctxPos').textContent; assert.equal(oldCard.isConnected, false);
  await oldCard.click(); assert.equal(h.box(11).checked, false);
  older.resolve(result('SYN-CLOSED')); await pending;
  assert.equal(h.element('ctxPos').textContent, heading); assert.equal(h.element('ctxModal').style.display, 'flex');
});

test('A-B-A and canvas navigation invalidate pending context responses', async () => {
  for (const navigate of [h => { h.selectCase(2); h.selectCase(1); }, h => { h.state.canvasId = 9; h.state.canvasGeneration += 1; }]) {
    const h = harness(), older = deferred(); h.network(() => older.promise); const pending = h.open(); navigate(h);
    const fresh = result('SYN-CURRENT-BINDING'), late = result('SYN-STALE-BINDING');
    fresh.suggestions.sources[0].name = '当前合成来源';
    late.suggestions.sources[0].name = '过期合成来源';
    await opened(h, fresh); const heading = h.element('ctxPos').textContent;
    older.resolve(late); await pending;
    assert.equal(h.element('ctxPos').textContent, heading); assert.equal(h.state.ctx.data.account, 'SYN-CURRENT-BINDING');
    assert.match(h.element('ctxSuggest').textContent, /当前合成来源/);
    assert.doesNotMatch(h.element('ctxSuggest').textContent, /过期合成来源/);
  }
});

test('tracking locks conditions and selection, deduplicates submission and retains checks on a no-op', async () => {
  const h = harness(); await opened(h); await h.check(11, true); const tracking = deferred(); h.track(() => tracking.promise);
  const first = h.submit(), duplicate = h.run("$('#ctxTrack').onclick()"); await flush();
  assert.equal(h.trackCalls.length, 1); assert.deepEqual(h.trackCalls[0], ['11']); assert.equal(h.state.ctx.phase, 'tracking');
  assert.equal(h.reviewWrites[0].token, h.state.ctx.data.review.token);
  assert.equal(h.reviewWrites[0].current(), true);
  for (const id of ['ctxX', 'ctxStart', 'ctxEnd', 'ctxMode-all', 'ctxMode-source', 'ctxMode-target', 'ctxTrack']) assert.equal(h.element(id).disabled, true, id);
  for (const box of h.element('ctxTbody').querySelectorAll('.ctx-ck')) assert.equal(box.disabled, true);
  for (const card of h.cards()) assert.equal(card.disabled, true);
  tracking.resolve(false); await Promise.all([first, duplicate]);
  assert.equal(h.element('ctxModal').style.display, 'flex'); assert.equal(h.box(11).checked, true);
  assert.equal(h.state.ctx.phase, 'ready'); assert.equal(h.element('ctxTrack').disabled, false); assert.match(h.element('ctxTrackStatus').textContent, /保留勾选/);
});

test('tracking errors preserve selection and only explicit success closes the context', async () => {
  const h = harness(); await opened(h); await h.check(11, true); h.track(async () => { throw new Error('合成上图故障'); });
  await h.submit(); assert.equal(h.box(11).checked, true); assert.equal(h.element('ctxModal').style.display, 'flex');
  assert.match(h.element('ctxTrackStatus').textContent, /失败/); assert.equal(h.element('ctxTrack').disabled, false);
  h.track(async () => true); await h.submit(); assert.equal(h.element('ctxModal').style.display, 'none'); assert.equal(h.state.ctx.closed, true);
});

test('late tracking completion cannot close or unlock a reopened context session', async () => {
  const h = harness(); await opened(h); await h.check(11, true); const tracking = deferred(); h.track(() => tracking.promise);
  const pending = h.submit(); await h.close(); await opened(h, result('SYN-NEXT-SESSION'));
  assert.equal(h.reviewWrites[0].current(), false);
  const current = h.state.ctx; tracking.resolve(true); await pending;
  assert.equal(h.state.ctx, current); assert.equal(h.element('ctxModal').style.display, 'flex'); assert.equal(h.element('ctxTrack').disabled, true);
  assert.equal(h.box(11).checked, false); assert.equal(h.state.ctx.phase, 'ready');
});

test('automatic source assessment uses the existing context read and keeps original balances and scores', async () => {
  const h = harness(); await opened(h);
  assert.equal(h.requests.length, 1);
  assert.deepEqual(h.element('ctxSuggest').querySelectorAll('.sg-title').map(title => title.textContent), ['来源', '去向']);
  assert.equal(cardJudgment(sourceCard(h)), '');
  assert.match(h.element('ctxSuggest').textContent, /88/);
  assert.match(h.rows()[2].textContent, /-10,000,000,000,000.01/);
  await h.mode('source');
  assert.equal(h.requests.length, 1, 'local filtering adds no analysis request');
  assert.equal(cardJudgment(sourceCard(h)), '');
  answerWindow(h, ['11']);
  await h.change('ctxEnd', '2026-10-17T12:34:30');
  assert.equal(h.element('ctxSuggest').querySelector('.context-score-note'), null);
  assert.doesNotMatch(h.element('ctxSuggest').textContent, /FIFO|条件范围/);
});

test('relationship summary shows only count and money and keeps actual date precision', async () => {
  const h = harness(), data = result();
  data.review.directional_funds = { forward: { status: 'partial', observation_count: 9, count: { lower: 0, upper: 1 },
    totals: [{ amount: null, currency: 'CNY', lower: '0.00', upper: '0.40' }] },
  booked: { forward: { cnt: 1, total: '0.40', amount_totals: [{ currency: 'CNY', amount: '0.40' }] } } };
  data.rows[0].trade_time = '2026-10-17 00:00:00';
  Object.assign(data.rows[0].review_fields, { trade_time_precision: 'date', trade_time_source_date: '2026-10-17' });
  data.rows[1].trade_time = '2026-10-17 00:00:00';
  await opened(h, data);
  const line = h.element('ctxAnchor').querySelector('.context-line-caption').textContent;
  assert.match(line, /1 笔 ¥0\.40/);
  assert.doesNotMatch(line, /待核|记录|未核|–/);
  assert.doesNotMatch(cells(h.rows()[0])[4].textContent, /00:00:00/);
  assert.match(cells(h.rows()[1])[4].textContent, /00:00:00/);
  data.rows[1].review_fields = { ...data.rows[1].review_fields, trade_time_precision: 'date_or_midnight' };
  await opened(h, data);
  assert.match(cells(h.rows()[1])[4].textContent, /2026-10-17\s*时刻未证/);
  assert.doesNotMatch(cells(h.rows()[1])[4].textContent, /00:00:00/);
  data.rows[1] = { ...data.rows[1], written_midnights: ['2026-10-17'] };
  data.rows[1].review_fields = { ...data.rows[1].review_fields, trade_time_source_date: '2026-10-17' };
  await opened(h, data);
  assert.match(cells(h.rows()[1])[4].textContent, /2026-10-17\s*00:00:00/);
  assert.doesNotMatch(cells(h.rows()[1])[4].textContent, /时刻未证/);
});

test('the times on a line state a written midnight, and the day alone where the clock is unknown', () => {
  const h = harness(), times = ['2026-10-16 00:00:00', '2026-10-17 00:00:00'];
  const line = (meta, format = 'long') => h.run(`contextLineTime(${JSON.stringify(meta)}, '${format}')`);
  assert.equal(line({ times }), '2026年10月16日 – 2026年10月17日');
  assert.equal(line({ times, written_midnights: ['2026-10-17'] }), '2026年10月16日 – 2026年10月17日 00:00:00');
  assert.equal(line({ times, written_midnights: ['2026-10-17'] }, 'short'), '2026年10月16日 – 2026年10月17日');
  assert.equal(line({ times: [times[0], '2026-10-17 09:08:07'] }), '2026年10月16日 – 2026年10月17日 09:08:07');
  assert.deepEqual([line({ times: [] }), line(undefined)], ['—', '—']);
});

test('a reviewed relation states each currency of its lines, their sum and their difference', async () => {
  const h = harness(), data = result(), line = (cnt, ...totals) => ({ cnt, total: null, amount_totals: totals.map(([currency, amount]) => ({ currency, amount })) });
  data.anchor = { ...data.anchor, id: null }; data.review.kind = 'edge';
  // The evidence behind them may still be undecided: what the canvas counts is stated all the same.
  const bounded = { status: 'bounded', count: { lower: 1, upper: 3 }, totals: [{ currency: 'CNY', amount: null, lower: '0.00', upper: '100.00' }] };
  data.review.directional_funds = { forward: bounded, reverse: bounded,
    booked: { forward: line(3, ['CNY', '100.00'], ['USD', '5.00'], ['', '7.00']), reverse: line(2, ['CNY', '30.00'], ['HKD', null]) },
    totals: [{ currency: '', total: '7.00', net: '7.00', direction: 'forward' }, { currency: 'CNY', total: '130.00', net: '70.00', direction: 'forward' },
      { currency: 'HKD', total: null, net: null, direction: null }, { currency: 'USD', total: '5.00', net: '5.00', direction: 'forward' }] };
  h.network(async () => data);
  await h.run("openContext(null, {view: state.graphView, revision: 0, source: 'SYN-A', target: 'SYN-B', forward_ids: ['12'], reverse_ids: ['13'], elsewhere_ids: ['13'], analysis_revision: state.lastGraph.analysis_revision, membership_digest: state.lastGraph.membership_digest})");
  assert.deepEqual(JSON.parse(h.requests[0].options.body).elsewhere_ids, ['13']);
  const captions = h.element('ctxAnchor').querySelectorAll('.context-line-caption').map(item => item.textContent.replace(/\s+/g, ' '));
  assert.match(captions[0], /3 笔 ¥100\.00 \/ USD 5\.00 \/ 未标注币种 7\.00/);
  assert.match(captions[1], /2 笔 ¥30\.00 \/ HKD 金额待定/);
  const totals = h.element('ctxLineTotals').textContent.replace(/\s+/g, ' ');
  assert.match(totals, /总额未标注币种 7\.00¥130\.00HKD 金额待定USD 5\.00/);
  assert.match(totals, /净值左 → 右 未标注币种 7\.00左 → 右 ¥70\.00HKD 金额待定左 → 右 USD 5\.00/);
  assert.doesNotMatch(totals + captions.join(), /待核|–/);
});

test('source and target cards show only the scoped Qwen explanation, with one request per card', async () => {
  const h = harness(), data = result();
  h.run('window.FundsDesktopPreferences = {}');
  const checks = {ledger_roles:true, currency_amount:true, order:true, own_balance:true, adjacent_balances:false, interval_records:true};
  Object.assign(data.suggestions.sources[0].evidence, { checks, conditional_group_share: null });
  data.suggestions.sources[0].score = 83;
  data.suggestions.targets[0].evidence = { checks, conditional_group_share: { min: '0.00', max: '1.00' } };
  h.network(async (path, options) => {
    if (path.endsWith('/model-trial/status')) return { enabled: true, configured: true };
    if (!path.endsWith('/review-model-trial')) return data;
    const body = JSON.parse(options.body);
    assert.equal(body.explain, true);
    assert.deepEqual([body.kind, body.group_flow_id], body.kind === 'trace_source' ? ['trace_source', '11'] : ['trace_target', '13']);
    return { state: body.kind === 'trace_source' ? 'proposal' : 'rule', explanation_calls: 1, explanation_model: 'qwen35-9b',
      explanation: body.kind === 'trace_source' ? '还要核对本方余额，才能追查这笔钱。' : '这笔入账最多可覆盖这笔支出中的 ¥1.00。',
      packet: { facts: { case_id: '1', canvas_id: '0', kind: body.kind,
        anchor_id: '12', group_flow_id: body.group_flow_id, revision: data.analysis_revision } } };
  });
  await h.open();
  const target = h.cards().find(card => card.dataset.key === 'target-0');
  await target.click(); await flush();
  assert.equal(cardJudgment(target), '这笔入账最多可覆盖这笔支出中的 ¥1.00。');
  const card = sourceCard(h);
  await card.click(); await flush();
  assert.equal(cardJudgment(card), '还要核对本方余额，才能追查这笔钱。');
  assert.equal(card.querySelector('.sg-score').textContent.trim(), '核对通过率 83%');
  assert.match(card.querySelector('.sg-evidence').textContent, /核对通过 5\/6 项，待核对侧余额/);
  assert.equal(card.parentElement.querySelectorAll('.sg-judgment').length, 1);
  await card.click(); await card.click(); await flush();
  assert.equal(h.requests.filter(request => request.path.endsWith('/review-model-trial')).length, 2);
  assert.equal(h.trackCalls.length, 0);
});

test('the ordinary review shows time exclusion and its source rows while the amount is pending', async () => {
  const h = harness(), data = result();
  h.run('window.FundsDesktopPreferences = {}');
  data.suggestions.sources.push({ ids: ['14'], account: 'SYN-SECOND-SOURCE', name: '合成来源二', score: 60 });
  const sourceId = '2'.repeat(32);
  h.network(async (path, options) => {
    if (path.endsWith('/model-trial/status')) return { enabled: true, configured: false };
    if (path.includes('/record/')) return { originals: [] };
    if (!path.endsWith('/review-model-trial')) return data;
    const body = JSON.parse(options.body);
    assert.deepEqual(body.group_flow_ids, ['11', '14']);
    return { state: 'pending', reason: 'trace_time_exclusion', receipt: { status: 'pending', proposition: 'conditional_range' },
      packet: { facts: { case_id: '1', canvas_id: '0', revision: data.analysis_revision,
        kind: body.kind, anchor_id: body.anchor_id, group_flow_ids: body.group_flow_ids,
        source_refs: ['F11', 'F14'], target_refs: ['F12'], checks: { interval_records: false },
        reasons: ['unresolved_source_records'] },
      records: ['F11', 'F12', 'F14'].map((id, index) => ({ id,
        raw: { trade_time_wall: id === 'F12' ? '2026-07-05 10:00:00' : '2026-07-05 10:01:00' },
        structured: {}, locator: { source_id: sourceId,
          source_row: index + 2, member_path: 'table.csv', file_url: '/synthetic-original' } })) } };
  });
  await h.open();
  await h.element('ctxTbody').querySelector('.ctx-record[data-id="12"]').click();
  await flush();
  const actions = h.element('ctxDetailContent').querySelector('.context-review-actions');
  assert.ok(actions && !actions.hidden, h.element('ctxDetailContent').textContent);
  const chooser = actions.querySelector('select');
  chooser.value = '1';
  await chooser.fire('change').completion;
  await actions.querySelector('button').click();
  assert.equal(actions.querySelector('[role="status"]').textContent,
    '原表交易时钟显示，所选出账早于所选入账。若这一时钟反映资金可用顺序，可排除这组入账为这些出账提供资金。');
  assert.match(actions.textContent, /资金份额待核，需核清区间内收支是否完整/);
  assert.match(actions.textContent, /案内有尚未界定账簿或时段的来源记录/);
  assert.equal(actions.querySelectorAll('a').length, 3);
  assert.match(actions.textContent, /原行 3 · 出账 · 2026-07-05 10:00:00/);
  assert.equal(h.trackCalls.length, 0);
});

for (const configured of [false, true]) test(`the joint review shows necessary upper limits (model configured: ${configured})`, async () => {
  const h = harness(), data = result();
  const account = data.anchor.self_account;
  for (const row of data.rows) {
    const incoming = row.id === 11 || row.id === 13;
    Object.assign(row, { self_account: account, payer_account: incoming ? 'SYN-COUNTER' : account,
      payee_account: incoming ? account : 'SYN-COUNTER' });
  }
  h.run('window.FundsDesktopPreferences = {}');
  const explainRequests = [], firstExplanation = deferred(); let waits = false;
  const sourceId = '3'.repeat(32), file = `/api/v1/cases/1/sources/${sourceId}/file`;
  h.network(async (path, options) => {
    if (path.endsWith('/model-trial/status')) return { enabled: true, configured };
    if (path.includes('/record/14?')) return { originals: [{
      filename: '合成原件', member_path: 'table.csv', source_row: 5, download_url: file,
      cells: [{ header: '合成栏名', value: '可回查原格' }],
    }] };
    if (path.includes('/record/')) return { originals: [] };
    if (!path.endsWith('/review-model-trial')) return data;
    const body = JSON.parse(options.body);
    assert.equal(body.kind, 'trace_source');
    assert.deepEqual(body.source_flow_ids, ['11', '13']);
    assert.deepEqual(body.target_flow_ids, ['12', '14']);
    if (body.explain) explainRequests.push(options.signal);
    const sequence = explainRequests.length;
    if (body.explain && sequence === 1) await firstExplanation.promise;
    if (body.explain && waits) throw caseWaits();
    return { state: 'pending', reason: 'ledger_evidence_missing',
      ...(body.explain ? { explanation: '已核证的条件上界和限制。', explanation_calls: 1, explanation_model: 'qwen35-9b' } : {}),
      receipt: { status: 'pending', proposition: 'conditional_range' },
      packet: { packet_sha256: sequence > 2 ? 'changed-packet' : 'initial-packet', facts: { case_id: '1', canvas_id: '0', revision: data.analysis_revision,
        kind: body.kind, anchor_id: body.anchor_id, selected_source_flow_ids: body.source_flow_ids,
        selected_target_flow_ids: body.target_flow_ids, source_count: 2, target_count: 2,
        selected_order_upper_bound: { currency: 'CNY', joint_upper: '5.37', same_direction_ties: true, targets: [
          { ref: 'F12', source_row: 3, upper: '3.35', later_source_rows: [4] },
          { ref: 'F14', source_row: 5, upper: '2.02', later_source_rows: [] },
        ] }, target_refs: ['F14'],
        checks: { own_balance: false, interval_records: false }, reasons: [] },
        records: [{ id: 'F14', raw: {}, locator: { source_id: sourceId, member_path: 'table.csv',
          source_row: 5, file_url: file } }] } };
  });
  await h.open();
  await h.element('ctxTbody').querySelector('.ctx-record[data-id="12"]').click();
  await flush();
  const actions = h.element('ctxDetailContent').querySelector('.context-review-actions');
  const chooser = actions.querySelector('select');
  chooser.value = '1';
  await chooser.fire('change').completion;
  for (const input of actions.querySelectorAll('input[name]')) input.checked = true;
  await actions.querySelector('button').click();
  assert.equal(actions.querySelector('[role="status"]').textContent,
    '按下列条件，所选入账合计至多承接 CNY 5.37。实际份额待核。');
  assert.match(actions.textContent, /原交易时钟反映资金可用顺序。同笔入账分给各目标的金额合计不超过该笔金额/);
  assert.match(actions.textContent, /所选同刻同向的原行各自保留，先后不影响上界/);
  assert.match(actions.textContent, /原行 3 出账单独核算，至多承接 CNY 3\.35。可排除较晚的入账原行 4/);
  assert.match(actions.textContent, /原行 5 出账单独核算，至多承接 CNY 2\.02/);
  assert.match(actions.textContent, /实际份额需核清本方余额是否为笔后账面余额、区间内收支是否完整/);
  assert.equal(explainRequests.length, 0);
  const action = [...actions.querySelectorAll('button')].find(item => item.textContent === '解释这组上界');
  assert.equal(!!action, configured);
  if (configured) {
    const pendingExplanation = action.click();
    await flush();
    assert.equal(explainRequests.length, 1);
    assert.equal(action.disabled, true);
    const original = actions.querySelectorAll('button').find(item => item.textContent === '查看原行 5');
    await original.click();
    assert.equal(explainRequests[0].aborted, true);
    const back = actions.querySelectorAll('button').find(item => item.textContent === '返回核证结果');
    await back.click();
    assert.equal(action.disabled, false);
    assert.doesNotMatch(actions.textContent, /正在生成说明/);
    firstExplanation.resolve();
    await pendingExplanation;
    assert.doesNotMatch(actions.textContent, /已核证的条件上界和限制/);
    await action.click();
    assert.equal(explainRequests.length, 2);
    assert.equal(actions.querySelector('[aria-label="条件上界说明"]').textContent, '已核证的条件上界和限制。');
    waits = true; await action.click(); waits = false;
    assert.equal(actions.querySelector('[aria-label="条件上界说明"]').textContent, caseWaits().message);
    assert.equal(action.disabled, false);
    await action.click();
    assert.equal(explainRequests.length, 4);
    assert.equal(actions.querySelector('[aria-label="条件上界说明"]'), null);
    assert.match(actions.textContent, /原件或所选流水已更新/);
  }
  assert.equal(h.trackCalls.length, 0);
});

async function citedUpperBound(h, readOriginal, { cited = true } = {}) {
  const data = result();
  data.suggestions.targets[0].anchor_ids = ['12'];
  const sourceId = '2'.repeat(32), member = 'synthetic.xlsx/worksheets/0001';
  const file = `/api/v1/cases/1/sources/${sourceId}/file`;
  const original = { filename: '合成目标', member_path: member, source_row: 96, download_url: file,
    cells: [{ header: '合成栏名', value: '合成目标原格' }] };
  h.run('window.FundsDesktopPreferences = {}');
  h.network(async (path, options) => {
    if (path.endsWith('/model-trial/status')) return { enabled: true, configured: false };
    if (path.includes('/record/13?')) {
      assert.equal(path, '/api/context/12/record/13?case_id=1&canvas_id=0&check_only=true');
      assert.equal(options.headers['X-FundsTrace-Review'], data.review.token);
      return readOriginal(original, options);
    }
    if (path.includes('/record/')) return { originals: [] };
    if (!path.endsWith('/review-model-trial')) return data;
    const body = JSON.parse(options.body);
    assert.equal(body.kind, 'trace_target');
    assert.equal(body.group_flow_id, '13');
    return { state: 'pending', reason: 'ledger_evidence_missing',
      packet: { facts: { case_id: '1', canvas_id: '0', revision: data.analysis_revision,
        kind: body.kind, anchor_id: body.anchor_id, group_flow_id: body.group_flow_id, target_refs: ['F13'],
        selected_order_upper_bound: { currency: 'CNY', joint_upper: '3.35',
          targets: [{ ref: 'F13', source_row: 96, upper: '3.35', later_source_rows: [97] }] } },
      records: [{ id: 'F13', raw: {}, locator: { source_id: sourceId, member_path: member,
        source_row: 96, file_url: cited ? file : null } }] } };
  });
  await h.open();
  await h.element('ctxTbody').querySelector('.ctx-record[data-id="12"]').click();
  await flush();
  const actions = h.element('ctxDetailContent').querySelector('.context-review-actions');
  assert.ok(actions && !actions.hidden);
  const picker = actions.querySelector('select');
  picker.value = '1';
  await picker.fire('change').completion;
  await actions.querySelector('button').click();
  const button = actions.querySelectorAll('button').find(item => item.textContent === '查看原行 96');
  return { actions, button };
}

test('the cited upper-bound original opens in scope and returns to the same result', async () => {
  const h = harness();
  const { actions, button } = await citedUpperBound(h, item => ({ originals: [
    { ...item, member_path: 'elsewhere.xlsx', cells: [{ header: '合成栏名', value: '合成错表原格' }] },
    item,
  ] }));
  assert.ok(button);
  assert.equal(button.tagName, 'BUTTON');
  assert.match(actions.textContent, /可排除较晚的入账原行 97/);
  await button.click();
  assert.match(actions.textContent, /合成目标原格/);
  assert.doesNotMatch(actions.textContent, /合成错表原格/);
  const back = actions.querySelectorAll('button').find(item => item.textContent === '返回核证结果');
  assert.ok(back);
  assert.equal(h.document.activeElement, back);
  await back.click();
  assert.equal(h.document.activeElement, button);
  assert.match(actions.textContent, /至多承接 CNY 3\.35/);
  assert.doesNotMatch(actions.textContent, /合成目标原格/);
  assert.equal(h.requests.filter(item => item.path.endsWith('/review-model-trial')).length, 1);
});

for (const mode of ['withdrawn', 'case changed', 'unavailable']) test(`the cited upper-bound original rejects ${mode} evidence`, async () => {
  const h = harness(), pending = deferred();
  let read;
  const { actions, button } = await citedUpperBound(h, (original, options) => {
    read = { original, options };
    if (mode === 'withdrawn') throw Object.assign(new Error('合成撤回'), { status: 409 });
    return pending.promise;
  }, { cited: mode !== 'unavailable' });
  if (mode === 'unavailable') {
    assert.equal(button, undefined);
    assert.match(actions.textContent, /原行 96 出账/);
    return;
  }
  assert.ok(button);
  const clicked = button.click();
  await flush();
  assert.ok(read);
  if (mode === 'case changed') {
    await h.selectCase(2);
    assert.equal(read.options.signal.aborted, true);
    pending.resolve({ originals: [read.original] });
  }
  await clicked;
  assert.doesNotMatch(h.element('ctxDetailContent').textContent, /合成目标原格/);
  assert.equal(h.element('ctxModal').style.display, 'none');
});

const caseWaits = () => Object.assign(new Error('后台正在核对本案流水，请稍后再试。'), { status: 409, waits: true });

test('an original refused while the case is recalculated leaves the card open and can be opened again', async () => {
  const h = harness(); let waits = true;
  const { actions, button } = await citedUpperBound(h, original => {
    if (waits) throw caseWaits();
    return { originals: [original] };
  });
  await button.click();
  assert.notEqual(h.element('ctxModal').style.display, 'none');
  assert.equal(h.notices.at(-1).message, caseWaits().message);
  assert.match(actions.textContent, /至多承接 CNY 3\.35/);
  waits = false; await button.click();
  assert.match(actions.textContent, /合成目标原格/);
});

test('a check of a column refused while the case is recalculated says so and can be sent again', async () => {
  const h = harness(); await opened(h);
  h.network(async path => {
    if (path.endsWith('/verify')) throw caseWaits();
    return { originals: [fieldOriginal] };
  });
  await selectField(h, '8'); await h.element('ctxVerifyField').click();
  assert.equal(h.element('ctxFieldStatus').textContent, caseWaits().message);
  assert.equal(h.element('ctxFieldColumn').value, '8');
  assert.equal(h.element('ctxVerifyField').disabled, false);
});

test('closing the review aborts an in-place model request and discards its late citation', async () => {
  const h = harness(), data = result(), late = deferred();
  h.run('window.FundsDesktopPreferences = {}');
  Object.assign(data.suggestions.sources[0].evidence, { checks: { ledger_roles: true, currency_amount: true }, conditional_group_share: null });
  h.network(async path => {
    if (path.endsWith('/model-trial/status')) return { enabled: true, configured: true };
    if (path.endsWith('/review-model-trial')) return late.promise;
    return data;
  });
  await h.open();
  await sourceCard(h).click(); await flush();
  const request = h.requests.find(item => item.path.endsWith('/review-model-trial'));
  assert.ok(request);
  await h.close();
  assert.equal(request.options.signal.aborted, true);
  await opened(h);
  late.resolve({ state: 'proposal', explanation_calls:1, explanation_model:'qwen35-9b', explanation:'过期的说明。',
    packet: { facts: { case_id: '1', canvas_id: '0', kind: 'trace_source',
      anchor_id: '12', group_flow_id: '11', revision: data.analysis_revision } } });
  await flush();
  assert.doesNotMatch(h.element('ctxSuggest').textContent, /过期的说明/);
});

test('source detail uses the bound token, leaves checks intact and discards late raw content', async () => {
  const h = harness(); await opened(h); await h.check(11, true);
  const detail = deferred();
  h.network(() => detail.promise);
  const trigger = h.element('ctxTbody').querySelector('.ctx-record[data-id="11"]');
  const loading = trigger.click();
  await flush();
  assert.equal(h.element('ctxDetail').hidden, false);
  assert.equal(h.element('ctxTrack').disabled, true);
  assert.match(h.requests.at(-1).path, /\/api\/context\/12\/record\/11/);
  assert.equal(h.requests.at(-1).options.headers['X-FundsTrace-Review'], h.state.ctx.data.review.token);
  await h.element('ctxDetailBack').click();
  detail.resolve({ originals: [{filename: 'SYN-LATE', cells: []}] });
  await loading;
  assert.equal(h.element('ctxDetail').hidden, true);
  assert.equal(h.element('ctxDetailContent').textContent, '');
  assert.equal(h.box(11).checked, true);
  assert.equal(h.element('ctxTrack').disabled, false);
});

const fieldScope = {
  source_id: '2'.repeat(32), sha256: 'c'.repeat(64), parser_version: 'funds-trace-table-v87',
  member_path: 'table.csv', source_row: 2, header_row: 1,
};
const fieldOriginal = {
  filename: 'synthetic.csv', member_path: 'table.csv', source_row: 2, download_url: '/synthetic-original',
  citation_scope: fieldScope, cells: [
    { column: 3, header: '对方账号', value: 'SYN-SAME' },
    { column: 8, header: '备注', value: 'SYN-SAME' },
  ],
};

function fieldReceipt(body, evidence_status) {
  // An original that supports the cited column verifies the record (F32).
  return { ...body, flow_id: '11', classification: 'rule_control',
    business_status: evidence_status === 'supported' ? 'verified' : 'pending', evidence_status };
}

async function selectField(h, column = '3') {
  await h.element('ctxTbody').querySelector('.ctx-record[data-id="11"]').click();
  assert.ok(h.element('ctxVerifyField').disabled);
  await h.change('ctxFieldCandidate', 'account');
  await h.change('ctxFieldColumn', column);
  assert.equal(h.element('ctxVerifyField').disabled, false);
}

test('original citation support and refusal stay in the review; only a manual checkbox tracks', async () => {
  const h = harness(); await opened(h);
  h.network(async (_path, options) => {
    if (!options.body) return { originals: [fieldOriginal] };
    const body = JSON.parse(options.body);
    assert.equal(options.headers['X-FundsTrace-Review'], h.state.ctx.data.review.token);
    assert.deepEqual(body, { case_id: 1, canvas_id: 0, analysis_revision: 'b'.repeat(32), candidate: 'account',
      citation: { ...fieldScope, column: body.citation.column } });
    return fieldReceipt(body, body.citation.column === 3 ? 'supported' : 'refuted');
  });
  await sourceCard(h).click();
  await selectField(h, '8'); await h.element('ctxVerifyField').click();
  assert.match(h.element('ctxFieldStatus').textContent, /拒绝所引原列.*业务判断待核/);
  await h.change('ctxFieldColumn', '3'); await h.element('ctxVerifyField').click();
  assert.match(h.element('ctxFieldStatus').textContent, /原第 2 行第 3 列的对手账号与本笔一致，已核/);
  assert.deepEqual(h.element('ctxDetailContent').querySelectorAll('dt').map(node => node.textContent), ['对方账号', '备注']);
  assert.equal(h.element('ctxDetailContent').querySelector('a').getAttribute('href'), '/synthetic-original');
  await h.element('ctxDetailBack').click();
  const card = sourceCard(h);
  assert.match(card.querySelector('.sg-score').textContent, /88/);
  assert.equal(cardJudgment(card), '');
  assert.match(card.querySelector('.sg-field-receipt').textContent, /对手账号与本笔一致，已核/);
  assert.equal(h.element('ctxTrack').disabled, true);
  assert.equal(h.box(11).checked, false);
  assert.equal(h.trackCalls.length, 0);
  await h.check(11, true); await h.submit(); assert.deepEqual(h.trackCalls, [['11']]);
});

test('a check written back to the record shows its result and leaves the original for viewing', async () => {
  const h = harness(); await opened(h);
  const written = { proposition: 'counterparty_identifier_column', classification: 'rule_control', analysis_revision: 'b'.repeat(32),
    business_status: 'verified', evidence_status: 'supported', reason: 'registered_counterparty_column', flow_id: '11',
    candidate: 'account', citation: { ...fieldScope, column: 3 }, verified_by: 'automatic' };
  h.network(async (_path, options) => {
    assert.equal(options.body, undefined, 'a verified record sends no check');
    return { originals: [fieldOriginal], verification: written };
  });
  await h.element('ctxTbody').querySelector('.ctx-record[data-id="11"]').click();
  assert.equal(h.element('ctxVerifyField'), null);
  assert.match(h.element('ctxFieldStatus').textContent, /原第 2 行第 3 列的对手账号与本笔一致，已核/);
  assert.deepEqual(h.element('ctxDetailContent').querySelectorAll('dt').map(node => node.textContent), ['对方账号', '备注']);
});

test('late original citation response cannot paint in an A-B-A case binding', async () => {
  const h = harness(), pending = deferred(); let body;
  await opened(h);
  h.network(async (_path, options) => {
    if (!options.body) return { originals: [fieldOriginal] };
    body = JSON.parse(options.body);
    return pending.promise;
  });
  await selectField(h);
  const admitted = h.element('ctxVerifyField').click();
  await flush();
  assert.match(h.element('ctxFieldStatus').textContent, /正在核证/);
  h.selectCase(2); h.selectCase(1);
  await opened(h, result('SYN-REBOUND'));
  pending.resolve(fieldReceipt(body, 'supported'));
  await admitted;
  assert.equal(h.element('ctxFieldStatus'), null);
  assert.doesNotMatch(h.element('ctxSuggest').textContent, /核证时的修订/);
  assert.equal(h.state.ctx.data.account, 'SYN-REBOUND');
});

test('local batch withdrawal revokes pending original citation display before awaiting the write', async () => {
  const h = harness(), proof = deferred(), removed = deferred(); let body;
  await opened(h);
  h.network(async (_path, options) => {
    if (!options.body) return { originals: [fieldOriginal] };
    body = JSON.parse(options.body);
    return proof.promise;
  });
  await selectField(h);
  const admission = h.element('ctxVerifyField').click();
  await flush();
  h.run(section('async function deleteBatch(', 'function bindBatchUI('));
  h.run(`const batchForWithdrawal = { id: 51, filename: 'synthetic.csv' };
    const batchView = { rows: [batchForWithdrawal] };
    const batchCurrent = () => true;
    const closeBatchMenu = () => {}, setBatchBusy = () => {}, renderBatchRows = () => {}, showBatchFeedback = () => {};
    const confirm = () => true, refreshAll = async () => {};
    let removalStarted = false;`);
  h.run(`const batchRequest = async (path, options) => {
    removalStarted = path === '/api/batches/51?case_id=1' && options.method === 'DELETE'
      && !!options.headers['X-FundsTrace-Withdrawal'];
    await window.testBatchRemoval;
    return { ok:true };
  };`);
  h.run('window').testBatchRemoval = removed.promise;
  const removal = h.run('deleteBatch(batchForWithdrawal, caseContext())');
  await flush();
  assert.equal(h.run('removalStarted'), true);
  assert.equal(h.state.ctx.closed, true);
  assert.equal(h.element('ctxDetailContent').textContent, '');
  proof.resolve(fieldReceipt(body, 'supported'));
  await admission;
  assert.equal(h.element('ctxDetailContent').textContent, '');
  assert.equal(h.element('ctxSuggest').textContent, '');
  removed.resolve();
  await removal;
});

const pairCheck = { domain: 'pair', position: 'group:synthetic', state: 'pending' };
const traceCheck = { domain: 'trace', position: 'step:0:12:target', state: 'pending' };
const checkStatus = (pending = [], ended = []) => ({ analysis_revision: 'b'.repeat(32), pending, ended });
const checksPath = '/api/v1/cases/1/decisions/status';

test('the same-pair check reads only its own result and keeps the original ticket, picks and controls', async () => {
  const h = harness(), data = result(), wait = deferred();
  data.review.model_check = pairCheck;
  let polls = 0, reads = 0;
  h.network(async path => {
    if (path === checksPath) return ++polls === 1 ? wait.promise
      : checkStatus([{ domain: 'trace', position: pairCheck.position }], [{ ...pairCheck, reason_class: 'undecidable' }]);
    if (++reads === 1) return data;
    return { ...data, review: { ...data.review, token: 'c'.repeat(32), model_check: { ...pairCheck, state: 'unresolved' } } };
  });
  await h.open();
  const input = h.box(11);
  await h.check(11, true);
  assert.match(h.element('ctxAnchor').textContent, /同笔.*核对中/);
  wait.resolve(checkStatus([pairCheck])); await flush(); await flush();
  assert.equal(polls, 2); assert.equal(reads, 2);
  assert.match(h.element('ctxAnchor').textContent, /同笔.*待核.*原件/);
  assert.equal(h.box(11), input); assert.ok(input.checked);
  assert.equal(h.state.ctx.data.review.token, 'a'.repeat(32));
  assert.deepEqual(h.requests.filter(call => call.options?.method === 'DELETE')
    .map(call => call.options.headers['X-FundsTrace-Review']), ['c'.repeat(32)]);
  assert.equal(h.trackCalls.length, 0);
});

test('a check whose card is refused while the case is recalculated is read again', async () => {
  const h = harness(), data = result();
  data.review.model_check = pairCheck;
  let reads = 0;
  h.network(async path => {
    if (path === checksPath) return checkStatus([], [{ ...pairCheck, reason_class: 'undecidable' }]);
    if (++reads === 1) return data;
    if (reads === 2) throw caseWaits();
    return { ...data, review: { ...data.review, model_check: { ...pairCheck, state: 'unresolved' } } };
  });
  await h.open(); await flush(); await flush(); await flush();
  assert.equal(reads, 3);
  assert.match(h.element('ctxAnchor').textContent, /同笔.*待核/);
  assert.doesNotMatch(h.element('ctxAnchor').textContent, /已更新/);
  assert.equal(h.box(11).disabled, false);
});

test('a changed analysis revision preserves the selections and blocks stale writes without inferring a same pair', async () => {
  const h = harness(), data = result(), gate = deferred();
  data.review.model_check = pairCheck;
  h.network(async path => path === checksPath ? gate.promise : data);
  await h.open(); await h.check(11, true);
  gate.resolve({ ...checkStatus(), analysis_revision: 'd'.repeat(32) }); await flush();
  assert.match(h.element('ctxAnchor').textContent, /已更新.*重新打开/);
  assert.ok(h.box(11).checked && h.box(11).disabled && h.element('ctxTrack').disabled);
  await h.submit();
  assert.equal(h.trackCalls.length, 0);
  assert.doesNotMatch(h.element('ctxAnchor').textContent, /同笔已核/);
  assert.equal(h.requests.filter(call => call.path.startsWith('/api/context/12?')).length, 1);
});

test('a late record receipt names only the original counterparty column and keeps the manual draft intact', async () => {
  const h = harness(), gate = deferred();
  await opened(h);
  let reads = 0;
  h.network(async (path, options) => {
    if (path === checksPath) return gate.promise;
    assert.equal(options.headers['X-FundsTrace-Review'], 'a'.repeat(32));
    assert.match(path, /^\/api\/context\/12\/record\/11\?/);
    if (++reads === 1) return { originals: [fieldOriginal], model_check: traceCheck };
    return { originals: [fieldOriginal], verification: fieldReceipt({ candidate: 'account', citation: { ...fieldScope, column: 3 },
      analysis_revision: 'b'.repeat(32) }, 'supported') };
  });
  await selectField(h, '8');
  const control = h.element('ctxFieldColumn'); control.focus();
  assert.match(h.element('ctxDetailContent').textContent, /对手.*核对中/);
  gate.resolve(checkStatus()); await flush();
  assert.equal(reads, 2);
  assert.equal(h.element('ctxFieldColumn'), control); assert.equal(control.value, '8');
  assert.equal(h.document.activeElement, control); assert.equal(h.element('ctxVerifyField').disabled, false);
  assert.match(h.element('ctxDetailContent').textContent, /原第 2 行第 3 列的对手账号.*已核.*去向.*本金/);
  assert.equal(h.element('ctxFieldStatus').textContent, '');
  assert.equal(h.trackCalls.length, 0);
});

test('leaving the original or changing case cancels its check and discards an uncancellable late reply', async () => {
  for (const leave of [h => h.element('ctxDetailBack').click(), h => h.close(), h => h.selectCase(2),
    h => h.run("openContextRecord('13', state.ctx.detail.button)")]) {
    const h = harness(), gate = deferred();
    await opened(h);
    let signal, reads = 0;
    h.network(async (path, options) => {
      if (path === checksPath) { signal = options.signal; return gate.promise; }
      if (path.includes('/record/13?')) return { originals: [], message: '合成新原行' };
      reads++;
      return { originals: [fieldOriginal], model_check: traceCheck };
    });
    await selectField(h); await flush();
    await leave(h);
    assert.ok(signal?.aborted);
    gate.resolve(checkStatus()); await flush();
    assert.equal(reads, 1);
    assert.doesNotMatch(h.element('ctxDetailContent').textContent, /核对中|已核/);
  }
});

test('a persistent pending group has a bounded status watch and never resubmits the original query', async () => {
  const h = harness(), data = result();
  data.review.model_check = pairCheck;
  h.network(async path => path === checksPath ? checkStatus([pairCheck]) : data);
  await h.open();
  for (let i = 0; i < 20; i++) await flush();
  assert.equal(h.requests.filter(call => call.path === checksPath).length, 30);
  assert.equal(h.requests.filter(call => call.path.startsWith('/api/context/')).length, 1);
  assert.match(h.element('ctxAnchor').textContent, /尚未查完/);
  assert.equal(h.trackCalls.length, 0);
});

test('a superseded card cannot update its successor, and the temporary ticket is returned even on a late response', async () => {
  const h = harness(), data = result(), gate = deferred();
  data.review.model_check = pairCheck;
  let reads = 0, signal;
  h.network(async (path, options) => {
    if (path === checksPath) return checkStatus();
    if (++reads === 1) return data;
    if (reads === 2) { signal = options.signal; return gate.promise; }
    const next = result('SYN-OTHER');
    next.review.token = 'd'.repeat(32);
    next.anchor.id = 14;
    return next;
  });
  await h.open(); await flush();
  await h.open(14);
  assert.ok(signal.aborted);
  gate.resolve({ ...data, review: { ...data.review, token: 'c'.repeat(32), model_check: { ...pairCheck, state: 'verified' } } });
  await flush();
  assert.equal(h.element('ctxPairCheck'), null);
  assert.equal(h.state.ctx.data.review.token, 'd'.repeat(32));
  assert.equal(h.requests.filter(call => call.options?.headers?.['X-FundsTrace-Review'] === 'c'.repeat(32)
    && call.options.method === 'DELETE').length, 1);
});

test('a different flow or analysis revision cannot prove the displayed original column', async () => {
  for (const patch of [{ flow_id: '13' }, { analysis_revision: 'c'.repeat(32) }]) {
    const h = harness(), gate = deferred();
    await opened(h);
    let reads = 0;
    h.network(async path => {
      if (path === checksPath) return gate.promise;
      return ++reads === 1 ? { originals: [fieldOriginal], model_check: traceCheck }
        : { originals: [fieldOriginal], verification: { ...fieldReceipt({ candidate: 'account', citation: { ...fieldScope, column: 3 },
          analysis_revision: 'b'.repeat(32) }, 'supported'), ...patch } };
    });
    await selectField(h, '8');
    gate.resolve(checkStatus()); await flush();
    assert.match(h.element('ctxRecordCheck').textContent, /已更新.*重新打开/);
    assert.doesNotMatch(h.element('ctxDetailContent').textContent, /与本笔一致/);
    assert.equal(h.element('ctxFieldColumn').value, '8');
    assert.ok(h.element('ctxVerifyField').disabled);
  }
});

function adoptedPair() {
  const previous = result(), card = result();
  previous.review.model_check = pairCheck;
  previous.review.pair = { status: 'conflict', reason: 'reference_reused', candidate_ids: ['11', '13', '14'] };
  const event = 'ftev_synthetic';
  card.analysis_revision = 'd'.repeat(32);
  card.review.token = 'e'.repeat(32);
  card.review.pair_check_receipt = { position: pairCheck.position, prior_revision: previous.analysis_revision,
    analysis_revision: card.analysis_revision, anchor_id: '12', event_id: event, member_ids: ['13', '12'] };
  card.review.pair = { status: 'confirmed', reason: 'scoped_settlement_and_opposite_ledgers',
    candidate_ids: ['12', '13'], more: false, proof: { policy: 'registered-pair-decision-v1',
      sides: [{ flow_id: '12', clock_kind: 'initiation', source_row: 2 }, { flow_id: '13', clock_kind: 'credit_posting', source_row: 3 }] } };
  for (const row of card.rows) {
    row.id = String(row.id);
    row.event_state = 'confirmed';
    row.event_id = ['12', '13'].includes(row.id) ? event : 'ftev_other';
    if (row.id === '13') row.context_relation = 'same_transaction';
  }
  return { previous, card };
}

test('a confirmed pair is read in place on its new revision without a model_check or a new user submission', async () => {
  const h = harness(), { previous, card } = adoptedPair(), status = deferred(), read = deferred();
  let reads = 0;
  h.network(async path => path === checksPath ? status.promise : ++reads === 1 ? previous : read.promise);
  await h.open();
  const input = h.box(11);
  await h.check(11, true);
  status.resolve({ ...checkStatus(), analysis_revision: card.analysis_revision }); await flush();
  assert.equal(reads, 2);
  const reread = h.requests.at(-1);
  assert.equal(reread.path, '/api/context/12?review=true&x=5&case_id=1&canvas_id=0');
  assert.equal(reread.options.headers['X-FundsTrace-Review'], previous.review.token);
  assert.ok(input.disabled && h.element('ctxTrack').disabled);
  read.resolve(card); await flush();
  assert.equal(h.element('ctxPairCheck').dataset.state, 'verified');
  assert.match(h.element('ctxPairCheck').textContent, /同一笔.*付款.*第 2 行.*收款.*第 3 行/);
  assert.equal(h.box(11), input); assert.ok(input.checked && input.disabled);
  assert.equal(h.box(13).checked, false);
  assert.equal(h.state.ctx.data.review.token, previous.review.token);
  await h.submit(); assert.equal(h.trackCalls.length, 0);
  assert.equal(h.requests.filter(call => call.options?.method === 'DELETE'
    && call.options.headers['X-FundsTrace-Review'] === card.review.token).length, 1);
});

test('a new revision is not a same-pair result unless its receipt, original scope and event members match', async () => {
  for (const mutate of [
    (_old, card) => { delete card.review.pair_check_receipt; },
    (_old, card) => { card.review.pair_check_receipt.position = 'group:other'; },
    (_old, card) => { card.review.pair_check_receipt.prior_revision = 'c'.repeat(32); },
    (_old, card) => { card.review.pair_check_receipt.analysis_revision = 'c'.repeat(32); },
    (_old, card) => { card.review.pair_check_receipt.anchor_id = '13'; },
    (_old, card) => { card.review.pair_check_receipt.member_ids = ['12', '14']; },
    (_old, card) => { card.review.pair_check_receipt.event_id = 'ftev_other'; },
    (_old, card) => { card.rows.find(row => row.id === '13').event_id = 'ftev_other'; },
    (_old, card) => { card.review.pair.proof.sides[1].flow_id = '11'; },
    (_old, card) => { card.review.pair.status = 'conflict'; },
    (old) => { old.review.pair.candidate_ids = ['11', '14']; },
    (_old, card) => { card.anchor.id = '14'; },
  ]) {
    const h = harness(), { previous, card } = adoptedPair();
    mutate(previous, card);
    let reads = 0;
    h.network(async path => path === checksPath ? { ...checkStatus(), analysis_revision: card.analysis_revision }
      : ++reads === 1 ? previous : card);
    await h.open(); await flush();
    assert.equal(h.element('ctxPairCheck').dataset.state, 'stale', String(mutate));
    assert.doesNotMatch(h.element('ctxPairCheck').textContent, /同一笔/);
    assert.ok(h.element('ctxTrack').disabled);
  }
});

test('a late successful pair cannot paint on a reopened case with the same anchor', async () => {
  const h = harness(), { previous, card } = adoptedPair(), read = deferred();
  let reads = 0;
  h.network(async path => path === checksPath ? { ...checkStatus(), analysis_revision: card.analysis_revision }
    : ++reads === 1 ? previous : read.promise);
  await h.open(); await flush();
  assert.equal(reads, 2);
  await h.selectCase(2); await h.selectCase(1);
  await opened(h, result('SYN-REBOUND'));
  read.resolve(card); await flush();
  assert.equal(h.element('ctxPairCheck'), null);
  assert.equal(h.state.ctx.data.account, 'SYN-REBOUND');
  assert.equal(h.state.ctx.phase, 'ready');
});

test('a timed-out pair check stays unverified and its readback cannot start another check', async () => {
  const h = harness(), data = result(), status = deferred();
  data.review.model_check = pairCheck;
  const reads = [];
  h.network(async (path, options) => {
    if (path === checksPath) return status.promise;
    reads.push(options?.headers?.['X-FundsTrace-Review']);
    if (reads.length === 1) return data;
    return { ...data, review: { ...data.review, token: 'c'.repeat(32),
      model_check: { ...pairCheck, state: 'unavailable', retryable: true, timed_out: true } } };
  });
  await h.open(); await h.check(11, true);
  status.resolve(checkStatus()); await flush(); await flush();
  const output = h.element('ctxPairCheck');
  assert.match(output.textContent, /超时.*重新打开/);
  assert.doesNotMatch(output.textContent, /通过|已核/);
  assert.deepEqual(reads, [undefined, 'a'.repeat(32)]);
  assert.equal(h.box(11).checked, true);
  assert.equal(h.trackCalls.length, 0);
});

test('only an explicit record open can repeat an interrupted field check', async () => {
  const h = harness(), gate = deferred(), reads = [];
  await opened(h);
  h.network(async path => {
    if (path === checksPath) return gate.promise;
    reads.push(path);
    return { originals: [fieldOriginal], model_check: reads.length === 1 ? traceCheck
      : { ...traceCheck, state: 'unavailable', retryable: true } };
  });
  await selectField(h, '8');
  gate.resolve(checkStatus()); await flush(); await flush();
  assert.deepEqual(reads, ['/api/context/12/record/11?case_id=1&canvas_id=0',
    '/api/context/12/record/11?case_id=1&canvas_id=0&check_only=true']);
  const output = h.element('ctxRecordCheck');
  assert.match(output.textContent, /未完成.*重新打开/);
  assert.doesNotMatch(output.textContent, /超时|已核/);
  assert.equal(h.element('ctxFieldColumn').value, '8');
  assert.equal(h.trackCalls.length, 0);
});
test('extra review hiding a competitor also hides the complete-book expanded range', async () => {
  const h=harness(),data=result();
  data.suggestions.targets[0].anchor_ids=['12'];
  data.suggestions.targets[0].evidence={conditional_group_share:{min:'20.00',max:'70.00'},
    basis:'完整账面区间 20.00–70.00 元，包含原件14。',judgment:'完整账面区间 20.00–70.00 元。'};
  await opened(h,data);
  answerWindow(h, ['11', '12', '13']);
  await h.change('ctxEnd','2026-10-17');
  const target=h.cards().find(card=>card.dataset.key==='target-0');
  assert.equal(target.querySelector('.sg-allocation'),null);
  await target.click();
  const detail=target.querySelector('.sg-evidence');
  assert.equal(detail.hidden,false);
  assert.doesNotMatch(detail.textContent,/20.00–70.00/);
});

test('money kept until the next payment is stated beside the clues and assigns none of them', async () => {
  for (const clues of [true, false]) {
    const h = harness(), data = result();
    if (!clues) data.suggestions.targets = [];
    data.review.trace_steps = [{ direction: 'target', status: 'none', rule: 'retained_until', basis: 'retained_until',
      until: '2026-10-19 11:00:00' }];
    await opened(h, data);
    const text = h.element('ctxSuggest').textContent;
    assert.match(text, /全额留存在账上，直到 2026-10-19 11:00:00 的下一笔转出。之后的去向待核/);
    assert.doesNotMatch(text, /既没有转出|没有相应流水/);
    assert.equal(h.trackCalls.length, 0);
  }
});

test('a step with nothing after it says how far the ledger goes, and concludes nothing where it may not be whole', async () => {
  const at = '2026-10-19 11:00:00';
  for (const [direction, ledger_end, said] of [
    ['target', { state: 'seen', at }, '截至账本末笔 2026-10-19 11:00:00，未见转出。'],
    ['source', { state: 'seen', at }, '自账本首笔 2026-10-19 11:00:00 起，未见更早的转入。'],
    ['target', { state: 'seen', at, mixed: true }, '截至账本同币种末笔 2026-10-19 11:00:00，未见同币种转出。'],
    ['source', { state: 'seen', at, mixed: true }, '自账本同币种首笔 2026-10-19 11:00:00 起，未见更早的同币种转入。'],
    ['source', { state: 'elsewhere' }, '对方账本另记有本方转入，来源无法判定。'],
    ['target', { state: 'held' }, '账本另有待核流水，去向无法判定。'],
    ['target', { state: 'cut' }, '账本流水可能不全，去向无法判定。'],
    ['source', { state: 'cut' }, '账本流水可能不全，来源无法判定。'],
  ]) {
    const h = harness(), data = result();
    data.suggestions.targets = [];
    data.suggestions.sources = [];
    data.review.trace_steps = [{ direction, status: 'none', rule: null,
      basis: direction === 'target' ? 'no_record_after' : 'no_record_before', ledger_end }];
    await opened(h, data);
    const text = h.element('ctxSuggest').textContent;
    assert.ok(text.includes(said), text);
    assert.equal(/未见/.test(text), /未见/.test(said));
  }
});

test('one refuted original does not erase an independent contribution to another recipient', async () => {
  const h = harness(), data = result();
  data.suggestions.targets = [
    { ids: ['13'], anchor_ids: ['12'], score: 66, evidence: { judgment: '被原件否决的自动对应' } },
    { ids: ['14'], anchor_ids: ['12'], score: 66, evidence: { judgment: '另一收款方可关联 CNY 0.00–20.00' } },
  ];
  data.review.trace_steps = [{ direction: 'target', status: 'pending', rule: 'original_refuted', row_ids: ['13'] }];
  await opened(h, data);
  const cards = h.cards().filter(card => card.dataset.key.startsWith('target'));
  const texts = cards.map(card => card.querySelector('.sg-allocation')?.textContent);
  assert.match(texts[0], /原件与自动对应的结果不符/);
  assert.match(texts[1], /0.00–20.00/);
});

test('a record folded into another of its own side is greyed and said to be the same transfer', async () => {
  const h = harness(), card = result();
  card.rows[0].same_side_role = 'kept'; card.rows[3].same_side_role = 'folded';
  await opened(h, card); await h.mode('all');
  const drawn = [11, 14].map(id => h.box(id));
  const [kept, folded] = drawn.map(box => box.closest('tr'));
  assert.equal(folded.classList.contains('mirror-folded'), true); assert.match(drawn[1].getAttribute('aria-label'), /与另一行为同一笔/);
  assert.equal(kept.classList.contains('mirror-folded'), false); assert.doesNotMatch(drawn[0].getAttribute('aria-label'), /同一笔/);
});

test('a mirrored observation needs its own two-sided receipt, matching peers and original group', async () => {
  for (const corrupt of [false, true]) {
    const h = harness(), previous = result(), card = result();
    previous.review.model_check = pairCheck;
    previous.mirror_groups = [{ payer_ids: ['12'], payee_ids: ['13', '14'], facts: {pair_count: 1}, group_key: 'synthetic', member_ids: ['12', '13', '14'], verdict: null }];
    card.analysis_revision = 'd'.repeat(32);
    card.review.token = 'e'.repeat(32);
    card.mirror_groups = [{ group_key: 'matched', member_ids: ['12','13'], verdict: 'same' }];
    card.review.pair_check_receipt = { kind: 'mirror_pair', decision_id: 'd1', group_key: 'matched',
      position: pairCheck.position, anchor_id: '12', member_ids: ['12','13'],
      prior_revision: previous.analysis_revision, analysis_revision: card.analysis_revision };
    Object.assign(card.rows[1], { mirror_peer_id: '13', mirror_role: 'kept' });
    Object.assign(card.rows[2], { mirror_peer_id: corrupt ? '14' : '12', mirror_role: 'folded' });
    let reads = 0;
    h.network(async path => path === checksPath ? { ...checkStatus(), analysis_revision: card.analysis_revision }
      : ++reads === 1 ? previous : card);
    await h.open(); await flush(); await flush();
    assert.equal(h.element('ctxPairCheck').dataset.state, corrupt ? 'stale' : 'verified');
    assert.equal(h.trackCalls.length, 0);
  }
});

test('a verified interval never claims a unique route and hides allocations outside the active window', async () => {
  const h = harness(), previous = result(), card = result();
  previous.review.model_check = traceCheck;
  card.review.token = 'e'.repeat(32);
  card.review.model_check = { ...traceCheck, state: 'verified', result: 'range' };
  card.review.trace_steps = [{ direction: 'target', row_ids: ['13', '14'], route_result: 'range', status: 'pending',
    proof: { grade: 'balance_range', score: 0, sentence: '账面有混同。', currency: 'CNY',
      allocations: [{ flow_id: '14', source_row: 18, lower: '0.00', upper: '35.00' }] } }];
  let reads = 0;
  h.network(async path => path === checksPath ? checkStatus() : ++reads === 1 ? previous : card);
  await h.open(); await flush(); await flush();
  assert.match(h.element('ctxPairCheck').textContent, /区间.*待确认/);
  assert.match(h.element('ctxSuggest').textContent, /原第 18 行.*35.00/);
  assert.equal(h.trackCalls.length, 0);
  answerWindow(h, ['11', '12', '13']);
  await h.change('ctxEnd', '2026-10-17');
  assert.doesNotMatch(h.element('ctxSuggest').textContent, /原第 18 行/);
});

test('a settled pair must not conceal an independent pending trace on the same card', async () => {
  for (const initial of ['pending', 'unresolved']) {
    const h = harness(), previous = result(), card = result(), wait = deferred();
    const pair = { ...pairCheck, state: 'unresolved' };
    previous.review.model_check = { ...pair, state: initial };
    previous.review.model_checks = [previous.review.model_check, traceCheck];
    card.review.token = 'e'.repeat(32);
    card.review.model_check = pair;
    card.review.model_checks = [pair, { ...traceCheck, state: 'verified', result: 'range' }];
    card.review.trace_steps = [{ direction: 'target', row_ids: ['13', '14'], route_result: 'range', status: 'pending',
      proof: { grade: 'balance_range', score: 0, sentence: '账面有混同。', currency: 'CNY',
        allocations: [{ flow_id: '14', source_row: 18, lower: '0.00', upper: '35.00' }] } }];
    let reads = 0, polls = 0;
    h.network(async path => path === checksPath ? (++polls === 1 ? wait.promise : checkStatus())
      : ++reads === 1 ? previous : card);
    await h.open(); await h.check(11, true);
    assert.match(h.element('ctxPairCheck').textContent, /资金去向.*核对中/);
    wait.resolve(checkStatus([traceCheck]));
    await flush(); await flush();
    assert.equal(polls, 2);
    assert.equal(reads, 2);
    assert.match(h.element('ctxPairCheck').textContent, /同笔.*待核.*区间.*待确认/);
    assert.match(h.element('ctxSuggest').textContent, /原第 18 行.*35.00/);
    assert.ok(h.box(11).checked);
    assert.equal(h.state.ctx.data.review.token, 'a'.repeat(32));
    assert.equal(h.state.ctx.data.review.model_check.domain, 'pair');
    assert.equal(h.trackCalls.length, 0);
  }
});

test('a dual check rejects a late result for a different anchor, canvas or pair', async () => {
  for (const [index, position] of [[1, 'step:0:17:target'], [1, 'step:5:12:target'], [0, 'group:different']]) {
    const h = harness(), previous = result(), card = result();
    previous.review.model_check = pairCheck;
    previous.review.model_checks = [pairCheck, traceCheck];
    card.review.token = 'e'.repeat(32);
    card.review.model_checks = previous.review.model_checks.map(v => ({ ...v, state: 'unresolved' }));
    card.review.model_checks[index].position = position;
    card.review.model_check = card.review.model_checks[0];
    let reads = 0;
    h.network(async path => path === checksPath ? checkStatus() : ++reads === 1 ? previous : card);
    await h.open(); await flush(); await flush();
    assert.equal(h.element('ctxPairCheck').dataset.state, 'stale');
    assert.equal(h.trackCalls.length, 0);
  }
});

test('a card opened while the books are compared says what it waits for, or that it broke off', async () => {
  for (const [state, reason, text] of [['pending', 'ledgers_pending', /同笔待核 · 等待后台核对完本案流水　资金去向待核 · 等待后台核对完本案流水/],
    ['unresolved', 'ledgers_uncompared', /同笔待核 · 本案流水未能核对完成，可在“案件与导入”页点“重新核对”/]]) {
    const h = harness(), data = result(), held = { state, reason, reason_class: 'unfinished' };
    data.review.model_checks = [{ ...pairCheck, ...held }, { ...traceCheck, ...held }];
    data.review.model_check = data.review.model_checks[0];
    h.network(async path => path === checksPath ? deferred().promise : data);
    await h.open();
    assert.match(h.element('ctxPairCheck').textContent, text);
  }
});

test('the wait for the books goes from an open card once they are compared, also where no model is asked', async () => {
  const books = '/api/graph/ledgers-unread?case_id=1', held = { reason: 'ledgers_pending', reason_class: 'unfinished' };
  for (const [state, later] of [['pending', /^同笔核对中…$/], ['unresolved', /^同笔待核 · 原件无法确定$/]]) {
    const h = harness(), data = result(), card = result(), last = deferred();
    data.review.model_check = { ...pairCheck, state, ...held };
    card.review.token = 'e'.repeat(32);
    card.review.model_check = { ...pairCheck, state: 'unresolved', reason_class: 'undecidable' };
    let asked = 0, cards = 0;
    h.network(async path => path === books ? { ledgers_unread: ++asked < 40 ? 'pending' : null }
      : path === checksPath ? (state === 'pending' ? last.promise : checkStatus()) : ++cards === 1 ? data : card);
    await h.open();
    for (let i = 0; i < 60; i++) await flush();
    assert.equal(asked, 40, 'the wait has no limit of reads');
    assert.match(h.element('ctxPairCheck').textContent, later);
  }
});

test('a dual check shares one polling budget and names the check still running', async () => {
  for (const initial of ['pending', 'unresolved']) {
    const h = harness(), data = result(), wait = deferred(), second = deferred();
    data.review.model_check = { ...pairCheck, state: initial };
    data.review.model_checks = [data.review.model_check, traceCheck];
    const status = checkStatus([traceCheck], [{ ...pairCheck, reason_class: 'undecidable' }]);
    let polls = 0;
    h.network(async path => {
      if (path !== checksPath) return data;
      return ++polls === 1 ? wait.promise : polls === 2 ? second.promise : status;
    });
    await h.open(); await h.check(11, true);
    wait.resolve(status); await flush();
    const output = h.element('ctxPairCheck');
    assert.match(output.textContent, /同笔待核.*原件无法确定.*资金去向核对中/);
    second.resolve(status);
    for (let i = 0; i < 20; i++) await flush();
    assert.match(output.textContent, /同笔待核.*原件无法确定.*资金去向尚未查完.*重新打开/);
    assert.notEqual(output.dataset.state, 'pending');
    assert.equal(polls, 30);
    assert.equal(h.requests.filter(call => call.path.startsWith('/api/context/')).length, 1);
    assert.ok(h.box(11).checked);
    assert.equal(h.trackCalls.length, 0);
  }
});

test('a check that read the originals to the end says so, never that it is unfinished', async () => {
  for (const [reason, reason_class, said] of [['review_abstained', 'unfinished', /同笔待核 · 已核对完，原件写的内容不足以判定/],
    ['pair_nothing_written', 'undecidable', /两行都没写对方是谁，也没有流水号/],
    ['pair_reopened', 'undecidable', /同笔待核 · 已撤回认定，由你判定$/], ['review_timeout', 'unfinished', /尚未查完/]]) {
    const h = harness(), data = result(), card = result();
    data.review.model_check = pairCheck; card.review.model_check = { ...pairCheck, state: 'unresolved' };
    let reads = 0;
    h.network(async path => path === checksPath ? checkStatus([], [{ ...pairCheck, reason, reason_class }]) : ++reads === 1 ? data : card);
    await h.open(); await flush(); await flush();
    assert.match(h.element('ctxPairCheck').textContent, said);
    const again = harness(), settled = result();
    settled.review.model_check = { ...pairCheck, state: 'unresolved', reason, reason_class };
    again.network(async () => settled);
    await again.open(); await flush();
    assert.match(again.element('ctxPairCheck').textContent, said);
  }
});

test('the dual card readback supersedes the queue snapshot without verifying a pending result', async () => {
  const h = harness(), data = result(), card = result();
  data.review.model_check = pairCheck;
  data.review.model_checks = [pairCheck, traceCheck];
  card.review.token = 'e'.repeat(32);
  card.review.model_check = { ...pairCheck, state: 'unresolved' };
  card.review.model_checks = [card.review.model_check, traceCheck];
  let reads = 0;
  h.network(async path => path === checksPath ? checkStatus() : ++reads === 1 ? data : card);
  await h.open(); await flush();
  assert.match(h.element('ctxPairCheck').textContent, /同笔待核.*资金去向尚未查完/);
  assert.equal(reads, 2);
  assert.equal(h.trackCalls.length, 0);
});

test('a dual check keeps the known outcome when the other status or card cannot be read', async () => {
  for (const failAt of ['status', 'card']) {
    const h = harness(), data = result(), wait = deferred();
    const pair = failAt === 'status' ? { ...pairCheck, state: 'unresolved' } : pairCheck;
    const trace = failAt === 'status' ? traceCheck : { ...traceCheck, state: 'verified', result: 'range' };
    data.review.model_check = pair;
    data.review.model_checks = [pair, trace];
    let reads = 0;
    h.network(async path => {
      if (path === checksPath) return wait.promise;
      if (++reads === 1) return data;
      throw Object.assign(new Error('SYN'), { status: 500 });
    });
    await h.open(); await h.check(11, true);
    if (failAt === 'status') wait.reject(Object.assign(new Error('SYN'), { status: 500 }));
    else wait.resolve(checkStatus());
    await flush(); await flush();
    const output = h.element('ctxPairCheck');
    assert.equal(output.dataset.state, 'unavailable');
    assert.match(output.textContent, failAt === 'status'
      ? /同笔待核.*资金去向.*无法读取/ : /同笔.*无法读取.*区间.*待确认/);
    assert.doesNotMatch(output.textContent, /核对中|已通过/);
    assert.equal(reads, failAt === 'status' ? 1 : 2);
    assert.ok(h.box(11).checked);
    assert.equal(h.state.ctx.data.review.token, 'a'.repeat(32));
    assert.equal(h.trackCalls.length, 0);
  }
});

test('the user answers an open step at a candidate, sees the answer and takes it back', async () => {
  const h = harness(), posts = [], answers = [{ open: true, mark: '' }, { open: false, mark: 'active:13', row_ids: ['13'] }, { open: true, mark: '' }];
  const step = answer => ({ direction: 'target', status: answer.open ? 'pending' : 'judged', rule: 'several_exact_amounts', answer });
  const data = () => { const value = result(); value.review.trace_steps = [step(answers[Math.min(posts.length, 2)])]; return value; };
  h.network(async (path, options) => {
    if (path !== '/api/track/answer') return data();
    posts.push(JSON.parse(options.body)); return { ok: true };
  });
  await h.open();
  const buttons = () => h.element('ctxSuggest').querySelectorAll('[data-trace-answer]');
  const labels = () => buttons().map(button => button.textContent);
  assert.deepEqual(labels(), ['认定为去向', '认定去向不明']);
  await h.check(11, true);
  buttons()[0].click(); await new Promise(resolve => setImmediate(resolve)); await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual({ ...posts[0], review_token: '' }, { case_id: 1, canvas_id: 0, anchor_id: '12', direction: 'target',
    verdict: 'chosen', mark: '', flow_ids: ['13'], review_token: '' });
  assert.deepEqual(labels(), ['撤回认定']);
  assert.match(h.element('ctxSuggest').textContent, /已认定 1 笔去向/);
  assert.equal(h.box(11).checked, true, 'the ticks of the user stay');
  buttons()[0].click(); await new Promise(resolve => setImmediate(resolve)); await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual([posts[1].verdict, posts[1].mark, posts[1].flow_ids], ['open', 'active:13', []]);
  assert.deepEqual(labels(), ['认定为去向', '认定去向不明']);
});

test('a trace answer and its withdrawal keep keyboard focus on the enabled action for that direction', async () => {
  const h = harness(), posts = [];
  h.network(async (path, options) => {
    if (path === '/api/track/answer') { posts.push(JSON.parse(options.body).verdict); return { ok: true }; }
    const data = result(), judged = posts.at(-1) === 'unknown';
    data.review.trace_steps = ['source', 'target'].map(direction => ({
      direction, status: direction === 'target' && judged ? 'judged' : 'pending',
      answer: direction === 'target' && judged ? { open: false, mark: 'active:12', row_ids: [] } : { open: true },
    }));
    return data;
  });
  await h.open();
  const button = verdict => h.element('ctxSuggest').querySelector(`[data-trace-role="target"][data-trace-answer="${verdict}"]`);
  const first = button('unknown');
  first.focus();
  for (const [action, next] of [['unknown', 'open'], ['open', 'unknown']]) {
    const trigger = button(action);
    await trigger.click(); await trigger.click(); await flush();
    assert.ok(button(next) && !button(next).disabled);
    assert.ok(h.document.activeElement === button(next), `lost focus after ${action}`);
    assert.ok(button(next).fire('keydown', { key: 'Enter', repeat: true }).defaultPrevented);
  }
  await first.click(); await flush();
  assert.deepEqual(posts, ['unknown', 'open']);
});

test('a rejected withdrawal returns to its button and a settled source returns to its own list', async () => {
  const h = harness(), data = result();
  data.review.trace_steps = [{ direction: 'source', status: 'judged', answer: { open: false, row_ids: [] } }];
  await opened(h, data);
  const button = h.element('ctxSuggest').querySelector('[data-trace-answer="open"]');
  button.focus();
  h.network(async () => { throw new Error('synthetic refusal'); });
  await button.click(); await flush();
  assert.ok(h.document.activeElement === button && !button.disabled);
  h.network(async path => path === '/api/track/answer' ? { ok: true } : result());
  await button.click(); await flush();
  assert.equal(h.document.activeElement.getAttribute('aria-label'), '来源列表');
});

test('a late trace answer cannot move focus after navigation or a competing reload', async () => {
  for (const move of ['away', 'reload', 'rebind']) {
    const h = harness(), pending = deferred(), data = result();
    data.review.trace_steps = [{ direction: 'target', status: 'pending', answer: { open: true } }];
    await opened(h, data);
    const trigger = h.element('ctxSuggest').querySelector('[data-trace-answer="unknown"]');
    const judged = result();
    judged.review.trace_steps = [{ direction: 'target', status: 'judged', answer: { open: false, row_ids: [] } }];
    h.network(async path => path === '/api/track/answer' ? { ok: true } : pending.promise);
    trigger.focus(); await trigger.click(); await flush();
    assert.equal(h.state.ctx.phase, 'loading');
    assert.equal(h.element('ctxAnswerStatus').textContent, '正在写入认定并更新图谱…');
    if (move === 'away') h.element('ctxCancel').focus();
    if (move === 'reload') { h.network(async () => judged); await h.load(); }
    if (move === 'rebind') { await h.selectCase(2); await h.selectCase(1); await opened(h, data); }
    const active = h.document.activeElement;
    pending.resolve(judged); await flush();
    assert.ok(h.document.activeElement === active, move);
    assert.ok(!h.element('ctxSuggest').querySelector('[data-trace-answer]').disabled);
    assert.equal(h.element('ctxAnswerStatus').textContent, '');
    assert.equal(h.requests.filter(r => r.path === '/api/track/answer').length, 1);
  }
});

test('a filtered panel and a settled step offer no answer', async () => {
  const h = harness(), data = result();
  data.review.trace_steps = [{ direction: 'target', status: 'pending', rule: 'several_exact_amounts', answer: { open: true } }];
  await opened(h, data);
  const buttons = () => h.element('ctxSuggest').querySelectorAll('[data-trace-answer]').length;
  assert.equal(buttons(), 2);
  answerWindow(h, ['11', '12', '13']);
  await h.change('ctxEnd', '2026-10-17T23:00:00');
  assert.equal(buttons(), 0);
  delete data.review.trace_steps[0].answer;
  await opened(h, data);
  assert.equal(buttons(), 0);
});

test('a cut through the printed hour retires money, picks, original links and decisions until a proven range returns', async () => {
  const h = harness(), data = result(), day = '2025-08-31T';
  data.rows.forEach(row => { row.trade_time = '2025-08-31 00:00:00'; });
  data.review.directional_funds = { booked: { forward: { cnt: 1, amount_totals: [{ currency: 'CNY', amount: '12.34' }] } } };
  data.review.trace_steps = [{direction:'target', status:'pending', answer:{open:true}}];
  await opened(h, data);
  const old = h.element('ctxTbody').querySelector('.ctx-record'), answer = h.element('ctxSuggest').querySelector('[data-trace-answer]');
  await h.check(11, true);
  const pending = deferred();
  h.network(async () => pending.promise);
  const cut = h.change('ctxEnd', day + '10:45');
  assert.equal(h.rows().length, 0);
  assert.equal(h.element('ctxTrack').disabled, true);
  assert.doesNotMatch(h.element('ctxAnchor').textContent, /12\.34/);
  await old.click(); await answer.click();
  pending.resolve({ state: 'indeterminate' }); await cut;
  assert.match(h.element('ctxPos').textContent, /时刻精度不足.*完整小时或整日/);
  assert.equal(h.element('ctxEnd').getAttribute('aria-describedby'), 'ctxPos');
  assert.equal(h.element('ctxTotal').textContent, '');
  assert.equal(h.element('ctxSuggest').textContent, '');
  assert.equal(h.element('ctxTbody').textContent, '');
  assert.equal(h.element('ctxTrack').disabled, true);
  assert.equal(h.element('ctxEnd').disabled, false);
  assert.equal(h.requests.length, 2);
  assert.equal(JSON.parse(h.requests[1].options.body).end, day + '10:45:59.999999');
  await h.run("openContextRecord('11', {})");
  assert.equal(h.requests.length, 2);
  answerWindow(h, ['11', '12', '13', '14']);
  await h.change('ctxEnd', day + '10:59');
  assert.equal(h.rows().length, 4);
  assert.equal(h.box(11).checked, false);
  assert.match(h.element('ctxAnchor').textContent, /12\.34/);
  assert.equal(h.element('ctxEnd').getAttribute('aria-describedby'), null);
  answerWindow(h, []);
  await h.change('ctxEnd', day + '00:59');
  assert.equal(h.rows().length, 0);
  assert.equal(h.cards().length, 0);
  assert.match(h.element('ctxTbody').textContent, /暂无/);
  await h.change('ctxEnd', '');
  assert.equal(h.rows().length, 4);
  assert.equal(h.trackCalls.length, 0);
});

test('a late window or line amount cannot republish controls across edits, reloads or a second review', async () => {
  for (const when of ['window', 'summary', 'reload', 'reopen', 'generation', 'revision', 'membership']) {
    const h = harness(), data = result(), late = deferred();
    await opened(h, data);
    h.network(async path => path === '/api/context/window' && when === 'summary'
      ? {state:'resolved',flow_ids:['11']} : late.promise);
    const first = h.change('ctxEnd', '2026-10-17T12:34');
    await flush();
    if (when === 'reopen') { await h.close(); await opened(h, result('SYN-REOPEN')); }
    else if (when === 'reload') {
      const next = result();
      next.review.token = 'b'.repeat(32);
      h.network(async path => path.startsWith('/api/context/12?') ? next : {state:'indeterminate'});
      await h.load();
      assert.equal(h.requests.at(-1).options.headers['X-FundsTrace-Review'], next.review.token);
    } else if (when === 'generation') h.state.canvasGeneration += 2;
    else if (when === 'revision') h.state.lastGraph.analysis_revision = 'c'.repeat(32);
    else if (when === 'membership') h.state.lastGraph.membership_digest = 'e'.repeat(64);
    else {
      h.network(async () => ({ state:'indeterminate' }));
      await h.change('ctxEnd', '2026-10-17T12:33');
    }
    const before = h.requests.length;
    late.resolve(when === 'summary' ? { stale:true } : {state:'resolved',flow_ids:['11']});
    await first;
    assert.equal(h.requests.length, before);
    assert.equal(h.rows().length, when === 'reopen' ? 4 : 0);
    assert.ok(!h.state.ctx.lineFunds?.stale);
    if (['reload','window','summary'].includes(when)) assert.match(h.element('ctxPos').textContent, /时刻精度不足/);
    assert.equal(h.trackCalls.length, 0);
  }
});

test('moving focus outside a review disclosure closes it, but moving within it keeps it open', async () => {
  const h = harness(), data = result();
  data.review.cards = { payer: [{ id: '0', account: 'SYN-PAYER' }], payee: [{ id: '0', account: 'SYN-PAYEE' }] };
  await opened(h, data);
  const menus = h.element('ctxAnchor').querySelectorAll('details');
  assert.equal(menus.length, 3);
  for (const [i, menu] of menus.entries()) {
    menu.querySelector('summary').focus();
    menu.open = true;
    menu.querySelector('input').focus();
    assert.equal(menu.open, true);
    (menus[i + 1]?.querySelector('summary') ?? h.element('ctxStart')).focus();
    assert.equal(menu.open, false);
  }
});

test('changing the loaded range restores line settings and the full, mixed or clear account selection', async () => {
  const h = harness(), data = result();
  data.review.cards = { payer: ['SYN-41', 'SYN-42'].map((card, id) => ({ id: String(id), account: 'SYN-PAYER', card })) };
  for (const row of data.rows) row.review_cards = { payer: String(row.id % 2) };
  await opened(h, data);
  h.network(async path => path.endsWith('/summary') ? {} : structuredClone(data));
  const find = selector => h.element('ctxAnchor').querySelector(selector);
  const option = field => find(`[data-line-option="${field}"]`);
  const account = () => find('[data-context-account]');
  for (const key of ['time', 'remark', 'summary']) {
    option(key).checked = true;
    await option(key).fire('change').completion;
  }
  option('format').value = 'long';
  await option('format').fire('change').completion;
  const reload = async (count, checked, mixed, cards, ids) => {
    const previous = account();
    await h.change('ctxX', count);
    assert.equal(previous.isConnected, false);
    assert.deepEqual([account().checked, account().indeterminate], [checked, mixed]);
    assert.deepEqual(h.element('ctxAnchor').querySelectorAll('[data-context-card]:checked').map(el => el.dataset.label), cards);
    assert.deepEqual(h.rows().map(row => row.dataset.flowId), ids);
    for (const key of ['time', 'remark', 'summary']) assert.equal(option(key).checked, true, key);
    assert.equal(option('format').disabled, false);
    assert.equal(option('format').value, 'long');
  };
  const all = ['11', '12', '13', '14'];
  await find('[data-action="all"]').click();
  await reload('6', true, false, ['SYN-41', 'SYN-42'], all);
  const first = find('[data-context-card]');
  first.checked = false;
  await first.fire('change').completion;
  await reload('5', false, true, ['SYN-42'], ['11', '13']);
  await find('[data-action="clear"]').click();
  await reload('6', false, false, [], all);
  await h.close();
  await opened(h, data);
  assert.deepEqual([option('time').checked, option('format').value, option('format').disabled], [false, 'short', true]);
});

test('a clock cut uses the selected account cards again after the review renumbers them', async () => {
  const h = harness();
  const card = (reverse = false) => {
    const data = result();
    const accounts = ['SYN-A','SYN-B'];
    if (reverse) accounts.reverse();
    data.review.cards = { payer: accounts.map((account, i) => ({ id: String(i), account })) };
    data.rows.forEach(row => { row.review_cards = { payer: String(accounts.indexOf(row.id === 11 ? 'SYN-A' : 'SYN-B')) }; });
    data.review.token = (reverse ? 'b' : 'a').repeat(32);
    return data;
  };
  await opened(h, card());
  h.network(async path => path.includes('/12?') ? card(true)
    : path.endsWith('/window') ? {state:'resolved',flow_ids:['11']} : {});
  const selected = h.element('ctxAnchor').querySelector('[data-context-card]');
  selected.checked = true;
  await selected.fire('change').completion; await flush();
  await h.change('ctxEnd', '2026-10-17T12:33');
  await h.load();
  const windows = h.requests.filter(r => r.path.endsWith('/window'));
  assert.equal(windows.length, 2);
  assert.deepEqual(windows.map(r=>r.options.headers['X-FundsTrace-Review']), ['a'.repeat(32),'b'.repeat(32)]);
  for (const r of windows) assert.deepEqual(JSON.parse(r.options.body).flow_ids, ['11']);
  assert.deepEqual(h.rows().map(row => row.dataset.flowId), ['11']);
  assert.equal(h.element('ctxAnchor').querySelector('[data-context-card]:checked').value, '1');
  await h.check(11, true);
  const box = h.box(11);
  box.dataset.id = '13';
  await h.submit();
  assert.equal(h.trackCalls.length, 0, 'a stale checkbox cannot submit an unselected row');
  box.dataset.id = '11';
  await h.submit();
  assert.deepEqual(h.trackCalls, [['11']]);
});

test('unauthorized, foreign, duplicated and unavailable clock replies cannot authorize a summary', async () => {
  for (const reply of [null, ['11','11'], ['11','56'], 401, 403]) {
    const h = harness();
    await opened(h);
    h.network(async () => {
      if (typeof reply === 'number') throw Object.assign(new Error('denied'), { status:reply });
      return { state:'resolved', flow_ids:reply };
    });
    await h.change('ctxStart', '2026-10-17T12:34');
    assert.equal(h.rows().length, 0);
    assert.equal(h.cards().length, 0);
    assert.equal(h.element('ctxTrack').disabled, true);
    assert.equal(h.requests.filter(r => r.path.endsWith('/summary')).length, 0);
    if (typeof reply === 'number') {
      assert.equal(h.state.ctx.phase,'stale');
      assert.equal(h.state.ctx.data,null);
      assert.equal(h.element('ctxEnd').disabled,true);
    }
  }
});

test('the original of a text table is named by its file alone, and a sheet or packed file keeps its own name', () => {
  const h = harness();
  const line = original => h.run(`contextOriginalMarkup(${JSON.stringify({ source_row: 5, cells: [], ...original })})`);
  assert.match(line({ filename: '合成甲.csv', member_path: 'table.csv' }), /<p>合成甲\.csv · 原行 5</);
  assert.match(line({ filename: '合成包.zip', member_path: 'table.csv' }), /合成包\.zip · table\.csv · 原行 5/);
  assert.match(line({ filename: '合成乙.xlsx', member_path: 'x', sheet: '明细' }), /合成乙\.xlsx · 明细 · 原行 5/);
  assert.match(line({ filename: '合成甲.csv', member_path: 'table.csv', download_url: '/synthetic' }), />保存原件副本</);
});
