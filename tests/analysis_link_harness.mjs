import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';
import { webcrypto } from 'node:crypto';

const source = readFileSync(new URL('../static/analysis.js', import.meta.url), 'utf8');
const page = readFileSync(new URL('../static/analysis.html', import.meta.url), 'utf8');
const money = readFileSync(new URL('../static/money.js', import.meta.url), 'utf8');
const tableScroll = readFileSync(new URL('../static/table-scroll.js', import.meta.url), 'utf8');
const cases = [{ id: 1, name: '合成甲案' }, { id: 2, name: '合成乙案' }];
const flush = async () => { for (let i = 0; i < 20; i += 1) await Promise.resolve(); };
function deferred() { let resolve, reject; const promise = new Promise((yes, no) => { resolve = yes; reject = no; }); return { promise, resolve, reject }; }
const response = (value, status = 200) => ({ ok: status >= 200 && status < 300, status,
  json: async () => value, text: async () => JSON.stringify(value), blob: async () => ({ name: 'synthetic-existing.png' }) });
const decode = value => value.replace(/&(amp|lt|gt|quot|#39);/g, (_match, key) => ({ amp: '&', lt: '<', gt: '>', quot: '"', '#39': "'" }[key]));

// The DOM preserves real ancestry, detached-control identity and event order.
// Analysis rendering, input events, dialog callbacks and shared scrolling run unchanged.
function harness({ url = 'http://synthetic.invalid/analysis?case_id=1', initialCases = cases, initialNetwork } = {}) {
  let document;
  const matches = (node, selector) => {
    if (!node || node.tagName === '#TEXT') return false;
    if (selector === ':focus') return document.activeElement === node;
    if (selector === '[open]') return node.open;
    if (selector === '[inert]') return node.inert;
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
      this.files = []; this.open = false; this.returnValue = ''; this.inert = false;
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
    get href() { return this.attributes.get('href') || ''; }
    set href(value) { this.attributes.set('href', String(value)); }
    get nextElementSibling() { const siblings = (this.parentElement?.children || []).filter(node => node.tagName !== '#TEXT'); return siblings[siblings.indexOf(this) + 1] || null; }
    get disabled() { return this._disabled || false; }
    set disabled(value) { this._disabled = Boolean(value); if (value && document?.activeElement === this) document.activeElement = document.body; }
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
        const parent = stack.at(-1); parent.appendChild(child);
        if (child.tagName === 'OPTION' && (child.getAttribute('selected') !== null || !parent.value)) parent.value = child.value;
        if (!voids.has(child.tagName) && !token[0].endsWith('/>')) stack.push(child);
      }
    }
    setAttribute(name, value) {
      value = String(value);
      if (name === 'class') { this.className = value; return; }
      this.attributes.set(name, value);
      if (name.startsWith('data-')) this.dataset[name.slice(5).replace(/-([a-z])/g, (_match, letter) => letter.toUpperCase())] = value;
      else if (['hidden', 'disabled', 'checked', 'open', 'inert'].includes(name)) this[name] = true;
      else if (name === 'tabindex') this.tabIndex = Number(value);
      else if (name === 'value') this.value = value;
      else if (name === 'style') for (const declaration of value.split(';')) { const [key, val] = declaration.split(':'); if (val) this.style[key.trim()] = val.trim(); }
    }
    getAttribute(name) { return this.attributes.get(name) ?? null; }
    removeAttribute(name) { this.attributes.delete(name); if (['hidden', 'disabled', 'open', 'inert'].includes(name)) this[name] = false; }
    appendChild(child) { child.remove(); child.parentElement = this; this.children.push(child); return child; }
    append(...children) { children.forEach(child => this.appendChild(child)); }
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
      const event = { type, target: this, key: '', relatedTarget: null, bubbles: !['scroll', 'resize', 'close', 'cancel'].includes(type), defaultPrevented: false, stopped: false, immediate: false,
        preventDefault() { this.defaultPrevented = true; }, stopPropagation() { this.stopped = true; },
        stopImmediatePropagation() { this.immediate = this.stopped = true; }, ...options };
      const path = []; for (let node = this; node; node = node.parentElement) path.push(node);
      const results = [], invoke = (node, capture) => {
        event.currentTarget = node;
        for (const item of node.listeners.get(type) || []) {
          if (item.capture === capture) results.push(item.handler.call(node, event));
          if (event.immediate) return;
        }
        if (!capture) results.push(node['on' + type]?.(event));
      };
      for (const node of [...path].reverse()) { invoke(node, true); if (event.stopped) break; }
      if (!event.stopped) for (const node of event.bubbles ? path : [this]) { invoke(node, false); if (event.stopped) break; }
      event.completion = Promise.all(results); return event;
    }
    click() { if (this.disabled) return Promise.resolve(); if (this.tagName === 'A' && this.download) downloads.push({ href: this.href, filename: this.download }); return this.fire('click').completion; }
    dispatchEvent(event) { return !this.fire(event.type, event).defaultPrevented; }
    focus() {
      if (!this.isConnected || this.disabled || this.closest('[inert]')) return;
      const previous = document.activeElement; document.activeElement = this;
      if (previous !== this) previous?.fire('focusout', { relatedTarget: this });
      this.fire('focusin', { relatedTarget: previous });
    }
    showModal() { this.open = true; this.setAttribute('open', ''); }
    close(value = '') { this.returnValue = value; this.open = false; this.removeAttribute('open'); return this.fire('close', { bubbles: false }).completion; }
    hasAttribute(name) { return this.attributes.has(name); }
    toggleAttribute(name, force) { const on = force ?? !this.hasAttribute(name); if (on) this.setAttribute(name, ''); else this.removeAttribute(name); return on; }
    select() {}
    getContext() { return { translate() {}, rotate() {}, fillText() {}, measureText: text => ({ width: String(text).length * 6 }) }; }
    toDataURL() { return 'data:image/png;base64,c3ludGhldGlj'; }
    setPointerCapture() {}
    getBoundingClientRect() { return { left: 20, right: 180, top: 20, bottom: 60, width: 160, height: 40 }; }
    getClientRects() {
      for (let node = this; node; node = node.parentElement) if (node.hidden || node.style.display === 'none') return [];
      return this.isConnected ? [this.getBoundingClientRect()] : [];
    }
  }
  document = { root: new Element('#document'), body: new Element('body'), documentElement: new Element('html'), activeElement: null,
    createElement: tag => new Element(tag), getElementById: id => document.root.querySelector('#' + id),
    querySelector: selector => document.root.querySelector(selector), querySelectorAll: selector => document.root.querySelectorAll(selector),
    addEventListener: (...args) => document.root.addEventListener(...args), removeEventListener: (...args) => document.root.removeEventListener(...args) };
  document.root.appendChild(document.body); document.activeElement = document.body;
  const add = (parent, id, tag = 'div') => { const node = new Element(tag); node.id = id; parent.appendChild(node); return node; };
  document.body.innerHTML = /<body\b[^>]*>([\s\S]*)<\/body>/i.exec(page)[1];
  const requests = [], downloads = [], objectUrls = [], revokedUrls = [], alerts = [], timers = [];
  const storage = new Map([['fund_case', '1']]);
  let network = initialNetwork || (async path => path === '/api/cases' ? initialCases : path.startsWith('/api/stats?') ? { flows: 8, accounts: 4 } : { rows: [], total: 0 });
  class SyntheticURL extends URL {
    static createObjectURL(blob) { const url = `blob:analysis-${objectUrls.length + 1}`; objectUrls.push({ url, blob }); return url; }
    static revokeObjectURL(url) { revokedUrls.push(url); }
  }
  const window = new Element('#window'); window.appendChild(document.root);
  const localFeedback = [];
  window.FundsFeedback = { bind() {}, task: event => localFeedback.push(event), notify: event => localFeedback.push(event) };
  window.crypto = webcrypto;
  const modalObservers = [];
  window.MutationObserver = class {
    constructor(callback) { this.callback = callback; modalObservers.push(this); }
    observe(target, options) { this.target = target; this.options = options; this.active = true; }
    disconnect() { this.active = false; }
  };
  const location = new URL(url);
  window.location = { get href() { return location.href; }, set href(value) { location.href = new URL(value, location).href; },
    get search() { return location.search; }, get origin() { return location.origin; }, get pathname() { return location.pathname; } };
  window.history = { replaceState(_state, _title, value) { window.location.href = new URL(value, window.location.href).href; } };
  const context = vm.createContext({ window, document, URL: SyntheticURL, URLSearchParams, Blob,
    fetch: async (path, options) => { requests.push({ path, options }); const value = await network(path, options); return value && typeof value.ok === 'boolean' ? value : response(value); },
    localStorage: { getItem: key => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, String(value)) },
    alert: message => alerts.push(String(message)),
    setTimeout: (callback, delay = 0) => { timers.push({ callback, delay }); return timers.length; }, clearTimeout() {},
    requestAnimationFrame: callback => { callback(); return 0; }, cancelAnimationFrame() {},
  });
  vm.runInContext(money, context, { filename: 'money.js' });
  vm.runInContext(tableScroll, context, { filename: 'table-scroll.js' });
  vm.runInContext(source, context, { filename: 'analysis.js' });
  const element = id => document.getElementById(id);
  return { document, window, requests, downloads, objectUrls, revokedUrls, alerts, timers, storage, element, localFeedback, modalObservers,
    modalMutation() { for (const observer of modalObservers) if (observer.active) observer.callback([{ type: 'attributes', attributeName: 'open' }]); },
    ready: flush, network(handler) { network = handler; }, run(code) { return vm.runInContext(code, context); },
    async algorithms(names) { for (const node of document.querySelectorAll('.alg')) { node.checked = names.includes(node.value); await node.fire('change').completion; } },
    edit(id, value) { const input = element(id); assert.ok(input, `missing input #${id}`); input.value = value; return input.fire('input').completion; },
    async select(id) { element('caseSel').value = String(id); await element('caseSel').fire('change').completion; await flush(); },
    async accept() { const dialog = element('analysisConfirm'); assert.equal(dialog?.open, true); await element('confirmAccept').click(); await flush(); },
    async cancel() { const dialog = element('analysisConfirm'); assert.equal(dialog?.open, true); await element('confirmCancel').click(); await flush(); },
  };
}

