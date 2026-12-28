'use strict';
const { contextBridge, ipcRenderer } = require('electron');
const channel = 'funds-trace:startup';
const listeners = new Set();
const stageListeners = new Set();
const STAGES = ['backend', 'database', 'workbench', 'data'];
// The Agent's part (desktop/startup.cjs AGENT_KEYS and AGENT_REASONS; a source test keeps them the same).
const AGENT_KEYS = ['agent-unpack', 'agent-check', 'agent-settings', 'agent-host', 'agent-session', 'agent-failed'];
const AGENT_REASONS = ['tar_missing', 'disk_full', 'verify_failed', 'unpack_failed', 'path_too_long', 'data_unprotected', 'harness_start_failed', 'session_failed', 'timeout'];
const scaleListeners = new Set(), agentListeners = new Set();
let scale = null, agent = null;
let stage = null;
let ready = false;
let completed = false;
const appearanceListeners = new Set();
let appearance = { version: 1, theme: 'dark', accent: 'blue', translucency: false };
function acceptAppearance(value) {
  if (!value || Object.keys(value).sort().join() !== 'accent,theme,translucency,version' || value.version !== 1
      || !['dark', 'light'].includes(value.theme) || !['blue', 'teal', 'violet', 'rose', 'amber'].includes(value.accent)
      || typeof value.translucency !== 'boolean') return;
  appearance = Object.freeze({ version: 1, theme: value.theme, accent: value.accent, translucency: value.translucency });
  for (const callback of appearanceListeners) { try { callback(appearance); } catch { /* Keep delivery independent. */ } }
}
try { const arg = process.argv?.find(value => value.startsWith('--funds-appearance=')); if (arg) acceptAppearance(JSON.parse(arg.slice('--funds-appearance='.length))); } catch { /* Normal dark defaults. */ }
ipcRenderer.on('funds-trace:appearance', (_event, value) => acceptAppearance(value));
// Buffer an early Main notification until the local document has subscribed.
function acceptAgent(value) {
  if (!value || typeof value !== 'object' || !AGENT_KEYS.includes(value.key) || typeof value.at !== 'number' || !(value.at >= 0 && value.at <= 1)
      || (agent && value.at < agent.at)) return null;
  if (value.n !== undefined && !(Number.isInteger(value.n) && value.n >= 0 && value.n <= 99)) return null;
  if ((value.key === 'agent-failed') !== AGENT_REASONS.includes(value.reason)) return null;
  return Object.freeze({ key: value.key, at: value.at, ...(value.n === undefined ? {} : { n: value.n }),
    ...(value.key === 'agent-failed' ? { reason: value.reason } : {}) });
}
ipcRenderer.on(channel, (_event, value) => {
  if (!ready && value && typeof value === 'object' && !Array.isArray(value)) {
    if (value.scale === 'first' && !scale) {
      scale = 'first';
      for (const callback of scaleListeners) { try { callback(scale); } catch { /* Keep delivery independent. */ } }
    } else if (value.agent) {
      const next = acceptAgent(value.agent);
      if (next) { agent = next; for (const callback of agentListeners) { try { callback(agent); } catch { /* Keep delivery independent. */ } } }
    }
    return;
  }
  if (!ready && STAGES.includes(value) && STAGES.indexOf(value) > STAGES.indexOf(stage)) {
    stage = value;
    for (const callback of stageListeners) { try { callback(stage); } catch { /* Keep delivery independent. */ } }
    return;
  }
  if (value !== 'ready' || ready) return;
  ready = true;
  for (const callback of listeners) callback();
});
// During the fade the page below is already in use; Main hands the wheel on to it.
globalThis.addEventListener?.('wheel', event => {
  if (!ready || completed || event.deltaMode !== 0) return;
  ipcRenderer.send(channel, 'wheel', { x: event.clientX, y: event.clientY, deltaX: event.deltaX, deltaY: event.deltaY,
    shift: event.shiftKey, control: event.ctrlKey, alt: event.altKey, meta: event.metaKey });
}, { passive: true });
contextBridge.exposeInMainWorld('FundsTraceStartup', Object.freeze({
  onAppearance: callback => {
    if (typeof callback !== 'function') return () => {};
    appearanceListeners.add(callback); callback(appearance);
    return () => appearanceListeners.delete(callback);
  },
  onStage: callback => {
    if (typeof callback !== 'function') return () => {};
    stageListeners.add(callback);
    if (stage) callback(stage);
    return () => stageListeners.delete(callback);
  },
  onScale: callback => {
    if (typeof callback !== 'function') return () => {};
    scaleListeners.add(callback);
    if (scale) callback(scale);
    return () => scaleListeners.delete(callback);
  },
  onAgent: callback => {
    if (typeof callback !== 'function') return () => {};
    agentListeners.add(callback);
    if (agent) callback(agent);
    return () => agentListeners.delete(callback);
  },
  onReady: callback => {
    if (typeof callback !== 'function') return () => {};
    listeners.add(callback);
    if (ready) callback();
    return () => listeners.delete(callback);
  },
  complete: () => {
    if (!ready || completed) return;
    completed = true;
    ipcRenderer.send(channel, 'complete');
  },
}));
