import { createHash } from 'node:crypto';
import { createRequire } from 'node:module';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { isDeepStrictEqual } from 'node:util';

const version = '0.2.3-alpha.4';
// SHA-256 of the parsed, ordered web entry tree in the official npm release.
const defaultFingerprint = 'd0c364d68484e0703ee49180bfcc59395acf561f0855ed2320249a5fc2e9a48e';
const policyFingerprint = '59ff02e8e610282dc1725dcf1e17bede8c39d67019cafe5b2702a535cd7c89d5';
export const syntheticProvider = 'fundstrace-synthetic';
export const localProvider = 'fundstrace-local';
// Creation mode (preset-cordis, plugin authoring and tool composition) is not offered; it is disabled below.
const presets = ['preset-standard', 'preset-ptc', 'preset-minimal'];

const disabledRows = [
  // The user's own terminal (terminal-controller, ui-sidebar-terminal) is mounted; Agent shells stay off below.
  'tool-bash', 'tool-pwsh',
  'tool-plugin-manager', 'plugin-recommendations',
  'client-ui-plugin-recommendations', 'creation-recommendations', 'client-ui-creation-recommendations',
  'cordis-host-runner', 'cordis-client-runner', 'ui-cordis',
  'deepseek-account', 'llm-deepseek-account', 'ui-settings-account', 'ui-account-notifications',
  'cli-account', 'mcp-account', 'ui-connector-account', 'remote-connection', 'mcp-manager', 'mcp-resources',
  'desktop-product-telemetry', 'product-analytics', 'session-telemetry-otel', 'session-log-deepseek',
  'ui-settings-session-log', 'plugin-package-inventory-deepseek', 'session-title-llm',
  'llm-deepseek', 'web-search-deepseek', 'web-deepseek-api', 'web-fetch-http', 'tool-web',
  'ui-settings-web-search', 'message-feedback', 'command-feedback', 'ui-message-feedback',
  // open-in-app would let any file (pages, scripts, terminal documents) reach an unsandboxed default application;
  // 本案文件's 在文件夹中显示 / 用其他应用打开 go through Main's own allow-list instead.
  'open-in-app', 'ui-open-in-app', 'ui-sidebar', 'authentication-token', 'office-kit', 'skill-office',
  'workspace-dependencies',
  // Creation mode and the subagent model picker page (subagents follow the Session's model).
  'preset-cordis', 'ui-settings-subagent'
];
const enabledRows = ['ui-sidebar-browser'];
const AUTO_REVIEW = "- insert:\n    - id: auto-review\n      name: '@deepseek-ai/dsh-experimental-auto-review'\n";
const restrictedPresetRows = new Set([
  'tool-bash', 'tool-pwsh', 'persistent-shell', 'pty', 'terminal-bash', 'persistent-bash', 'terminal-pwsh',
  'persistent-pwsh', 'tool-plugin-manager', 'tool-plugin-market', 'tool-cordis', 'tool-web', 'tool-schedule', 'tool-document'
]);

const fingerprint = value => createHash('sha256').update(JSON.stringify(value)).digest('hex');
async function codec(runtimeDir) {
  const fromRuntime = createRequire(path.join(path.resolve(runtimeDir), 'package.json'));
  const pkg = JSON.parse(readFileSync(fromRuntime.resolve('@deepseek-ai/dsh/package.json'), 'utf8'));
  if (pkg.version !== version) throw Error('Unexpected Harness package version');
  return import(pathToFileURL(fromRuntime.resolve('@deepseek-ai/cordis-plugin-include')).href);
}

function disablePresetTools(rows) {
  for (const row of rows) {
    if (restrictedPresetRows.has(row.id)) row.disabled = true;
    if (row.group === true) disablePresetTools(row.config);
  }
}

