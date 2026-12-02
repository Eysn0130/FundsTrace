(function (root) {
  'use strict';
  // Desktop-only rail entry for the Main-owned local model download. The bridge
  // carries fixed actions and a fixed snapshot; this view never sees paths or URLs.
  const bridge = root.FundsDesktopModels;
  if (!bridge || !root.customElements || root.customElements.get('funds-desktop-models')) return;
  const errors = { NETWORK: '下载失败', CHECKSUM: '校验未通过', ENOSPC: '磁盘空间不足', IO: '无法写入模型目录' };
  const notices = { IMPORTED: '已导入', IMPORT_MISMATCH: '文件校验未通过', IMPORT_UNKNOWN: '不是所需的模型文件', ENOSPC: '磁盘空间不足', IO: '导入失败' };
  const MEMORY_HINT = '建议 16 GB 内存';
  const percentOf = value => Math.floor(Math.max(0, Math.min(100, Number(value?.percent) || 0)));
  function describe(value) {
    switch (value.phase) {
      case 'downloading': return `下载中 ${percentOf(value)}%`;
      case 'paused': return `已暂停 ${percentOf(value)}%`;
      case 'verifying': return '校验中';
      case 'importing': return '导入中';
      case 'error': return errors[value.errorCode] || errors.NETWORK;
      default: return value.lowMemory ? MEMORY_HINT : '未下载';
    }
  }
  const primary = { downloading: ['暂停', 'pause'], paused: ['继续', 'start'], error: ['重试', 'start'], idle: ['下载', 'start'] };
  const commands = ['start', 'pause', 'import', 'setAuto'];
  root.customElements.define('funds-desktop-models', class extends HTMLElement {
    connectedCallback() {
      const doc = this.ownerDocument || document;
      const make = (tag, className, text) => {
        const element = doc.createElement(tag);
        if (className) element.className = className;
        if (text) element.textContent = text;
        return element;
      };
      this.button = make('button', 'funds-model-button'); this.button.type = 'button';
      this.button.setAttribute('aria-expanded', 'false');
      const ring = make('span', 'funds-model-ring'); ring.setAttribute('aria-hidden', 'true');
      this.button.append(ring);
      this.panel = make('div', 'funds-model-panel');
      this.panel.id = 'fundsModelPanel';
      this.panel.setAttribute('popover', 'auto'); this.panel.setAttribute('role', 'dialog');
      this.panel.setAttribute('aria-labelledby', 'fundsModelTitle');
      const title = make('p', 'funds-model-title', '本地模型'); title.id = 'fundsModelTitle';
      this.statusLine = make('p', 'funds-model-status');
      // Announce phase changes only; the progress element exposes the percentage.
      this.announcer = make('span', 'funds-model-sr'); this.announcer.setAttribute('role', 'status');
      this.progress = make('progress', 'funds-model-progress'); this.progress.max = 100;
      this.progress.setAttribute('aria-labelledby', 'fundsModelTitle');
      this.hint = make('p', 'funds-model-hint', MEMORY_HINT);
      this.notice = make('p', 'funds-model-notice');
      const actions = make('div', 'funds-model-actions');
      this.primary = make('button', 'btn small primary'); this.primary.type = 'button';
      this.importer = make('button', 'btn small', '离线导入'); this.importer.type = 'button';
      actions.append(this.primary, this.importer);
      this.autoRow = make('label', 'funds-model-auto');
      this.autoInput = make('input'); this.autoInput.type = 'checkbox'; this.autoInput.setAttribute('role', 'switch');
      this.autoRow.append(make('span', '', '自动下载'), this.autoInput);
      this.panel.append(title, this.statusLine, this.announcer, this.progress, this.hint, this.notice, actions, this.autoRow);
      this.replaceChildren(this.button, this.panel);
      // A native invoker gives toggle, light dismiss and focus return without script positioning.
      this.button.popoverTargetElement = this.panel;
      this.panel.addEventListener('toggle', event => this.button.setAttribute('aria-expanded', String(event.newState === 'open')));
      this.primary.addEventListener('click', () => this.run(this.primary.dataset.action));
      this.importer.addEventListener('click', () => this.run('import'));
      this.autoInput.addEventListener('change', () => this.run('setAuto', this.autoInput.checked === true));
      this.received = false;
      this.unsubscribe = bridge.subscribe(value => { this.received = true; this.render(value); });
      void Promise.resolve().then(() => bridge.state()).then(value => { if (!this.received) this.render(value); }).catch(() => this.render(null));
    }
    disconnectedCallback() { this.unsubscribe?.(); }
    async run(command, value) {
      if (!commands.includes(command) || typeof bridge[command] !== 'function' || this.pending) return;
      this.pending = true; this.render(this.state);
      try {
        const next = await bridge[command](value);
        if (next && typeof next === 'object') this.state = next;
      } catch (_) { /* Main reports failures through its next state. */ }
      finally { this.pending = false; this.render(this.state); }
    }
    render(value) {
      if (!this.isConnected) return;
      this.state = value;
      const visible = !!value && typeof value.phase === 'string' && !['unavailable', 'ready'].includes(value.phase);
      this.hidden = !visible;
      if (!visible) {
        try { this.panel.hidePopover?.(); } catch (_) { /* Already closed. */ }
        return;
      }
      const text = describe(value), action = primary[value.phase], percent = percentOf(value);
      this.button.dataset.phase = value.phase;
      this.button.dataset.attention = String(value.phase === 'error' || value.lowMemory === true);
      this.button.style.setProperty('--funds-model-progress', `${percent}%`);
      this.button.title = `本地模型 · ${text}`;
      this.button.setAttribute('aria-label', `本地模型 ${text}`);
      this.statusLine.textContent = text;
      const announcement = value.phase === 'downloading' ? '下载中' : value.phase === 'paused' ? '已暂停' : text;
      if (this.announcer.textContent !== announcement) this.announcer.textContent = announcement;
      this.progress.hidden = !['downloading', 'paused'].includes(value.phase);
      this.progress.value = percent;
      this.hint.hidden = value.lowMemory !== true || text === MEMORY_HINT;
      this.notice.textContent = notices[value.importCode] || '';
      this.notice.hidden = !this.notice.textContent;
      this.notice.dataset.tone = value.importCode === 'IMPORTED' ? 'success' : 'warning';
      this.primary.hidden = !action;
      if (action) { this.primary.textContent = action[0]; this.primary.dataset.action = action[1]; }
      this.primary.disabled = !!this.pending;
      this.importer.disabled = !!this.pending || ['verifying', 'importing'].includes(value.phase);
      // The memory floor disables automatic download, so its switch is not offered.
      this.autoRow.hidden = value.lowMemory === true;
      this.autoInput.checked = value.auto === true;
      this.autoInput.disabled = !!this.pending;
    }
  });
})(window);
