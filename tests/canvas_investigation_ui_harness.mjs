import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import vm from 'node:vm';
import test from 'node:test';

const require = createRequire(import.meta.url);
const presentation = require('../static/graph-presentation.js');
const controllerSource = readFileSync(new URL('../static/canvas-investigation.js', import.meta.url), 'utf8');
const clone = value => JSON.parse(JSON.stringify(value));
const flush = async () => { for (let i = 0; i < 6; i++) await new Promise(resolve => setImmediate(resolve)); };
const deferred = () => { let resolve, reject; const promise = new Promise((yes, no) => { resolve = yes; reject = no; }); return { promise, resolve, reject }; };
const time1 = '2026-10-23 10:00:00.123456', time2 = '2026-10-23 10:00:00.123457';
const sourceGraph = () => ({ nodes: [
  { account: 'A', name: 'Synthetic A', id_no: 'SYNTHETIC-ID', photo_at: 'synthetic-photo-version', in_cnt: 2, out_cnt: 2,
    in_totals: [{ currency: 'CNY', amount: '10000000000000000.01' }], out_totals: [{ currency: 'USD', amount: '0.02' }] },
  { account: 'B', name: 'Synthetic B', in_cnt: 2, out_cnt: 0 },
], edges: [{ source: 'A', target: 'B', cnt: 2, ids: ['9007199254740993', '9007199254740994'],
  amount_totals: [{ currency: 'CNY', amount: '10000000000000000.01' }, { currency: 'USD', amount: '0.02' }] }],
tracked_ids: ['9007199254740993', '9007199254740994'], main_accounts: ['A'] });
const projection = (amount = '0.01') => ({ nodes: [{ account: 'A', name: 'Synthetic A', in_cnt: 0, out_cnt: 1,
  in_totals: [], out_totals: [{ currency: 'CNY', amount }] }, { account: 'B', name: 'Synthetic B', in_cnt: 1, out_cnt: 0 }],
edges: [{ source: 'A', target: 'B', cnt: 1, ids: ['9007199254740993'], amount_totals: [{ currency: 'CNY', amount }] }],
timeline: [{ time: time1 }, { time: time2 }], summary: { amount_totals: [{ currency: 'CNY', amount }] } });