/** Build the CLI's final policy overlay from a fresh web --dump-default-config. */
export async function createHarnessPolicy({runtimeDir, dump}) {
  const {parseEntryYaml, stringifyEntryYaml} = await codec(runtimeDir);
  const rows = parseEntryYaml(dump);
  if (fingerprint(rows) !== defaultFingerprint) throw Error('Unrecognized Harness web bundle composition');
  const byId = new Map(rows.map(row => [row.id, row]));
  const patches = disabledRows.map(id => {
    const row = byId.get(id);
    if (!row) throw Error('Missing Harness capability ' + id);
    return {id, name: row.name, disabled: true};
  });
  // The user's built-in browser tab (client-only; no Host side). Its network is Main's: off by default, each site
  // confirmed natively, no FundsTrace headers, never the app or local addresses (desktop/host-policy.cjs).
  // Pinned on explicitly so an upstream default change cannot silently alter the composition.
  for (const id of enabledRows) {
    const row = byId.get(id);
    if (!row) throw Error('Missing Harness capability ' + id);
    patches.push({id, name: row.name, disabled: false});
  }
  for (const id of presets) {
    const {name, config} = byId.get(id);
    disablePresetTools(config.plugins);
    patches.push({id, name, config});
  }
  // Subagents may not pick their own (possibly external) model: the setting is pinned off.
  const subagent = byId.get('subagent-model-selection-settings');
  patches.push({id:subagent.id, name:subagent.name, config:{enabled:false, allowedModels:[]}});
  const runtime = byId.get('web-runtime');
  patches.push({id:runtime.id, name:runtime.name, config:{...runtime.config, openBrowser:false, printUrl:false}});
  // Upstream's optional 自动审查 preset, switched on with its own bundle patch (unchanged): the permission menu's fourth
  // entry, as in upstream's desktop app with the bundle enabled. It reviews with the conversation's own model.
  return stringifyEntryYaml(patches).trimEnd() + '\n' + AUTO_REVIEW;
}

/**
 * Check the entire effective --dump-config before starting the Host.
 * extraEntries contains complete appended entries from trusted local integration code.
 * syntheticModel is the explicit test-only model name for provider fundstrace-synthetic.
 */
// Settings the user may change (the settings page writes them into a profile's user layer). They are the only
// difference from the pinned composition a Host may carry: the settings Host checks their values against these
// domains; each case Host must carry exactly the values Main passed it (or none). The rest stays pinned.
const plain = value => typeof value === 'string' && value.length <= 256 && !/[\u0000-\u001F\u007F]/u.test(value);
const oneOf = (...values) => value => values.includes(value);
const between = (min, max) => value => Number.isInteger(value) && value >= min && value <= max;
export const USER_SETTINGS = Object.freeze({
  'ui-theme': {fontSize: between(10, 22), codeFontSize: between(10, 16), terminalFontSize: between(10, 20),
    textFontFamily: plain, codeFontFamily: plain, terminalFontFamily: plain, preference: oneOf('light', 'dark', 'system')},
  'locale': {preference: value => value === '' || (typeof value === 'string' && /^[a-z]{2,3}(-[A-Za-z0-9]{2,8})*$/.test(value))},
  'ui-chat': {transcriptView: oneOf('compact', 'standard', 'detailed', 'verbose'), collapseTiming: oneOf('completion', 'next-input'),
    foldedReplies: oneOf('all', 'final'), performanceUsage: oneOf('compact', 'detailed'), linkOpening: oneOf('sidebar', 'new-tab')},
  'ui-settings': {enabled: value => typeof value === 'boolean'},
  'permission': {defaultPreset: oneOf('read-only', 'workspace-write', 'danger-full-access')},
  'ui-conversation': {busyEnter: oneOf('queue', 'steer')},
  'agent-preset-registry': {selectedDefault: oneOf('standard', 'ptc', 'minimal')},
});

/**
 * Remove user settings from effective rows before the structural comparison.
 * expected undefined: check each value against its domain (the settings Host's own user layer).
 * expected object {rowId: {key: value}}: every carried value must equal Main's, and every expected one must be there.
 */