const result = (marker = '合成环路') => ({ case_id: 1, algorithms: ['cycles'], subjects: [], source_snapshot: { flows: 3, accounts: 2 },
  cycles: { count: 1, window_days: 7, cycles: [{ accounts_names: [marker, '合成乙'], edges: [{ id: '17' }, { id: '18' }], len: 2, total: '12.34', currency: 'CNY', span_days: 1 }] } });
const emptyResult = (algorithms = ['cycles']) => ({ case_id: 1, algorithms, subjects: [], source_snapshot: { flows: 3, accounts: 2 },
  ...(algorithms.includes('cycles') ? { cycles: { count: 0, window_days: 7, cycles: [] } } : {}),
  ...(algorithms.includes('fast_flows') ? { fast_flows: { count: 0, window_minutes: 30, tolerance: .25, pairs: [] } } : {}),
  ...(algorithms.includes('outliers') ? { outliers: { count: 0, sigma: 2.5, outliers: [] } } : {}),
  ...(algorithms.includes('paths') ? { paths: { count: 0, src: 'SYN-A', dst: 'SYN-B', max_hops: 4, paths: [] } } : {}),
});
const posts = (h, path = '/api/analysis/run') => h.requests.filter(request => request.path === path);
const paramsOf = request => JSON.parse(request.options.body).params;
const feedback = h => ['analysisError', 'runStatus', 'reportStatus', 'caseStats'].map(id => h.element(id)?.textContent || '').join(' ') + h.alerts.join(' ');
async function finishedRun(h, value = result()) { await h.algorithms(value.algorithms || ['cycles']); h.network(() => value); await h.run('run()'); }

