import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';

const markup = readFileSync(new URL('../static/index.html', import.meta.url), 'utf8');
const source = readFileSync(new URL('../static/ribbon.js', import.meta.url), 'utf8');

// Minimal DOM uses the shipped markup, with no browser or frontend npm dependency.
function harness({ slotWidth = 1144, hidden = false, resizeObserver = true } = {}) {
  let doc;
  const all = [], events = [], windowEvents = [], listeners = new Map(), observers = [];
  const matches = (node, selector) => {
    if (selector.startsWith('.')) return node.classList.contains(selector.slice(1));
    const attribute = selector.match(/^\[([^=\]]+)(?:="([^"]*)")?\]$/);
    if (attribute) return node.hasAttribute(attribute[1]) && (attribute[2] === undefined || node.getAttribute(attribute[1]) === attribute[2]);
    return node.tagName.toLowerCase() === selector;
  };
  class Element {
    constructor(tag, attrs = {}) {
      this.tagName = tag.toUpperCase(); this.attrs = new Map(Object.entries(attrs)); this.children = [];
      this.id = attrs.id || ''; this.dataset = {}; this.handlers = new Map();
      this.style = { setProperty(key, value) { this[key] = String(value); }, getPropertyValue(key) { return this[key] || ''; } };
      this.hidden = 'hidden' in attrs; this.inert = false; this.disabled = 'disabled' in attrs;
      this.checked = 'checked' in attrs; this.type = attrs.type || ''; this.value = attrs.value || ''; this.tabIndex = +(attrs.tabindex || 0);
      this.isConnected = true; this.textContent = ''; this.clicks = 0;
      const classes = new Set((attrs.class || '').split(/\s+/));
      this.classList = { contains: n => classes.has(n), add: n => classes.add(n), remove: n => classes.delete(n) };
      for (const [key, value] of Object.entries(attrs)) if (key.startsWith('data-')) this.dataset[key.slice(5).replace(/-([a-z])/g, (_, a) => a.toUpperCase())] = value;
      all.push(this);
    }
    hasAttribute(key) { return this.attrs.has(key); }
    getAttribute(key) { return this.attrs.get(key) ?? null; }
    setAttribute(key, value) { this.attrs.set(key, String(value)); }
    appendChild(node) { if (node.parentElement) node.parentElement.children = node.parentElement.children.filter(c => c !== node); this.children.push(node); node.parentElement = this; }
    insertBefore(node, next) { if (!next) return this.appendChild(node); if (node.parentElement) node.parentElement.children = node.parentElement.children.filter(c => c !== node); this.children.splice(this.children.indexOf(next), 0, node); node.parentElement = this; }
    get nextSibling() { return this.parentElement?.children[this.parentElement.children.indexOf(this) + 1] || null; }
    querySelectorAll(selector) { const out = []; const visit = n => { for (const child of n.children) { if (matches(child, selector)) out.push(child); visit(child); } }; visit(this); return out; }
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
    closest(selector) { for (let node = this; node; node = node.parentElement) if (selector === '[hidden]' ? node.hidden : matches(node, selector)) return node; return null; }
    contains(node) { for (; node; node = node.parentElement) if (node === this) return true; return false; }
    focus() { doc.activeElement = this; }
    getClientRects() { return this.closest('[hidden]') ? [] : [{}]; }
    getBoundingClientRect() {
      if (this.id === 'graphPage') return { left: 56, right: 56 + this.clientWidth, width: this.clientWidth, top: 32, bottom: 800, height: 768 };
      if (this.id === 'editorToolbar') {
        // Model the shipped CSS width/zoom relationship, independently of the
        // width source selected by ribbon.js. The 56px navigation rail remains
        // outside this slot and must never contribute to the toolbar's width.
        const width = Number.parseFloat(this.style.getPropertyValue('--toolbar-fit-width')) * Number(this.style.getPropertyValue('--toolbar-fit-scale'));
        return { left: 56, right: 56 + width, width, top: 32, bottom: 180, height: 148 };
      }
      return { left: 1100, bottom: 180, width: 320, height: 180 };
    }
    addEventListener(name, fn) { const list = this.handlers.get(name) || []; list.push(fn); this.handlers.set(name, list); }
    fire(name, detail = {}) { const event = { target: this, preventDefault() { this.prevented = true; }, stopPropagation() { this.stopped = true; }, ...detail }; for (const fn of this.handlers.get(name) || []) fn(event); return event; }
    click() {
      if (this.disabled) return;
      this.clicks++;
      // The shared controller captures real menu triggers before bubble handlers.
      if (this.hasAttribute('data-toolbar-menu')) window.FundsToolbarMenu.open(this);
      else this.fire('click');
    }
  }
  const documentRoot = new Element('document');
  const stack = [documentRoot];
  const voidTags = new Set(['input','img','meta','link','br','hr','source']);
  for (const match of markup.matchAll(/<(\/?)([a-z][\w-]*)([^>]*?)>/gi)) {
    const [, closing, tag, raw] = match;
    if (closing) { while (stack.length > 1) if (stack.pop().tagName === tag.toUpperCase()) break; continue; }
    const attrs = {};
    for (const attribute of raw.matchAll(/([^\s=]+)(?:="([^"]*)"|='([^']*)'|=([^\s]+))?/g)) attrs[attribute[1]] = attribute[2] ?? attribute[3] ?? attribute[4] ?? '';
    const node = new Element(tag, attrs); stack.at(-1).appendChild(node);
    if (!voidTags.has(tag.toLowerCase()) && !raw.endsWith('/')) stack.push(node);
  }
  doc = { activeElement: null, body: all.find(n => n.tagName === 'BODY'), documentElement: all.find(n => n.tagName === 'HTML'), createElement: tag => new Element(tag), getElementById: id => all.find(n => n.id === id), querySelectorAll: selector => all.filter(n => matches(n, selector)), querySelector: selector => all.find(n => matches(n, selector)), addEventListener(name, fn) { const list = listeners.get(name) || []; list.push(fn); listeners.set(name, list); }, dispatchEvent(event) { if (event.type === 'funds:ribbon-command') events.push(event); for (const fn of listeners.get(event.type) || []) fn(event); }, fire(name, detail = {}) { const event = { preventDefault() { this.prevented = true; }, stopPropagation() { this.stopped = true; }, ...detail }; for (const fn of listeners.get(name) || []) fn(event); return event; } };
  const windowHandlers = new Map();
  const window = { document: doc, innerWidth: 1200, innerHeight: 800, CustomEvent: class { constructor(type, init) { this.type = type; this.detail = init.detail; } }, addEventListener(name, fn) { const list = windowHandlers.get(name) || []; list.push(fn); windowHandlers.set(name, list); }, dispatchEvent(event) { windowEvents.push(event); for (const fn of windowHandlers.get(event.type) || []) fn(event); } };
  Object.defineProperty(doc.documentElement, 'clientWidth', { get: () => window.innerWidth });
  const host = doc.getElementById('graphPage');
  host.hidden = hidden;
  Object.defineProperty(host, 'clientWidth', { get: () => host.closest('[hidden]') ? 0 : slotWidth });
  if (resizeObserver) window.ResizeObserver = class {
    constructor(callback) { this.callback = callback; this.targets = new Set(); observers.push(this); }
    observe(target) { this.targets.add(target); }
    disconnect() { this.targets.clear(); }
  };
  const notifySlotResize = () => {
    for (const observer of observers) if (observer.targets.has(host)) observer.callback([{ target: host, contentRect: host.getBoundingClientRect() }]);
  };
  // Keep ribbon unit tests focused on ownership/reflow. Real capture, focus,
  // placement and dismissal run with both production scripts in toolbar_menu_harness.
  let menu = null;
  window.FundsToolbarMenu = {
    getState: () => ({ open: !!menu, menuId: menu?.panel.id || null, triggerId: menu?.trigger.id || null }),
    close() {
      if (!menu) return;
      const previous = menu; menu = null;
      previous.trigger.setAttribute('aria-expanded', 'false');
      previous.panel.hidden = previous.panel.inert = true;
      doc.dispatchEvent({ type: 'funds:toolbar-menu-change', detail: { open: false, menuId: previous.panel.id } });
    },
    open(trigger) {
      this.close(); window.FundsRibbon?.closePopovers();
      const panel = doc.getElementById(trigger.getAttribute('data-toolbar-menu'));
      doc.body.appendChild(panel); panel.hidden = panel.inert = false;
      panel.classList.add('toolbar-menu'); panel.classList.add('is-open');
      trigger.setAttribute('aria-expanded', 'true'); menu = { trigger, panel };
    },
  };
  vm.runInNewContext(source, { window });
  return { doc, window, events, windowEvents, observers, notifySlotResize,
    resizeSlot(width, notify = true) { slotWidth = width; if (notify) notifySlotResize(); },
    api: window.FundsRibbon, node: id => doc.getElementById(id), fireWindow(name, detail = {}) { for (const fn of windowHandlers.get(name) || []) fn(detail); } };
}

test('the ribbon follows its slot without scaling text, the rail, caption or content', () => {
  const h = harness(), layout = h.node('layoutSel');
  assert.equal(h.node('topbar'), undefined, 'the old stacked app header is replaced by the navigation rail');
  assert.ok(h.node('appRail'));
  assert.ok(h.node('browserCaption'));
  layout.value = 'dagre';
  for (const [viewportWidth, availableWidth, logicalWidth, expectedScale] of [
    [1512, 1456, 1456, 1], [1336, 1280, 1280, 1], [1920, 1864, 1864, 1],
    [1024, 968, 968, 1], [960, 904, 904, 1], [615, 559, 559, 1], [616, 560, 560, 1],
    [775, 719, 719, 1], [776, 720, 720, 1],
    [1255, 1199, 1199, 1], [1256, 1200, 1200, 1], [1336, 1280, 1280, 1]
  ]) {
    h.window.innerWidth = viewportWidth;
    h.resizeSlot(availableWidth, false);
    h.fireWindow('resize');
    for (const id of ['editorToolbar']) {
      const style = h.node(id).style;
      const logical = Number.parseFloat(style.getPropertyValue('--toolbar-fit-width'));
      const scale = Number(style.getPropertyValue('--toolbar-fit-scale'));
      assert.equal(logical, logicalWidth);
      assert.equal(scale, expectedScale);
      assert.equal(h.node(id).getBoundingClientRect().right, viewportWidth, 'the complete toolbar fits beside the 56px rail');
      assert.equal(h.node(id).getBoundingClientRect().width, availableWidth);
      assert.equal(h.node(id).getAttribute('data-ribbon-layout'), availableWidth < 560 ? 'stacked' : availableWidth < 1200 ? 'narrow' : 'wide');
    }
    assert.equal(h.doc.body.style.getPropertyValue('--toolbar-fit-scale'), '');
    assert.equal(h.node('appRail').style.getPropertyValue('--toolbar-fit-scale'), '');
    assert.equal(h.node('browserCaption').style.getPropertyValue('--toolbar-fit-scale'), '');
    assert.equal(h.node('flowTableScroll').style.getPropertyValue('--toolbar-fit-scale'), '');
    assert.equal(h.node('layoutSel'), layout);
    assert.equal(layout.value, 'dagre');
  }
  assert.equal(h.events.length, 0, 'adapting chrome must not invoke a graph command');
  assert.ok(h.windowEvents.some(event => event.detail.reason === 'toolbar-fit' && event.detail.phase === 'prepare'));
  assert.ok(h.windowEvents.some(event => event.detail.reason === 'toolbar-fit' && event.detail.phase === 'start'));
});

test('slot resizing reflows the ribbon without a window resize and coordinates the canvas first', () => {
  const h = harness({ slotWidth: 1456 }), toolbar = h.node('editorToolbar'), layout = h.node('layoutSel');
  h.window.innerWidth = 1512;
  layout.value = 'dagre';
  const samples = [];
  h.window.addEventListener('fundstrace:workspace-resize', event => {
    if (event.detail.reason === 'toolbar-fit') samples.push([event.detail.phase, toolbar.getBoundingClientRect().width]);
  });
  h.resizeSlot(968);
  assert.equal(h.window.innerWidth, 1512);
  assert.equal(toolbar.getBoundingClientRect().width, 968);
  assert.deepEqual(samples, [['prepare', 1456], ['start', 968]], 'camera coordination surrounds the CSS geometry change');
  h.notifySlotResize();
  assert.equal(samples.length, 2, 'unchanged observer notifications do not restart camera coordination');
  h.resizeSlot(1456);
  assert.equal(toolbar.getBoundingClientRect().right, 1512);
  assert.equal(h.node('layoutSel'), layout);
  assert.equal(layout.value, 'dagre');
  assert.equal(h.events.length, 0);
});

test('a temporarily hidden slot retains its fit and observes the restored slot width', () => {
  const h = harness({ slotWidth: 968 }), toolbar = h.node('editorToolbar'), host = h.node('graphPage');
  const style = [toolbar.style.getPropertyValue('--toolbar-fit-width'), toolbar.style.getPropertyValue('--toolbar-fit-scale')];
  host.hidden = true;
  h.resizeSlot(1456);
  h.window.innerWidth = 1512; h.fireWindow('resize');
  assert.deepEqual([toolbar.style.getPropertyValue('--toolbar-fit-width'), toolbar.style.getPropertyValue('--toolbar-fit-scale')], style, 'a zero-width hidden slot must not be replaced by the whole viewport');
  host.hidden = false; h.notifySlotResize();
  assert.equal(toolbar.getBoundingClientRect().width, 1456);
  assert.equal(toolbar.style.getPropertyValue('--toolbar-fit-scale'), '1');
  assert.equal(h.events.length, 0);
});

test('a ribbon mounted in a hidden slot waits for geometry and retains the window-resize fallback', () => {
  const h = harness({ slotWidth: 968, hidden: true, resizeObserver: false }), toolbar = h.node('editorToolbar');
  assert.equal(toolbar.style.getPropertyValue('--toolbar-fit-scale'), '');
  h.node('graphPage').hidden = false; h.fireWindow('resize');
  assert.equal(toolbar.getBoundingClientRect().width, 968);
  h.resizeSlot(1456, false); h.window.innerWidth = 1512; h.fireWindow('resize');
  assert.equal(toolbar.getBoundingClientRect().right, 1512);
});

test('slot resizing closes a floating popover and returns focus without replacing its controls', () => {
  const h = harness({ slotWidth: 1456 }); h.api.setCollapsed(true);
  const trigger = h.node('btnDisplayActions'), panel = h.node('toolbarDisplayExtra'), checkbox = h.node('showIdCk');
  const originalParent = panel.parentElement;
  checkbox.checked = false;
  trigger.click(); checkbox.focus();
  h.resizeSlot(968);
  assert.equal(panel.hidden, true);
  assert.equal(panel.parentElement, originalParent);
  assert.equal(h.doc.activeElement, trigger);
  assert.equal(h.node('showIdCk'), checkbox);
  assert.equal(checkbox.checked, false);
  assert.equal(h.events.length, 0);
});

test('floating controls delegate to the shared controller and return home with identity and focus intact', () => {
  const h = harness(); h.api.setCollapsed(true);
  const trigger = h.node('btnDisplayActions'), panel = h.node('toolbarDisplayExtra');
  const originalParent = panel.parentElement, originalNext = panel.nextSibling, checkbox = h.node('showIdCk');
  checkbox.checked = false;
  h.window.innerWidth = 1024; h.fireWindow('resize');
  trigger.click();
  assert.equal(panel.parentElement, h.doc.body);
  assert.equal(panel.hidden, false);
  assert.equal(h.window.FundsToolbarMenu.getState().menuId, panel.id);
  assert.equal(trigger.getAttribute('data-toolbar-menu'), panel.id);
  assert.equal(panel.getAttribute('data-toolbar-panel'), 'form');
  checkbox.focus();
  h.window.innerWidth = 960; h.fireWindow('resize');
  assert.equal(panel.hidden, true);
  assert.equal(panel.parentElement, originalParent);
  assert.equal(panel.nextSibling, originalNext);
  assert.equal(h.doc.activeElement, trigger);
  assert.equal(h.node('showIdCk'), checkbox);
  assert.equal(checkbox.checked, false);
  h.api.setCollapsed(false);
  assert.equal(panel.hidden, false);
  assert.equal(panel.getAttribute('role'), 'group');
  assert.equal(panel.parentElement, originalParent);
  assert.equal(h.events.length, 0);
});

test('four real tabs show one panel and support wrapping keyboard navigation', () => {
  const h = harness();
  assert.equal(h.doc.querySelectorAll('.ribbon-panel').filter(p => !p.hidden).length, 1);
  h.node('ribbonTab-common').fire('keydown', { key: 'ArrowLeft' });
  assert.equal(h.api.getState().tab, 'view');
  assert.equal(h.doc.activeElement, h.node('ribbonTab-view'));
  h.node('ribbonTab-view').fire('keydown', { key: 'Home' });
  assert.equal(h.api.getState().tab, 'common');
  h.node('ribbonTab-common').fire('keydown', { key: 'End' });
  assert.equal(h.api.getState().tab, 'view');
  assert.equal(h.events.length, 0, 'switching tabs must not invoke graph commands');
});

test('compact mode retains tabs, case/canvas and history while moving the original editing controls', () => {
  const h = harness();
  const layout = h.node('layoutSel'), currency = h.node('relationCurrency'), checkbox = h.node('showPhotoCk');
  const persistent = new Map([
    'ribbonTab-common', 'ribbonTab-trace', 'ribbonTab-style', 'ribbonTab-view',
    'caseSelect', 'canvasSel', 'btnCanvasSave', 'btnUndo', 'btnRedo', 'btnWorkspaceView',
  ].map(id => [id, h.node(id)]));
  layout.value = 'dagre'; currency.value = 'USD'; checkbox.checked = false;
  h.node('caseSelect').value = 'synthetic-case'; h.node('canvasSel').value = 'synthetic-canvas';
  h.api.setCollapsed(true);
  assert.equal(h.node('ribbonCompact').contains(layout), true);
  assert.equal(h.node('ribbonTabs').parentElement.hidden, false);
  assert.equal(h.node('ribbonTabs').parentElement.inert, false);
  assert.equal(h.doc.querySelectorAll('[data-ribbon-tab]').length, 4);
  for (const [id, original] of persistent) {
    assert.ok(original, id);
    assert.equal(h.node(id), original, `${id} retains its control identity`);
    assert.equal(h.doc.querySelectorAll(`[id="${id}"]`).length, 1, `${id} remains unique`);
    for (let ancestor = original; ancestor; ancestor = ancestor.parentElement) {
      assert.equal(ancestor.hidden || ancestor.inert, false, `${id} remains reachable in compact mode`);
    }
  }
  assert.equal(h.node('ribbonPanels').hidden, true, 'the fixed-height panel container must release its space');
  assert.equal(h.node('ribbonPanels').inert, true);
  assert.equal(h.doc.querySelectorAll('.ribbon-panel').filter(p => !p.hidden).length, 0);
  h.api.activateTab('trace'); h.api.setCollapsed(false);
  assert.equal(h.node('ribbonPanels').hidden, false);
  assert.equal(h.node('ribbonPanels').inert, false);
  assert.equal(h.node('ribbonPanel-trace').contains(currency), true);
  assert.equal(h.node('layoutSel'), layout); assert.equal(layout.value, 'dagre');
  assert.equal(currency.value, 'USD'); assert.equal(checkbox.checked, false);
  assert.equal(h.node('caseSelect').value, 'synthetic-case'); assert.equal(h.node('canvasSel').value, 'synthetic-canvas');
  assert.equal(h.events.length, 0);
});

test('clicking a visible tab or navigating with ArrowRight expands its matching tool panel', () => {
  const h = harness(), changes = [];
  h.node('workspace').fundsWorkspaceShell = { setToolbarCollapsed(collapsed) {
    changes.push(collapsed);
    h.window.dispatchEvent({ type: 'fundstrace:workspace-resize', detail: { toolbarCollapsed: collapsed } });
  } };
  h.api.setCollapsed(true);
  h.node('ribbonTab-style').click();
  assert.equal(h.api.getState().collapsed, false);
  assert.equal(h.api.getState().tab, 'style');
  assert.equal(h.node('ribbonPanel-style').hidden, false);
  assert.equal(h.node('ribbonPanel-style').inert, false);

  h.api.setCollapsed(true);
  const key = h.node('ribbonTab-style').fire('keydown', { key: 'ArrowRight' });
  assert.equal(key.prevented, true);
  assert.equal(h.api.getState().collapsed, false);
  assert.equal(h.api.getState().tab, 'view');
  assert.equal(h.doc.activeElement, h.node('ribbonTab-view'));
  assert.equal(h.node('ribbonPanel-view').hidden, false);
  assert.equal(h.node('ribbonPanel-view').inert, false);
  assert.deepEqual(changes, [false, false], 'visible tab activation expands the toolbar through its shell');
  assert.equal(h.events.length, 0);
});

test('the top fold button toggles the shell and keeps its next action and accessibility state current', () => {
  const h = harness(), changes = [], tabbar = h.node('ribbonTabs').parentElement;
  const fold = tabbar.querySelector('.ribbon-collapse-button'), label = h.node('ribbonCollapseLabel');
  h.node('workspace').fundsWorkspaceShell = { setToolbarCollapsed(collapsed) {
    changes.push(collapsed);
    h.window.dispatchEvent({ type: 'fundstrace:workspace-resize', detail: { toolbarCollapsed: collapsed } });
  } };
  assert.equal(fold.dataset.ribbonCollapse, 'true');
  assert.equal(fold.getAttribute('aria-expanded'), 'true');
  assert.equal(label.textContent, '收起功能区');

  fold.click();
  assert.equal(h.api.getState().collapsed, true);
  assert.equal(fold.dataset.ribbonCollapse, 'false');
  assert.equal(fold.getAttribute('aria-expanded'), 'false');
  assert.equal(label.textContent, '展开功能区');
  assert.match(fold.querySelector('img').src, /chevron-down\.svg$/);
  assert.equal(Boolean(fold.closest('[hidden]')), false);

  fold.click();
  assert.equal(h.api.getState().collapsed, false);
  assert.equal(fold.dataset.ribbonCollapse, 'true');
  assert.equal(fold.getAttribute('aria-expanded'), 'true');
  assert.equal(label.textContent, '收起功能区');
  assert.match(fold.querySelector('img').src, /chevron-up\.svg$/);
  assert.deepEqual(changes, [true, false]);
  assert.equal(h.events.length, 0);
});

test('compact popovers close through the ribbon API, resize and tab changes with valid focus restoration', () => {
  const h = harness(); h.api.setCollapsed(true);
  const button = h.node('btnDisplayActions'), panel = h.node('toolbarDisplayExtra');
  button.click(); assert.equal(panel.hidden, false); assert.equal(button.getAttribute('aria-expanded'), 'true');
  h.node('showIdCk').focus();
  h.api.closePopovers(true);
  assert.equal(panel.hidden, true); assert.equal(h.doc.activeElement, button);
  button.click(); h.node('showIdCk').focus(); h.fireWindow('resize');
  assert.equal(h.doc.activeElement, button); assert.equal(panel.hidden, true);
  button.click(); h.api.activateTab('view'); assert.equal(panel.hidden, true);
  h.api.setCollapsed(false); assert.equal(panel.hidden, false, 'expanded labels are inline');
});

test('adaptive inline controls are groups and compact popovers alone use dialog roles', () => {
  const h = harness();
  const ids = ['textStylePopover', 'edgeStylePopover', 'toolbarDisplayExtra'];
  for (const id of ids) {
    assert.equal(h.node(id).getAttribute('role'), 'group', `${id} is inline in expanded mode`);
    assert.equal(h.node(id).hidden, false);
  }
  h.api.activateTab('style');
  for (const id of ids) assert.equal(h.node(id).getAttribute('role'), 'group');
  h.api.setCollapsed(true);
  for (const id of ids) {
    assert.equal(h.node(id).getAttribute('role'), 'dialog');
    assert.equal(h.node(id).hidden, true);
  }
  h.node('btnTextStyle').click();
  assert.equal(h.node('textStylePopover').getAttribute('role'), 'dialog');
  assert.equal(h.node('textStylePopover').hidden, false);
  h.api.setCollapsed(false);
  for (const id of ids) assert.equal(h.node(id).getAttribute('role'), 'group');
});

test('commands carry values, text entry is not intercepted and underline is an active command', () => {
  const h = harness(); h.api.activateTab('style');
  h.node('labelBold').click();
  assert.equal(h.events.at(-1).detail.command, 'labelBold'); assert.equal(h.events.at(-1).detail.value, true);
  h.node('labelFontSize').value = '20'; h.node('labelFontSize').fire('change');
  assert.equal(h.events.at(-1).detail.value, '20');
  const input = h.node('graphFindInput'); input.value = '  synthetic account  ';
  input.fire('keydown', { key: 'ArrowRight' }); assert.equal(h.events.length, 2);
  input.fire('keydown', { key: 'Enter' });
  assert.equal(h.events.length, 2, 'the finder form owns Enter; ribbon must not dispatch a duplicate search');
  assert.equal(input.value, '  synthetic account  ', 'the ribbon leaves local text editing to the finder');
  h.api.setStatus({ selectionCount: 3, busy: false });
  for (const node of h.doc.querySelectorAll('[data-planned]')) assert.equal(node.disabled, true);
  assert.equal(h.node('labelUnderline').disabled, false);
  h.node('labelUnderline').click();

  assert.equal(h.doc.querySelectorAll('[data-ribbon-command="clearSelection"]')[0].disabled, false);
  h.api.setStatus({ busy: true });
  assert.equal(h.doc.querySelectorAll('[data-ribbon-command="clearSelection"]')[0].disabled, true);
});

test('proxy buttons invoke the existing single business handler and updates emit no commands', () => {
  const h = harness();
  const proxy = h.doc.querySelectorAll('[data-ribbon-proxy="btnImport"]')[0];
  proxy.click(); assert.equal(h.node('btnImport').clicks, 1);
  h.api.setValues({ widthCurrency: 'EUR', amountWidthCk: true, labelBold: true });
  assert.equal(h.node('widthCurrency').value, 'EUR'); assert.equal(h.node('amountWidthCk').checked, true);
  assert.equal(h.node('labelBold').getAttribute('aria-pressed'), 'true');
  assert.equal(h.events.length, 0);
});

test('mixed styles show placeholders and toggles enable consistently without extra commands', () => {
  const h = harness();
  h.api.setStatus({ selectionCount: 2 });
  h.api.setValues({ labelFontFamily: { mixed: true }, labelFontSize: { mixed: true },
    labelBold: { mixed: true }, labelItalic: { mixed: true }, labelColor: { mixed: true } });
  for (const id of ['labelFontFamily', 'labelFontSize']) {
    const node = h.node(id), placeholder = node.children.at(-1);
    assert.equal(node.value, ''); assert.equal(placeholder.textContent, '混合值');
    assert.equal(placeholder.disabled, true); assert.equal(placeholder.hidden, true);
    node.fire('change');
  }
  assert.equal(h.node('labelBold').getAttribute('aria-pressed'), 'mixed');
  assert.equal(h.node('labelItalic').getAttribute('aria-pressed'), 'mixed');
  assert.equal(h.node('labelColor').getAttribute('data-mixed'), 'true');
  assert.match(h.node('labelColor').getAttribute('aria-description'), /混合值/);
  assert.equal(h.events.length, 0);
  h.node('labelBold').click(); h.node('labelItalic').click();
  assert.deepEqual(h.events.map(event => [event.detail.command, event.detail.value]), [['labelBold', true], ['labelItalic', true]]);
  h.api.setValues({ labelFontFamily: 'Arial', labelFontSize: 16, labelBold: true, labelItalic: false, labelColor: '#123456' });
  assert.equal(h.node('labelFontSize').value, '16');
  assert.equal(h.node('labelBold').getAttribute('aria-pressed'), 'true');
  assert.equal(h.node('labelItalic').getAttribute('aria-pressed'), 'false');
  assert.equal(h.node('labelColor').getAttribute('data-mixed'), 'false');
  assert.equal(h.node('labelColor').getAttribute('aria-description'), '');
  h.api.setCollapsed(true); h.api.setCollapsed(false);
  assert.equal(h.node('labelFontFamily').value, 'Arial');
  assert.equal(h.events.length, 2);
});

test('selected relationships have an accurate status and only compatible fallback commands', () => {
  const h = harness(); h.api.setStatus({ selectionCount: 0, edgeSelectionCount: 1 });
  assert.equal(h.node('ribbonSelectionStatus').textContent, '已选 1 条关系');
  const command = name => h.doc.querySelectorAll(`[data-ribbon-command="${name}"]`)[0];
  assert.equal(command('clearSelection').disabled, false);
  assert.equal(command('fitSelection').disabled, false);
  assert.equal(command('accountDetails').disabled, true);
  h.api.setStatus({ edgeSelectionCount: 0 });
  assert.equal(h.node('ribbonSelectionStatus').textContent, '', 'empty selection does not add a standing instruction');
});

test('expanded and compact details entries share exact selection availability and the command route', () => {
  const h = harness(), buttons = h.doc.querySelectorAll('[data-ribbon-command="inspectSelection"]');
  assert.equal(buttons.length, 2);
  for (const [selectionCount, edgeSelectionCount, allowed, label] of [
    [0, 0, false, '查看详情'], [2, 0, false, '查看详情'], [1, 1, false, '查看详情'],
    [1, 0, true, '查看账户详情'], [0, 1, true, '查看资金流向'],
  ]) {
    h.api.setStatus({ selectionCount, edgeSelectionCount, busy: false });
    for (const button of buttons) {
      assert.equal(button.disabled, !allowed); assert.equal(button.getAttribute('aria-label'), label);
      if (allowed) assert.match(button.title, /Enter/);
    }
  }
  h.api.setStatus({ busy: true });
  for (const button of buttons) assert.equal(button.disabled, true);
  h.api.setStatus({ busy: false }); h.api.setCommandEnabled('inspectSelection', false);
  for (const button of buttons) assert.equal(button.disabled, true);
  h.api.setCommandEnabled('inspectSelection', true);
  const compact = buttons.find(button => h.node('ribbonCompact').contains(button));
  const expanded = buttons.find(button => button !== compact);
  assert.ok(compact); assert.ok(expanded);
  expanded.click(); h.api.setCollapsed(true); compact.click();
  assert.deepEqual(h.events.map(event => event.detail.command), ['inspectSelection', 'inspectSelection']);
  h.api.setStatus({ selectionCount: 2, edgeSelectionCount: 0 });
  for (const button of buttons) assert.equal(button.disabled, true, 'a stale command override cannot enable multiple objects');
});

test('the workspace-view menu remains reachable through ribbon collapse and graph busy states', () => {
  const h = harness(), trigger = h.node('btnWorkspaceView');
  assert.ok(trigger);
  assert.equal(trigger.hasAttribute('data-ribbon-command'), false,
    'view chrome belongs to the workspace shell rather than the graph command adapter');
  for (const collapsed of [false, true, false]) {
    h.api.setCollapsed(collapsed);
    h.api.setStatus({ busy: true, cameraReady: false, selectionCount: 0, edgeSelectionCount: 0 });
    assert.equal(h.node('btnWorkspaceView'), trigger, 'the same menu trigger survives the ribbon move');
    assert.equal(trigger.disabled, false, 'a pending graph operation does not disable workspace chrome');
    assert.equal(Boolean(trigger.closest('[hidden]')), false, 'focus mode must retain a visible way to change the workspace view');
    trigger.click();
  }
  assert.equal(h.events.length, 0, 'opening workspace views does not emit a graph editing command');
});

test('the horizontal rail follows the visible command row and releases the wheel at its edges', () => {
  const h = harness(), row = h.node('ribbonPanel-common'), compact = h.node('ribbonCompact');
  const rail = h.node('ribbonScroll');
  for (const [viewport, width, fullWidth] of [[row, 600, 1000], [compact, 600, 680]]) {
    viewport.clientWidth = width;
    viewport.scrollWidth = fullWidth;
    let x = 0;
    Object.defineProperty(viewport, 'scrollLeft', {
      get: () => x,
      set: value => { x = Math.max(0, Math.min(viewport.scrollWidth - viewport.clientWidth, value)); },
    });
  }
  h.api.activateTab('common');
  assert.equal(rail.hidden, false);
  assert.equal(rail.max, '400');
  assert.equal(rail.getAttribute('aria-controls'), row.id);
  const wheel = options => row.fire('wheel', { cancelable: true, deltaY: 3, deltaMode: 1, ...options });
  assert.ok(wheel().prevented);
  row.fire('scroll');
  assert.equal(rail.value, '48');
  for (const modifier of ['ctrlKey', 'metaKey', 'shiftKey', 'altKey']) {
    assert.ok(!wheel({ [modifier]: true }).prevented);
  }
  assert.ok(!wheel({ deltaX: 5 }).prevented);
  rail.value = rail.max; rail.fire('input');
  assert.equal(row.scrollLeft, 400);
  assert.ok(!wheel().prevented, 'already at the right edge');
  h.api.setCollapsed(true);
  assert.equal(rail.getAttribute('aria-controls'), compact.id);
  assert.equal(rail.max, '80');
  rail.fire('keydown', { key: 'ArrowRight' });
  assert.equal(compact.scrollLeft, 40);
  h.api.setCollapsed(false);
  assert.equal(rail.value, '400', 'the native scroller owns its position');
  rail.focus(); row.clientWidth = 1000; h.notifySlotResize();
  assert.equal(rail.hidden, true);
  assert.equal(h.doc.activeElement, h.node('ribbonTab-common'));
});

test('overflow rail floats over the command gutter without adding toolbar height', () => {
  const css = readFileSync(new URL('../static/style.css', import.meta.url), 'utf8');
  const rule = css.match(/#ribbonScroll \{([^}]*)\}/)[1];
  assert.match(rule, /position: absolute;/);
  assert.match(rule, /border: 0;/);
  assert.match(rule, /background: transparent;/);
  assert.doesNotMatch(css, /--ribbon-rail-height/);
  assert.match(css, /#ribbonScroll::-webkit-slider-runnable-track \{[^}]*background: transparent;/);
});

test('the header groups history only and leaves collapsing the ledger at the divider', () => {
  const h = harness(), quick = h.doc.querySelector('.ribbon-quick');
  assert.deepEqual(quick.querySelectorAll('button').map(button=>button.id), ['btnCanvasSave','btnUndo','btnRedo']);
  assert.equal(quick.getAttribute('role'),'toolbar');
  assert.equal(h.node('btnSidebarToggle').getAttribute('aria-controls'),'left');
  assert.equal(h.node('canvasActions').contains(h.node('btnClearGraph')),true);
  assert.equal(h.node('editorToolbar').contains(h.node('btnClearGraph')),false);
  assert.equal(h.node('labelFontSize').querySelectorAll('option').filter(option=>option.value==='13').length,1);
});

test('adaptive display keeps a single set of controls and switches their role at the available slot width', () => {
  const h = harness({slotWidth:1051}), currency = h.node('widthCurrency'), panel = h.node('ribbonWidthOptions');
  h.api.activateTab('trace'); currency.value='currency:USD'; currency.focus();
  h.resizeSlot(660);
  assert.equal(panel.hidden,true); assert.equal(panel.getAttribute('role'),'dialog');
  assert.equal(h.doc.activeElement,h.node('btnWidthActions'));
  h.node('btnWidthActions').click();assert.equal(panel.hidden,false);
  h.resizeSlot(1000);
  assert.equal(panel.hidden,false);assert.equal(panel.getAttribute('role'),'group');
  assert.equal(h.node('widthCurrency'),currency);assert.equal(currency.value,'currency:USD');
  assert.deepEqual(h.events,[]);
});

test('unavailable commands in named menus describe the missing selection and cannot execute', () => {
  const h = harness(), button=h.node('groupActions').querySelector('[data-ribbon-command="createGroup"]');
  h.api.setCommandEnabled('createGroup',false);
  assert.equal(button.getAttribute('aria-disabled'),'true');assert.match(button.getAttribute('aria-description'),/选择/);
  button.click();assert.equal(h.events.length,0);
  h.api.setCommandEnabled('createGroup',true);
  assert.equal(button.getAttribute('aria-disabled'),'false');button.click();
  assert.deepEqual(h.events.map(e=>e.detail.command),['createGroup']);
});

test('a failed refresh replaces progress and disables commands until the retry settles', () => {
  const h = harness();
  const command = name => h.doc.querySelectorAll('[data-ribbon-command="' + name + '"]');
  const selection = h.node('ribbonSelectionStatus');
  const reason = '刷新失败，请点击“查询”重试';
  // The adapter owns the two-node minimum, the ribbon owns its explanation.
  h.api.setCommandEnabled('alignLeft', false);
  h.api.setStatus({ selectionCount: 1, busy: true, cameraReady: true });
  assert.match(selection.textContent, /正在更新/);
  assert.equal(command('zoomIn')[0].getAttribute('aria-disabled'), 'false');
  h.api.setStatus({ busy: false, retryReason: reason, cameraReady: false });
  assert.equal(selection.textContent, '等待重试');
  assert.equal(selection.title, reason);
  assert.equal(h.node('btnCanvasSave').getAttribute('aria-description'), reason);
  for (const collapsed of [true, false]) {
    h.api.setCollapsed(collapsed);
    for (const node of command('inspectSelection')) {
      assert.equal(node.disabled, true);
      assert.equal(node.title, reason);
      node.fire('click');
    }
    for (const name of ['selectAll', 'alignLeft', 'zoomIn']) {
      for (const node of command(name)) {
        assert.ok(node.disabled || node.getAttribute('aria-disabled') === 'true');
        assert.equal(node.getAttribute('aria-description'), reason);
        node.fire('click');
      }
    }
    assert.equal(h.node('btnWorkspaceView').disabled, false);
    assert.equal(command('toggleSidebar')[0].disabled, false);
    assert.equal(h.events.length, 0);
  }
  h.api.setStatus({ busy: true, retryReason: '' });
  assert.match(selection.textContent, /正在更新/);
  assert.equal(command('inspectSelection')[0].disabled, true);
  h.api.setStatus({ busy: false, cameraReady: true });
  assert.equal(selection.textContent, '已选 1 个节点');
  assert.equal(selection.title, selection.textContent);
  assert.equal(h.node('btnCanvasSave').getAttribute('aria-description'), '');
  assert.equal(command('inspectSelection')[0].disabled, false);
  assert.match(command('inspectSelection')[0].title, /Enter/);
  assert.equal(command('zoomIn')[0].getAttribute('aria-disabled'), 'false');
  assert.doesNotMatch(command('zoomIn')[0].getAttribute('aria-description') || '', /重试/);
  assert.equal(command('alignLeft')[0].getAttribute('aria-description'), '至少选择两个账户');
});