// This fixture implements only browser behavior used by this controller:
// dynamic form replacement, scoped selectors, dialog lifecycle and event capture.
// It deliberately keeps aborted responses deliverable to test stale-read guards.
function fixture() {
  const elements = new Map(), windowListeners = new Map(), documentListeners = new Map();
  const calls = [], toasts = [], commands = [], fitRequests = [], timers = new Map();
  let timerSequence = 0, historyBusy = false, dragging = false, acceptCommand = true, renderCount = 0;
  const attrValue = (attrs, name) => attrs.match(new RegExp(`(?:^|\\s)${name}="([^"]*)"`))?.[1];
  const decode = value => String(value ?? '').replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&');
  class Element {
    constructor(id = '', tagName = 'div') {
      this.id = id; this.tagName = tagName.toUpperCase(); this.value = ''; this.textContent = ''; this.dataset = {};
      this.checked = false; this.disabled = false; this.open = false; this.hidden = false;
      this.style = { setProperty(name, value) { this[name] = value; } }; this.offsetHeight = 48;
      this.children = []; this.listeners = new Map(); this.parentElement = null;
      if (id) elements.set(id, this);
    }
    addEventListener(type, listener) { if (!this.listeners.has(type)) this.listeners.set(type, []); this.listeners.get(type).push(listener); }
    appendChild(child) { child.parentElement = this; this.children.push(child); if (child.id) elements.set(child.id, child); return child; }
    replaceChildren(...children) {
      for (const child of this.children) { if (child.id && elements.get(child.id) === child) elements.delete(child.id); child.parentElement = null; }
      this.children = []; for (const child of children) this.appendChild(child);
    }
    set innerHTML(html) {
      this.replaceChildren(); this.html = html;
      const tags = /<([a-z][\w-]*)\b([^>]*?)>/gi;
      for (let match; (match = tags.exec(html));) {
        const [, tag, attrs] = match, id = attrValue(attrs, 'id'), name = attrValue(attrs, 'name');
        if (!id && !name && !/data-[\w-]+=/.test(attrs)) continue;
        const child = new Element(id || '', tag); child.name = name || ''; child.value = decode(attrValue(attrs, 'value'));
        child.checked = /(?:^|\s)checked(?:\s|$)/.test(attrs); child.disabled = /(?:^|\s)disabled(?:\s|$)/.test(attrs);
        for (const entry of attrs.matchAll(/data-([\w-]+)="([^"]*)"/g)) child.dataset[entry[1].replace(/-([a-z])/g, (_, char) => char.toUpperCase())] = decode(entry[2]);
        if (tag === 'textarea') child.value = decode(html.slice(tags.lastIndex).split('</textarea>')[0]);
        if (tag === 'select') {
          const options = [...html.slice(tags.lastIndex).split('</select>')[0].matchAll(/<option\b([^>]*?)>/g)];
          child.value = decode(attrValue(options.find(option => /\bselected\b/.test(option[1]))?.[1] || options[0]?.[1] || '', 'value'));
        }
        this.appendChild(child);
      }
    }
    get innerHTML() { return this.html || ''; }
    querySelectorAll(selector) {
      const descendants = this.children.flatMap(child => [child, ...child.children]);
      if (selector === 'button,input,select,textarea') return descendants.filter(child => ['BUTTON','INPUT','SELECT','TEXTAREA'].includes(child.tagName));
      if (selector === '[name=groupMember]:checked') return descendants.filter(child => child.name === 'groupMember' && child.checked);
      const data = selector.match(/^\[data-([\w-]+)\]$/)?.[1]?.replace(/-([a-z])/g, (_, char) => char.toUpperCase());
      return data ? descendants.filter(child => Object.hasOwn(child.dataset, data)) : [];
    }
    closest(selector) { for (let node = this; node; node = node.parentElement) if (selector === '#' + node.id) return node; return null; }
    get isConnected() { return !!this.parentElement || !!this.id && elements.get(this.id) === this; }
    focus() {}
    showModal() { this.open = true; }
    close() { if (!this.open) return; this.open = false; for (const fn of this.listeners.get('close') || []) fn({ target: this }); }
    async dispatch(type, extra = {}) {
      const event = { target: this, currentTarget: this, preventDefault() {}, ...extra };
      for (const listener of documentListeners.get(type) || []) listener(event);
      await Promise.all((this.listeners.get(type) || []).map(listener => listener(event)));
    }
    click() { return this.disabled ? Promise.resolve() : this.dispatch('click'); }
  }
  const element = id => elements.get(id) || new Element(id);
  for (const id of ['investigationDialog', 'investigationTitle', 'investigationContext', 'investigationBody', 'investigationStatus', 'investigationClose',
    'investigationTransport', 'investigationFrame', 'investigationSeek', 'investigationPlay', 'investigationPrevious', 'investigationNext', 'investigationKeep', 'investigationStop', 'graphContainer']) element(id);
  const region = new Element('graphRegion'); region.appendChild(element('graphContainer'));
  const statusStack = new Element('graphStatusStack'); region.appendChild(statusStack); statusStack.appendChild(element('graphLedgerSummary'));
  for (const id of ['investigationFrame', 'investigationSeek', 'investigationPlay', 'investigationPrevious', 'investigationNext', 'investigationKeep', 'investigationStop']) element('investigationTransport').appendChild(element(id));
  const graph = sourceGraph();
  const state = { caseId: 1, canvasId: 0, caseGeneration: 1, canvasGeneration: 1, canvasName: '', cases: [{ id: 1, name: 'Synthetic case' }],
    graphLoading: false, graphView: { revision: 1, exportDepth: 0 }, presentation: presentation.create(), lastGraph: graph,
    graphSelection: { ids: new Set(['A']), status: () => ({ dragging }), rebind(ids) { this.ids = new Set(ids); } } };
  let visible = graph;
  state.graph = { getNodes: () => visible.nodes.map(node => ({ getModel: () => ({ id: node.account, data: node }) })),
    getEdges: () => visible.edges.map(edge => ({ getModel: () => edge })), findById: id => visible.nodes.some(node => node.account === id) ? {} : null };
  const window = { addEventListener(type, fn) { if (!windowListeners.has(type)) windowListeners.set(type, []); windowListeners.get(type).push(fn); },
    FundsCanvasEditor: { history: { status: () => ({ busy: historyBusy }) }, async command(label, action) {
      if (!acceptCommand) return false; await action(); commands.push(label); return true;
    } }, FundsRibbon: { closePopovers() {} }, FundsToolbarMenu: { close() {} }, FundsRibbonCommands: { sync() {}, execute() {} } };
  const document = { readyState: 'complete', hidden: false, getElementById: id => elements.get(id) || null,
    createElement: tag => new Element('', tag), addEventListener(type, fn) { if (!documentListeners.has(type)) documentListeners.set(type, []); documentListeners.get(type).push(fn); } };
  const context = () => ({ caseId: state.caseId, canvasId: state.canvasId, caseGeneration: state.caseGeneration, canvasGeneration: state.canvasGeneration });
  const env = { window, document, state, layoutJob: null, AbortController, crypto: { randomUUID: () => `synthetic-${commands.length}` },
    setTimeout(fn, delay) { const id = ++timerSequence; timers.set(id, { fn, delay }); return id; }, clearTimeout: id => timers.delete(id),
    caseContext: context, isCurrentCase: value => !!value && JSON.stringify(value) === JSON.stringify(context()),
    jsonOpts: body => ({ headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
    newGraphPresentation: presentation.create, captureEdgeLabelRatios() {}, savePositions() {},
    totalLabel: totals => totals.map(value => `${value.currency} ${value.amount}`).join(' / '),
    esc: value => String(value ?? '').replace(/[&<>"']/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char])),
    toast: (message, type) => toasts.push({ message, type }), FundsGraphRelations: require('../static/graph-relations.js'),
    fetch(path, options) { const pending = deferred(); calls.push({ path, options, body: JSON.parse(options.body), ...pending }); return pending.promise; },
    renderGraph() { renderCount++; fitRequests.push(state.forceFit === true); visible = window.FundsInvestigation.displayGraph(state.lastGraph); state.graphView.revision++;
      for (const fn of windowListeners.get('funds:graph-metric') || []) fn({ type: 'funds:graph-metric' }); },
  };
  vm.createContext(env);
  vm.runInContext(readFileSync(new URL('../static/money.js', import.meta.url), 'utf8'), env);
  vm.runInContext(readFileSync(new URL('../static/principal-analysis.js', import.meta.url), 'utf8'), env);
  window.FundsFacts = env.FundsFacts;
  window.FundsTime = env.FundsTime;
  vm.runInContext(controllerSource, env, { filename: 'canvas-investigation.js' });
  const respond = (index, payload = projection(), status = 200) => calls[index].resolve({ ok: status === 200, status, json: async () => clone(payload) });
  const reject = (index, error = new Error('synthetic unavailable')) => calls[index].reject(error);
  return { api: window.FundsInvestigation, state, env, element, calls, toasts, commands, fitRequests, timers, respond, reject,
    render: env.renderGraph, renders: () => renderCount, currentVisible: () => visible,
    setBusy(value) { historyBusy = value; }, setDragging(value) { dragging = value; }, setAccepted(value) { acceptCommand = value; },
    async emit(type, extra = {}) { for (const fn of documentListeners.get(type) || []) fn(extra); await flush(); },
    async emitWindow(type, extra = {}) { for (const fn of windowListeners.get(type) || []) fn(extra); await flush(); },
    rebind(caseId, source = state.lastGraph) { state.caseId = caseId; state.caseGeneration++; state.lastGraph = source; window.FundsInvestigation.sync(); },
  };
}
// tests/time_playback_harness.mjs drives this fixture with public API responses.
export { fixture, flush };

for (const fail of [false, true]) test('opening follows the time window through its visible subset, failure=' + fail, async () => {
  const h = fixture();
  h.state.presentation.timeWindow = { end: time1 };
  let visible, finished = false;
  h.env.renderGraph = () => {
    const projected = h.api.displayGraph(h.state.lastGraph);
    visible = h.api.scopeGraph({ nodes: projected.nodes.slice(0, 1), edges: [] }, projected);
  };
  h.env.renderGraph();
  const opening = h.api.waitForOpeningProjection().then(() => { finished = true; });
  await flush();
  assert.equal(finished, false);
  h.respond(0); await flush();
  assert.equal(finished, false);
  assert.deepEqual(h.calls.map(call => call.path), ['/api/canvas/investigation/time', '/api/graph/view']);
  if (fail) {
    h.reject(1);
    await assert.rejects(opening, /synthetic unavailable/);
    assert.equal(visible.nodes.length, 0);
  } else {
    h.respond(1, { nodes: [{ account: 'A' }], edges: [] });
    await opening;
    assert.equal(visible.nodes[0].account, 'A');
  }
  assert.equal(h.calls.length, 2);
});

test('opening rejects a late time projection after A-B-A', async () => {
  const h = fixture();
  h.state.presentation.timeWindow = { end: time1 };
  h.render();
  const opening = h.api.waitForOpeningProjection();
  h.rebind(2); h.rebind(1);
  h.respond(0);
  await assert.rejects(opening);
  assert.equal(h.currentVisible().nodes.length, 0);
});

test('bounded display remains empty while pending or failed and only an explicit retry sends another request', async () => {
  const h = fixture(), original = JSON.stringify(h.state.lastGraph);
  h.state.presentation.timeWindow = { start: '', end: time1, includeUndated: false };
  for (let i = 0; i < 3; i++) assert.equal(h.api.displayGraph(h.state.lastGraph).edges.length, 0);
  assert.equal(h.calls.length, 1); assert.equal(h.calls[0].body.end, time1);
  h.reject(0); await flush();
  await assert.rejects(h.api.waitForOpeningProjection(), /synthetic unavailable/);
  for (let i = 0; i < 4; i++) { h.api.sync(); assert.equal(h.api.displayGraph(h.state.lastGraph).nodes.length, 0); }
  assert.equal(h.calls.length, 1, 'a persistent read error must not trigger an automatic retry loop');
  assert.match(h.element('investigationScope').textContent, /synthetic unavailable/);
  await h.element('investigationScope').click(); assert.equal(h.calls.length, 2);
  h.respond(1); await flush();
  assert.equal(h.api.displayGraph(h.state.lastGraph).edges[0].amount_totals[0].amount, '0.01');
  assert.equal(JSON.stringify(h.state.lastGraph), original);
});

test('no figure of the whole canvas stays on a node, a subtotal or the undrawn count inside a window', async () => {
  // A withdrawal outside the window: the whole canvas lists it on A, the window's own reading does not.
  const h = fixture(), full = h.state.lastGraph;
  full.nodes[0].terminal_subtotals = [{ kind: 'cash', direction: 'out', label: '取现', cnt: 1, amount_totals: [{ currency: 'CNY', amount: '500.00' }] }];
  full.undrawn = { count: 2, amount_totals: [{ currency: 'CNY', amount: '16.00' }] };
  h.state.presentation.timeWindow = { start: '', end: time1, includeUndated: true };
  assert.equal(h.api.displayGraph(full).undrawn, null, 'an unread window shows no count of the whole canvas');
  h.respond(0, { ...projection(), undrawn: { count: 1, amount_totals: [{ currency: 'CNY', amount: '6.00' }] } }); await flush();
  const display = h.api.displayGraph(full);
  assert.equal(Object.hasOwn(display.nodes[0], 'terminal_subtotals'), false);
  assert.deepEqual(clone(display.undrawn), { count: 1, amount_totals: [{ currency: 'CNY', amount: '6.00' }] });
  // The same inside a relation filter of that window.
  const subset = { ...display, edges: [] };
  h.api.scopeGraph(subset, display); h.respond(1, { nodes: projection().nodes, edges: [] }); await flush();
  const scoped = h.api.scopeGraph(subset, display);
  assert.equal(scoped.nodes.length, 2); assert.equal(Object.hasOwn(scoped.nodes[0], 'terminal_subtotals'), false);
});

test('projection keeps current account metadata and leaves the complete source facts lossless', async () => {
  const h = fixture(), original = JSON.stringify(h.state.lastGraph);
  h.state.presentation.timeWindow = { start: '', end: time1, includeUndated: true };
  h.api.displayGraph(h.state.lastGraph); h.respond(0, projection('9007199254740993.01')); await flush();
  const display = h.api.displayGraph(h.state.lastGraph), account = display.nodes[0];
  assert.equal(account.name, 'Synthetic A'); assert.equal(account.photo_at, 'synthetic-photo-version'); assert.equal(account.id_no, 'SYNTHETIC-ID');
  assert.equal(account.in_cnt, 0); assert.equal(account.out_totals[0].amount, '9007199254740993.01');
  assert.equal(display.edges[0].ids[0], '9007199254740993'); assert.equal(display.tracked_ids, h.state.lastGraph.tracked_ids);
  assert.equal(JSON.stringify(h.state.lastGraph), original); assert.equal(h.calls.length, 1);
  assert.equal(h.api.exportWindow().end, time1); assert.equal(h.api.exportWindow().preview, false);
  h.state.lastGraph.nodes[0].id_no = 'SYN-UPDATED-ID'; h.state.lastGraph.nodes[0].is_main = 1;
  const refreshed = h.api.displayGraph(h.state.lastGraph).nodes[0];
  assert.equal(refreshed.id_no, 'SYN-UPDATED-ID'); assert.equal(refreshed.is_main, 1);
  assert.equal(refreshed.out_totals[0].amount, '9007199254740993.01'); assert.equal(h.calls.length, 1);
  h.state.presentation.timeWindow = { start: '', end: '', includeUndated: true };
  assert.equal(h.api.displayGraph(h.state.lastGraph), h.state.lastGraph, 'clearing the display restriction reveals the original graph');
});

test('relationship scope selects backend cards and amounts without viewport or page inputs', async () => {
  const h = fixture(), full = h.state.lastGraph;
  full.nodes.push({ account: 'C', display_account: 'SYN-C' });
  full.edges.push({ source: 'A', target: 'C', ids: ['99'] });
  const subset = { nodes: full.nodes.slice(0,2), edges: full.edges.slice(0,1) };
  assert.equal(h.api.scopeGraph(subset, full).nodes.length, 0);
  assert.equal(h.api.projectionReady(), false);
  assert.equal(h.calls[0].path, '/api/graph/view');
  assert.deepEqual(clone(h.calls[0].body.visible_accounts), ['A','B']);
  assert.deepEqual(clone(h.calls[0].body.visible_edges), [{source:'A',target:'B'}]);
  assert.equal(Object.hasOwn(h.calls[0].body, 'viewport'), false);
  const result = projection(); result.nodes[0].display_account = 'SYN-OLD';
  h.respond(0,result); await flush();
  const selected = h.api.scopeGraph(subset,full);
  assert.equal(selected.nodes[0].display_account, 'SYN-OLD');
  assert.equal(selected.nodes[0].out_totals[0].amount, '0.01');
  assert.equal(selected.nodes[0].id_no, 'SYNTHETIC-ID');
  assert.equal(h.api.projectionReady(), true);
  for(let i=0;i<4;i++) h.api.scopeGraph(subset,full);
  assert.equal(h.calls.length, 1);
  assert.equal(h.api.scopeGraph(full,full), full);
  assert.equal(full.nodes[0].display_account, undefined);
  full.nodes[0].id_no = 'SYN-UPDATED-ID'; full.nodes[0].is_main = 1;
  const refreshed = h.api.scopeGraph(subset, full).nodes[0];
  assert.equal(refreshed.id_no, 'SYN-UPDATED-ID'); assert.equal(refreshed.is_main, 1);
  assert.equal(refreshed.display_account, 'SYN-OLD'); assert.equal(refreshed.out_totals[0].amount, '0.01');
  assert.equal(h.calls.length, 1);
});

test('relationship projection cannot publish after A-B-A or source replacement', async () => {
  const h = fixture(), full = h.state.lastGraph;
  const subset = { nodes: full.nodes.slice(0,1), edges: [] };
  h.api.scopeGraph(subset,full);
  h.rebind(2); h.rebind(1);
  assert.equal(h.calls[0].options.signal.aborted, true);
  h.api.scopeGraph(subset,full);
  h.respond(0,projection('111.11')); await flush();
  assert.equal(h.api.scopeGraph(subset,full).nodes.length, 0);
  h.respond(1,projection('222.22')); await flush();
  assert.equal(h.api.scopeGraph(subset,full).nodes[0].out_totals[0].amount, '222.22');
});

test('a projection read while the books are not compared is not served again, nor beside one of another state', async () => {
  const h = fixture(), full = h.state.lastGraph, all = { nodes: full.nodes, edges: full.edges };
  const one = { nodes: full.nodes.slice(0,1), edges: [] }, none = { nodes: [], edges: full.edges };
  const answer = async (index, amount, unread) => { h.respond(index, { ...projection(amount), ledgers_unread: unread }); await flush(); };
  h.api.scopeGraph(one,full); await answer(0,'111.11','pending');
  assert.equal(h.api.scopeGraph(one,full).nodes[0].out_totals[0].amount, '111.11', 'it stays drawn');
  assert.equal(h.calls.length, 1);
  h.api.scopeGraph(none,full); await answer(1,'111.11','pending');
  assert.equal(h.api.scopeGraph(one,full).nodes.length, 0); assert.equal(h.calls.length, 3, 'and is read again when it is come back to');
  await answer(2,'222.22',null);
  assert.equal(h.api.scopeGraph(one,full).nodes[0].out_totals[0].amount, '222.22');
  h.api.scopeGraph(none,full); assert.equal(h.calls.length, 4, 'the other, read before, went with the change');
  await answer(3,'222.22',null);
  h.api.scopeGraph(one,full); h.api.scopeGraph(none,full); assert.equal(h.calls.length, 4, 'settled ones are kept');
  assert.equal(h.api.scopeGraph(all,full), all);
});

for (const change of ['A-B-A', 'source-replacement']) test(`${change} discards a delayed projection without poisoning the new binding cache`, async () => {
  const h = fixture(); h.state.presentation.timeWindow = { start: '', end: time1, includeUndated: false };
  h.api.displayGraph(h.state.lastGraph); const first = h.calls[0];
  if (change === 'A-B-A') { h.rebind(2); h.rebind(1); } else h.rebind(1, clone(h.state.lastGraph));
  assert.equal(first.options.signal.aborted, true);
  h.api.displayGraph(h.state.lastGraph); assert.equal(h.calls.length, 2);
  h.respond(0, projection('111.11')); await flush();
  assert.equal(h.api.displayGraph(h.state.lastGraph).edges.length, 0, 'old successful response cannot display or complete the new read');
  h.respond(1, projection('222.22')); await flush();
  assert.equal(h.api.displayGraph(h.state.lastGraph).edges[0].amount_totals[0].amount, '222.22');
  assert.equal(h.calls.length, 2);
});

test('group form creates, edits and deletes only display metadata through successful commands', async () => {
  const h = fixture(), original = JSON.stringify(h.state.lastGraph);
  await h.api.execute('createGroup'); h.element('groupName').value = '待补充流水'; h.element('groupNotes').value = '核对原始凭证';
  await h.element('groupCreate').click();
  assert.equal(h.state.presentation.groups.length, 1); assert.equal(h.state.presentation.groups[0].name, '待补充流水');
  assert.deepEqual(h.state.presentation.groups[0].members, ['A']); assert.equal(h.commands.length, 1);
  const id = h.state.presentation.groups[0].id;
  h.state.graphSelection.ids = new Set(['A', 'B']); await h.api.execute('addToGroup'); await h.element('groupAdd').click();
  assert.deepEqual(h.state.presentation.groups[0].members, ['A', 'B'], 'duplicate membership is deduplicated');
  await h.api.execute('manageGroups'); h.element('groupName').value = '待人工复核';
  const boxes = h.element('investigationBody').querySelectorAll('[name=groupMember]:checked'); boxes.find(box => box.value === 'B').checked = false;
  await h.element('groupSave').click(); assert.equal(h.state.presentation.groups[0].name, '待人工复核');
  assert.deepEqual(h.state.presentation.groups[0].members, ['A']); assert.equal(h.state.presentation.groups[0].id, id);
  await h.api.execute('manageGroups'); await h.element('groupDelete').click(); await h.element('groupDeleteConfirm').click();
  assert.deepEqual(h.state.presentation.groups, []); assert.equal(JSON.stringify(h.state.lastGraph), original);
});

test('a refused group command never reports success or records an unexecuted change', async () => {
  const h = fixture(); await h.api.execute('createGroup'); h.element('groupName').value = '尚未创建'; h.setAccepted(false);
  await h.element('groupCreate').click();
  assert.deepEqual(h.state.presentation.groups, []); assert.equal(h.commands.length, 0);
  assert.equal(h.toasts.some(value => /已创建分组/.test(value.message)), false, 'command refusal cannot become a success toast');
  assert.ok(h.toasts.some(value => value.type === 'err') || h.element('investigationStatus').dataset.error === 'true');
});

test('a group dialog from a previous canvas generation cannot mutate the current grouping', async () => {
  const h = fixture(); await h.api.execute('createGroup'); const oldButton = h.element('groupCreate'); h.element('groupName').value = '旧窗口';
  h.rebind(2); h.rebind(1); await oldButton.click();
  assert.deepEqual(h.state.presentation.groups, []); assert.equal(h.commands.length, 0);
});

async function startPlayback(h) {
  const opening = h.api.execute('timePlayback'); h.respond(h.calls.length - 1); await opening;
  const start = h.element('investigationStartPlayback').click(); await flush();
  // The window is read once for its frames.
  assert.equal(h.calls.at(-1).path, '/api/canvas/investigation/playback');
  h.respond(h.calls.length - 1); await flush();
  // The first cumulative frame keeps the window, adds its timeline point and has its own request.
  assert.equal(h.calls.at(-1).path, '/api/canvas/investigation/frame');
  assert.equal(h.calls.at(-1).body.until, time1, JSON.stringify({calls:h.calls.map(call=>call.body),status:h.element('investigationStatus').textContent,toasts:h.toasts})); h.respond(h.calls.length - 1); await start; await flush();
  assert.equal(h.api.exportWindow().until, time1); assert.equal(h.api.exportWindow().preview, true);
}

test('editing and applying a saved microsecond boundary preserves all digits', async () => {
  const h = fixture(); h.state.presentation.timeWindow = { start: time1, end: time2, includeUndated: false };
  const opening = h.api.execute('timeWindow'); h.respond(0); await opening;
  assert.match(h.element('investigationBody').innerHTML, /id="investigationEnd" type="text"/,
    'native datetime-local fields discard six-digit fractions');
  assert.equal(h.element('investigationEnd').value, time2);
  const applying = h.element('investigationTimeApply').click(); await flush();
  assert.equal(h.calls[1].body.start, time1); assert.equal(h.calls[1].body.end, time2);
  h.respond(1); await applying;
  assert.equal(h.state.presentation.timeWindow.end, time2); assert.equal(h.commands.length, 1);
});

test('equivalent fractional boundaries compare as the same local time and preserve source precision', async () => {
  const h = fixture(), opening = h.api.execute('timeWindow'); h.respond(0); await opening;
  h.element('investigationStart').value = '2026-10-23 10:00:00.100000';
  h.element('investigationEnd').value = '2026-10-23T10:00:00.1';
  const checking = h.element('investigationTimePreview').click(); await flush();
  assert.equal(h.calls[1].body.end, '2026-10-23 10:00:00.1'); h.respond(1); await checking;
  assert.equal(h.element('investigationStatus').dataset.error, 'false');
});

for (const exact of [true, false]) {
  test(`time preview uses the evidence projection as its only primary amount: ${exact ? 'confirmed' : 'unresolved'}`, async () => {
    const h = fixture(), result = projection();
    const funds = { status: exact ? 'exact' : 'bounded', observation_count: 2, count: { lower: exact ? 1 : 0, upper: exact ? 1 : 2 },
      totals: [{ currency: 'CNY', amount: exact ? '100.00' : null, lower: exact ? '100.00' : '0.00', upper: exact ? '100.00' : '200.00' }] };
    result.funds = result.summary.funds = funds; result.analysis_revision = 'synthetic-current-revision';
    result.summary.selected_count = 2; result.summary.amount_totals = [{ currency: 'CNY', amount: '200.00' }];
    const opening = h.api.execute('timeWindow'); h.respond(0, result); await opening;
    await h.element('investigationTimePreview').click();
    const status = h.element('investigationStatus').textContent;
    assert.match(status, exact ? /1 个事件 · ¥100\.00/ : /0–2 个事件（待核） · CNY 0\.00–200\.00（待核）/);
    assert.doesNotMatch(status, /2 笔|镜像配对后|接纳记账记录/);
    if (exact) assert.doesNotMatch(status, /200\.00/);
    assert.equal(h.calls.length, 1, 'formatting and cached preview add no request');
  });
}

test('invalid timestamp syntax is explained before a request and calendar errors are visible', async () => {
  const h = fixture(), opening = h.api.execute('timeWindow'); h.respond(0); await opening;
  h.element('investigationStart').value = '10/23/2026'; await h.element('investigationTimeApply').click();
  assert.equal(h.calls.length, 1); assert.equal(h.commands.length, 0);
  assert.match(h.element('investigationStatus').textContent, /YYYY-MM-DD/);
  h.element('investigationStart').value = '2026-02-30 10:00';
  const checking = h.element('investigationTimeApply').click(); await flush();
  h.respond(1, {detail:[{msg:'Value error, 时间格式无效'}]}, 422); await checking;
  assert.match(h.element('investigationStatus').textContent, /时间格式无效/);
  assert.equal(h.element('investigationDialog').open, true); assert.equal(h.commands.length, 0);
});

test('playback controls preserve saved scope and wait for layout, history and node drag before fetching another frame', async () => {
  const h = fixture(), saved = clone(h.state.presentation.timeWindow); await startPlayback(h);
  const count = h.calls.length;
  for (const mode of ['layout', 'history', 'drag']) {
    if (mode === 'layout') h.env.layoutJob = {}; else if (mode === 'history') h.setBusy(true); else h.setDragging(true);
    await h.element('investigationNext').click(); await flush();
    assert.equal(h.calls.length, count, `${mode} blocks a new frame read`);
    assert.equal(h.api.exportWindow().until, time1);
    h.env.layoutJob = null; h.setBusy(false); h.setDragging(false); h.api.sync();
  }
  assert.deepEqual(h.state.presentation.timeWindow, saved); assert.equal(h.commands.length, 0);
  const next = h.element('investigationNext').click(); await flush(); assert.equal(h.calls.length, count + 1);
  h.respond(count, projection('0.02')); await next; await flush(); assert.equal(h.api.exportWindow().until, time2);
  await h.element('investigationKeep').click();
  assert.equal(h.state.presentation.timeWindow.end, time2); assert.equal(h.api.exportWindow().preview, false);
  assert.equal(h.commands.length, 1, 'only applying the playback window enters display history');
});

test('dragging the progress slider reads the frame it was dropped on', async () => {
  const h = fixture(); await startPlayback(h);
  const count = h.calls.length, seek = h.element('investigationSeek');
  assert.equal(seek.value, '0'); seek.value = '1'; await seek.dispatch('change'); await flush();
  assert.equal(h.calls.length, count + 1); assert.equal(h.calls[count].body.until, time2);
  h.respond(count, projection('0.02')); await flush();
  assert.equal(h.api.exportWindow().until, time2); assert.equal(seek.value, '1');
});

test('playback frames never request a fit or consume a saved-canvas opening fit', async () => {
  const h = fixture(); let openingFits = 0;
  h.state.graphView.openingFit = { beforeProjection() { openingFits++; return () => openingFits++; } };
  await startPlayback(h);
  const next = h.element('investigationNext').click(); await flush();
  h.respond(h.calls.length - 1, projection('0.02')); await next; await flush();
  assert.equal(h.api.exportWindow().until, time2);
  assert.equal(h.fitRequests.length, 2, 'both cumulative frames were rendered');
  assert.deepEqual(h.fitRequests, [false, false]);
  assert.equal(openingFits, 0, 'frame publication does not inherit opening camera ownership');
});

for (const interruption of ['pointer', 'stop', 'history-busy', 'layout-busy', 'dragging', 'hidden', 'resize', 'pause', 'binding-change']) test(`pending playback frame is discarded after ${interruption}`, async () => {
  const h = fixture(); await startPlayback(h);
  const next = h.element('investigationNext').click(); await flush(); const pending = h.calls.length - 1;
  assert.equal(h.calls[pending].body.until, time2);
  if (interruption === 'pointer') await h.element('graphContainer').dispatch('pointerdown');
  else if (interruption === 'stop') await h.element('investigationStop').click();
  else if (interruption === 'history-busy') h.setBusy(true);
  else if (interruption === 'layout-busy') h.env.layoutJob = {};
  else if (interruption === 'dragging') h.setDragging(true);
  else if (interruption === 'hidden') { h.env.document.hidden = true; await h.emit('visibilitychange'); }
  else if (interruption === 'resize') await h.emitWindow('fundstrace:workspace-resize');
  else if (interruption === 'pause') {
    assert.equal(h.element('investigationPlay').disabled,false,'Pause stays reachable while a frame is loading');
    await h.element('investigationPlay').click();
  }
  else h.rebind(2);
  h.respond(pending, projection('0.02')); await next; await flush();
  if (interruption === 'stop' || interruption === 'binding-change') assert.equal(h.api.exportWindow(), null);
  else assert.equal(h.api.exportWindow().until, time1);
  assert.equal(h.commands.length, 0); assert.equal(h.timers.size, 0);
});

test('a cancelled frame continuation cannot cancel a newer explicit request for the same pending timestamp', async () => {
  const h = fixture(); await startPlayback(h);
  await h.element('investigationNext').click(); await flush(); const pending = h.calls.length - 1;
  await h.element('investigationPlay').click();
  await h.element('investigationNext').click(); await flush();
  assert.equal(h.calls.length, pending + 1, 'the newer frame may reuse the existing read for this exact timestamp');
  h.respond(pending, projection('0.02')); await flush();
  assert.equal(h.api.exportWindow().until, time2, 'only the latest explicit frame intent owns publication');
  assert.equal(h.element('investigationNext').disabled, true, 'the final frame was reached');
});

for (const mode of ['refused', 'layout', 'history', 'export', 'drag']) test(`applying a frame while ${mode} preserves the paused preview and its scope`, async () => {
  const h = fixture(); await startPlayback(h);
  const saved = clone(h.state.presentation.timeWindow), before = h.renders();
  if (mode === 'refused') h.setAccepted(false);
  if (mode === 'layout') h.env.layoutJob = {};
  if (mode === 'history') h.setBusy(true);
  if (mode === 'export') h.state.graphView.exportDepth = 1;
  if (mode === 'drag') h.setDragging(true);
  await h.element('investigationKeep').click();
  assert.equal(h.renders(), before); assert.equal(h.api.exportWindow()?.preview, true);
  assert.equal(h.api.exportWindow()?.until, time1); assert.equal(h.element('investigationTransport').hidden, false);
  assert.deepEqual(h.state.presentation.timeWindow, saved); assert.equal(h.commands.length, 0);
  assert.equal(h.currentVisible().edges[0].amount_totals[0].amount, '0.01');
  h.setAccepted(true); h.env.layoutJob = null; h.setBusy(false); h.setDragging(false); h.state.graphView.exportDepth = 0;
  await h.element('investigationKeep').click();
  assert.equal(h.api.exportWindow()?.preview, false); assert.equal(h.state.presentation.timeWindow.end, time1);
  assert.equal(h.element('investigationTransport').hidden, true); assert.equal(h.commands.length, 1);
});

async function playZoned(h, start, end, point) {
  const zoned = projection(); zoned.timeline = [{ time: point }];
  const opening = h.api.execute('timePlayback'); h.respond(0); await opening;
  h.element('investigationStart').value = start; h.element('investigationEnd').value = end;
  const playing = h.element('investigationStartPlayback').click(); await flush();
  h.respond(1, zoned); await flush();
  const frame = h.calls[2].body; h.respond(2, zoned); await playing; await flush();
  return frame;
}

test('a frame keeps source wall-clock bounds beside its instant point and is not saved as one window', async () => {
  const h = fixture(), point = '2026-03-04 09:00:00+00:00';
  const frame = await playZoned(h, '2026-03-04 08:00:00', '2026-03-04 10:00:00', point);
  assert.deepEqual([frame.start, frame.end, frame.until], ['2026-03-04 08:00:00', '2026-03-04 10:00:00', point]);
  assert.match(h.api.description(), /2026-03-04 08:00:00 — 2026-03-04 10:00:00（含边界） · 窗口内累计至 2026-03-04 09:00:00\+00:00/);
  assert.equal(h.element('investigationKeep').disabled, true);
  // The reason is visible in the frame status, which the button names as its description.
  assert.match(h.element('investigationFrame').textContent, /本次播放的帧不能存为时间窗口：边界未带时区偏移，记录带时区/);
  assert.match(readFileSync(new URL('../static/index.html', import.meta.url), 'utf8'),
    /<button[^>]*id="investigationKeep"[^>]*aria-describedby="investigationFrame"/);
  const saved = clone(h.state.presentation.timeWindow);
  await h.element('investigationKeep').click();
  assert.deepEqual(clone(h.state.presentation.timeWindow), saved); assert.equal(h.commands.length, 0);
  assert.equal(h.api.exportWindow().preview, true);
});

test('a frame whose point shares the offset bounds\' basis is saved with the point as its end', async () => {
  const h = fixture(), point = '2026-03-04 09:00:00+00:00';
  await playZoned(h, '2026-03-04 08:00:00+08:00', '2026-03-04 18:00:00+08:00', point);
  assert.equal(h.element('investigationKeep').disabled, false);
  assert.doesNotMatch(h.element('investigationFrame').textContent, /不能存为时间窗口/);
  await h.element('investigationKeep').click();
  assert.deepEqual(clone(h.state.presentation.timeWindow), { start: '2026-03-04 08:00:00+08:00', end: point, includeUndated: false });
  assert.equal(h.commands.length, 1);
});

for (const mode of ['layout', 'history', 'export', 'drag']) test(`ending playback during ${mode} cannot redraw or cancel the active operation`, async () => {
  const h = fixture(); await startPlayback(h); const before = h.renders();
  if (mode === 'layout') h.env.layoutJob = {};
  if (mode === 'history') h.setBusy(true);
  if (mode === 'export') h.state.graphView.exportDepth = 1;
  if (mode === 'drag') h.setDragging(true);
  await h.element('investigationStop').click();
  assert.equal(h.renders(), before); assert.equal(h.api.exportWindow()?.preview, true);
  h.env.layoutJob = null; h.setBusy(false); h.setDragging(false); h.state.graphView.exportDepth = 0;
  await h.element('investigationStop').click();
  assert.equal(h.renders(), before + 1); assert.equal(h.api.exportWindow(), null);
  assert.equal(h.currentVisible(), h.state.lastGraph);
});

test('path step displays one amount as currently decided and names open same-payment groups', async () => {
  const h = fixture(); await h.api.execute('findGraphPaths');
  h.element('pathSource').value = 'A'; h.element('pathTarget').value = 'B';
  const search = h.element('pathSearch').click(); await flush();
  h.respond(0, {complete:true, paths:[{accounts:['A','B'],currency:'CNY',steps:[{
    source:'A',target:'B',amount:'200.00',count:2,undecided_groups:1,flow_ids:[],funds:{status:'bounded',count:{lower:0,upper:2},
      totals:[{currency:'CNY',amount:null,lower:'0.00',upper:'200.00'}]}}]}],flows:[]});
  await search;
  assert.match(h.element('pathResults').innerHTML, /200\.00<br><small class="muted">待认定 1 组</);
  assert.doesNotMatch(h.element('pathResults').innerHTML, /–200\.00|（待核）/);
  assert.match(h.element('pathResults').innerHTML, /investigation-chain">Synthetic A A → Synthetic B B</);
});

test('strict paths print each compared credit and debit time and count the steps left open or found debit first', async () => {
  const h = fixture(); await h.api.execute('findGraphPaths');
  h.element('pathSource').value = 'A'; h.element('pathTarget').value = 'C'; h.element('pathMode').value = 'chronological';
  const search = h.element('pathSearch').click(); await flush();
  assert.equal(h.calls[0].body.mode, 'chronological');
  const check = { account: 'B', display_account: 'SYN-B<卡>', credit_time: '2026-01-02', credit_time_precision: 'date',
    credit_time_source: 'counterparty_ledger', debit_time: '2026-01-02 00:05:00', debit_time_precision: 'time',
    debit_time_source: 'unattributed', order: 'credit_first', credit_entry_id: '6', credit_entry_in_scope: true,
    debit_entry_id: '31', debit_entry_in_scope: false,
    debit_entry_provenance: { flow_id: '31', trade_time: '2026-01-02 00:05:00', sources: [{ filename: 'synthetic.zip', member_path: 'b<1>.csv', member_row: '3', source_row: '2' }] } };
  const steps = [{ source: 'A', target: 'B', amount: '0.01', flow_ids: ['7'], first_time: '2026-01-02', first_time_precision: 'date',
    last_time: '2026-01-02', last_time_precision: 'date' },
  { source: 'B', target: 'C', amount: '0.01', flow_ids: ['8'], first_time: '2026-01-02 00:05:00', first_time_precision: 'time',
    last_time: '2026-01-02 00:05:00', last_time_precision: 'time' }];
  const flows = [{ id: '7', amount: '0.01', currency: 'CNY', trade_time: '2026-01-02 00:00:00', trade_time_precision: 'date',
    trade_time_entry_id: '6', original_ids: ['7', '6'], provenance: [] },
  { id: '8', amount: '0.01', currency: 'CNY', trade_time: '2026-01-02 00:05:00', trade_time_precision: 'time',
    trade_time_entry_id: '8', original_ids: ['8'], provenance: [] }];
  h.respond(0, { complete: false, truncation_reason: 'result_limit', flows,
    summary: { excluded_unproved_order_step_count: 2, excluded_reversed_order_step_count: 3, excluded_order_counts_complete: false },
    paths: [{ accounts: ['A', 'B', 'C'], currency: 'CNY', hop_checks: [check], steps }] });
  await search;
  const html = h.element('pathResults').innerHTML;
  assert.match(html, /每一跳按中转账户自身账簿的入账、出账时刻比较/);
  assert.match(html, /SYN-B&lt;卡&gt;：入账 2026-01-02（仅日期）（时间取自对方账簿） → 出账 2026-01-02 00:05:00（时间所属账簿未标明）（原记录 31 不在当前画布或时间窗内 · b&lt;1&gt;\.csv 行 3）（先入后出）/);
  assert.doesNotMatch(html, /<卡>/, 'account labels are escaped');
  // The step table names its time basis, and a date-only record never shows a stored midnight.
  assert.match(html, /<th>交易时间<br><small class="muted">同一笔优先取本次范围内的付款方原行<\/small><\/th>/);
  assert.match(html, /<td>2026-01-02（仅日期） — 2026-01-02（仅日期）<\/td>/);
  assert.match(html, /<td>2026-01-02 00:05:00 — 2026-01-02 00:05:00<\/td>/);
  assert.match(html, /<b>流水 7<\/b> · 0\.01 CNY · 2026-01-02（仅日期）（时间取自原记录 6）<br>/);
  assert.match(html, /<b>流水 8<\/b> · 0\.01 CNY · 2026-01-02 00:05:00<br>/);
  assert.doesNotMatch(html, /2026-01-02 00:00:00/);
  const status = h.element('investigationStatus').textContent;
  assert.match(status, /搜索或展示已达上限/);
  assert.match(status, /按有向关系可在剩余跳数内通向终点的相邻交易中（不考虑时序和已经过的账户，计数为上界），另有 2 处先后未能确定（只有日期、同一时刻没有记账顺序或时间依据不同），3 处按中转账户的入账、出账时刻比对为出账在前，未列入严格时间路径，可改用“有向关系可达”查看；搜索未完成，以上计数只含已检查部分。/);
  h.element('pathMode').value = 'topological';
  const relation = h.element('pathSearch').click(); await flush();
  assert.equal(h.calls[1].body.mode, 'topological');
  h.respond(1, { complete: true, summary: {}, flows: [], paths: [{ accounts: ['A', 'B', 'C'], currency: 'CNY',
    steps: [{ source: 'A', target: 'B', amount: '0.01', flow_ids: [] }, { source: 'B', target: 'C', amount: '0.01', flow_ids: [] }] }] });
  await relation;
  assert.doesNotMatch(h.element('pathResults').innerHTML, /入账 /, 'a relation path states no compared times');
  assert.match(h.element('pathResults').innerHTML, /<td>— — —<\/td>/, 'a step without times shows no date note');
  assert.doesNotMatch(h.element('investigationStatus').textContent, /先后未能确定|出账在前|计数/);
  // Where the original writes that midnight out, the check, the step and the payment state it.
  h.element('pathMode').value = 'chronological';
  const again = h.element('pathSearch').click(); await flush();
  const midnight = { written_midnights: ['2026-01-02'] };
  h.respond(2, { complete: true, summary: {}, flows: [{ ...flows[0], ...midnight }, flows[1]],
    paths: [{ accounts: ['A', 'B', 'C'], currency: 'CNY', hop_checks: [{ ...check, credit_written_midnight: true }], steps: [{ ...steps[0], ...midnight }, steps[1]] }] });
  await again;
  const stated = h.element('pathResults').innerHTML;
  assert.match(stated, /：入账 2026-01-02 00:00:00（时间取自对方账簿） → 出账 2026-01-02 00:05:00/);
  assert.match(stated, /<td>2026-01-02 00:00:00 — 2026-01-02 00:00:00<\/td>/);
  assert.match(stated, /<b>流水 7<\/b> · 0\.01 CNY · 2026-01-02 00:00:00（时间取自原记录 6）<br>/);
  assert.doesNotMatch(stated, /仅日期/);
});

test('ZIP path evidence distinguishes member line from archive record number', async () => {
  const h = fixture(); await h.api.execute('findGraphPaths');
  h.element('pathSource').value = 'A'; h.element('pathTarget').value = 'B';
  const search = h.element('pathSearch').click(); await flush();
  h.respond(0, {complete:true, paths:[{accounts:['A','B'],currency:'CNY',steps:[{
    source:'A',target:'B',amount:'0.01',flow_ids:['7']}]}], flows:[{id:'7',amount:'0.01',currency:'CNY',
    provenance:[{flow_id:'7',sources:[{filename:'synthetic.zip',member_path:'member.csv',source_row:'1',member_row:'2'},
      {filename:'synthetic.csv',sheet:'Sheet 1',source_row:'8'}]}]}]});
  await search;
  const html = h.element('pathResults').innerHTML;
  assert.match(html, /member\.csv · 行 2 · 包内记录 1/);
  assert.match(html, /Sheet 1 · 行 8 · 原记录 7/);
  assert.doesNotMatch(html, /member\.csv · 行 1/);
});

test('path controls display card aliases and preserve selected internal keys for actions', async () => {
  const h = fixture();
  for (const node of h.state.lastGraph.nodes) node.display_account = `SYN-CARD-${node.account}`;
  h.state.graphSelection.ids = new Set(['A', 'B']);
  await h.api.execute('findGraphPaths');
  assert.equal(h.element('pathSource').value, 'SYN-CARD-A');
  assert.equal(h.element('pathTarget').value, 'SYN-CARD-B');
  const search = h.element('pathSearch').click(); await flush();
  assert.equal(h.calls[0].body.start_account, 'A'); assert.equal(h.calls[0].body.end_account, 'B');
  h.respond(0, { complete: true, paths: [{ accounts: ['A', 'B'], currency: 'CNY', steps: [{ source: 'A', target: 'B', amount: '0.01', flow_ids: [] }] }] });
  await search;
  assert.match(h.element('pathResults').innerHTML, /SYN-CARD-A → SYN-CARD-B/);
  assert.doesNotMatch(h.element('pathResults').innerHTML, />A → B</);
});

test('the downloaded path file states an unknown time of day by its day alone', async () => {
  const h = fixture(), files = [];
  Object.assign(h.env, { Blob: class { constructor(parts) { files.push(parts.join('')); } },
    URL: { createObjectURL: () => 'blob:synthetic', revokeObjectURL() {} } });
  h.env.document.body = { appendChild() {} };
  const create = h.env.document.createElement;
  h.env.document.createElement = tag => Object.assign(create(tag), { remove() {} });
  await h.api.execute('findGraphPaths');
  h.element('pathSource').value = 'A'; h.element('pathTarget').value = 'B';
  const pending = h.element('pathSearch').click();
  await flush();
  const day = '2026-03-05 00:00:00', proved = { trade_time: '2026-03-05T00:00:00+08:00', trade_time_wall: day, trade_time_utc: '2026-03-04T16:00:00Z' };
  h.respond(0, { complete: true, window: { start: day, end: null }, summary: { time_min: day, time_max: '2026-03-06 00:00:00Z' }, flows: [
    { id: '1', trade_time: day, trade_time_wall: day, trade_time_utc: null, trade_time_precision: 'date', provenance: [{ flow_id: '1', trade_time: day }] },
    { id: '2', ...proved }],
  paths: [{ accounts: ['A', 'B'], currency: 'CNY', steps: [{ source: 'A', target: 'B', amount: '1.00', first_time: day, last_time: '2026-03-06 09:00:00', flow_ids: ['1', '2'] }] }] });
  await pending; await flush();
  await h.element('pathDownload').click();
  assert.doesNotMatch(h.element('investigationStatus').textContent, /待更新/); assert.equal('trace_status' in JSON.parse(files[0]).result, false);
  const { result } = JSON.parse(files[0]);
  assert.deepEqual(result.flows[0], { id: '1', trade_time: '2026-03-05', trade_time_wall: '2026-03-05', trade_time_utc: null,
    trade_time_precision: 'date', provenance: [{ flow_id: '1', trade_time: '2026-03-05' }] });
  assert.deepEqual(result.flows[1], { id: '2', ...proved });
  assert.equal(result.paths[0].steps[0].first_time, '2026-03-05'); assert.equal(result.paths[0].steps[0].last_time, '2026-03-06 09:00:00');
  assert.deepEqual(result.summary, { time_min: '2026-03-05', time_max: '2026-03-06 00:00:00Z' });
  assert.equal(result.window.start, day, 'a bound the user chose is no payment time');
});


test('UTC preview displays selected transaction facts and replaces the initial mixed-domain explanation', async () => {
  const h = fixture(), opening = h.api.execute('timeWindow');
  const mixed = projection(); mixed.timeline = []; mixed.summary.time_basis = 'mixed';
  h.respond(0, mixed); await opening;
  assert.match(h.element('investigationTimeRange').textContent, /不能共同播放/);
  h.element('investigationStart').value = '2026-04-05T00:00:00Z';
  h.element('investigationEnd').value = '2026-04-05T23:59:59.999999Z';
  const checking = h.element('investigationTimePreview').click(); await flush();
  const selected = projection('9.06'); selected.timeline = [{time:'2026-04-05 16:02:03.456789+00:00'}];
  selected.summary = {time_basis:'utc',time_incomparable_count:1,other_clock_count:2,transactions:{cnt:3,total:'9.06',amount_totals:[{currency:'CNY',amount:'9.06'}]}};
  h.respond(1, selected); await checking;
  assert.match(h.element('investigationStatus').textContent, /3 笔.*CNY 9.06/);
  assert.match(h.element('investigationStatus').textContent, /1 条未标时区记录未参与UTC比较/);
  assert.match(h.element('investigationStatus').textContent, /2 笔时间依据不同，未参与播放/);
  assert.doesNotMatch(h.element('investigationTimeRange').textContent, /不能共同播放/);
  assert.match(h.element('investigationTimeRange').textContent, /16:02:03.456789\+00:00/);
});

// A frame of the date-only rule: its point lies inside 2026-03-04, which some records give no time of.
const openFrame = (unknown = {}) => ({ ...projection('20.00'), summary: { amount_totals: [{ currency: 'CNY', amount: '20.00' }],
  transactions: { cnt: 1, amount_totals: [{ currency: 'CNY', amount: '20.00' }] },
  time_of_day_unknown: { date: '2026-03-04', dates: ['2026-03-04'], cnt: 1, amount_totals: [{ currency: 'CNY', amount: '10.00' }],
    ids: ['9007199254740994'], possible_same_count: 0, source_ledger_count: 0, ...unknown } } });
async function playAt(h, point, frame = projection()) {
  const timeline = projection(); timeline.timeline = [{ time: point }];
  const opening = h.api.execute('timePlayback'); h.respond(h.calls.length - 1, timeline); await opening;
  const playing = h.element('investigationStartPlayback').click(); await flush();
  h.respond(h.calls.length - 1, timeline); await flush();
  assert.equal(h.calls.at(-1).body.until, point); h.respond(h.calls.length - 1, frame); await playing; await flush();
}

test('a frame names the records its point reaches without proving, and cannot become a window', async () => {
  const h = fixture();
  await playAt(h, '2026-03-04 06:00:00', openFrame({ possible_same_count: 1, source_ledger_count: 2 }));
  const sentence = '确定 1 笔 · CNY 20.00；另有时刻未知 1 笔 · CNY 10.00（2026-03-04），未计入，其中 1 条可能与已计入记录为同一笔（待认定）';
  // The whole-canvas frame draws no source postings at any point, so it does not name them.
  assert.ok(h.element('investigationFrame').textContent.includes(sentence + ' · 临时预览'), h.element('investigationFrame').textContent);
  assert.ok(h.api.description().includes('窗口内累计至 2026-03-04 06:00:00：' + sentence + ' · '));
  assert.equal(h.api.exportWindow().time_of_day_unknown.source_ledger_count, 2);
  assert.equal(h.element('investigationKeep').disabled, true);
  assert.match(h.element('investigationFrame').textContent, /时刻未知的记录存为时间窗口会按日期计入或排除，不能应用此帧/);
  assert.deepEqual(h.api.exportWindow().time_of_day_unknown.dates, ['2026-03-04']);
  // A narrower view draws source postings (/api/graph/view) and names those the point leaves out.
  h.api.scopeGraph({ nodes: [{ account: 'A' }], edges: [] }, h.currentVisible());
  h.respond(h.calls.length - 1, { nodes: [{ account: 'A' }], edges: [] }); await flush(); h.api.sync();
  assert.ok(h.element('investigationFrame').textContent.includes(
    '全画布本帧：' + sentence + '；另有时刻未知的来源记账 2 条，未计入（可能大于当前可见子图）'), h.element('investigationFrame').textContent);
  assert.equal(h.api.exportWindow().narrower_view, true);
  // A source posting alone keeps the whole-canvas frame plain but still from becoming a window.
  const g = fixture();
  await playAt(g, '2026-03-04 06:00:00', openFrame({ cnt: 0, amount_totals: [], ids: [], source_ledger_count: 1 }));
  assert.ok(g.element('investigationFrame').textContent.includes('1/1 · 1 笔 · CNY 20.00 · 临时预览'), g.element('investigationFrame').textContent);
  assert.equal(g.api.exportWindow().time_of_day_unknown, undefined);
  assert.equal(g.element('investigationKeep').disabled, true);
});

test('a window starting or ending inside a day says its records of unknown time stay apart, also at a day end', async () => {
  const h = fixture(), opening = h.api.execute('timeWindow'); h.respond(0); await opening;
  // The range line names a bare start after its day's midnight and a bare end before its day's last instant.
  const tail = ' 在当日内部：该日时刻未知的记录可能在窗口内外，各帧都单独列出、不计入。';
  for (const [start, end, named] of [['2026-03-04 06:00:00', '', '起点 2026-03-04 06:00:00'], ['2026-03-04 00:00:00', '', ''],
    ['2026-03-04 06:00:00+08:00', '', ''], ['', '2026-03-04 06:00:00', '终点 2026-03-04 06:00:00'],
    ['', '2026-03-04 23:59:59.999999', ''], ['2026-03-04 06:00:00', '2026-03-05 12:00:00', '起点 2026-03-04 06:00:00、终点 2026-03-05 12:00:00']]) {
    h.element('investigationStart').value = start; h.element('investigationEnd').value = end;
    const checking = h.element('investigationTimePreview').click(); await flush();
    const result = projection(); result.window = { start: start || null, end: end || null, include_undated: true, until: null };
    h.respond(h.calls.length - 1, result); await checking;
    const text = h.element('investigationTimeRange').textContent;
    assert.equal(text.includes(tail), !!named, `${start} — ${end}`);
    if (named) assert.ok(text.endsWith(named + tail), text);
  }
  // A day-end frame names no day of its own; it lists the start day's record under that day, and still cannot become a window.
  const g = fixture();
  await playAt(g, '2026-03-05 23:59:59.999999', openFrame({ date: null }));
  assert.ok(g.element('investigationFrame').textContent.includes(
    '累计至 2026-03-05 当日结束 · 1/1 · 确定 1 笔 · CNY 20.00；另有时刻未知 1 笔 · CNY 10.00（2026-03-04），未计入 · 临时预览'), g.element('investigationFrame').textContent);
  assert.equal(g.api.exportWindow().time_of_day_unknown.date, null);
  assert.equal(g.element('investigationKeep').disabled, true);
});

test('a saved window names how its bounds inside a day select that day\'s records of unknown time', async () => {
  for (const [start, end, expected] of [
    ['2026-03-04 06:00:00', '2026-03-04 12:00:00', ' · 起点在当日内部：该日只写日期或零点的记录按日期计在起点之前，不选入 · 终点在当日内部：该日只写日期或零点的记录按日期选入'],
    ['2026-03-04 00:00:00', '2026-03-04 23:59:59.999999', ''],
    ['2026-03-04 06:00:00+08:00', '', '']]) {
    const h = fixture();
    h.state.presentation.timeWindow = { start, end, includeUndated: true };
    const text = h.api.description();
    assert.ok(text.includes(`（含边界）${expected} · 含无时间记录`), text);
  }
});

test('a frame whose reading has left the cache cannot be applied until it is read again', async () => {
  const h = fixture();
  await playAt(h, '2026-03-04 06:00:00', projection());
  assert.equal(h.element('investigationKeep').disabled, false);
  // Twelve narrower views of the paused frame push its reading out of the bounded cache.
  for (let i = 0; i < 12; i++) {
    h.api.scopeGraph({ nodes: [{ account: `X${i}` }], edges: [] }, h.currentVisible());
    h.respond(h.calls.length - 1, { nodes: [], edges: [] }); await flush();
  }
  assert.equal(h.calls.at(-1).body.until, '2026-03-04 06:00:00', 'the frame is read again');
  assert.equal(h.element('investigationKeep').disabled, true);
  await h.element('investigationKeep').click(); assert.equal(h.commands.length, 0);
  h.respond(h.calls.length - 1, projection()); await flush(); h.api.sync();
  assert.equal(h.element('investigationKeep').disabled, false);
});

test('a path searched in a frame names its point and the records it leaves unknown', async () => {
  for (const [point, label, unknown, text] of [
    ['2026-03-04 23:59:59.999999', '2026-03-04 当日结束', null, null],
    ['2026-03-04 06:00:00', '2026-03-04 06:00:00', { cnt: 1, amount_totals: [{ currency: 'CNY', amount: '10.00' }], dates: ['2026-03-04'] },
      '另有时刻未知 1 笔 · CNY 10.00（2026-03-04），未计入，不作为路径中的一跳']]) {
    const h = fixture(); await playAt(h, point, projection());
    await h.api.execute('findGraphPaths');
    h.element('pathSource').value = 'A'; h.element('pathTarget').value = 'B';
    const search = h.element('pathSearch').click(); await flush();
    assert.equal(h.calls.at(-1).body.until, point);
    h.respond(h.calls.length - 1, { complete: true, paths: [], flows: [], summary: unknown ? { time_of_day_unknown: unknown } : {} });
    await search;
    const header = h.element('pathResults').innerHTML;
    assert.ok(header.includes(`窗口内累计至 ${label}`), header);
    if (text) assert.ok(header.includes(text), header); else assert.doesNotMatch(header, /23:59:59\.999999|时刻未知/);
  }
});

test('paths searched while the tracing is unfinished say so, on the page and in the saved file', async () => {
  const h = fixture(), files = [];
  Object.assign(h.env, { Blob: class { constructor(parts) { files.push(parts.join('')); } },
    URL: { createObjectURL: () => 'blob:synthetic', revokeObjectURL() {} } });
  h.env.document.body = { appendChild() {} };
  const create = h.env.document.createElement;
  h.env.document.createElement = tag => Object.assign(create(tag), { remove() {} });
  await h.api.execute('findGraphPaths');
  h.element('pathSource').value = 'A'; h.element('pathTarget').value = 'B';
  const pending = h.element('pathSearch').click(); await flush();
  h.respond(0, { complete: true, trace_status: '追踪结果待更新', paths: [] });
  await pending; await flush();
  assert.match(h.element('investigationStatus').textContent, /^追踪结果待更新 · 找到 0 条候选路径/);
  await h.element('pathDownload').click();
  assert.equal(JSON.parse(files[0]).result.trace_status, '追踪结果待更新');
});

test('the line of a time window stands in the status stack, where it cannot cover that the tracing is unfinished', () => {
  const h = fixture();
  assert.equal(h.element('investigationScope').parentElement, h.element('graphLedgerSummary').parentElement);
  const css = readFileSync(new URL('../static/style.css', import.meta.url), 'utf8');
  for (const [, rule] of css.matchAll(/\.investigation-scope \{([^}]*)\}/g)) assert.doesNotMatch(rule, /position:/);
});