const adapter = readFileSync(new URL('../static/analysis-link.js', import.meta.url), 'utf8');
async function linkedHarness() {
  const h = harness({ url: 'http://synthetic.invalid/analysis?embedded=1&case_id=1' });
  await h.ready();
  const messages = [], parent = { postMessage(message, origin) { messages.push({ message, origin }); } };
  h.window.parent = parent;
  h.run('globalThis.parent=window.parent;globalThis.location=window.location;');
  h.run(adapter); await h.ready();
  const receive = (message, extra = {}) => h.window.fire('message', { origin: h.window.location.origin, source: parent,
    data: { channel: 'fundstrace:workspace', version: 1, ...message }, ...extra }).completion;
  const bind = (caseId = '1', generation = 1, extra = {}) => receive({ type: 'context', caseId, generation, name: `合成案件${caseId}`, revision: 0, surface: 'analysis', active: true, retainedCaseIds: [], ...extra });
  const last = () => messages.at(-1).message;
  await bind(); await h.ready();
  return { ...h, messages, receive, bind, last };
}

test('a retained embedded analysis document never replaces the host case preference', async () => {
  const h = await linkedHarness();
  h.storage.set('fund_case', 'host-case');
  await h.bind('2', 2, { active: false }); await h.ready();
  assert.equal(h.element('caseSel').value, '2');
  assert.equal(h.storage.get('fund_case'), 'host-case');
});

