'use strict';

const path = require('node:path');
const { pathToFileURL } = require('node:url');
const { randomUUID } = require('node:crypto');
const { HEADER, pageAllowed } = require('./host-policy.cjs');
const appearance = require('./appearance.cjs');

const CHANNEL = 'funds-trace:startup';
// Real startup milestones, in order; the curtain never shows invented progress.
const STAGES = Object.freeze(['backend', 'database', 'workbench', 'data']);
const WORKBENCH_CHANNEL = 'funds-trace:workbench';
const startupFile = path.join(__dirname, 'startup/index.html');
const startupUrl = pathToFileURL(startupFile).href;
const assetUrls = new Set(['startup/index.html', 'startup/style.css', 'startup/renderer.js', 'assets/icon.png']
  .map(name => pathToFileURL(path.join(__dirname, name)).href));

// The Agent's part of the startup page: the real step it is in and how far, from events Main sees itself (the
// runtime's unpack and check counts, Host phases, the conversation page loading) or the first window reports once
// each (its Session bound, the conversation's own input showing). The bar's position comes from the scale fixed
// when the runtime first reports (the first start after an install or upgrade unpacks and checks the tree; a normal
// start does not); nothing here moves with time. Every step has a limit, so the startup page always reaches an end.
const AGENT_KEYS = Object.freeze(['agent-unpack', 'agent-check', 'agent-settings', 'agent-host', 'agent-session', 'agent-failed']);
// Reason codes the startup page can name (no paths, no messages).
const AGENT_REASONS = Object.freeze(['tar_missing', 'disk_full', 'verify_failed', 'unpack_failed', 'path_too_long', 'data_unprotected', 'harness_start_failed',
  'session_failed', 'timeout']);
// Where each step sits on the bar. A normal start has the data line up to 0.85; the first start gives the Agent most
// of the bar, so minutes of unpacking keep moving.
const SCALES = Object.freeze({
  normal: Object.freeze({ unpack: [0.85, 0.85], check: [0.85, 0.85], settings: [0.85, 0.87], host: [0.87, 0.93], session: [0.93, 0.98] }),
  first: Object.freeze({ unpack: [0.30, 0.75], check: [0.75, 0.88], settings: [0.88, 0.90], host: [0.90, 0.96], session: [0.96, 0.99] }),
});
// The real events of a step, in order (host.mjs phase marks; a reused composition check skips the three CLI ones).
const HOST_PHASES = Object.freeze(['defaultDump', 'mergedDump', 'policyCheck', 'hostReady']);
const SESSION_EVENTS = Object.freeze(['page-loaded', 'session-bound', 'input-ready']);
const STEPS = Object.freeze(['unpack', 'check', 'settings', 'host', 'session']);
const LIMITS = Object.freeze({ idle: 120_000, uncounted: 600_000, settings: 180_000, host: 180_000, session: 120_000 });

const clamp = value => Math.max(0, Math.min(1, value));
const count = value => Number.isSafeInteger(value) && value >= 0 ? value : 0;

