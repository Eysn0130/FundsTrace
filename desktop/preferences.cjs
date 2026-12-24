'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { randomUUID } = require('node:crypto');
const { pageAllowed } = require('./host-policy.cjs');
const CHANNEL = 'funds-trace:preferences';
const DEFAULT_APPEARANCE = Object.freeze({ version: 1, theme: 'dark', accent: 'blue', translucency: false });
const labels = new Set(['money', 'time', 'summary', 'currency']);
const pinnableKinds = new Set(['word', 'excel', 'ppt', 'pdf', 'image', 'code', 'web', 'notes', 'browser', 'terminal', 'files']);
const keys = new Set(['fund_case', 'fund_edge_type', 'fund_show_ids', 'fund_show_photos', 'fund_edge_label', 'fund_edge_labels', 'fund_sidebar_width', 'fund_appearance', 'fund_minimap_expanded', 'fund_conversation_shortcuts', 'fund_case_file_pins', 'fund_last_canvas']);

function normalizeAppearance(parsed) {
  if (!parsed || Array.isArray(parsed) || Object.keys(parsed).sort().join() !== 'accent,theme,translucency,version'
      || parsed.version !== 1 || !['dark', 'light', 'system'].includes(parsed.theme)
      || !['blue', 'teal', 'violet', 'rose', 'amber'].includes(parsed.accent) || typeof parsed.translucency !== 'boolean') return null;
  return { version: 1, theme: parsed.theme, accent: parsed.accent, translucency: parsed.translucency };
}

function readAppearance(value) {
  if (typeof value !== 'string' || value.length > 256) return null;
  try { return normalizeAppearance(JSON.parse(value)); } catch { return null; }
}

function readWindowState(value) {
  try {
    const state = JSON.parse(value), bounds = state?.bounds;
    if (!bounds || typeof state.maximized !== 'boolean'
        || Object.keys(state).sort().join() !== 'bounds,maximized'
        || Object.keys(bounds).sort().join() !== 'height,width,x,y'
        || !['x', 'y', 'width', 'height'].every(key => Number.isSafeInteger(bounds[key]))
        || Math.abs(bounds.x) > 100000 || Math.abs(bounds.y) > 100000
        || bounds.width < 1 || bounds.width > 32768 || bounds.height < 1 || bounds.height > 32768) return null;
    return state;
  } catch { return null; }
}

// Window actions are a closed set; this preference cannot add commands or accelerators to Main.
function validConversationShortcuts(raw) {
  if (typeof raw !== 'string' || raw.length > 6144) return false;
  const record = value => value !== null && typeof value === 'object' && !Array.isArray(value);
  const keyCode = /^(?:Key[A-Z]|Digit[0-9]|F(?:[1-9]|1[0-9]|2[0-4])|Slash|Comma|Period|Backslash|Backquote|Minus|Equal|BracketLeft|BracketRight|Semicolon|Quote|Enter|Escape|Space|Tab|Backspace|Delete|Arrow(?:Up|Down|Left|Right))$/;
  try {
    const doc = JSON.parse(raw);
    if (!record(doc) || Object.keys(doc).sort().join() !== 'profiles,schemaVersion' || ![1,2].includes(doc.schemaVersion) || !record(doc.profiles)) return false;
    return Object.entries(doc.profiles).every(([profile, overrides]) => /^(?:web|desktop):(?:macos|windows|linux)$/.test(profile)
      && record(overrides) && Object.entries(overrides).every(([id,binding]) => {
        if (!['settings.open','sidebar.left.toggle','session.new','session.search'].includes(id)) return false;
        if (binding === null) return true;
        if (!record(binding) || !keyCode.test(binding.code) || typeof binding.code !== 'string' || !Array.isArray(binding.modifiers)) return false;
        if (!Object.keys(binding).every(k => ['code','secondCode','modifiers'].includes(k))) return false;
        if (Object.hasOwn(binding,'secondCode') && (doc.schemaVersion < 2 || typeof binding.secondCode !== 'string' || !keyCode.test(binding.secondCode) || binding.secondCode === binding.code)) return false;
        return binding.modifiers.length <= 5 && binding.modifiers.every(m => ['primary','control','alt','shift','meta'].includes(m));
      }));
  } catch { return false; }
}