test('the analysis page reads what is open only while it is shown, and once when it is shown for the first time since', async () => {
  const h = await linkedHarness(), split = () => h.requests.filter(item => item.path === '/api/v1/cases/1/stats').length;
  let answer = () => ({ flows: 3, accounts: 2, analysis_revision: 'r2', certainty: { state: 'settled', confirmed: { cnt: 2 }, open: { cnt: 1 } } });
  h.network(path => path.startsWith('/api/v1/') ? answer() : path === '/api/cases' ? cases : { flows: 3, accounts: 2, analysis_revision: 'r2' });
  await h.bind('1', 1, { active: false }); const before = split();
  for (const revision of [1, 2]) { await h.bind('1', 1, { active: false, revision }); await h.ready(); }
  assert.equal(split(), before, 'not while the canvas is in front'); assert.equal(h.element('caseStats').textContent, '流水 3 笔 · 2 个账户');
  await h.bind('1', 1, { revision: 2 }); await h.ready();
  assert.equal(split(), before + 1); assert.match(h.element('caseStats').textContent, /已确认 2 笔 · 待认定 1 笔/);
  await h.bind('1', 1, { revision: 2, active: false }); await h.bind('1', 1, { revision: 2 }); await h.ready(); assert.equal(split(), before + 1, 'the present state was read');
  await h.bind('1', 1, { revision: 3 }); await h.ready(); assert.equal(split(), before + 2, 'a change while it is shown');
  // Changed and shown in one message: the reading of the state before is not started.
  await h.bind('1', 1, { revision: 4, active: false }); await h.ready(); await h.bind('1', 1, { revision: 5 }); await h.ready(); assert.equal(split(), before + 3);
});

test('analysis requests a parent-owned case and preserves its draft across home and case changes', async () => {
  const h = await linkedHarness(); await h.edit('subjects', 'SYN-CASE-A'); await h.edit('pSrc', '000-A');
  await h.bind('1', 1, { active: false }); await h.bind('1', 1, { active: true });
  assert.equal(h.element('subjects').value, 'SYN-CASE-A');
  const selecting = h.select(2); await flush();
  const message = h.last(); assert.equal(message.action, 'select-case'); assert.equal(message.payload.caseId, '2');
  assert.equal(h.element('caseSel').value, '1');
  await h.bind('2', 2); await h.receive({ type: 'result', requestId: message.requestId, ok: true }); await selecting;
  assert.equal(h.element('caseSel').value, '2'); assert.equal(h.element('subjects').value, '');
  await h.edit('subjects', 'SYN-CASE-B'); await h.bind('1', 3); await h.ready();
  assert.equal(h.element('subjects').value, 'SYN-CASE-A'); assert.equal(h.element('pSrc').value, '000-A');
  const returning = h.element('backToGraph').click(); await flush();
  const back = h.last(); assert.equal(back.action, 'open-graph'); assert.equal(back.generation, 3);
  await h.receive({ type: 'result', requestId: back.requestId, ok: true }); await returning;
  assert.equal(h.window.location.pathname, '/analysis', 'the embedded page never navigates away from its retained host');
});

test('a same-case list refresh preserves unsaved analysis inputs and completed results', async () => {
  const h = await linkedHarness(); await h.algorithms(['cycles']);
  h.network(path => path === '/api/cases' ? cases : path === '/api/analysis/run' ? result('RETAINED-RESULT') : { flows: 3, accounts: 2 });
  await h.run('run()'); await h.edit('subjects', 'UNSUBMITTED-SUBJECT'); await h.edit('pSrc', '0000123');
  await h.receive({ type: 'cases-changed' }); await h.ready();
  assert.equal(h.element('subjects').value, 'UNSUBMITTED-SUBJECT'); assert.equal(h.element('pSrc').value, '0000123');
  assert.match(h.element('results').textContent, /RETAINED-RESULT/);
});

test('a host case rebinding rejects an old in-flight result without hiding the new case', async () => {
  const h = await linkedHarness(); await h.algorithms(['cycles']); const pending = deferred();
  h.network(path => path === '/api/analysis/run' ? pending.promise : { flows: 0, accounts: 0 });
  const running = h.run('run()'); await flush();
  await h.bind('2', 2); pending.resolve(result('STALE-CASE-A')); await running;
  assert.equal(h.element('caseSel').value, '2'); assert.doesNotMatch(h.element('results').textContent, /STALE-CASE-A/);
  assert.equal(h.element('btnReport').disabled, true);
});

