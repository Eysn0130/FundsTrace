// The Agent workbench's settings Host: the same Harness runtime and composition as the case Hosts, with the settings
// bridge plugin added. Its profile (upstream's user layer: plugins, providers, permission and every other setting)
// is what each case Host starts from, so the settings page edits what conversations actually run with.
import {access, cp, mkdir, open, readFile, rename, rm} from 'node:fs/promises';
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
    if (await exists(marker)) continue;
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
// Installed versions before 0.2.1 kept their settings Host (DeepSeek Harness 0.2.2-rc.5) in userData/agent-harness,
// laid out as upstream's home (dsh/profiles/web, dsh/.credentials.yaml and .env, agents). The first time the settings
// home is prepared, that user layer, keys and agents are carried over once; a settings home that already has a
// profile is never overwritten, and the old folder (with its old sessions) is left as it was. A choice already in the
// old layer (permission, session log) is the user's: FundsTrace's default for it is not written over it.
export const MIGRATION_MARKER = 'fundstrace-migrated-rc5';
const UNVERIFIED = 'fundstrace-migrated-rc5-unverified';
async function exists(file) {
  try { await access(file); return true; }
  catch (error) { if (error?.code === 'ENOENT') return false; throw error; }
}
export async function migrateLegacySettings({legacyHome, settingsHome}) {
  const marker = path.join(settingsHome, MIGRATION_MARKER);
  if (await exists(marker)) return 'done before';
  const source = path.join(legacyHome, 'dsh', 'profiles', 'web');
  const target = path.join(settingsHome, 'dsh', 'profiles', 'web');
  let result = 'nothing to carry over';
  if (await exists(target)) result = 'settings already present';
  else if (await exists(source)) {
    await mkdir(path.dirname(target), {recursive: true, mode: 0o700});
    const incoming = target + '.incoming';
    await rm(incoming, {recursive: true, force: true});
    await cp(source, incoming, {recursive: true, verbatimSymlinks: true});
    for (const name of ['.credentials.yaml', '.env']) {
      await cp(path.join(legacyHome, 'dsh', name), path.join(settingsHome, 'dsh', name), {force: false, errorOnExist: false}).catch(error => { if (error?.code !== 'ENOENT') throw error; });
    }
    await cp(path.join(legacyHome, 'agents'), path.join(settingsHome, 'agents'), {recursive: true, force: false, errorOnExist: false, verbatimSymlinks: true}).catch(error => { if (error?.code !== 'ENOENT') throw error; });
    // Earlier users keep the permission they had: FundsTrace's 完全权限 default is for new installs only. The session
    // log default (off) is skipped only when the old layer sets it explicitly.
    const patch = await readFile(path.join(incoming, 'cordis.patch.yml'), 'utf8').catch(error => {
      if (error?.code === 'ENOENT') return '';
      throw error;
    });
    const entry = id => (patch.split(/^(?=- )/m).find(block => new RegExp('^- id: ["\']?' + id + '["\']?\\s*$', 'm').test(block)) || '');
    const seeds = ['fundstrace-defaults-v2'];
    if (/^\s+enabled:\s*(true|false)\s*$/m.test(entry('session-log-deepseek'))) seeds.push('fundstrace-defaults-v3');
    for (const seed of seeds) await (await open(path.join(settingsHome, seed), 'a', 0o600)).close();
    // Until a settings Host has started on it, the carried-over layer is on trial (see workbenchSettings).
    await (await open(path.join(settingsHome, UNVERIFIED), 'a', 0o600)).close();
    await rename(incoming, target);
    result = 'carried over';
  }
  await mkdir(settingsHome, {recursive: true, mode: 0o700});
  await (await open(marker, 'a', 0o600)).close();
  return result;
}

const seededIn = async home => (await Promise.all(SEEDS.map(seed => exists(path.join(home, seed.marker))))).every(Boolean);

// The settings Host runs on demand: started by the settings page (or a case before the defaults exist) and stopped
// after it has been idle for idleMs. settingsHome is its home folder (homeFor in host.mjs, same identity).
export function workbenchSettings({startHost, onChange, settingsHome, idleMs = 120000}) {
  let opening, active, retired = false, controller, idle, busy = 0, stopping = null, inUse = 0, gate = Promise.resolve();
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
    // A failed start does not prove an invalid profile. Retry the same
    // user layer on the next request, preserving permission and log choices.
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
    await rm(path.join(settingsHome, UNVERIFIED), {force: true});
    active = record;
    return record;
  }
  async function get() {
    // A write to the profile from outside (exclusive) is let finish first.
    await gate;
    if (retired) throw Error('Harness stopped');
    if (active) return active;
    if (!opening) opening = launch().finally(() => { opening = undefined; });
    return opening;
  }
  async function using(work) {
    busy++;
    try {
      const record = await get();
      inUse++;
      try { return await work(record); } finally { inUse--; }
    } finally { busy--; arm(); }
  }
  return {
    // The profile a case Host starts from (the settings Host runs once first if the defaults are not written yet).
    // Whether the defaults are written (a first install's settings Host has not run yet otherwise).
    seeded: () => seededIn(settingsHome),
    async profile() {
      if (retired) throw Error('Harness stopped');
      // A settings Host still starting may be writing the defaults: wait for it.
      if (opening) await opening.catch(() => {});
      if (!await seededIn(settingsHome)) await using(async () => {});
      if (!await seededIn(settingsHome)) throw Error('Settings unavailable');
      return path.join(settingsHome, 'dsh', 'profiles', 'web');
    },
    // Run work while no settings Host has the profile open: a Host starting is waited for, requests under way
    // finish, a running Host is stopped (the next request starts a new one, on the profile as work left it).
    exclusive(work) {
      const run = gate.then(async () => {
        await new Promise(resolve => setImmediate(resolve));
        if (opening) await opening.catch(() => {});
        while (inUse) await new Promise(resolve => setTimeout(resolve, 50));
        if (stopping) await stopping;
        const record = active;
        if (record && !retired) {
          active = undefined;
          record.service.close();
          await record.host.stop().catch(() => {});
        }
        return work();
      });
      gate = run.catch(() => {});
      return run;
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
