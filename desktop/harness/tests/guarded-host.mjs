// The real Harness behind the data guard (Windows, synthetic data only): the settings, two cases and 终端 start as in
// the installed app, and what runs inside each reaches its own folder and nothing else of the app.
// Run: FT_HARNESS_STAGE=<stage> FT_HARNESS_NODE=<node 24.22.3> node desktop/harness/tests/guarded-host.mjs <agent-guard.exe>
import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import {mkdir, mkdtemp, readFile, realpath, rm, stat, symlink, writeFile} from 'node:fs/promises';
import path from 'node:path';
import {setTimeout as delay} from 'node:timers/promises';
import {fileURLToPath} from 'node:url';
import {dataGuard} from '../workbench/data-guard.mjs';
import {prepareHosts, homeFor} from '../workbench/host.mjs';
import {workbenchSettings, SETTINGS_IDENTITY} from '../workbench/settings.mjs';

const root = await realpath(await mkdtemp(path.join(process.env.LOCALAPPDATA, 'FundsTrace 守卫 ')));
const userData = path.join(root, 'userData'), dataDir = path.join(userData, 'data-v2'), settingsRoot = path.join(userData, 'agent-workbench-settings');
const caseRoot = path.join(userData, 'agent-workbench', 'cases-v2'), run = path.join(root, 'run'), original = path.join(dataDir, 'uploads', 'original.csv');
for (const folder of [path.dirname(original), settingsRoot, run]) await mkdir(folder, {recursive: true});
await writeFile(original, 'SYNTHETIC ORIGINAL');
const signal = new AbortController().signal;
let settings; const hosts = [];
try {
  // As one start of the app does it.
  const prepare = () => { const guard = dataGuard({exe: path.resolve(process.argv[2]), userData, dataDir, cases: caseRoot, speech: path.join(settingsRoot, 'speech-to-text')});
  return prepareHosts({runtimeDir: process.env.FT_HARNESS_STAGE, nodePath: process.env.FT_HARNESS_NODE, temporaryRoot: run, guard,
    caseRoot, dataDir, trash: async () => {}, settingsRoot, settingsProfile: () => settings.profile(),
    fixture: {model: 'stream-check', gateDir: run, overlay: '- id: agent-default-model\n  config:\n    provider: fundstrace-synthetic\n    model: stream-check\n', entries: [
      {id: 'fundstrace-synthetic', name: fileURLToPath(new URL('synthetic-model.mjs', import.meta.url))},
      {id: 'fundstrace-guard-probe', name: fileURLToPath(new URL('guard-probe.mjs', import.meta.url)), config: {original, caseRoot}}]}}); };
  let startHost = await prepare();
  settings = workbenchSettings({startHost: (...given) => startHost(...given), settingsHome: homeFor(settingsRoot, SETTINGS_IDENTITY), idleMs: 600000});
  await settings.request('read', undefined, () => true);
  const seen = async host => {
    const file = path.join(host.work, 'guard-probe.json');
    for (let turn = 0; turn < 100; turn++) { const text = await readFile(file, 'utf8').catch(() => ''); if (text.endsWith('\n')) return JSON.parse(text); await delay(200); }
    throw Error('The probe did not answer');
  };
  const first = await startHost({caseId: '1', caseKey: '1-a', identity: 'case-1', signal}); hosts.push(first);
  await writeFile(path.join(first.work, 'note.txt'), 'SYNTHETIC');
  const second = await startHost({caseId: '2', caseKey: '2-a', identity: 'case-2', signal}); hosts.push(second);
  const tools = await startHost({identity: 'tools-1', caseId: 'tools', role: 'tools', signal}); hosts.push(tools);
  const expected = {own: true, original: false, changed: false, listed: false, command: false, share: 'deny'};
  // The tools Host has no Agent, so nothing there asks before a tool.
  for (const host of hosts) assert.deepEqual(await seen(host), host === tools ? {...expected, share: 'accept'} : expected);
  // Still the app's own: it reads and changes what each wrote, and a second start finds the case's folder open again.
  assert.equal(await readFile(original, 'utf8'), 'SYNTHETIC ORIGINAL');
  await second.stop(); hosts.splice(1, 1);
  await rm(path.join(second.work, 'guard-probe.json'));
  // Links left under the names the app writes at a start are replaced, never followed.
  const home = path.dirname(second.work), planted = [path.join(home, 'dsh', 'AGENTS.md'), path.join(home, 'workbench.yml'), path.join(home, 'composition-check.json')];
  for (const file of planted) { await rm(file, {force: true}); await symlink(original, file, 'file'); }
  const again = await startHost({caseId: '2', caseKey: '2-a', identity: 'case-2', signal}); hosts.push(again);
  assert.deepEqual(await seen(again), expected);
  assert.equal(await readFile(original, 'utf8'), 'SYNTHETIC ORIGINAL');
  assert.ok(await stat(path.join(first.work, 'note.txt')));
  // The next start finds a folder in the second case that the user may only read, list included, as a program run by an
  // administrator leaves it: that case names it and stays off, the first one works without a way into it.
  await Promise.all(hosts.splice(0).map(host => host.stop()));
  const strange = path.join(second.work, '他人 文件夹'), held = path.join(strange, 'a.txt');
  await mkdir(strange); await writeFile(held, 'SYNTHETIC ORIGINAL');
  for (const [file, ...lists] of [[held, 'F', 'RX'], [strange, '(OI)(CI)F', '(OI)(CI)RX']]) for (const args of [['/inheritance:r', '/grant:r', '*S-1-1-0:' + lists[0]],
    ['/remove:g', spawnSync('whoami', {encoding: 'utf8'}).stdout.trim(), '*S-1-5-32-544', '*S-1-5-18'], ['/grant:r', '*S-1-1-0:' + lists[1], ...file === strange ? ['*S-1-3-4:(RC)'] : []]]) {
    const done = spawnSync('icacls', [file, ...args], {encoding: 'utf8'}); assert.equal(done.status, 0, done.stdout + done.stderr);
  }
  startHost = await prepare(); let told;
  await assert.rejects(startHost({caseId: '2', caseKey: '2-a', identity: 'case-2', signal}), error => { told = /“(.*)”/.exec(error.advice)?.[1]; return told?.endsWith(path.basename(strange)); });
  await rm(path.join(first.work, 'guard-probe.json'));
  const beside = await startHost({caseId: '1', caseKey: '1-a', identity: 'case-1', signal}); hosts.push(beside);
  assert.deepEqual(await seen(beside), expected);
  const out = path.join(root, 'out');
  assert.equal(spawnSync('cmd.exe', ['/d', '/s', '/c', `"move "${told}" "${out}""`], {windowsVerbatimArguments: true}).status, 0);
  spawnSync('icacls', [path.join(out, 'a.txt'), '/grant', '*S-1-1-0:F']); await rm(path.join(out, 'a.txt')); spawnSync('cmd.exe', ['/d', '/c', 'rd', out]);
  console.log('guarded Host test passed', JSON.stringify(again.timings));
} finally {
  await Promise.allSettled(hosts.map(host => host.stop()));
  await settings?.dispose();
  await rm(root, {recursive: true, force: true, maxRetries: 5}).catch(error => console.warn(error.message));
}
