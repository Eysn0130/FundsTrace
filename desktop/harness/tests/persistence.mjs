// The installed app's case homes (synthetic data only): a case's conversations and files persist across Host starts
// in one registered home; a stopped Host leaves no copy of the model keys; a deleted case's home goes to the Recycle
// Bin (a stand-in folder here) without its rebuilt parts, and only once the case list confirms the deletion.
// Run: FT_HARNESS_STAGE=<stage> FT_HARNESS_NODE=<node 24.22.3> node desktop/harness/tests/persistence.mjs
import assert from 'node:assert/strict';
import {mkdir, mkdtemp, readFile, readdir, realpath, rename, rm, stat, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {prepareHosts, homeFor} from '../workbench/host.mjs';
import {workbenchSettings, SETTINGS_IDENTITY} from '../workbench/settings.mjs';
import {caseHomeName} from '../workbench/registry.mjs';

const root = await realpath(await mkdtemp(path.join(tmpdir(), 'fundstrace-persist-')));
const exists = file => stat(file).then(() => true, () => false);
let settings;
try {
  const settingsRoot = path.join(root, 'settings'), caseRoot = path.join(root, 'cases'), dataDir = path.join(root, 'data'), bin = path.join(root, 'bin');
  await Promise.all([settingsRoot, dataDir, bin].map(dir => mkdir(dir, {recursive: true})));
  const trashed = [];
  const trash = async file => { trashed.push(path.basename(file)); await rename(file, path.join(bin, path.basename(file))); };
  // As in the installed app: the local model through the data service's relay, on a new port at every start (a stand-in
  // address only; a Host does not call the model when it starts).
  let relayPort = 41000, relayModel = 'qwen35-9b';
  const localModel = async () => ({baseUrl: 'http://127.0.0.1:' + (relayPort++) + '/v1', model: relayModel, apiKey: 'synthetic-relay-key'});
  const prepare = () => prepareHosts({runtimeDir: process.env.FT_HARNESS_STAGE, nodePath: process.env.FT_HARNESS_NODE,
    settingsRoot, settingsProfile: () => settings.profile(), caseRoot, dataDir, trash, localModel});
  let startHost = await prepare();
  settings = workbenchSettings({startHost, settingsHome: homeFor(settingsRoot, SETTINGS_IDENTITY), idleMs: 600000});
  await settings.request('read', undefined, () => true);
  await writeFile(path.join(homeFor(settingsRoot, SETTINGS_IDENTITY), 'dsh', '.credentials.yaml'), 'refs:\n  SYNTHETIC_KEY: synthetic-not-a-key\n', {mode: 0o600});

  // As Main and the gateway do on a new user folder: clean-up first (nothing exists yet), then the start.
  await startHost.purge([{id: 1, created_at: '2026-12-01 08:00:00'}]);
  const caseKey = '1-2026-12-01 08:00:00', name = caseHomeName(caseKey), home = path.join(caseRoot, name);
  // Abort between copying settings and starting the Host, while the
  // composition is checked. A later open must not inherit any key copy.
  const cancelled = new AbortController();
  const placeholder = path.join(homeFor(settingsRoot, SETTINGS_IDENTITY), 'dsh', '.env');
  await writeFile(placeholder, 'SYNTHETIC_TEST_ONLY=1\n', {mode: 0o600});
  await assert.rejects(startHost({caseId:'1', caseKey, identity:caseKey, signal:cancelled.signal,
    onPhase: phase => { if (phase === 'defaultDump') cancelled.abort(); }}), {name:'AbortError'});
  assert.equal(cancelled.signal.aborted, true);
  for (const name of ['.env', '.credentials.yaml']) {
    assert.equal(await exists(path.join(home, 'dsh', name)), false);
    assert.equal(await exists(path.join(homeFor(settingsRoot, SETTINGS_IDENTITY), 'dsh', name)), true);
  }
  await rm(placeholder);
  let host = await startHost({caseId: '1', caseKey, identity: caseKey, signal: new AbortController().signal});
  assert.equal(path.dirname(host.work), home, 'the case home is named for its case incarnation');
  assert.equal(host.timings.reused, undefined, 'a first start runs the composition check');
  assert.ok(await exists(path.join(home, 'dsh', '.credentials.yaml')), 'a running Host has the keys');
  await writeFile(path.join(host.work, '合成小结.md'), '# synthetic\n');
  await host.stop();
  assert.equal(await exists(path.join(home, 'dsh', '.credentials.yaml')), false, 'a stopped Host leaves no copy of the keys');
  host = await startHost({caseId: '1', caseKey, identity: caseKey, signal: new AbortController().signal});
  assert.equal(await readFile(path.join(host.work, '合成小结.md'), 'utf8'), '# synthetic\n', 'files persist across starts');
  assert.equal(host.timings.reused, 1, 'a repeated start with the same inputs reuses the checked composition');
  assert.equal(host.timings.defaultDump, undefined, 'without running the CLI checks');
  // A changed settings profile is a new composition: checked again before the Host starts.
  await host.stop();
  const profileNote = path.join(homeFor(settingsRoot, SETTINGS_IDENTITY), 'dsh', 'profiles', 'web', 'synthetic-note.txt');
  await writeFile(profileNote, 'synthetic\n');
  host = await startHost({caseId: '1', caseKey, identity: caseKey, signal: new AbortController().signal});
  assert.equal(host.timings.reused, undefined, 'a changed profile is checked again');
  assert.ok(host.timings.defaultDump >= 0 && host.timings.mergedDump >= 0);
  await host.stop();
  await rm(profileNote);
  host = await startHost({caseId: '1', caseKey, identity: caseKey, signal: new AbortController().signal});
  assert.equal(host.timings.reused, undefined, 'and back again');
  // Upstream's home layer (DSH_HOME/cordis.patch.yml, kept in the case home) is part of the composition too.
  await host.stop();
  const homePatch = path.join(home, 'dsh', 'cordis.patch.yml');
  await writeFile(homePatch, '[]\n');
  host = await startHost({caseId: '1', caseKey, identity: caseKey, signal: new AbortController().signal});
  assert.equal(host.timings.reused, undefined, 'a changed home layer is checked again');
  await host.stop();
  host = await startHost({caseId: '1', caseKey, identity: caseKey, signal: new AbortController().signal});
  assert.equal(host.timings.reused, 1, 'and reused while it stays the same');
  await host.stop();
  await rm(homePatch);
  host = await startHost({caseId: '1', caseKey, identity: caseKey, signal: new AbortController().signal});
  assert.equal(host.timings.reused, undefined, 'its removal too');
  // A later start of the app: settings Host gone, everything prepared again, the relay on another port. The check is
  // reused (the relay's address is not part of it) and the Host gets this start's address.
  await host.stop();
  await settings.dispose();
  startHost = await prepare();
  settings = workbenchSettings({startHost, settingsHome: homeFor(settingsRoot, SETTINGS_IDENTITY), idleMs: 600000});
  // The settings Host runs again too (as when the settings page opens), on its own new relay port.
  await settings.request('read', undefined, () => true);
  host = await startHost({caseId: '1', caseKey, identity: caseKey, signal: new AbortController().signal});
  assert.equal(host.timings.reused, 1, 'a later start with the relay on a new port reuses the check');
  const written = await readFile(path.join(home, 'workbench.yml'), 'utf8');
  assert.ok(written.includes('"baseURL":"http://127.0.0.1:' + (relayPort - 1) + '/v1"') && !written.includes('FT_LOCAL_MODEL_ADDRESS'),
    'with this start\'s address');
  // Another model is another composition.
  await host.stop();
  relayModel = 'd1-2b';
  host = await startHost({caseId: '1', caseKey, identity: caseKey, signal: new AbortController().signal});
  assert.equal(host.timings.reused, undefined, 'another model is checked again');
  const registry = JSON.parse(await readFile(path.join(caseRoot, 'registry.json'), 'utf8'));
  assert.equal(registry.dataDir, dataDir);
  assert.equal(registry.homes[name].caseKey, caseKey);

  // While its Host runs, a deleted case's home stays; an unreadable or scoped list removes nothing either.
  await startHost.purge([{id: 2, created_at: 'x'}]);
  await startHost.purge(null);
  await startHost.purge([{id: 2, created_at: 'x', scoped_canvas_id: 3}]);
  assert.deepEqual(trashed, []);
  await host.stop();
  await startHost.purge([{id: 1, created_at: '2026-12-01 08:00:00'}]);
  assert.deepEqual(trashed, [], 'a live case keeps its home');
  await startHost.purge([{id: 2, created_at: 'x'}]);
  assert.deepEqual(trashed, [name], 'the deleted case\'s home goes to the Recycle Bin');
  const kept = await readdir(path.join(bin, name, 'workspace'));
  assert.deepEqual(kept, ['合成小结.md'], 'with its conversations and files');
  assert.equal(await exists(path.join(bin, name, 'dsh', 'profiles')), false, 'without the rebuilt profile copy');
  assert.equal(await exists(path.join(bin, name, 'composition-check.json')), false, 'or its composition check');
  assert.deepEqual(JSON.parse(await readFile(path.join(caseRoot, 'registry.json'), 'utf8')).homes, {});
  // Upgrade an explicitly selected local default. The same model name on another provider is the user's choice.
  relayModel = 'qwen35-9b';
  const upgrade = await prepareHosts({runtimeDir: process.env.FT_HARNESS_STAGE, nodePath: process.env.FT_HARNESS_NODE,
    temporaryRoot: root, localModel});
  const upgradedHome = homeFor(root, 'upgrade');
  const profile = path.join(upgradedHome, 'dsh', 'profiles', 'web', 'cordis.patch.yml');
  await mkdir(path.dirname(profile), {recursive: true});
  for (const [provider, model, follows] of [['fundstrace-local', 'qwen35-4b', true],
    ['other-provider', 'qwen35-4b', false], ['fundstrace-local', 'other-model', false]]) {
    const saved = '- id: "agent-default-model"\n  name: "@deepseek-ai/dsh-agent-default-model"\n  config:\n    provider: ' + provider + '\n    model: ' + model + '\n';
    await writeFile(profile, saved);
    const upgraded = await upgrade({caseId: '2', identity: 'upgrade', signal: new AbortController().signal});
    try {
      const overlay = await readFile(path.join(upgradedHome, 'workbench.yml'), 'utf8');
      assert.equal(overlay.includes('provider: fundstrace-local\n    model: qwen35-9b'), false);
      const written = await readFile(profile, 'utf8');
      if (follows) assert.match(written, /provider: fundstrace-local\n    model: qwen35-9b/);
      else assert.equal(written, saved);
    } finally { await upgraded.stop(); }
  }
  // Cold launch and a late relay honor both user layers, even with a cached composition.
  for (const withProfile of [false, true]) {
    const identity = withProfile ? 'both-layers' : 'home-layer';
    const directory = homeFor(root, identity), home = path.join(directory, 'dsh');
    const defaults = path.join(home, 'cordis.patch.yml');
    const profile = path.join(home, 'profiles', 'web', 'cordis.patch.yml');
    await mkdir(path.dirname(profile), {recursive:true});
    const choice = model => '- id: agent-default-model\n  name: "@deepseek-ai/dsh-agent-default-model"\n  config:\n    provider: other-provider\n    model: '+model+'\n';
    await writeFile(defaults, choice('explicit-home'));
    if (withProfile) await writeFile(profile, choice('explicit-profile'));
    for (let i = 0; i < 2; i++) {
      const entry = await upgrade({caseId:'2', identity, signal:new AbortController().signal});
      try {
        const overlay = await readFile(path.join(directory, 'workbench.yml'), 'utf8');
        assert.equal(overlay.includes('provider: fundstrace-local\n    model: qwen35-9b'), false);
        assert.equal(await readFile(defaults, 'utf8'), choice('explicit-home'));
        if (withProfile) assert.equal(await readFile(profile, 'utf8'), choice('explicit-profile'));
      } finally { await entry.stop(); }
    }
  }
  // The home layer overrides the profile. The profile editor cannot migrate a home-owned 4B default.
  const legacyHome = homeFor(root, 'old-home-layer'), legacyFile = path.join(legacyHome, 'dsh', 'cordis.patch.yml');
  const oldSelection = '- id: agent-default-model\n  name: "@deepseek-ai/dsh-agent-default-model"\n  config:\n    provider: fundstrace-local\n    model: qwen35-4b\n';
  await mkdir(path.dirname(legacyFile), {recursive:true});
  await writeFile(legacyFile, oldSelection);
  for (let i = 0; i < 2; i++) {
    const host = await upgrade({caseId:'2', identity:'old-home-layer', signal:new AbortController().signal});
    try {
      const overlay = await readFile(path.join(legacyHome, 'workbench.yml'), 'utf8');
      assert.ok(overlay.includes('provider: fundstrace-local\n    model: qwen35-9b'));
      assert.equal(await readFile(legacyFile, 'utf8'), oldSelection);
    } finally { await host.stop(); }
  }
  console.log('case homes: persist, drop keys on stop, go to the Recycle Bin only when confirmed deleted');
} finally {
  await settings?.dispose().catch(() => {});
  await rm(root, {recursive: true, force: true});
}