test('a failed host request from an earlier binding cannot write an error into the new case', async () => {
  const h = await linkedHarness();
  const selecting = h.select(2); await flush(); const old = h.last();
  await h.bind('2', 2); await h.bind('1', 3);
  await h.receive({ type: 'result', requestId: old.requestId, ok: false, error: 'STALE-HOST-FAILURE' }); await selecting;
  assert.equal(h.element('caseSel').value, '1'); assert.doesNotMatch(h.element('analysisError').textContent, /STALE-HOST-FAILURE/);
});

test('a data revision speaks of an old result only when one is on the page', async () => {
  const h = await linkedHarness(); await h.algorithms(['cycles']);
  await h.bind('1', 1, { revision: 1 }); await h.ready();
  assert.equal(h.element('resultScope').textContent, '');
  h.network(path => path === '/api/analysis/run' ? result('HISTORICAL-RESULT') : { flows: 4, accounts: 3 });
  await h.run('run()');
  for (const revision of [2, 3]) {
    await h.bind('1', 1, { revision }); await h.ready();
    assert.match(h.element('resultScope').textContent, /原结果为历史快照/);
  }
});

test('a run cut off by a data revision is said on the page, first run or repeated', async () => {
  for (const repeated of [false, true]) {
    const h = await linkedHarness(); await h.algorithms(['cycles']); const pending = deferred();
    h.network(path => path === '/api/analysis/run' ? result('EARLIER-RESULT') : { flows: 4, accounts: 3 });
    if (repeated) await h.run('run()');
    h.network(path => path === '/api/analysis/run' ? pending.promise : { flows: 4, accounts: 3 });
    const running = h.run('run()'); await flush();
    assert.match(h.element('results').textContent, /正在分析/);
    await h.bind('1', 1, { revision: 1 }); await h.ready();
    pending.resolve(result('CUT-OFF-RESULT')); await running; await flush();
    const page = h.element('results').textContent;
    assert.match(page, /本次分析已中断/); assert.match(page, /请重新运行/);
    assert.doesNotMatch(page, /正在分析|CUT-OFF-RESULT|EARLIER-RESULT/);
    assert.equal(h.element('btnReport').disabled, true);
  }
});

test('data revisions revoke completed-result actions without automatically rerunning analysis', async () => {
  const h = await linkedHarness(); await h.algorithms(['cycles']);
  h.network(path => path === '/api/analysis/run' ? result('HISTORICAL-RESULT') : { flows: 4, accounts: 3 });
  await h.run('run()'); const before = posts(h).length;
  await h.bind('1', 1, { revision: 1 }); await h.ready();
  assert.equal(h.element('btnReport').disabled, true);
  assert.match(h.element('resultScope').textContent, /数据已更新/);
  assert.equal(posts(h).length, before);
  assert.equal(h.element('results').querySelectorAll('button').every(button => button.disabled), true);
});

test('one-click cycle tracking and canvas opening both use the owning host without a child POST', async () => {
  const h = await linkedHarness(); await h.algorithms(['cycles']);
  h.network(path => path === '/api/analysis/run' ? result('HOST-TRACKING') : { flows: 3, accounts: 2 });
  await h.run('run()'); const button = h.element('results').querySelector('.btn-track');
  await button.click(); await flush();
  const track = h.last(); assert.equal(track.action, 'track-cycle');
  assert.deepEqual(JSON.parse(JSON.stringify(track.payload.flow_ids)), ['17', '18']);
  assert.equal(h.requests.some(request => request.path === '/api/canvases/from-flows'), false);
  await h.receive({ type: 'result', requestId: track.requestId, ok: true, result: { canvas_id: '7', added: 2 } }); await flush();
  const link = h.element('results').querySelector('.btn-graph'); assert.ok(link);
  const opening = link.click(); await flush();
  const open = h.last(); assert.equal(open.action, 'open-canvas'); assert.equal(open.payload.canvasId, '7');
  assert.equal(open.payload.flowId, '17');
  await h.receive({ type: 'result', requestId: open.requestId, ok: true }); await opening;
  assert.equal(h.window.location.pathname, '/analysis');
});

