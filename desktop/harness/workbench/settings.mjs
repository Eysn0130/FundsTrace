// The Agent workbench's settings Host: the same Harness runtime and composition as the case Hosts, with the settings
// bridge plugin added. Its profile (upstream's user layer: plugins, providers, permission and every other setting)
// is what each case Host starts from, so the settings page edits what conversations actually run with.
import {access, open} from 'node:fs/promises';
import path from 'node:path';
import {startHarnessSettings} from '../settings-service.mjs';

// FundsTrace's defaults, each written once into the settings profile's user layer (the user changes them there);
// a marker beside the profile records each one.
// v2: new conversations start with 完全权限. v3: session logs are not uploaded until the user turns them on.
const SEEDS = [
  {marker: 'fundstrace-defaults-v2', id: 'permission', value: 'danger-full-access', confirmed: true},
  {marker: 'fundstrace-defaults-v3', id: 'sessionLog', value: false},
];
export async function seedDefaults(home, service) {
  let seeded = false;
  for (const seed of SEEDS) {
    const marker = path.join(home, seed.marker);
    if (await access(marker).then(() => true, () => false)) continue;
    // The value first, read back; the marker only once it holds (a start interrupted in between seeds again).
    let field = (await service.read())?.fields?.[seed.id];
    if (!field) throw Error('Missing setting ' + seed.id);
    if (field.value !== seed.value) {
      await service.change({type: 'set', id: seed.id, value: seed.value, revision: field.revision, ...(seed.confirmed ? {confirmed: true} : {})});
      field = (await service.read())?.fields?.[seed.id];
      if (field?.value !== seed.value) throw Error('Setting not written: ' + seed.id);
    }
    const handle = await open(marker, 'a', 0o600);
    await handle.close();
    seeded = true;
  }
  return seeded;
}
const seededIn = async home => (await Promise.all(SEEDS.map(seed => access(path.join(home, seed.marker)).then(() => true, () => false)))).every(Boolean);

// The settings Host runs on demand: started by the settings page (or a case before the defaults exist) and stopped
// after it has been idle for idleMs. settingsHome is its home folder (homeFor in host.mjs, same identity).
export function workbenchSettings({startHost, onChange, settingsHome, idleMs = 120000}) {
  let opening, active, retired = false, controller, idle, busy = 0, stopping = null;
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
    const host = await startHost({caseId: 'settings', caseKey: 'fundstrace-settings', identity: SETTINGS_IDENTITY,
      role: 'settings', signal: controller.signal});
    if (retired) { await host.stop(); throw Error('Harness stopped'); }
    const service = startHarnessSettings({child: host.child});
    const record = {host, service};
    const stopWatching = service.subscribe(() => onChange?.());
    host.exited.then(() => { stopWatching(); service.close(); if (active === record) active = undefined; });
    // Defaults are in place before anyone sees this Host; a Host that could not seed them is not kept.
    try { await seedDefaults(path.dirname(host.work), service); }
    catch (error) { stopWatching(); service.close(); await host.stop(); throw error; }
    active = record;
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
    // The profile a case Host starts from (the settings Host runs once first if the defaults are not written yet).
    async profile() {
      if (retired) throw Error('Harness stopped');
      // A settings Host still starting may be writing the defaults: wait for it.
      if (opening) await opening.catch(() => {});
      if (!await seededIn(settingsHome)) await using(async () => {});
      if (!await seededIn(settingsHome)) throw Error('Settings unavailable');
      return path.join(settingsHome, 'dsh', 'profiles', 'web');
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
export const SETTINGS_IDENTITY = 'fundstrace-settings';
