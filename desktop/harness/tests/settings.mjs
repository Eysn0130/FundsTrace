// Settings regression on the staged runtime (synthetic data only): the settings Host writes FundsTrace's defaults
// once, a change made on the settings page survives a restart, and every case Host starts from that same profile
// (upstream's whole user layer), reading back the permission chosen there. Also: kept-off reporting stays off by
// default, and no token Main holds is visible in a Host's arguments or environment.
// Run: FT_HARNESS_STAGE=<stage> FT_HARNESS_NODE=<node 24.22.3> node desktop/harness/tests/settings.mjs
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {mkdir, mkdtemp, readFile, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {prepareHosts, homeFor} from '../workbench/host.mjs';
import {startHarnessSettings} from '../settings-service.mjs';
import {seedDefaults, workbenchSettings, SETTINGS_IDENTITY} from '../workbench/settings.mjs';

const root = await mkdtemp(path.join(tmpdir(), 'fundstrace-settings-'));
await mkdir(path.join(root, 'run'));
await mkdir(path.join(root, 'settings'));
let settings;
try {
  const settingsRoot = path.join(root, 'settings');
  const startHost = await prepareHosts({runtimeDir: process.env.FT_HARNESS_STAGE, nodePath: process.env.FT_HARNESS_NODE,
    temporaryRoot: path.join(root, 'run'), settingsRoot, settingsProfile: () => settings.profile()});
  settings = workbenchSettings({startHost, settingsHome: homeFor(settingsRoot, SETTINGS_IDENTITY), idleMs: 600000});
  const read = () => settings.request('read', undefined, () => true);
  const change = action => settings.request('change', action, () => true);

  // First run: defaults are seeded (完全权限, session logs off); upstream's whole settings are there.
  let view = await read();
  assert.equal(view.version, '0.2.3-alpha.4');
  assert.equal(view.fields.permission.value, 'danger-full-access', 'new conversations start with 完全权限 by default');
  assert.ok(view.fields.permission.options.some(o => o.value === 'workspace-write' && o.label === '案件内修改'));
  assert.equal(view.fields.sessionLog?.value, false, 'session logs are off until the user turns them on');
  assert.ok(view.presets.some(preset => preset.id === 'cordis'), 'creation mode is offered as upstream offers it');
  assert.notEqual(view.providersLocked, true, 'model providers can be added');
  await change({type: 'set', id: 'transcriptView', value: 'compact', revision: view.fields.transcriptView.revision});
  view = await read();
  await change({type: 'set', id: 'permission', value: 'read-only', revision: view.fields.permission.revision});
  await settings.dispose();

  // Restart: the user layer is kept and the defaults are not written again.
  settings = workbenchSettings({startHost, settingsHome: homeFor(settingsRoot, SETTINGS_IDENTITY), idleMs: 600000});
  view = await read();
  assert.equal(view.fields.transcriptView.value, 'compact', 'the setting survives a restart');
  assert.equal(view.fields.permission.value, 'read-only');

  // A key saved on the models page lives beside the profile (upstream's $DSH_HOME/.credentials.yaml); the user's agents
  // live in the settings home. Both reach every case (synthetic values).
  const settingsHome = homeFor(settingsRoot, SETTINGS_IDENTITY);
  await writeFile(path.join(settingsHome, 'dsh', '.credentials.yaml'), 'refs:\n  SYNTHETIC_PROVIDER_KEY: synthetic-not-a-key\n', {mode: 0o600});
  await mkdir(path.join(settingsHome, 'agents'), {recursive: true});
  await writeFile(path.join(settingsHome, 'agents', 'reviewer.md'), '# synthetic agent\n');
  // Case Hosts start from that profile: default permission read back as chosen, then 完全权限, then 案件内修改.
  const readBack = [];
  for (const value of [null, 'danger-full-access', 'workspace-write']) {
    if (value) { view = await read(); await change({type: 'set', id: 'permission', value, revision: view.fields.permission.revision, confirmed: true}); }
    const host = await startHost({caseId: '1', caseKey: '1', identity: 'case-1', signal: new AbortController().signal});
    readBack.push(host.readback.permission);
    assert.ok(host.readback.permissionOptions.includes('auto'));
    const copied = await readFile(path.join(path.dirname(host.work), 'dsh', 'profiles', 'web', 'cordis.patch.yml'), 'utf8');
    assert.match(copied, /transcriptView: compact/, 'the case Host carries the user layer');
    assert.match(copied, /id: session-log-deepseek[\s\S]*?enabled: false/, 'the case Host starts with session logs off');
    const caseHome = path.dirname(host.work);
    assert.match(await readFile(path.join(caseHome, 'dsh', '.credentials.yaml'), 'utf8'), /SYNTHETIC_PROVIDER_KEY/, 'saved keys reach the case');
    assert.equal(await readFile(path.join(caseHome, 'agents', 'reviewer.md'), 'utf8'), '# synthetic agent\n', 'the user\'s agents reach the case');
    // Neither Main's tokens nor the peer secret are in the Host's arguments or environment (what an Agent shell sees).
    const pid = host.pid;
    if (pid) {
      const visible = execFileSync('/bin/ps', ['-E', '-ww', '-o', 'command=', '-p', String(pid)], {encoding: 'utf8'});
      assert.ok(!visible.includes(host.peer), 'the peer secret is visible to the Host process');
      assert.ok(!/FT_HARNESS_TEST|FUNDS_TRACE_(TOKEN|BOOTSTRAP)/.test(visible));
    }
    await host.stop();
  }
  assert.deepEqual(readBack, ['read-only', 'danger-full-access', 'workspace-write']);
  console.log(JSON.stringify({permissionsReadBack: readBack, sessionLogDefault: false, tokensVisible: false}));
  console.log('settings regression passed');
} finally {
  await settings?.dispose();
  await rm(root, {recursive: true, force: true});
}