test('a host write-lock rejection cannot be bypassed by one-click cycle tracking', async () => {
  const h = await linkedHarness(); await h.algorithms(['cycles']);
  h.network(path => path === '/api/analysis/run' ? result() : { flows: 3, accounts: 2 }); await h.run('run()');
  await h.element('results').querySelector('.btn-track').click(); await flush(); const track = h.last();
  await h.receive({ type: 'result', requestId: track.requestId, ok: false, error: '合成宿主写入未确认' }); await flush();
  assert.match(h.element('analysisError').textContent, /合成宿主写入未确认/);
  assert.equal(h.requests.some(request => request.path === '/api/canvases/from-flows'), false);
  assert.equal(h.element('results').querySelector('.btn-graph'), null);
});

test('a host case change during list refresh reenables controls after the same-case response', async () => {
  const h = await linkedHarness(), pending = deferred();
  h.network(path => path === '/api/cases' ? pending.promise : { flows: 3, accounts: 2 });
  await h.receive({ type: 'cases-changed' }); await flush();
  assert.equal(h.element('caseSel').disabled, true);
  await h.bind('2', 2); await h.ready();
  assert.equal(h.element('caseSel').value, '2');
  assert.equal(h.element('btnRun').disabled, true, 'the case list is still loading when the new context arrives');
  pending.resolve(cases); await h.ready();
  assert.equal(h.element('caseSel').value, '2');
  assert.equal(h.element('caseSel').disabled, false);
  assert.equal(h.element('btnRun').disabled, false);
  assert.equal(h.element('subjects').disabled, false);
});

test('a case list failure and retry retain dirty inputs and algorithms without replaying results', async () => {
  const h = await linkedHarness(); await h.algorithms(['cycles']);
  h.network(path => path === '/api/analysis/run' ? result('BEFORE-READ-FAILURE') : { flows: 3, accounts: 2 });
  await h.run('run()');
  await h.algorithms(['cycles', 'paths']); await h.edit('subjects', 'SYN-UNSAVED');
  await h.edit('pSrc', '000123'); await h.edit('pDst', 'ACCT.0');
  const runs = posts(h).length;
  assert.equal(h.element('draftStatus').textContent, '参数已修改');
  h.network(path => path === '/api/cases' ? response({ detail: 'Synthetic list unavailable' }, 500) : { flows: 3, accounts: 2 });
  await h.receive({ type: 'cases-changed' }); await h.ready();
  assert.equal(h.element('subjects').value, 'SYN-UNSAVED');
  assert.equal(h.element('pSrc').value, '000123'); assert.equal(h.element('pDst').value, 'ACCT.0');
  assert.equal(h.element('btnRun').disabled, true);
  h.network(path => path === '/api/cases' ? cases : { flows: 3, accounts: 2 });
  await h.run('loadCases()'); await h.ready();
  assert.equal(h.element('caseSel').value, '1');
  assert.equal(h.element('subjects').value, 'SYN-UNSAVED');
  assert.equal(h.element('pSrc').value, '000123'); assert.equal(h.element('pDst').value, 'ACCT.0');
  assert.equal(h.document.querySelectorAll('.alg').filter(input => input.checked).map(input => input.value).join(','), 'cycles,paths');
  assert.equal(h.element('draftStatus').textContent, '参数已修改');
  assert.equal(h.element('btnRun').disabled, false); assert.equal(h.element('btnReport').disabled, true);
  assert.doesNotMatch(h.element('results').textContent, /BEFORE-READ-FAILURE/);
  assert.equal(posts(h).length, runs, 'restoring inputs never runs analysis or reconstructs its business results');
});

test('a host case change during list recovery cannot replace another case draft with cleared loader fields', async () => {
  const h = await linkedHarness(); await h.edit('subjects', 'SYN-CASE-A-DRAFT');
  h.network(path => path === '/api/cases' ? response({ detail: 'Synthetic list unavailable' }, 500) : { flows: 3, accounts: 2 });
  await h.receive({ type: 'cases-changed' }); await h.ready();
  await h.bind('2', 2);
  h.network(path => path === '/api/cases' ? cases : { flows: 3, accounts: 2 });
  await h.run('loadCases()'); await h.ready();
  assert.equal(h.element('caseSel').value, '2'); assert.equal(h.element('subjects').value, '');
  await h.bind('1', 3); await h.ready();
  assert.equal(h.element('subjects').value, 'SYN-CASE-A-DRAFT');
  assert.equal(h.element('draftStatus').textContent, '参数已修改');
  assert.equal(posts(h).length, 0);
});

