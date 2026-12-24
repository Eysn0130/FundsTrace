'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const models = require('../models.cjs');

const flush = () => new Promise(resolve => setImmediate(resolve));
function fixture(initial) {
  class Element {
    constructor(tag) {
      this.tagName = tag; this.children = []; this.attributes = {}; this.listeners = {}; this.isConnected = true;
      this.properties = {}; this.style = { setProperty: (key, value) => { this.properties[key] = value; } };
    }
    append(...items) { this.children.push(...items); }
    replaceChildren(...items) { this.children = items; }
    setAttribute(key, value) { this.attributes[key] = String(value); }
    addEventListener(name, callback) { this.listeners[name] = callback; }
    click() { if (!this.disabled) this.listeners.click?.(); }
    hidePopover() { this.popoverOpen = false; }
    get dataset() { return this.data ||= {}; }
    set textContent(value) { this.text = value; this.children = []; }
    get textContent() { return (this.text || '') + this.children.map(child => child.textContent).join(''); }
    find(className) {
      if (String(this.className || '').split(' ').includes(className)) return this;
      for (const child of this.children) { const found = child.find?.(className); if (found) return found; }
      return null;
    }
  }
  const definitions = new Map(), calls = [];
  let notify, current = initial;
  const bridge = {
    state: async () => current,
    subscribe(callback) { notify = callback; return () => { notify = undefined; }; },
    start: async () => { calls.push(['start']); return { ...current, phase: 'downloading' }; },
    pause: async () => { calls.push(['pause']); return { ...current, phase: 'paused' }; },
    import: async () => { calls.push(['import']); return { ...current, phase: 'importing' }; },
    setAuto: async enabled => { calls.push(['setAuto', enabled]); return { ...current, auto: enabled }; },
  };
  const window = { FundsDesktopModels: bridge,
    customElements: { get: name => definitions.get(name), define: (name, value) => definitions.set(name, value) } };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../../static/desktop-models.js'), 'utf8'), {
    window, HTMLElement: Element, document: { createElement: tag => new Element(tag) },
  });
  const view = new (definitions.get('funds-desktop-models'))('funds-desktop-models');
  view.connectedCallback();
  const part = name => view.find(name);
  return { view, calls, bridge, part, emit: value => { current = value; notify?.(value); },
    button: view.children[0], panel: view.children[1] };
}
const base = { phase: 'idle', percent: 0, auto: true, errorCode: '', importCode: '', ready: 0, total: 3 };

test('the rail entry stays hidden outside the desktop or once every model is ready', async () => {
  const h = fixture({ ...base, phase: 'unavailable' }); await flush();
  assert.equal(h.view.hidden, true);
  h.emit({ ...base, phase: 'ready', percent: 100, ready: 3 });
  assert.equal(h.view.hidden, true);
  h.panel.popoverOpen = true;
  h.emit({ ...base, phase: 'downloading', percent: 12.7 });
  assert.equal(h.view.hidden, false);
  h.emit({ ...base, phase: 'ready', percent: 100, ready: 3 });
  assert.equal(h.panel.popoverOpen, false, 'a finished download closes its open panel');
  h.emit(null); assert.equal(h.view.hidden, true);
  assert.deepEqual(h.calls, [], 'rendering never starts a download');
});

test('the panel lists what is downloaded and how much in all', async () => {
  const files = models.loadManifest().files.map(({ name, bytes }) => ({ name, bytes }));
  const h = fixture({ ...base, files }); await flush();
  const list = h.part('funds-model-files');
  assert.equal(h.part('funds-model-status').textContent, '未下载');
  assert.deepEqual(list.children.map(child => child.textContent), [
    'd1-2B-Q4_K_M', '1.10 GB', 'vllm-d3-nano-Q8_0', '2.55 GB', 'Qwen3.5-9B-Q4_K_M', '5.68 GB',
    'Qwen3-Embedding-0.6B-Q8_0', '0.64 GB', '合计', '9.97 GB']);
  h.emit({ ...base, files, phase: 'error', errorCode: 'ENOSPC' });
  assert.equal(h.part('funds-model-status').textContent, '磁盘空间不足');
  assert.equal(list.hidden, false, 'with the size still in view');
  h.emit({ phase: 'unsupported' }); assert.equal(list.hidden, true);
});