function agentStartup({ send, setTimer = setTimeout, clearTimer = clearTimeout } = {}) {
  let scale = null, step = 'unpack', fraction = 0, n, reason = null, finished = false, at = 0, timer = null, lastCount = '', hostReady = false, dataDone = false, settingsDone = false;
  let resolveDone;
  const done = new Promise(resolve => { resolveDone = resolve; });
  const hostSeen = new Set(), sessionSeen = new Set();
  function view() {
    if (reason) return { key: 'agent-failed', at, reason };
    const [from, to] = SCALES[scale || 'normal'][step];
    at = Math.max(at, from + (to - from) * clamp(fraction));
    return { key: 'agent-' + step, at, ...(n === undefined ? {} : { n }) };
  }
  const show = () => send?.(view(), scale);
  // A step without a real event within its limit ends the Agent's part as a timeout.
  function arm(name) {
    clearTimer(timer);
    timer = setTimer(() => fail('timeout'), LIMITS[name]);
    timer?.unref?.();
  }
  function end(value) {
    if (finished) return;
    finished = true; clearTimer(timer);
    resolveDone(value);
  }
  function enter(next) {
    if (finished || reason || STEPS.indexOf(next) < STEPS.indexOf(step)) return false;
    if (next !== step) { step = next; fraction = 0; n = undefined; }
    return true;
  }
  function fail(code) {
    if (finished || reason) return;
    reason = AGENT_REASONS.includes(code) ? code : 'harness_start_failed';
    show(); end({ ok: false, reason });
  }
  return {
    done,
    get scale() { return scale; },
    // The runtime's own state (runtime-unpack.cjs via Main's runtimeState): unpacking counts done/total, the full check
    // after a fresh unpack counts checked/checkTotal, ready hands over to the Host.
    runtime(state) {
      if (finished || reason || !state || typeof state.state !== 'string') return;
      if (state.state === 'failed') { fail(state.reason); return; }
      const done = count(state.done), total = count(state.total), checked = count(state.checked), checkTotal = count(state.checkTotal);
      if (scale === null && (state.state === 'preparing' || state.state === 'ready')) scale = state.state === 'preparing' && total > 0 && done < total ? 'first' : 'normal';
      // Ready: the tree's part is done; the settings Host (first install) or the case Host comes next, by their events.
      // Nothing is timed until the Host can start (Main says so): a slow data service is not the Agent's delay.
      // Once the data line is done the Host can start at once, so its limit runs from here.
      if (state.state === 'ready') {
        clearTimer(timer); timer = null;
        if (step === 'unpack' || step === 'check') { fraction = 1; n = scale === 'first' ? 99 : undefined; show(); }
        if (dataDone && !hostReady) arm('host');
        return;
      }
      if (state.state !== 'preparing') return;
      const key = [done, total, checked, checkTotal].join();
      // A full check without counts can take minutes on a slow machine: its own wider limit, the module's own failure first.
      if (key !== lastCount) { lastCount = key; arm(total > 0 && done >= total && !checkTotal ? 'uncounted' : 'idle'); }
      if (total > 0 && done < total) { if (enter('unpack')) { fraction = done / total; n = Math.min(99, Math.floor(done * 100 / total)); show(); } return; }
      if (scale === 'first' && enter('check')) {
        if (checkTotal > 0) { fraction = checked / checkTotal; n = Math.min(99, Math.floor(checked * 100 / checkTotal)); } else { fraction = 0; n = undefined; }
        show();
      }
    },
    // First install: the settings Host writes the defaults before a case Host can start.
    settings(event) {
      if (event === 'start' && enter('settings')) { arm('settings'); fraction = 0; show(); }
      else if (event === 'ready' && step === 'settings' && !reason) { settingsDone = true; fraction = 1; show(); }
    },
    // Main starts the Hosts (the data service is up): from now the Host's limit runs.
    hostStarting() { if (!finished && !reason && !hostReady && (step !== 'settings' || settingsDone)) arm('host'); },
    // The data line is done: the Session can come now, and something must be timed whatever has or has not been heard.
    dataLineDone() {
      if (finished || reason) return;
      dataDone = true;
      if (hostReady) arm('session'); else if (!timer) arm('host');
    },
    hostPhase(name) {
      const index = HOST_PHASES.indexOf(name === 'compositionReused' ? 'policyCheck' : name);
      if (index < 0 || !enter('host')) return;
      if (!hostSeen.size) arm('host');
      hostSeen.add(index);
      fraction = Math.max(fraction, (index + 1) / HOST_PHASES.length);
      if (name === 'hostReady') { hostReady = true; enter('session'); if (dataDone) arm('session'); else { clearTimer(timer); timer = null; } }
      show();
    },
    // Each Session event counts once and only forward: a later one implies the earlier ones (a frame load Main may have
    // missed), an earlier or repeated one changes nothing.
    session(name) {
      const index = SESSION_EVENTS.indexOf(name);
      if (index < 0 || index < sessionSeen.size || !enter('session')) return false;
      if (!sessionSeen.size || !timer) arm('session');
      for (let i = 0; i <= index; i++) sessionSeen.add(i);
      fraction = (index + 1) / SESSION_EVENTS.length;
      show();
      if (name === 'input-ready') end({ ok: true });
      return true;
    },
    fail,
    dispose() { clearTimer(timer); finished = true; },
  };
}

