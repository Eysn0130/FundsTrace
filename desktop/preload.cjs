'use strict';
const { contextBridge, ipcRenderer, webFrame, webUtils } = require('electron');
const offsetArgument = '--funds-trace-content-offset=';
const contentOffset = typeof process === 'undefined' ? NaN : Number(
  process.argv?.find(argument => argument.startsWith(offsetArgument))?.slice(offsetArgument.length)
);
// The browser version retains its own brand; the desktop host already owns it.
window.addEventListener('DOMContentLoaded', () => {
  const root = document.documentElement;
  root.dataset.fundsDesktopShell = 'true';
  if (!Number.isInteger(contentOffset) || contentOffset <= 0) return;
  // The status surface uses window DIPs, while the business view may be zoomed.
  root.style.setProperty('--funds-window-content-offset', contentOffset + 'px');
  let previous;
  const syncZoom = () => {
    const zoom = webFrame.getZoomFactor();
    if (zoom !== previous) root.style.setProperty('--funds-window-page-zoom', String(zoom));
    previous = zoom;
  };
  syncZoom();
  window.addEventListener('resize', syncZoom);
}, { once: true });
// Readiness is a one-way signal from the initialized main workbench, with no data.
window.addEventListener('funds-trace:workbench', event => {
  if (event.detail === 'ready' || event.detail === 'failed') ipcRenderer.send('funds-trace:workbench', event.detail);
});
// The only local path comes from a genuine file granted by the OS picker
// or drop. Never accept a renderer-supplied path, or send this over IPC.
if (typeof process !== 'undefined' && process.isMainFrame && window.location?.pathname === '/'
    && window.location.protocol === 'http:' && window.location.hostname === '127.0.0.1') {
  const transfer = 'funds-trace:file-transfer';
  contextBridge.exposeInMainWorld('fundsTransfer', Object.freeze({
    previewPath(file) {
      if (!window.navigator.userActivation?.isActive || !webUtils || window.location.pathname !== '/' ||
          new URLSearchParams(window.location.search).get('page') !== 'transfer') return '';
      try {
        const local = webUtils.getPathForFile(file);
        if (!local || /[\u0000-\u001f\u007f]/.test(local)) return '';
        const name = process.platform === 'win32' ? local.replace(/\\/g, '/') : local;
        if (name.includes('\\') || !/^(?:\/(?!\/)|[A-Za-z]:\/)/.test(name)) return '';
        return name;
      } catch { return ''; }
    },
    profile: () => ipcRenderer.invoke(transfer, 'profile'),
    ready: () => ipcRenderer.invoke(transfer, 'ready'),
    send: input => {
      if (!window.navigator.userActivation?.isActive) {
        return Promise.resolve({ ok: false, code: 'DENIED', message: '请点击发送按钮确认发送。' });
      }
      if (!input || Object.keys(input).length !== 2 || typeof input.name !== 'string'
          || !(input.bytes instanceof ArrayBuffer) || !input.bytes.byteLength || input.bytes.byteLength > 80 * 1024 * 1024) {
        return Promise.resolve({ ok: false, code: 'INVALID', message: '请选择一份不超过 80 MiB 的非空文件。' });
      }
      return ipcRenderer.invoke(transfer, 'send', { name: input.name, bytes: input.bytes });
    },
    status: () => ipcRenderer.invoke(transfer, 'status'),
    revoke: () => ipcRenderer.invoke(transfer, 'revoke'),
    close: () => ipcRenderer.invoke(transfer, 'close'),
  }));
}
if (typeof process !== 'undefined' && process.argv?.includes('--fundstrace-agent-preview') && process.isMainFrame) {
  contextBridge.exposeInMainWorld('FundsAgentWorkbench', Object.freeze({
    open: caseId => ipcRenderer.invoke('fundstrace:agent-open', caseId),
    tools: () => ipcRenderer.invoke('fundstrace:agent-tools'),
    inspectBrowserPoint: request => ipcRenderer.invoke('fundstrace:browser-point', request),
    bindCanvas: selection => ipcRenderer.sendSync('fundstrace:agent-canvas', selection),
    revoke: () => ipcRenderer.sendSync('fundstrace:agent-revoke'),
  }));
}
const channel = 'funds-trace:preferences';
const appearanceChannel = 'funds-trace:appearance';
const appearanceListeners = new Set();
let lastAppearance;
ipcRenderer.on(appearanceChannel, (_event, change) => {
  if (!change || change.key !== 'fund_appearance' || typeof change.value !== 'string' || change.value.length > 256) return;
  lastAppearance = Object.freeze({ key: 'fund_appearance', value: change.value });
  for (const callback of appearanceListeners) { try { callback(lastAppearance); } catch { /* One subscriber cannot interrupt delivery. */ } }
});
const preferences = Object.freeze({
  compareAndSetShortcuts: (expected, value) => ipcRenderer.sendSync(
    channel, 'compare-shortcuts', 'fund_conversation_shortcuts', [expected, value]) === true,
  changeAppearance: fields => ipcRenderer.sendSync(channel, 'change-appearance', 'fund_appearance', fields),
  getItem: key => ipcRenderer.sendSync(channel, 'get', String(key)),
  setItem: (key, value) => {
    if (ipcRenderer.sendSync(channel, 'set', String(key), String(value)) !== true) throw new Error('偏好设置保存失败');
  },
  removeItem: key => {
    if (ipcRenderer.sendSync(channel, 'remove', String(key)) !== true) throw new Error('偏好设置保存失败');
  },
  subscribe: callback => {
    if (typeof callback !== 'function') return () => {};
    appearanceListeners.add(callback);
    if (lastAppearance) callback(lastAppearance);
    return () => appearanceListeners.delete(callback);
  },
});
contextBridge.exposeInMainWorld('FundsDesktopPreferences', preferences);
contextBridge.exposeInMainWorld('FundsPreferences', preferences);
const updateChannel = 'funds-trace:updates';
contextBridge.exposeInMainWorld('FundsDesktopUpdates', Object.freeze({
  state: () => ipcRenderer.invoke(updateChannel, 'state'),
  check: () => ipcRenderer.invoke(updateChannel, 'check'),
  download: () => ipcRenderer.invoke(updateChannel, 'download'),
  install: () => ipcRenderer.invoke(updateChannel, 'install'),
  subscribe: callback => {
    if (typeof callback !== 'function') return () => {};
    const listener = (_event, state) => callback(state);
    ipcRenderer.on(updateChannel, listener);
    return () => ipcRenderer.removeListener(updateChannel, listener);
  },
}));
// Fixed model actions only; Main chooses files and never returns paths or URLs.
const modelChannel = 'funds-trace:models';
contextBridge.exposeInMainWorld('FundsDesktopModels', Object.freeze({
  state: () => ipcRenderer.invoke(modelChannel, 'state'),
  start: () => ipcRenderer.invoke(modelChannel, 'start'),
  pause: () => ipcRenderer.invoke(modelChannel, 'pause'),
  import: () => ipcRenderer.invoke(modelChannel, 'import'),
  setAuto: enabled => ipcRenderer.invoke(modelChannel, enabled === true ? 'auto-on' : 'auto-off'),
  subscribe: callback => {
    if (typeof callback !== 'function') return () => {};
    const listener = (_event, state) => callback(state);
    ipcRenderer.on(modelChannel, listener);
    return () => ipcRenderer.removeListener(modelChannel, listener);
  },
}));
const sourceChannel = 'funds-trace:source-copy';
contextBridge.exposeInMainWorld('FundsDesktopSources', Object.freeze({
  prepare: ({ caseId, sourceId }) => ipcRenderer.invoke(sourceChannel, 'prepare', { caseId, sourceId }),
  perform: ({ ticket, action }) => ipcRenderer.invoke(sourceChannel, 'perform', { ticket, action }),
  release: ticket => ipcRenderer.invoke(sourceChannel, 'release', { ticket }),
}));
// App pages and exports that open their own window.
contextBridge.exposeInMainWorld('FundsDesktopPages', Object.freeze({ open: url => ipcRenderer.invoke('funds-trace:open-page', String(url)) }));
// The Agent panel's runtime: off, idle, preparing (done/total), ready or failed (a reason code). No paths.
const runtimeListeners = new Set();
ipcRenderer.on('funds-trace:runtime-state', (_event, state) => {
  if (!state || typeof state.state !== 'string') return;
  const copy = Object.freeze({ state: state.state, done: Number(state.done) || 0, total: Number(state.total) || 0,
    ...(Number(state.checkTotal) > 0 ? { checked: Number(state.checked) || 0, checkTotal: Number(state.checkTotal) } : {}),
    ...(typeof state.reason === 'string' ? { reason: state.reason } : {}) });
  for (const callback of runtimeListeners) { try { callback(copy); } catch { /* One subscriber cannot stop the others. */ } }
});
// The first window's conversation tells the startup page once it is bound and its own input shows (Main keeps only
// the first of each, and only while starting).
const STARTUP_EVENTS = ['session-bound', 'input-ready', 'failed', 'files-ready', 'files-failed'];
const STARTUP_REASONS = ['tar_missing', 'disk_full', 'verify_failed', 'unpack_failed', 'path_too_long', 'harness_start_failed', 'session_failed', 'timeout'];
contextBridge.exposeInMainWorld('FundsAgentStartup', Object.freeze({
  prewarm: typeof process !== 'undefined' && process.isMainFrame === true && process.argv?.includes('--fundstrace-startup-prewarm') === true,
  report: async (name, reason) => {
    if (!STARTUP_EVENTS.includes(name)) return false;
    const code = name === 'failed' ? (STARTUP_REASONS.includes(reason) ? reason : 'session_failed') : undefined;
    try { return await ipcRenderer.invoke('funds-trace:startup-agent', name, code) === true; }
    catch { return false; }
  },
}));
contextBridge.exposeInMainWorld('FundsRuntimeState', Object.freeze({
  get: () => ipcRenderer.invoke('funds-trace:runtime-state'),
  subscribe: callback => {
    if (typeof callback !== 'function') return () => {};
    runtimeListeners.add(callback);
    return () => runtimeListeners.delete(callback);
  },
}));
const harnessChannel = 'funds-trace:harness-settings';
contextBridge.exposeInMainWorld('FundsDesktopHarnessSettings', Object.freeze({
  read: () => ipcRenderer.invoke(harnessChannel, 'read'),
  change: action => ipcRenderer.invoke(harnessChannel, 'change', action),
  history: action => ipcRenderer.invoke(harnessChannel, 'history', action),
  subscribe: callback => {
    if (typeof callback !== 'function') return () => {};
    const listener = () => callback();
    ipcRenderer.on(harnessChannel, listener);
    return () => ipcRenderer.removeListener(harnessChannel, listener);
  },
}));