test('embedded tasks publish only to the owning host with a stable instance and request identity', async () => {
  const h = await linkedHarness(); await h.bind('1', 27); await h.algorithms(['cycles']);
  h.network(path => path === '/api/analysis/run' ? result() : { flows: 3, accounts: 2 });
  await h.run('run()');
  const messages = h.messages.filter(item => item.message.type === 'feedback');
  assert.equal(messages.length, 2);
  const [started, completed] = messages.map(item => item.message);
  const ready = h.messages.find(item => item.message.type === 'ready');
  assert.ok(ready); assert.equal(ready.origin, h.window.location.origin);
  assert.equal(ready.message.instanceId, started.instanceId);
  assert.equal(started.caseId, '1'); assert.equal(started.generation, 27);
  assert.match(started.instanceId, /^[0-9a-f-]{36}$/); assert.equal(completed.instanceId, started.instanceId);
  assert.equal(started.event.id, completed.event.id);
  assert.equal(started.event.status, 'running'); assert.equal(completed.event.status, 'success');
  assert.equal(messages.every(item => item.origin === h.window.location.origin), true);
  assert.equal(h.localFeedback.length, 0, 'the iframe does not also populate a local task dock');
});

test('a same-case data revision retires task display and rejects late success without cancelling server work', async () => {
  const h = await linkedHarness(); await h.algorithms(['cycles']); const pending = deferred();
  h.network(path => path === '/api/analysis/run' ? pending.promise : { flows: 4, accounts: 3 });
  const running = h.run('run()');
  const started = h.messages.filter(item => item.message.type === 'feedback').at(-1).message;
  await h.bind('1', 1, { revision: 1 });
  let events = h.messages.filter(item => item.message.type === 'feedback' && item.message.event.id === started.event.id);
  assert.deepEqual(events.map(item => item.message.event.status), ['running', 'unknown']);
  assert.match(events.at(-1).message.event.detail, /数据已更新/);
  pending.resolve(result('LATE-REVISION')); await running;
  events = h.messages.filter(item => item.message.type === 'feedback' && item.message.event.id === started.event.id);
  assert.equal(events.length, 2); assert.equal(h.element('btnRun').disabled, false);
  assert.doesNotMatch(h.element('results').textContent, /LATE-REVISION/);
  assert.equal(posts(h).length, 1, 'invalidating feedback never submits another server request');
});

test('foreign context messages cannot rebind the feedback publisher', async () => {
  const h = await linkedHarness();
  const before = h.window.FundsAnalysisFeedback.capture();
  await h.receive({ type: 'context', caseId: '2', generation: 99 }, { origin: 'https://foreign.invalid' });
  await h.receive({ type: 'context', caseId: '2', generation: 99 }, { source: {} });
  const after = h.window.FundsAnalysisFeedback.capture();
  assert.equal(after.caseId, before.caseId); assert.equal(after.generation, before.generation);
  await h.bind('2', 2);
  const count = h.messages.length;
  assert.equal(h.window.FundsAnalysisFeedback.publish({ id: 'stale', kind: 'task', operation: 'analysis', status: 'success', title: '旧任务' }, before), false);
  assert.equal(h.messages.length, count);
});

test('a trusted parent hello repeats the document instance handshake and rejects other senders or protocols', async () => {
  const h = await linkedHarness(), original = h.messages.find(item => item.message.type === 'ready').message;
  const readyCount = () => h.messages.filter(item => item.message.type === 'ready').length;
  const before = readyCount();
  await h.receive({ type: 'feedback-hello' }, { origin: 'https://foreign.invalid' });
  await h.receive({ type: 'feedback-hello' }, { source: {} });
  await h.receive({ type: 'feedback-hello', channel: 'foreign' });
  await h.receive({ type: 'feedback-hello', version: 2 });
  assert.equal(readyCount(), before);
  await h.receive({ type: 'feedback-hello' });
  const latest = h.messages.filter(item => item.message.type === 'ready').at(-1);
  assert.equal(readyCount(), before + 1); assert.equal(latest.message.instanceId, original.instanceId);
  assert.equal(latest.origin, h.window.location.origin);
});

