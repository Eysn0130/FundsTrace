// Static loading and bundled panels can evaluate separate module copies in the same document.
const viewportKey = Symbol.for('fundstrace.feedback.viewport');

export function mountFeedbackViewport(document, store, { host = document.body, modalBlocked = false } = {}) {
  let viewport = document[viewportKey];
  if (!viewport) {
    viewport = createViewport(document);
    Object.defineProperty(document, viewportKey, { value: viewport, configurable: true });
  }
  return viewport.attach(store, host, modalBlocked);
}

function createViewport(document) {
  const window = document.defaultView;
  const sources = new Map();
  const hold = Symbol('feedback viewport');
  let row, hovered = false, modalSignal = false, suppressed = false;

  function element(tag, className) {
    const node = document.createElement(tag);
    node.className = className;
    return node;
  }

  const root = element('div', 'funds-feedback ff-root');
  const stack = element('div', 'ff-toast-stack');
  const popover = typeof stack.showPopover === 'function';
  if (popover) stack.setAttribute('popover', 'manual');
  stack.setAttribute('role', 'region');
  stack.setAttribute('aria-label', '操作提示');
  stack.hidden = true;
  const polite = element('div', 'ff-sr'), urgent = element('div', 'ff-sr');
  polite.setAttribute('aria-live', 'polite'); polite.setAttribute('aria-atomic', 'true');
  urgent.setAttribute('aria-live', 'assertive'); urgent.setAttribute('aria-atomic', 'true');
  root.append(stack, polite, urgent);

  const connected = node => node.isConnected && node.ownerDocument === document;

  function blocked() {
    if (document.hidden || [...sources.values()].some(source => [...source.mounts].some(mount => mount.blocked && connected(mount.host)))) return true;
    if (modalSignal && document.querySelector('dialog[open]')) return true;
    // The class also covers older non-native dialogs in the G6 workspace.
    try { if (document.querySelector('dialog:modal')) return true; }
    catch { if (document.querySelector('dialog[open]')) return true; }
    return [...document.querySelectorAll('.modal')].some(node => {
      if (!node.isConnected || node.hidden) return false;
      const style = window.getComputedStyle(node);
      return style.display !== 'none' && style.visibility !== 'hidden';
    });
  }

  function visible(show) {
    if (popover && !show && stack.matches(':popover-open')) stack.hidePopover();
    if (stack.hidden === show) stack.hidden = !show;
    if (popover && show && !stack.matches(':popover-open')) stack.showPopover();
  }

  function syncTimers(paused = blocked()) {
    for (const source of sources.values()) {
      if (!paused && row?.source === source && !row.leaving && !hovered && !stack.contains(document.activeElement)) source.store.resume(hold);
      else source.store.pause(hold);
    }
  }

  function announce(message = '', severity) {
    const normal = severity === 'error' ? '' : message, error = severity === 'error' ? message : '';
    if (polite.textContent !== normal) polite.textContent = normal;
    if (urgent.textContent !== error) urgent.textContent = error;
  }

  function removeRow() {
    if (!row) return;
    row.focusWatch.abort();
    row.node.remove();
    row = null;
    hovered = false;
    announce();
  }

  function expireRow() {
    const leaving = row;
    leaving.leaving = true;
    leaving.node.inert = true;
    leaving.node.dataset.leaving = '';
    announce();
    syncTimers();
    const animations = leaving.node.getAnimations?.({ subtree: true }) ?? [];
    function finish() {
      if (row !== leaving) return;
      removeRow();
      render();
    }
    if (animations.length) Promise.allSettled(animations.map(animation => animation.finished)).then(finish);
    else finish();
  }

  function current(entry) {
    if (sources.get(entry.source.store) !== entry.source) return false;
    return entry.item.scope === null || entry.source.store.snapshot().scope === entry.binding;
  }

  function makeRow(candidate) {
    const node = element('article', 'ff-toast');
    const title = element('span', 'ff-title');
    const action = element('button', 'ff-title ff-action');
    const close = element('button', 'ff-close');
    action.type = close.type = 'button';
    const svgNamespace = 'http://www.w3.org/2000/svg';
    const icon = document.createElementNS(svgNamespace, 'svg');
    icon.setAttribute('class', 'ff-icon');
    icon.setAttribute('viewBox', '0 0 24 24');
    icon.setAttribute('aria-hidden', 'true');
    const x = document.createElementNS(svgNamespace, 'path');
    x.setAttribute('d', 'M6 6l12 12M18 6L6 18');
    icon.append(x);
    close.append(icon); node.append(title, action, close);
    const entry = { ...candidate, node, title, action, close, focusWatch: new AbortController() };
    // A message can outlive its triggering control. Remember the actual last
    // focus, including the nested conversation editor, only while it is shown.
    function watchFocus(doc) {
      doc.addEventListener('focusout', event => {
        const target = event.target;
        if (!node.contains(target) && target !== doc.body && target.tagName !== 'IFRAME') entry.trigger = target;
      }, {capture:true, signal:entry.focusWatch.signal});
      for (const frame of doc.querySelectorAll('iframe')) {
        if (frame.contentDocument) watchFocus(frame.contentDocument);
      }
    }
    watchFocus(document);
    const usable = () => row === entry && connected(node) && !entry.leaving && !blocked() && current(entry);
    close.onmousedown = event => {
      if (event.button === 0) event.preventDefault();
    };
    close.onclick = () => {
      if (!usable()) return;
      const target = entry.trigger;
      if (node.contains(document.activeElement) && target?.isConnected &&
          target.ownerDocument?.defaultView?.top === window.top && !target.closest('[inert],[hidden]')) {
        target.focus({preventScroll:true});
      }
      entry.source.store.dismiss(entry.item.id);
    };
    action.onclick = () => {
      if (!usable() || !entry.item.actions.length) return;
      const failed = () => {
        if (current(entry)) entry.source.store.notify({ scope: entry.item.scope, severity: 'error',
          title: '操作未完成', detail: '请核对当前任务状态后再试。' });
      };
      try {
        const result = entry.source.store.runAction(entry.item.id, entry.item.actions[0].id);
        if (result && typeof result.then === 'function') result.catch(failed);
      } catch { failed(); }
    };
    stack.append(node);
    return entry;
  }

  function setText(node, text) {
    if (node.textContent !== text) node.textContent = text;
  }

  function updateRow(entry, item) {
    entry.item = item;
    const action = item.actions[0], title = item.title;
    entry.node.dataset.status = item.severity;
    entry.node.dataset.feedbackId = item.id;
    entry.node.title = [title, item.detail, action?.label].filter(Boolean).join('。');
    if (entry.title.hidden !== Boolean(action)) entry.title.hidden = Boolean(action);
    if (entry.action.hidden !== !action) entry.action.hidden = !action;
    setText(entry.title, action ? '' : title);
    setText(entry.action, action ? title : '');
    if (action) entry.action.setAttribute('aria-label', title + '，' + action.label);
    entry.close.setAttribute('aria-label', '关闭提示：' + title);
    entry.close.title = '关闭提示';
  }

  function nextCandidate() {
    let next = null;
    for (const source of sources.values()) {
      const { toasts, scope } = source.store.snapshot(), item = toasts[0];
      if (!item) continue;
      const mount = [...source.mounts].find(mount => connected(mount.host));
      if (!mount) continue;
      const candidate = { source, item, binding: scope, host: mount.host };
      if (row?.source === source && row.item.id === item.id) return candidate;
      if (!next || item.createdAt < next.item.createdAt) next = candidate;
    }
    return next;
  }

  function render() {
    const paused = blocked();
    suppressed = paused;
    // A binding revoked mid-fade leaves neither visible text nor an old live announcement.
    if (row && (!current(row) || !connected(root) || (paused && row.leaving))) removeRow();
    // Adopting a panel into another document must not transplant its case notices.
    if (root.ownerDocument !== document) document.adoptNode(root);
    if (root.inert !== paused) root.inert = paused;
    if (paused) {
      visible(false); announce();
      hovered = false;
      if (root.getAttribute('aria-hidden') !== 'true') root.setAttribute('aria-hidden', 'true');
      syncTimers(true);
      return;
    }
    if (root.getAttribute('aria-hidden') !== null) root.removeAttribute('aria-hidden');
    if (row?.leaving) return;
    const next = nextCandidate();
    if (row && (row.source !== next?.source || row.item.id !== next?.item.id)) {
      expireRow();
      return;
    }
    if (!next) {
      visible(false); syncTimers(false);
      return;
    }
    if (root.parentElement !== next.host) {
      visible(false); next.host.append(root);
    }
    row ??= makeRow(next);
    updateRow(row, next.item);
    visible(true);
    announce([next.item.title, next.item.detail, next.item.actions[0]?.label].filter(Boolean).join('。'), next.item.severity);
    syncTimers(false);
  }

  const enter = () => { hovered = true; syncTimers(); };
  const leave = () => { hovered = false; syncTimers(); };
  const localModal = event => {
    modalSignal = event.detail?.open === true;
    render();
  };
  stack.addEventListener('pointerenter', enter);
  stack.addEventListener('pointerleave', leave);
  stack.addEventListener('focusin', () => syncTimers());
  stack.addEventListener('focusout', () => queueMicrotask(syncTimers));
  document.addEventListener('visibilitychange', render);
  window.addEventListener('funds:feedback-modal', localModal);
  const observer = new window.MutationObserver(() => {
    const paused = blocked();
    const detached = !connected(root);
    if (suppressed !== paused || root.inert !== paused || root.ownerDocument !== document ||
        (detached && row) || (!paused && (!row || detached) && nextCandidate())) render();
  });
  observer.observe(document.body, { subtree: true, attributes: true, attributeFilter: ['open', 'style', 'hidden', 'inert'], childList: true });

  const viewport = {
    attach(store, host, modalBlocked) {
      let source = sources.get(store);
      if (!source) {
        store.pause(hold);
        source = { store, mounts: new Set(), unsubscribe: store.subscribe(render) };
        sources.set(store, source);
      }
      const mount = { host, blocked: modalBlocked };
      source.mounts.add(mount);
      if (!connected(root) && connected(host)) host.append(root);
      render();
      return {
        setModalBlocked(value) {
          if (!source.mounts.has(mount)) return;
          mount.blocked = value === true;
          render();
        },
        dispose() {
          if (!source.mounts.delete(mount)) return;
          if (!source.mounts.size) {
            source.unsubscribe();
            sources.delete(store);
            store.resume(hold);
          }
          if (sources.size) render();
          else {
            observer.disconnect();
            document.removeEventListener('visibilitychange', render);
            window.removeEventListener('funds:feedback-modal', localModal);
            root.remove();
            removeRow();
            if (document[viewportKey] === viewport) delete document[viewportKey];
          }
        },
      };
    },
  };
  return viewport;
}