// A separate local-only renderer never receives the backend origin, token or case data.
function createStartup(win, { onFailure, contentInset = 0, focusContents = win.webContents, focusTop = 0, appearance: initialAppearance = appearance.DEFAULT }, { WebContentsView, session, ipcMain, setTimer = setTimeout, clearTimer = clearTimeout } = require('electron')) {
  let snapshot = appearance.resolveAppearance(initialAppearance);
  // Keep the EventEmitter reference before the native window can be destroyed.
  const contentView = win.contentView;
  const local = session.fromPartition(`funds-trace-startup-${randomUUID()}`, { cache: false });
  const view = new WebContentsView({ webPreferences: {
    preload: path.join(__dirname, 'startup/preload.cjs'), session: local,
    sandbox: true, contextIsolation: true, nodeIntegration: false, webSecurity: true,
    allowRunningInsecureContent: false, webviewTag: false, spellcheck: false,
    // Only this short-lived layer runs while occluded, so the fade can finish
    // and release its renderer even if the user switches to another app.
    backgroundThrottling: false,
    additionalArguments: [appearance.ARGUMENT + JSON.stringify(snapshot)],
  } });
  const contents = view.webContents;
  let disposed = false, finishing = false, finishTimer;
  let resolveFinished;
  const finished = new Promise(resolve => { resolveFinished = resolve; });
  const denyPermission = (_contents, _permission, callback) => callback(false);
  local.setPermissionRequestHandler(denyPermission);
  local.setPermissionCheckHandler(() => false);
  local.webRequest.onBeforeRequest((details, callback) => callback({
    cancel: disposed || details.webContentsId !== contents.id || !assetUrls.has(details.url),
  }));
  local.webRequest.onBeforeSendHeaders((details, callback) => {
    const headers = { ...details.requestHeaders };
    for (const key of Object.keys(headers)) if (key.toLowerCase() === HEADER.toLowerCase()) delete headers[key];
    callback({ requestHeaders: headers });
  });
  local.on('will-download', event => event.preventDefault());
  contents.on('will-navigate', event => event.preventDefault());
  contents.on('will-redirect', event => event.preventDefault());
  contents.on('will-attach-webview', event => event.preventDefault());
  contents.setWindowOpenHandler(() => ({ action: 'deny' }));
  contents.on('render-process-gone', () => { if (!disposed) onFailure(); });
  const sendAppearance = () => {
    if (!disposed && !contents.isDestroyed() && contents.getURL() === startupUrl) contents.send(appearance.CHANNEL, snapshot);
  };
  contents.on('did-finish-load', sendAppearance);

  function fit() {
    if (disposed || win.isDestroyed()) return;
    const { width, height } = win.getContentBounds();
    view.setBounds({ x: 0, y: contentInset, width, height: Math.max(0, height - contentInset) });
  }
  function dispose(completed = false) {
    if (disposed) return;
    disposed = true;
    clearTimer(finishTimer);
    ipcMain.removeListener(CHANNEL, onComplete);
    contents.removeListener('did-finish-load', sendAppearance);
    contents.removeListener('did-finish-load', sendStage);
    contents.removeListener('did-finish-load', sendAgent);
    contents.removeListener('before-mouse-event', passPointer);
    contents.removeListener('before-input-event', noteKeys);
    focusContents.removeListener?.('before-input-event', noteKeys);
    win.removeListener('resize', fit);
    win.removeListener('closed', onClosed);
    contentView.removeListener('bounds-changed', fit);
    if (!win.isDestroyed()) contentView.removeChildView(view);
    // Removing a child View does not destroy its renderer.
    if (!contents.isDestroyed()) contents.close();
    resolveFinished(completed);
  }
  const onClosed = () => dispose();
  // While the layer fades, the page under it is the one in use, and this layer only draws. The pointer reaches
  // the top view alone, so what arrives here is handed to that page at its own coordinates (focusTop is where it
  // begins in the window). Above it is the title bar, which stays this layer's drag region.
  // The native event carries neither the keys nor the buttons held, so both are kept here: without them a drag
  // reads as a hover and a Ctrl-click as a plain click.
  const BUTTONS = ['left', 'middle', 'right'], KEYS = ['shift', 'control', 'alt', 'meta'];
  const pressed = new Set();
  let keys = [];
  const noteKeys = (_event, input) => { keys = KEYS.filter(key => input?.[key] === true); };
  function passPointer(event, mouse) {
    if (disposed || !finishing || focusContents.isDestroyed()) return;
    const button = mouse.button ?? 'none';
    // A side button would arrive below as a left click.
    if (button !== 'none' && !BUTTONS.includes(button)) { event.preventDefault(); return; }
    const y = mouse.y + contentInset - focusTop;
    // A press that began on the page is followed to its release wherever that is, and the page always learns
    // that the pointer left it.
    if (y < 0 && !pressed.size && mouse.type !== 'mouseLeave') return;
    event.preventDefault();
    if (mouse.type === 'mouseDown') pressed.add(button);
    if (mouse.type === 'mouseUp') pressed.delete(button);
    focusContents.sendInputEvent({ ...mouse, y, modifiers: [...keys, ...BUTTONS.filter(held => pressed.has(held)).map(held => `${held}buttondown`)] });
    // A press lands on this layer's surface and would take the keyboard with it.
    if (mouse.type === 'mouseDown') focusContents.focus();
  }
  // The wheel does not pass through before-mouse-event, so the layer's own page reports it.
  function passWheel(wheel) {
    const values = [wheel?.x, wheel?.y, wheel?.deltaX, wheel?.deltaY];
    if (!values.every(Number.isFinite) || focusContents.isDestroyed()) return;
    const y = Math.round(wheel.y) + contentInset - focusTop;
    if (y < 0) return;
    focusContents.sendInputEvent({ type: 'mouseWheel', x: Math.round(wheel.x), y, deltaX: -wheel.deltaX, deltaY: -wheel.deltaY,
      canScroll: true, modifiers: ['shift', 'control', 'alt', 'meta'].filter(key => wheel[key] === true) });
  }
  function onComplete(event, action, detail) {
    if (disposed || !finishing || !['complete', 'wheel'].includes(action) || event.sender !== contents
        || event.senderFrame !== contents.mainFrame || event.senderFrame?.url !== startupUrl
        || contents.getURL() !== startupUrl) return;
    if (action === 'wheel') { passWheel(detail); return; }
    dispose(true);
    if (!win.isDestroyed() && !focusContents.isDestroyed()) focusContents.focus();
  }
  ipcMain.on(CHANNEL, onComplete);
  win.on('resize', fit);
  win.once('closed', onClosed);
  contentView.on('bounds-changed', fit);
  view.setBackgroundColor('rgba(0, 0, 0, 0)');
  contentView.addChildView(view);
  fit();
  const loaded = contents.loadFile(startupFile);
  let stageIndex = -1;
  const sendStage = () => {
    if (stageIndex >= 0 && !disposed && !finishing && !contents.isDestroyed() && contents.getURL() === startupUrl) contents.send(CHANNEL, STAGES[stageIndex]);
  };
  contents.on('did-finish-load', sendStage);
  // The Agent's part (agentStartup above): the scale of a first start, and its current real step and position.
  let scaleName = null, agentView = null;
  const sendAgent = () => {
    if (disposed || finishing || contents.isDestroyed() || contents.getURL() !== startupUrl) return;
    if (scaleName) contents.send(CHANNEL, { scale: scaleName });
    if (agentView) contents.send(CHANNEL, { agent: agentView });
  };
  contents.on('did-finish-load', sendAgent);
  return { loaded, finished, dispose,
    // A first start (the runtime unpacks and checks its tree) gives the Agent most of the bar.
    scale(name) {
      if (disposed || finishing || scaleName || name !== 'first') return false;
      scaleName = name; sendAgent(); return true;
    },
    // Only known steps and reasons, a position between 0 and 1 that never goes back, a whole percentage.
    agent(view) {
      if (disposed || finishing || !view || !AGENT_KEYS.includes(view.key) || typeof view.at !== 'number' || !(view.at >= 0 && view.at <= 1)
          || (agentView && view.at < agentView.at)) return false;
      if (view.n !== undefined && !(Number.isInteger(view.n) && view.n >= 0 && view.n <= 99)) return false;
      if ((view.key === 'agent-failed') !== AGENT_REASONS.includes(view.reason)) return false;
      agentView = Object.freeze({ key: view.key, at: view.at, ...(view.n === undefined ? {} : { n: view.n }),
        ...(view.key === 'agent-failed' ? { reason: view.reason } : {}) });
      sendAgent(); return true;
    },
    // Stages only move forward; a repeated or earlier stage is ignored.
    stage(name) {
      const index = STAGES.indexOf(name);
      if (disposed || finishing || index <= stageIndex) return false;
      stageIndex = index; sendStage(); return true;
    },
    setAppearance(value) {
      const next = appearance.readAppearance(JSON.stringify(value));
      if (disposed || !next || next.theme === 'system') return false;
      snapshot = next; sendAppearance(); return true;
    },
    finish() {
      if (disposed || finishing) return;
      finishing = true;
      finishTimer = setTimer(() => { dispose(); onFailure(); }, 10_000);
      finishTimer.unref?.();
      contents.on('before-mouse-event', passPointer);
      contents.on('before-input-event', noteKeys);
      focusContents.on?.('before-input-event', noteKeys);
      // The keyboard goes to the page from here on, not only once the fade has ended.
      if (!win.isDestroyed() && !focusContents.isDestroyed()) focusContents.focus();
      contents.send(CHANNEL, 'ready');
    },
  };
}

