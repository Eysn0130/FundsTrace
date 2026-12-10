// The Agent workbench's settings Host: the same Harness runtime, sandbox and offline policy as the case Hosts, with
// the settings bridge plugin added. It replaces the separate settings runtime while the workbench is in use, so the
// settings page shows and edits the Harness that conversations actually run on.
import {randomUUID} from 'node:crypto';
import {open, readFile, rename, unlink, writeFile} from 'node:fs/promises';
import path from 'node:path';
import {startHarnessSettings} from '../settings-service.mjs';
import {checkedUserSettings} from '../policy/policy.mjs';

// FundsTrace's defaults, each written once into the settings profile's user layer (still editable there); a marker
// beside the profile (outside the sandbox's writable folders) records each one.
// v1: the code work view is off. v2: new conversations start with 完全权限, as upstream's menu offers it.
const SEEDS = [
  {marker: 'fundstrace-defaults-v1', id: 'developerTools', value: false},
  {marker: 'fundstrace-defaults-v2', id: 'permission', value: 'danger-full-access', confirmed: true},
];
export async function seedDefaults(home, service) {
  let seeded = false;
  for (const seed of SEEDS) {
    const marker = path.join(home, seed.marker);
    let handle;
    try { handle = await open(marker, 'wx', 0o600); } catch (error) { if (error?.code === 'EEXIST') continue; throw error; }
    try {
      const view = await service.read();
      const field = view?.fields?.[seed.id];
      if (field && field.value !== seed.value) await service.change({type: 'set', id: seed.id, value: seed.value, revision: field.revision,
        ...(seed.confirmed ? {confirmed: true} : {})});
      seeded = true;
    } catch (error) {
      await handle.close(); handle = null;
      await unlink(marker).catch(() => {});
      throw error;
    } finally { await handle?.close(); }
  }
  return seeded;
}

// Settings page fields carried into case Hosts, by Harness row and key (the interface language stays Chinese in
// the embedded conversation, and session logs are not mounted).
// Font sizes and families share their row with the theme, which the embedded conversation owns at run time, so
// they are not carried yet.
const CARRIED = {
  transcriptView: ['ui-chat', 'transcriptView'], collapseTiming: ['ui-chat', 'collapseTiming'], foldedReplies: ['ui-chat', 'foldedReplies'],
  performanceUsage: ['ui-chat', 'performanceUsage'], linkOpening: ['ui-chat', 'linkOpening'], developerTools: ['ui-settings', 'enabled'],
  permission: ['permission', 'defaultPreset'], busyAction: ['ui-conversation', 'busyEnter'], defaultPreset: ['agent-preset-registry', 'selectedDefault'],
};
export function caseSettingsFrom(view) {
  const out = {};
  for (const [field, [row, key]] of Object.entries(CARRIED)) {
    const value = view?.fields?.[field]?.value;
    // Empty font families mean "system default": leave the row's own default in place.
    if (value === undefined || value === '') continue;
    (out[row] ||= {})[key] = value;
  }
  return out;
}

// Case Hosts start from a Main-owned copy of the carried values (written beside the settings profile, outside every
// sandbox's writable folders), so opening a case does not wait for the settings Host. The copy is rewritten whenever
// the settings Host starts or reports a change; a missing or invalid copy falls back to the settings Host itself.
export async function readSnapshot(file) {
  if (!file) return null;
  try {
    const parsed = JSON.parse(await readFile(file, 'utf8'));
    if (parsed?.version !== 1) return null;
    const settings = checkedUserSettings(parsed.settings);
    // Only carried rows and keys.
    for (const [row, values] of Object.entries(settings)) for (const key of Object.keys(values)) {
      if (!Object.values(CARRIED).some(([r, k]) => r === row && k === key)) return null;
    }
    return settings;
  } catch { return null; }
}
export async function writeSnapshot(file, settings) {
  if (!file) return;
  const temp = file + '.' + randomUUID() + '.tmp';
  await writeFile(temp, JSON.stringify({version: 1, settings: checkedUserSettings(settings)}), {mode: 0o600});
  await rename(temp, file).catch(async error => { await unlink(temp).catch(() => {}); throw error; });
}

// The settings Host runs on demand: started by the settings page (or a case without a copy) and stopped after it has
// been idle for idleMs.
export function workbenchSettings({startHost, onChange, snapshotFile, idleMs = 120000}) {
  let opening, active, retired = false, controller, idle, busy = 0, stopping = null;
  // Copies are written one at a time, newest read last; a copy that cannot be brought up to date is removed, so the
  // next case asks the settings Host instead of using stale values.
  let writing = Promise.resolve();
  const refresh = record => (writing = writing.then(async () => {
    try { await writeSnapshot(snapshotFile, caseSettingsFrom(await record.service.read())); }
    catch (error) { console.error('[agent-workbench] settings copy not updated:', error?.message); await unlink(snapshotFile).catch(() => {}); }
  }));
  const arm = () => {
    clearTimeout(idle);
    idle = setTimeout(() => {
      const record = active;
      if (!record || busy || retired) return;
      active = undefined;
      record.service.close();
      // A new settings Host for the same profile starts only once this one has fully exited.
      stopping = record.host.stop().catch(() => {}).finally(() => { stopping = null; });
    }, idleMs);
    idle.unref?.();
  };
  async function launch() {
    if (stopping) await stopping;
    if (retired) throw Error('Harness stopped');
    controller = new AbortController();
    const host = await startHost({caseId: 'settings', caseKey: 'fundstrace-settings', identity: 'fundstrace-settings',
      role: 'settings', signal: controller.signal});
    if (retired) { await host.stop(); throw Error('Harness stopped'); }
    const service = startHarnessSettings({child: host.child});
    const record = {host, service};
    const stopWatching = service.subscribe(() => { void refresh(record).finally(() => onChange?.()); });
    host.exited.then(() => { stopWatching(); service.close(); if (active === record) active = undefined; });
    // Defaults are in place before the page sees this Host; a Host that could not seed them is not kept.
    try { await seedDefaults(path.dirname(host.work), service); }
    catch (error) { stopWatching(); service.close(); await host.stop(); throw error; }
    active = record;
    await refresh(record);
    return record;
  }
  async function get() {
    if (retired) throw Error('Harness stopped');
    if (active) return active;
    if (!opening) opening = launch().finally(() => { opening = undefined; });
    return opening;
  }
  async function using(work) {
    busy++;
    try { return await work(await get()); } finally { busy--; arm(); }
  }
  return {
    // Current values for a case Host about to start: the saved copy, or the settings Host when there is none.
    async caseSettings() {
      if (retired) throw Error('Harness stopped');
      const saved = await readSnapshot(snapshotFile);
      if (saved) return saved;
      return using(async ({service}) => {
        await writing;
        return caseSettingsFrom(await service.read());
      });
    },
    async request(action, value, isCurrent) {
      if (!isCurrent()) throw Error('Settings client is no longer available');
      return using(async ({service}) => {
        if (retired || !isCurrent()) throw Error('Settings client is no longer available');
        if (action === 'read') return service.read();
        if (action === 'change') return service.change(value);
        if (action === 'history') return service.history(value);
        throw Error('Unknown settings operation');
      });
    },
    async dispose() {
      retired = true;
      clearTimeout(idle);
      controller?.abort();
      await opening?.catch(() => {});
      await stopping;
      const record = active;
      if (!record) return true;
      record.service.close();
      await record.host.stop();
      return true;
    },
  };
}