// Theme and language belong to the embedded conversation, which sets them at run time from FundsTrace; they are
// never carried by Main and are checked by domain in every Host.
const RUNTIME_OWNED = new Set(['ui-theme', 'locale']);
export function withoutUserSettings(rows, expected) {
  const seen = new Set();
  for (const row of rows) {
    const spec = Object.hasOwn(USER_SETTINGS, row.id) ? USER_SETTINGS[row.id] : undefined;
    const exact = expected !== undefined && !RUNTIME_OWNED.has(row.id);
    if (!spec || row.config === undefined) continue;
    if (!row.config || typeof row.config !== 'object' || Array.isArray(row.config)) throw Error('Invalid user setting row ' + row.id);
    const rest = {};
    for (const [key, value] of Object.entries(row.config)) {
      if (!Object.hasOwn(spec, key)) { rest[key] = value; continue; }
      if (!exact) { if (!spec[key](value)) throw Error('Invalid user setting ' + row.id + '.' + key); }
      else if (!Object.hasOwn(expected[row.id] || {}, key) || !isDeepStrictEqual(expected[row.id][key], value)) throw Error('Unexpected user setting ' + row.id + '.' + key);
      seen.add(row.id + '.' + key);
    }
    if (Object.keys(rest).length) row.config = rest; else delete row.config;
  }
  if (expected !== undefined) {
    for (const [id, values] of Object.entries(expected)) for (const key of Object.keys(values)) {
      if (!seen.has(id + '.' + key)) throw Error('Missing user setting ' + id + '.' + key);
    }
  }
  return rows;
}
export const withoutDisplayPreferences = rows => withoutUserSettings(rows);

/** Check Main's settings for case Hosts: known rows and keys, values inside their domains. */
export function checkedUserSettings(settings) {
  const out = {};
  for (const [id, values] of Object.entries(settings || {})) {
    const spec = Object.hasOwn(USER_SETTINGS, id) && !RUNTIME_OWNED.has(id) ? USER_SETTINGS[id] : undefined;
    if (!spec || !values || typeof values !== 'object') throw Error('Invalid user setting row ' + id);
    for (const [key, value] of Object.entries(values)) {
      if (!Object.hasOwn(spec, key) || !spec[key](value)) throw Error('Invalid user setting ' + id + '.' + key);
      (out[id] ||= {})[key] = value;
    }
  }
  return out;
}

/** Whole-row patch entries carrying user settings into a case Host (rows replace their config whole, so the
 *  pinned default config of each row is kept and the user values added to it). */
export async function userSettingsPatch({runtimeDir, dump, settings}) {
  const {parseEntryYaml, stringifyEntryYaml} = await codec(runtimeDir);
  const byId = new Map(parseEntryYaml(dump).map(row => [row.id, row]));
  const patches = Object.entries(checkedUserSettings(settings)).map(([id, values]) => {
    const row = byId.get(id);
    if (!row) throw Error('Missing Harness capability ' + id);
    return {id, name: row.name, config: {...(row.config || {}), ...values}};
  });
  return patches.length ? stringifyEntryYaml(patches) : '';
}

export async function verifyHarnessPolicy({runtimeDir, dump, extraEntries = [], syntheticModel, route, userSettings}) {
  const {parseEntryYaml} = await codec(runtimeDir);
  const rows = withoutUserSettings(parseEntryYaml(dump), userSettings === undefined ? undefined : checkedUserSettings(userSettings));
  if (!Array.isArray(rows) || rows.length < extraEntries.length) throw Error('Invalid effective web entry list');
  if (extraEntries.length) {
    const trailing = rows.splice(rows.length - extraEntries.length);
    const expected = extraEntries.map(entry => path.isAbsolute(entry.name)
      ? {...entry, name:pathToFileURL(entry.name).href} : entry);
    if (!isDeepStrictEqual(trailing, expected)) throw Error('Unexpected additional Harness plugins');
  }
  if (route !== undefined) {
    const row = rows.find(entry => entry.id === 'agent-default-model');
    if (route.provider !== localProvider || !isDeepStrictEqual(row?.config, route)) throw Error('Unexpected local default route');
    row.config = {provider:'deepseek-official', model:'deepseek-flash'};
  }
  if (syntheticModel !== undefined) {
    if (typeof syntheticModel !== 'string' || !syntheticModel) throw Error('Invalid synthetic model');
    const route = rows.find(row => row.id === 'agent-default-model');
    if (!isDeepStrictEqual(route?.config, {provider: syntheticProvider, model: syntheticModel})) {
      throw Error('Unexpected synthetic default route');
    }
    // Restore the pinned declaration for the structural comparison. Its adapter is disabled.
    route.config = {provider:'deepseek-official', model:'deepseek-flash'};
  }
  if (fingerprint(rows) !== policyFingerprint) throw Error('Effective web composition diverged from the pinned offline policy');
  return true;
}
