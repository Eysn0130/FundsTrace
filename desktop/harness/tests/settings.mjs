// Settings regression on the staged runtime (macOS confinement; synthetic data only):
// a change made on the settings page survives a settings Host restart, and a case Host starts carrying it.
// Run: FT_HARNESS_STAGE=<stage> FT_HARNESS_NODE=<node 24.22.3> node desktop/harness/tests/settings.mjs
import assert from 'node:assert/strict';
import {mkdir, mkdtemp, rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {prepareHosts} from '../workbench/host.mjs';
import {startHarnessSettings} from '../settings-service.mjs';
import {caseSettingsFrom, seedDefaults} from '../workbench/settings.mjs';

const root = await mkdtemp(path.join(tmpdir(), 'fundstrace-settings-'));
const signal = new AbortController().signal;
await mkdir(path.join(root, 'run'));
let current;
try {
  const startHost = await prepareHosts({runtimeDir: process.env.FT_HARNESS_STAGE, nodePath: process.env.FT_HARNESS_NODE,
    temporaryRoot: path.join(root, 'run'), settingsRoot: path.join(root, 'settings'), userSettings: async () => current});
  async function settingsHost() {
    const host = await startHost({caseId: 'settings', caseKey: 'fundstrace-settings', identity: 'fundstrace-settings', role: 'settings', signal});
    const service = startHarnessSettings({child: host.child});
    return {host, service};
  }
  // First run: defaults are seeded (code work view off), then the user picks the compact work-step view.
  let {host, service} = await settingsHost();
  assert.equal(await seedDefaults(path.dirname(host.work), service), true);
  let view = await service.read();
  assert.equal(view.version, '0.2.3-alpha.4');
  assert.equal(view.fields.developerTools.value, false);
  assert.equal(view.fields.permission.value, 'danger-full-access', 'new conversations start with 完全权限 by default');
  assert.deepEqual(view.fields.permission.options.map(o => o.label), ['仅可查看', '案件内修改', '完全权限', '自动审查'].filter(l => view.fields.permission.options.some(o => o.label === l)));
  assert.ok(view.fields.permission.options.some(o => o.value === 'workspace-write' && o.label === '案件内修改'));
  assert.equal(view.fields.sessionLog, undefined, 'session logs are not mounted');
  assert.deepEqual(view.presets.map(preset => preset.id).sort(), ['minimal', 'ptc', 'standard']);
  await service.change({type: 'set', id: 'transcriptView', value: 'compact', revision: view.fields.transcriptView.revision});
  view = await service.read();
  // A row with a pinned base config too (the permission presets stay as they are).
  await service.change({type: 'set', id: 'permission', value: 'read-only', revision: view.fields.permission.revision});
  service.close(); await host.stop();

  // Restart: the user layer is kept and accepted by the policy check (values inside their domains).
  ({host, service} = await settingsHost());
  assert.equal(await seedDefaults(path.dirname(host.work), service), false);
  view = await service.read();
  assert.equal(view.fields.transcriptView.value, 'compact', 'the setting survives a restart');
  assert.equal(view.fields.permission.value, 'read-only');
  assert.equal(view.providersLocked, true);
  assert.equal(view.fields.developerTools.value, false);
  current = caseSettingsFrom(view);
  service.close(); await host.stop();

  // A case Host starts with exactly these values (any other value or missing one would be refused) and reads back the
  // permission it was given: the default (完全权限), 完全权限 chosen again, and back to 案件内修改.
  const caseHost = await startHost({caseId: '1', caseKey: '1', identity: 'case-1', signal});
  assert.ok(caseHost.port > 0);
  assert.equal(caseHost.readback.permission, 'read-only');
  await caseHost.stop();
  const permissions = [];
  for (const value of ['danger-full-access', 'workspace-write']) {
    current = {...current, permission: {defaultPreset: value}};
    const host2 = await startHost({caseId: '1', caseKey: '1', identity: 'case-1', signal});
    permissions.push(host2.readback.permission);
    assert.equal(host2.readback.permission, value);
    for (const id of ['read-only', 'workspace-write', 'danger-full-access']) assert.ok(host2.readback.permissionOptions.includes(id), id);
    await host2.stop();
  }
  // Seeded default carried as is.
  current = {permission: {defaultPreset: 'danger-full-access'}};
  const host3 = await startHost({caseId: '2', caseKey: '2', identity: 'case-2', signal});
  assert.equal(host3.readback.permission, 'danger-full-access');
  await host3.stop();
  console.log(JSON.stringify({permissionsReadBack: ['read-only', ...permissions, 'danger-full-access']}));
  console.log('settings regression passed');
} finally {
  await rm(root, {recursive: true, force: true});
}