// The application's first case, graph and table must finish initializing. A health
// response or did-finish-load alone does not mean the workbench is usable.
function waitForWorkbench(win, origin, { ipcMain, contents = win.webContents, setTimer = setTimeout, clearTimer = clearTimeout } = require('electron')) {
  let settled = false, initialized = false, navigated = false, resolve;
  const ready = new Promise(yes => { resolve = yes; });
  function finish(value) {
    if (settled) return;
    settled = true;
    clearTimer(timer);
    ipcMain.removeListener(WORKBENCH_CHANNEL, onReady);
    win.removeListener('closed', onClosed);
    resolve(value);
  }
  const onClosed = () => finish(false);
  function onReady(event, phase) {
    if (event.sender !== contents || event.senderFrame !== contents.mainFrame
        || event.senderFrame?.url !== contents.getURL()
        || !pageAllowed(contents.getURL(), origin) || new URL(contents.getURL()).pathname !== '/') return;
    if (phase === 'ready') { initialized = true; if (navigated) finish(true); }
    else if (phase === 'failed') finish(false);
  }
  ipcMain.on(WORKBENCH_CHANNEL, onReady);
  win.once('closed', onClosed);
  const timer = setTimer(() => finish(false), 120_000);
  timer.unref?.();
  return { ready, dispose: () => finish(false), navigated() {
    navigated = true;
    if (initialized) finish(true);
  } };
}

module.exports = { STAGES, createStartup, waitForWorkbench, CHANNEL, WORKBENCH_CHANNEL,
  AGENT_KEYS, AGENT_REASONS, SCALES, HOST_PHASES, SESSION_EVENTS, LIMITS, agentStartup };