function validPreference(key, value) {
  if (key === 'fund_conversation_shortcuts') return validConversationShortcuts(value);
  if (typeof value !== 'string' || value.length > 256) return false;
  switch (key) {
    case 'fund_appearance': return readAppearance(value) !== null;
    case 'fund_case': return /^[1-9]\d{0,18}$/.test(value);
    // The canvas each case last showed, as case:canvas pairs, most recent last. IDs only; the page checks them against the case.
    case 'fund_last_canvas': return /^[1-9]\d{0,18}:[1-9]\d{0,18}(?:,[1-9]\d{0,18}:[1-9]\d{0,18}){0,15}$/.test(value);
    case 'fund_edge_type': return ['line', 'polyline', 'quadratic'].includes(value);
    case 'fund_show_ids': case 'fund_show_photos': case 'fund_minimap_expanded': return value === '0' || value === '1';
    case 'fund_sidebar_width': return /^(0|[1-9]\d{0,2})$/.test(value) && Number(value) <= 760;
    // Main owns normal window bounds. This key is never exposed by preference IPC.
    case 'fund_window_state': return readWindowState(value) !== null;
    // Main owns the background model download switch; renderer IPC cannot read or write it.
    case 'fund_model_auto': return value === '0' || value === '1';
    // 本案文件 kinds pinned to the rail: at most four distinct known kinds, in pin order.
    case 'fund_case_file_pins':
      try { const items = JSON.parse(value); return Array.isArray(items) && items.length <= 4 && new Set(items).size === items.length && items.every(item => pinnableKinds.has(item)); }
      catch { return false; }
    case 'fund_edge_label': return labels.has(value) || value === 'all';
    case 'fund_edge_labels':
      try { const items = JSON.parse(value); return Array.isArray(items) && items.length >= 1 && items.length <= 4 && items.every(item => labels.has(item)) && new Set(items).size === items.length; }
      catch { return false; }
    default: return false;
  }
}

// Only presentation preferences enter this file. Sessions, tokens and case facts
// remain in their existing owners; renderer origins/ports may change each launch.
function preferenceStore(directory) {
  const file = path.join(directory, 'preferences.json');
  let values = {};
  try {
    if (fs.statSync(file).size <= 16384) {
      const saved = JSON.parse(fs.readFileSync(file, 'utf8'));
      if (saved && typeof saved === 'object' && !Array.isArray(saved))
        values = Object.fromEntries(Object.entries(saved).filter(([key, value]) => validPreference(key, value)));
    }
  } catch { /* Missing/invalid preferences use the normal UI defaults. */ }
  function save(next) {
    const temporary = path.join(directory, `preferences-${randomUUID()}.tmp`);
    try {
      fs.mkdirSync(directory, { recursive: true });
      fs.writeFileSync(temporary, JSON.stringify(next) + '\n', { mode: 0o600, flag: 'wx' });
      fs.renameSync(temporary, file);
      values = next;
      return true;
    } catch { return false; }
    finally { try { fs.unlinkSync(temporary); } catch { /* Already renamed. */ } }
  }
  return {
    getItem(key) { return Object.hasOwn(values, key) ? values[key] : null; },
    setItem(key, value) { return validPreference(key, value) && save({ ...values, [key]: value }); },
    removeItem(key) {
      // An unknown key must not grant a general-purpose persistence channel.
      if (!keys.has(key)) return false;
      const next = { ...values }; delete next[key]; return save(next);
    },
  };
}

function preferenceRequest(store, event, origin, owned, operation, key, value) {
  const sender = event.sender, frame = event.senderFrame;
  if (!sender || sender.isDestroyed() || !owned.has(sender.id) || !frame || frame !== sender.mainFrame || !pageAllowed(frame.url, origin)) return null;
  if (typeof key !== 'string' || !keys.has(key)) return null;
  if (operation === 'get') return store.getItem(key);
  if (key === 'fund_conversation_shortcuts') {
    return operation === 'compare-shortcuts' && Array.isArray(value) && value.length === 2
      && value[0] === store.getItem(key) && validConversationShortcuts(value[1]) && store.setItem(key, value[1]);
  }
  if (operation === 'change-appearance' && key === 'fund_appearance') {
    if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
    const fields = Object.keys(value);
    if (!fields.length || !fields.every(field => ['theme', 'accent', 'translucency'].includes(field))) return null;
    const current = readAppearance(store.getItem(key)) || DEFAULT_APPEARANCE;
    const merged = normalizeAppearance({ ...current, ...value });
    if (!merged) return null;
    const serialized = JSON.stringify(merged);
    return store.setItem(key, serialized) ? serialized : null;
  }
  if (operation === 'set') return validPreference(key, value) && store.setItem(key, value);
  if (operation === 'remove') return store.removeItem(key);
  return null;
}

module.exports = { CHANNEL, DEFAULT_APPEARANCE, validPreference, preferenceStore, preferenceRequest, readWindowState, readAppearance };
