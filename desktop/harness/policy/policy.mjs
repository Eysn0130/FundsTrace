import { createHash } from 'node:crypto';
import { createRequire } from 'node:module';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { isDeepStrictEqual } from 'node:util';

const version = '0.2.3-alpha.4';
// SHA-256 of the parsed, ordered web entry tree in the official npm release.
const defaultFingerprint = 'd0c364d68484e0703ee49180bfcc59395acf561f0855ed2320249a5fc2e9a48e';
const policyFingerprint = '6152b2cef7dbe04d331c6f79dc637717a3a9d2002fc685beec5ea9f1e28792c5';
export const syntheticProvider = 'fundstrace-synthetic';
export const localProvider = 'fundstrace-local';
// Creation mode (preset-cordis, plugin authoring and tool composition) is not offered; it is disabled below.
const presets = ['preset-standard', 'preset-ptc', 'preset-minimal'];

const disabledRows = [
  // The user's own terminal (terminal-controller, ui-sidebar-terminal) is mounted; Agent shells stay off below.
  'ui-sidebar-browser', 'tool-bash', 'tool-pwsh',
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
  return stringifyEntryYaml(patches);
}

/**
 * Check the entire effective --dump-config before starting the Host.
 * extraEntries contains complete appended entries from trusted local integration code.
 * syntheticModel is the explicit test-only model name for provider fundstrace-synthetic.
 */
// The settings page persists display language and theme in the profile's user layer.
// Only those two preference keys may differ from the pinned composition.
export function withoutDisplayPreferences(rows) {
  for (const row of rows) {
    if ((row.id !== 'locale' && row.id !== 'ui-theme') || row.config === undefined) continue;
    const {preference, ...rest} = row.config;
    if (preference !== undefined && typeof preference !== 'string') throw Error('Invalid display preference');
    if (Object.keys(rest).length) row.config = rest; else delete row.config;
  }
  return rows;
}

export async function verifyHarnessPolicy({runtimeDir, dump, extraEntries = [], syntheticModel, route}) {
  const {parseEntryYaml} = await codec(runtimeDir);
  const rows = withoutDisplayPreferences(parseEntryYaml(dump));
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