test('native modal visibility follows the host binding and hello replay without changing confirmation behavior', async () => {
  const h = await linkedHarness(), ready = h.messages.find(item => item.message.type === 'ready').message;
  const modalMessages = () => h.messages.filter(item => item.message.type === 'feedback-modal').map(item => item.message);
  const observer = h.modalObservers[0];
  assert.equal(observer.target, h.document.body); assert.equal(observer.options.subtree, true);
  assert.equal(observer.options.attributeFilter.join(','), 'open');
  const confirmation = h.run("confirmAnalysisAction({title:'合成确认',message:'合成说明'})");
  h.modalMutation();
  let latest = modalMessages().at(-1);
  assert.equal(latest.open, true); assert.equal(latest.caseId, '1'); assert.equal(latest.generation, 1);
  assert.equal(latest.instanceId, ready.instanceId);
  const count = modalMessages().length; h.modalMutation();
  assert.equal(modalMessages().length, count, 'unrelated mutations do not repeatedly announce an unchanged modal');
  await h.receive({ type: 'feedback-hello' });
  assert.equal(modalMessages().at(-1).open, true, 'a reconnected parent receives the currently open modal');
  await h.cancel(); assert.equal(await confirmation, false); h.modalMutation();
  assert.equal(modalMessages().at(-1).open, false);
  await h.bind('2', 2);
  latest = modalMessages().at(-1); assert.equal(latest.caseId, '2'); assert.equal(latest.generation, 2);
  await h.window.fire('pagehide').completion;
  assert.equal(observer.active, false); assert.equal(modalMessages().at(-1).open, false);
});

test('only a current, visible analysis shortcut can change the draft and it never runs the analysis', async () => {
  const h = await linkedHarness();
  const message = { type: 'algorithm', algorithm: 'paths', caseId: '1', generation: 1, revision: 0 };
  const chosen = () => h.document.querySelectorAll('.alg').filter(node => node.checked).map(node => node.value).join(',');
  await h.algorithms(['cycles']); await h.edit('subjects', 'SYN-RETAIN');
  for (const old of [{caseId:'2'}, {generation:0}, {revision:2}, {algorithm:'constructor'}]) {
    await h.receive({ ...message, ...old }); assert.equal(chosen(), 'cycles');
  }
  await h.bind('1',1,{active:false}); await h.receive(message); assert.equal(chosen(), 'cycles');
  await h.bind(); await h.element('btnAnalysisConfig').click(); assert.equal(h.element('panel').hidden, true);
  await h.receive(message);
  assert.equal(chosen(), 'paths'); assert.equal(h.element('panel').hidden, false);
  assert.equal(h.element('subjects').value, 'SYN-RETAIN'); assert.equal(posts(h).length, 0);
});

test('a menu shortcut during a pending run cannot edit the locked controls', async () => {
  const h = await linkedHarness(), job = deferred();
  await h.algorithms(['cycles']); h.network(() => job.promise);
  const running = h.run('run()');
  await h.receive({ type: 'algorithm', algorithm: 'paths', caseId: '1', generation: 1, revision: 0 });
  assert.equal(h.document.querySelector('.alg').checked, true);
  job.resolve(result()); await running;
  assert.equal(h.document.querySelector('.alg').checked, true);
  assert.equal(posts(h).length, 1);
});

test('retry through the visible case button consumes only a still-current shortcut after restoring the draft', async () => {
  for (const change of ['same','leave','rebind','revision']) {
    const h = await linkedHarness(), reading = deferred();
    await h.algorithms(['cycles']); await h.edit('pSrc','SYN-RETRY');
    h.network(path => path === '/api/cases' ? reading.promise : { flows: 3, accounts: 2 });
    await h.receive({type:'cases-changed'});
    await h.receive({type:'algorithm',caseId:'1',generation:1,revision:0,algorithm:'paths'});
    reading.resolve(response({detail:'synthetic outage'},503)); await h.ready();
    assert.equal(h.element('caseRetry').hidden,false);
    assert.equal(h.element('btnRun').disabled,true);
    if (change === 'leave') { await h.bind('1',1,{active:false}); await h.bind(); }
    if (change === 'rebind') await h.bind('1',2);
    if (change === 'revision') await h.bind('1',1,{revision:1});
    h.network(path => path === '/api/cases' ? cases : {flows:3,accounts:2});
    await h.element('caseRetry').click(); await h.ready();
    assert.equal(h.element('btnRun').disabled,false);
    assert.equal(h.document.querySelectorAll('.alg').filter(node=>node.checked).map(node=>node.value).join(','),
      change === 'same' ? 'paths' : 'cycles',change);
    assert.equal(h.element('pSrc').value,'SYN-RETRY');
    assert.equal(posts(h).length,0);
  }
});
