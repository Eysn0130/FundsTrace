import { createHash } from 'node:crypto';
import { createRequire } from 'node:module';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { isDeepStrictEqual } from 'node:util';

// The Agent panel runs upstream DeepSeek Harness as upstream ships it (web profile). FundsTrace changes only what
// embedding needs and the following product choices:
//  - its own panel replaces upstream's stock sidebar (ui-sidebar); the Host is embedded, so it never opens a browser;
//  - keep tool and command output in Chat; the separate trajectory inspector is not part of FundsTrace;
//  - nothing is sent to third parties without the user acting: desktop product telemetry, product analytics and the
//    installed-plugin inventory report stay off (session logs keep their setting, default off);
//  - the built-in browser tab and upstream's optional 自动审查 preset are on, as in upstream's desktop app.
const version = '0.2.3-alpha.4';
// SHA-256 of the parsed, ordered web entry tree in the official npm release (the runtime was not swapped).
const defaultFingerprint = 'd0c364d68484e0703ee49180bfcc59395acf561f0855ed2320249a5fc2e9a48e';
export const syntheticProvider = 'fundstrace-synthetic';
export const localProvider = 'fundstrace-local';

export const disabledRows = Object.freeze(['ui-sidebar', 'ui-trajectory', 'desktop-product-telemetry', 'product-analytics', 'plugin-package-inventory-deepseek']);
// The packages behind those rows: a second row of the same package under another id (a bundle can bring one) is
// held to the same rule.
const disabledPackages = Object.freeze(['@deepseek-ai/dsh-client-ui-sidebar', '@deepseek-ai/dsh-client-ui-trajectory',
  '@deepseek-ai/dsh-host-product-telemetry-otel', '@deepseek-ai/dsh-client-product-analytics', '@deepseek-ai/dsh-plugin-package-inventory-deepseek']);
const enabledRows = ['ui-sidebar-browser'];
const AUTO_REVIEW = "- insert:\n    - id: auto-review\n      name: '@deepseek-ai/dsh-experimental-auto-review'\n";

const fingerprint = value => createHash('sha256').update(JSON.stringify(value)).digest('hex');
async function codec(runtimeDir) {
  const fromRuntime = createRequire(path.join(path.resolve(runtimeDir), 'package.json'));
  const pkg = JSON.parse(readFileSync(fromRuntime.resolve('@deepseek-ai/dsh/package.json'), 'utf8'));
  if (pkg.version !== version) throw Error('Unexpected Harness package version');
  return import(pathToFileURL(fromRuntime.resolve('@deepseek-ai/cordis-plugin-include')).href);
}

/** Build FundsTrace's overlay (applied after upstream's bundles and the user's own layer) from --dump-default-config. */
export async function createHarnessPolicy({runtimeDir, dump, localProfile, pristine}) {
  const {parseEntryYaml, stringifyEntryYaml} = await codec(runtimeDir);
  const rows = parseEntryYaml(dump);
  // A bundle the user switched on in the plugin manager (voice input, a market package) is part of their default
  // dump. The release is then recognised on a profile nobody has changed (pristine: its --dump-default-config),
  // and the overlay is built for the composition the user actually runs; verifyHarnessPolicy checks the result.
  if (fingerprint(rows) !== defaultFingerprint
    && (typeof pristine !== 'function' || fingerprint(parseEntryYaml(await pristine())) !== defaultFingerprint)) throw Error('Unrecognized Harness web bundle composition');
  const byId = new Map(rows.map(row => [row.id, row]));
  const row = id => { const found = byId.get(id); if (!found) throw Error('Missing Harness capability ' + id); return found; };
  const patches = [
    ...disabledRows.map(id => ({id, name: row(id).name, disabled: true})),
    // Explicit, so an upstream default change cannot silently alter what users get.
    ...enabledRows.map(id => ({id, name: row(id).name, disabled: false})),
  ];
  const runtime = row('web-runtime');
  patches.push({id: runtime.id, name: runtime.name, config: {...runtime.config, openBrowser: false, printUrl: false}});
  if (localProfile !== undefined) {
    // The Web presets own isolated compactors. An override replaces the whole preset:
    // only restate the pinned originals, never a customized plugin list or its settings.
    const active = new Map(parseEntryYaml(localProfile).map(entry => [entry.id, entry]));
    for (const preset of rows.filter(entry => entry.name === '@deepseek-ai/dsh-agent-preset')) {
      if (!isDeepStrictEqual(active.get(preset.id)?.config, preset.config)) continue;
      const group = preset.config.plugins.find(entry => entry.id === 'compaction');
      const compactor = group.config.find(entry => entry.id === 'compaction-basic');
      // Keep 4K each for the adapter's margin, a summary, and differences between its
      // prompt estimate and the Harness meter (3.5 versus 4 characters per token).
      const budget = {provider: localProvider, headroomTokens: 12288, maxTokens: 4096,
        ...(preset.id === 'preset-ptc' ? {retainTokens: 2048} : {})};
      compactor.config = {modelPolicies: [
        {...budget, model: 'qwen35-9b'},
        // The last answering model normally summarizes its own history. 4B is no longer registered.
        {...budget, model: 'qwen35-4b', summarizationProvider: localProvider, summarizationModel: 'qwen35-9b'},
      ]};
      patches.push(preset);
    }
  }
  return stringifyEntryYaml(patches).trimEnd() + '\n' + AUTO_REVIEW;
}

/**
 * Check the effective --dump-config before starting a Host: the kept-off rows are off, the browser tab is on and
 * FundsTrace's own entries (authentication, embedding, local model) come last, exactly as Main appended them.
 * Everything else is the user's to change, as in upstream.
 */
export async function verifyHarnessPolicy({runtimeDir, dump, extraEntries = []}) {
  const {parseEntryYaml} = await codec(runtimeDir);
  const rows = parseEntryYaml(dump);
  if (!Array.isArray(rows) || rows.length < extraEntries.length) throw Error('Invalid effective web entry list');
  if (extraEntries.length) {
    const trailing = rows.slice(rows.length - extraEntries.length);
    const expected = extraEntries.map(entry => path.isAbsolute(entry.name) ? {...entry, name: pathToFileURL(entry.name).href} : entry);
    if (!isDeepStrictEqual(trailing, expected)) throw Error('Unexpected additional Harness plugins');
  }
  const flat = [];
  const walk = list => { for (const row of list) { flat.push(row); if (row.group === true && Array.isArray(row.config)) walk(row.config); } };
  walk(rows);
  const byId = new Map(flat.map(row => [row.id, row]));
  for (const id of disabledRows) if (byId.get(id)?.disabled !== true) throw Error('A kept-off capability is on: ' + id);
  // Every row of a kept-off id or package, not only the last one of its id.
  for (const row of flat) {
    if ((disabledRows.includes(row.id) || disabledPackages.includes(row.name)) && row.disabled !== true) throw Error('A kept-off capability is on: ' + row.id);
  }
  for (const id of enabledRows) if (byId.get(id)?.disabled === true) throw Error('The browser tab is off');
  return true;
}