test('progress, pause, continue, offline import and the automatic switch use only the fixed bridge actions', async () => {
  const h = fixture({ ...base, phase: 'downloading', percent: 41.9 }); await flush();
  assert.equal(h.view.hidden, false);
  assert.equal(h.button.popoverTargetElement, h.panel, 'the rail button is the native popover invoker');
  assert.equal(h.panel.attributes.popover, 'auto');
  assert.equal(h.button.dataset.phase, 'downloading');
  assert.equal(h.button.properties['--funds-model-progress'], '41%');
  assert.equal(h.part('funds-model-status').textContent, '下载中 41%');
  assert.equal(h.part('funds-model-progress').value, 41);
  assert.equal(h.part('funds-model-sr').textContent, '下载中', 'screen readers hear phase changes, not each percent');
  const primary = h.part('primary');
  assert.equal(primary.textContent, '暂停');
  primary.click(); await flush();
  assert.equal(primary.textContent, '继续');
  primary.click(); await flush();
  h.part('funds-model-auto').children[1].checked = false;
  h.part('funds-model-auto').children[1].listeners.change(); await flush();
  const importer = h.part('funds-model-actions').children[1];
  assert.equal(importer.textContent, '离线导入');
  importer.click(); await flush();
  assert.deepEqual(h.calls, [['pause'], ['start'], ['setAuto', false], ['import']]);
  assert.equal(importer.disabled, true, 'a running import cannot be started twice');
  h.emit({ ...base, phase: 'paused', percent: 41, importCode: 'IMPORT_MISMATCH' });
  assert.equal(h.part('funds-model-notice').textContent, '文件校验未通过');
  assert.equal(h.part('funds-model-notice').hidden, false);
  h.emit({ ...base, phase: 'paused', percent: 70, importCode: 'IMPORTED' });
  assert.equal(h.part('funds-model-notice').dataset.tone, 'success');
  h.emit({ ...base, phase: 'paused', percent: 80, importCode: 'IMPORT_PARTIAL' });
  assert.equal(h.part('funds-model-notice').textContent, '部分文件已导入');
  assert.equal(h.part('funds-model-notice').dataset.tone, 'warning');
});

test('below the memory floor the entry stays visible as a neutral, read-only explanation', async () => {
  const text = '本机内存不足 16 GB，智能判断（2+1）不启用。规则判不了的同笔记录会在金额右上角打小黄点，由你裁决。需 16 GB 内存才能智能判断。';
  const h = fixture({ phase: 'unsupported' }); await flush();
  assert.equal(h.view.hidden, false, 'an 8 GB machine still sees why smart review is off');
  assert.equal(h.button.popoverTargetElement, h.panel);
  assert.equal(h.button.dataset.attention, 'false', 'no warning dot');
  assert.equal(h.button.dataset.phase, 'unsupported');
  assert.match(h.button.attributes['aria-label'], /内存不足 16 GB.*智能判断不启用/);
  assert.equal(h.part('funds-model-status').textContent, text);
  for (const name of ['funds-model-actions', 'funds-model-auto', 'funds-model-progress', 'funds-model-notice'])
    assert.equal(h.part(name).hidden, true, `${name} is not offered`);
  h.part('primary').click(); h.part('funds-model-actions').children[1].click();
  h.part('funds-model-auto').children[1].listeners.change(); await flush();
  assert.deepEqual(h.calls, [], 'no bridge action can be sent from the explanation');
  h.emit({ ...base, phase: 'downloading', percent: 5 });
  assert.equal(h.part('funds-model-actions').hidden, false, 'a supported state restores the actions');
  assert.equal(h.part('funds-model-auto').hidden, false);
});

test('failures show one fixed reason and a retry, never Main error details', async () => {
  const h = fixture({ ...base, phase: 'error', errorCode: 'ENOSPC', percent: 20 }); await flush();
  assert.equal(h.part('funds-model-status').textContent, '磁盘空间不足');
  assert.equal(h.part('primary').textContent, '重试');
  assert.equal(h.button.dataset.attention, 'true');
  for (const [code, text] of [['NETWORK', '下载源均不可用，可离线导入'], ['CHECKSUM', '校验未通过'], ['IO', '无法写入模型目录'], ['C:\\Users\\x\\secret', '下载源均不可用，可离线导入']]) {
    h.emit({ ...base, phase: 'error', errorCode: code });
    assert.equal(h.part('funds-model-status').textContent, text);
  }
  h.emit({ ...base, phase: 'verifying', percent: 100 });
  assert.equal(h.part('primary').hidden, true);
  assert.equal(h.part('funds-model-progress').hidden, true);
});
