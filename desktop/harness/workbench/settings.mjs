// The Agent workbench's settings Host: the same Harness runtime, sandbox and offline policy as the case Hosts, with
// the settings bridge plugin added. It replaces the separate settings runtime while the workbench is in use, so the
// settings page shows and edits the Harness that conversations actually run on.
import {open, unlink} from 'node:fs/promises';
import path from 'node:path';
import {startHarnessSettings} from '../settings-service.mjs';

// A new settings profile starts with FundsTrace's defaults written into its user layer (still editable there):
// the code work view is off. A marker beside the profile (outside the sandbox's writable folders) records it once.
export async function seedDefaults(home, service) {
  const marker = path.join(home, 'fundstrace-defaults-v1');
  let handle;
  try { handle = await open(marker, 'wx', 0o600); } catch (error) { if (error?.code === 'EEXIST') return false; throw error; }
  try {
    const view = await service.read();
    const field = view?.fields?.developerTools;
    if (field && field.value !== false) await service.change({type: 'set', id: 'developerTools', value: false, revision: field.revision});
  } catch (error) {
    await handle.close(); handle = null;
    await unlink(marker).catch(() => {});
    throw error;
  } finally { await handle?.close(); }
  return true;
}

export function workbenchSettings({startHost, onChange}) {
  let opening, active, retired = false;
  async function launch() {
    if (retired) throw Error('Harness stopped');
    const controller = new AbortController();
    const host = await startHost({caseId: 'settings', caseKey: 'fundstrace-settings', identity: 'fundstrace-settings',
      role: 'settings', signal: controller.signal});
    if (retired) { await host.stop(); throw Error('Harness stopped'); }
    const service = startHarnessSettings({child: host.child});
    const stopWatching = service.subscribe(onChange);
    const record = {host, service};
    host.exited.then(() => { stopWatching(); service.close(); if (active === record) active = undefined; });
    active = record;
    await seedDefaults(path.dirname(host.work), service);
    return record;
  }
  async function get() {
    if (retired) throw Error('Harness stopped');
    if (active) return active;
    if (!opening) opening = launch().finally(() => { opening = undefined; });
    return opening;
  }
  return {
    async request(action, value, isCurrent) {
      if (!isCurrent()) throw Error('Settings client is no longer available');
      const {service} = await get();
      if (retired || !isCurrent()) throw Error('Settings client is no longer available');
      if (action === 'read') return service.read();
      if (action === 'change') return service.change(value);
      if (action === 'history') return service.history(value);
      throw Error('Unknown settings operation');
    },
    async dispose() {
      retired = true;
      await opening?.catch(() => {});
      const record = active;
      if (!record) return true;
      record.service.close();
      await record.host.stop();
      return true;
    },
  };
}
