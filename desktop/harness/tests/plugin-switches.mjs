// The panel's plugin page inside a case (synthetic data only): what it switches on or off is kept in the settings,
// so it holds after a restart and in every other case; a case with voice input on still starts; no other bundle
// is ever handed to upstream; settings no case can start on go back to the last ones one started
// with; the local speech model is kept once for all cases.
// Run: FT_HARNESS_STAGE=<stage> FT_HARNESS_NODE=<node 24.22.3> node desktop/harness/tests/plugin-switches.mjs
import assert from 'node:assert/strict';
import {mkdir, mkdtemp, readFile, realpath, rm, stat, symlink, truncate, writeFile} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {prepareHosts, homeFor} from '../workbench/host.mjs';
import {workbenchSettings, SETTINGS_IDENTITY} from '../workbench/settings.mjs';
import {caseHomeName} from '../workbench/registry.mjs';
import {goodSettings, keepGood, mergeBundles, mergePatch, restoreGood, speechAssets} from '../workbench/profile-sync.mjs';

// The merge itself: only switches travel, the settings' own later changes stay, kept-off rows are never carried.
{
  const base = '# layer\n- id: a\n  config:\n    x: 1\n- id: b\n  disabled: true\n';
  const settings = '# layer\n- id: a\n  config:\n    x: 2\n- id: b\n  disabled: true\n- id: s\n  disabled: true\n';
  assert.equal(mergePatch(base, base, settings), null);
  assert.equal(mergePatch(base, base + '- id: c\n  disabled: true\n', settings), settings + '- id: c\n  disabled: true\n', 'a switch set in the case');
  assert.equal(mergePatch(base, '# layer\n- id: a\n  config:\n    x: 1\n', settings),
    '# layer\n- id: a\n  config:\n    x: 2\n- id: s\n  disabled: true\n', 'a switch put back to its default');
  assert.equal(mergePatch(base, base.replace('disabled: true', 'disabled: false'), settings), settings.replace('- id: b\n  disabled: true', '- id: b\n  disabled: false'));
  // What is not a switch stays in the case: a model, a provider, a permission, an insert list.
  assert.equal(mergePatch(base, base.replace('x: 1', 'x: 9') + '- id: agent-default-model\n  config:\n    provider: remote\n- insert:\n    - id: p\n      name: q\n', settings), null);
  // A switch on a row that says more keeps the rest of the row as the settings have it.
  assert.equal(mergePatch(base, base.replace('- id: a\n', '- id: a\n  disabled: true\n'), settings), settings.replace('- id: a\n', '- id: a\n  disabled: true\n'));
  assert.equal(mergePatch(base.replace('- id: a\n', '- id: a\n  disabled: true\n'), base, settings.replace('- id: a\n', '- id: a\n  disabled: true\n')), settings);
  // The settings changed the same switch meanwhile: theirs stays.
  assert.equal(mergePatch(base, base.replace('disabled: true', 'disabled: false'), settings.replace('- id: b\n  disabled: true\n', '')), null);
  assert.equal(mergePatch(base, base + '- id: ui-trajectory\n  disabled: false\n', settings, ['ui-trajectory']), null);
  assert.equal(mergePatch('# c\n[]\n', '# c\n- id: c\n  disabled: true\n', '# c\n[]\n'), '# c\n- id: c\n  disabled: true\n');
  assert.equal(mergePatch('- id: c\n  disabled: true\n', '[]\n', '- id: c\n  disabled: true\n'), '[]\n');
  // Going back to the last good settings never overwrites ones changed since the refused start read them.
  const at = await mkdtemp(path.join(tmpdir(), 'fundstrace-good-')), layer = path.join(at, 'web');
  await mkdir(layer);
  const write = async (patch, bundles) => { await writeFile(path.join(layer, 'cordis.patch.yml'), patch); await writeFile(path.join(layer, 'package.json'), bundles); };
  await keepGood(layer, ['good', '{}']); await write('refused', '{}');
  assert.deepEqual(await goodSettings(layer, ['refused', '{}']), ['good', '{}']);
  assert.equal(await goodSettings(layer, ['good', '{}']), null);
  await write('newer', '{}'); await restoreGood(layer, ['good', '{}'], ['refused', '{}']);
  assert.equal(await readFile(path.join(layer, 'cordis.patch.yml'), 'utf8'), 'newer');
  await write('refused', '{}'); await restoreGood(layer, ['good', '{}'], ['refused', '{}']);
  assert.equal(await readFile(path.join(layer, 'cordis.patch.yml'), 'utf8'), 'good');
  assert.equal(await readFile(path.join(at, 'web.replaced', 'cordis.patch.yml'), 'utf8'), 'refused');
  await rm(at, {recursive: true});
  const manifest = bundles => JSON.stringify({name: 'p', dsh: {profile: {bundles}}}, undefined, 2) + '\n';
  const shipped = name => name !== 'elsewhere';
  assert.equal(mergeBundles(['a'], manifest(['a']), manifest(['a', 's']), shipped), null);
  assert.equal(mergeBundles(['a'], manifest(['a', 'v', 'elsewhere']), manifest(['a', 's']), shipped), manifest(['a', 's', 'v']));
  assert.equal(mergeBundles(['a', 'v'], manifest(['a']), manifest(['a', 'v', 's']), shipped), manifest(['a', 's']));
}

const VOICE = '@deepseek-ai/dsh-experimental-voice-input-bundle';
const root = await realpath(await mkdtemp(path.join(tmpdir(), 'fundstrace-switches-')));
const exists = file => stat(file).then(() => true, () => false);
let settings;
try {
  const settingsRoot = path.join(root, 'settings'), caseRoot = path.join(root, 'cases'), dataDir = path.join(root, 'data');
  await Promise.all([settingsRoot, dataDir].map(dir => mkdir(dir, {recursive: true})));
  const settingsHome = homeFor(settingsRoot, SETTINGS_IDENTITY), profile = path.join(settingsHome, 'dsh', 'profiles', 'web');
  const startHost = await prepareHosts({runtimeDir: process.env.FT_HARNESS_STAGE, nodePath: process.env.FT_HARNESS_NODE,
    settingsRoot, settingsProfile: () => settings.profile(), settingsQuiet: work => settings.exclusive(work), caseRoot, dataDir, trash: async () => {}});
  settings = workbenchSettings({startHost, settingsHome, idleMs: 600000});
  await settings.request('read', undefined, () => true);
  const keyOf = id => id + '-2026-12-01 08:00:00';
  const homeOf = id => path.join(caseRoot, caseHomeName(keyOf(id)));
  const start = id => startHost({caseId: id, caseKey: keyOf(id), identity: keyOf(id), signal: new AbortController().signal});
  const patchOf = folder => readFile(path.join(folder, 'cordis.patch.yml'), 'utf8');
  const bundlesOf = async folder => JSON.parse(await readFile(path.join(folder, 'package.json'), 'utf8')).dsh.profile.bundles;
  const caseProfile = id => path.join(homeOf(id), 'dsh', 'profiles', 'web');
  // As upstream's plugin manager writes them: a bundle into the profile's bundle list, a plugin's switch as a row.
  const switchBundle = async (folder, name) => {
    const file = path.join(folder, 'package.json'), manifest = JSON.parse(await readFile(file, 'utf8'));
    manifest.dsh.profile.bundles.push(name);
    await writeFile(file, JSON.stringify(manifest, undefined, 2) + '\n');
  };
  const switchOff = async (folder, id) => writeFile(path.join(folder, 'cordis.patch.yml'), await patchOf(folder) + '- id: ' + id + '\n  disabled: true\n');

  // Case 1 is open; the user turns voice input on and a plugin off in its panel, and a kept-off row on.
  let one = await start('1');
  await switchBundle(caseProfile('1'), VOICE);
  await switchOff(caseProfile('1'), 'session-title-llm');
  await writeFile(path.join(caseProfile('1'), 'cordis.patch.yml'), await patchOf(caseProfile('1')) + '- id: ui-trajectory\n  disabled: false\n');
  // The speech model finished downloading in case 1 (stand-ins of the pinned sizes: the real digest is what counts).
  const assets = await speechAssets(process.env.FT_HARNESS_STAGE);
  assert.equal(assets.length, 4, 'the runtime pins the speech files');
  const vad = assets.find(asset => asset.folder === 'silero'), tokens = assets.find(asset => asset.name === 'tokens.txt');
  const speechIn = (folder, asset) => path.join(folder, 'sensevoice', 'models', asset.folder, asset.name);
  const ownSpeech = (id, asset) => speechIn(path.join(homeOf(id), 'dsh', 'speech-to-text'), asset);
  for (const asset of [vad, tokens]) {
    await mkdir(path.dirname(ownSpeech('1', asset)), {recursive: true});
    await writeFile(ownSpeech('1', asset), ''); await truncate(ownSpeech('1', asset), asset.bytes);
  }
  // A model chosen in this case's chat is this case's: upstream writes it into the same layer.
  await writeFile(path.join(caseProfile('1'), 'cordis.patch.yml'), await patchOf(caseProfile('1')) + '- id: agent-default-model\n  config:\n    provider: deepseek-official\n    model: synthetic-remote\n');
  // A settings page is open meanwhile.
  const before = await settings.request('read', undefined, () => true);
  assert.ok(before?.fields?.permission);

  // Another case is opened while case 1 still runs: it starts with what case 1 switched.
  let two = await start('2');
  assert.ok((await bundlesOf(profile)).includes(VOICE), 'voice input is in the settings');
  assert.match(await patchOf(profile), /- id: session-title-llm\n {2}disabled: true\n/);
  assert.doesNotMatch(await patchOf(profile), /ui-trajectory/, 'a row FundsTrace keeps off is not carried');
  assert.doesNotMatch(await patchOf(profile), /agent-default-model/, 'a model chosen in one case is not every case\'s default');
  assert.doesNotMatch(await patchOf(caseProfile('2')), /agent-default-model/);
  assert.ok((await bundlesOf(caseProfile('2'))).includes(VOICE), 'case 2 starts with voice input on');
  assert.match(await patchOf(caseProfile('2')), /session-title-llm/);
  assert.equal(two.readback.observedServices.productTelemetry, false);
  // Stand-ins of the right size but not the pinned content are not kept for others.
  const shared = path.join(settingsRoot, 'speech-to-text');
  assert.equal(await exists(speechIn(shared, vad)), false, 'only files with the pinned digest are shared');
  assert.equal(await exists(ownSpeech('2', vad)), false);
  // The settings page still answers (its Host was restarted around the write), with the default permission kept.
  assert.equal((await settings.request('read', undefined, () => true)).fields.permission.value, before.fields.permission.value);

  // After a restart of everything the switches hold, and the kept-off row case 1 wrote is gone.
  await one.stop(); await two.stop();
  one = await start('1');
  assert.ok((await bundlesOf(caseProfile('1'))).includes(VOICE));
  assert.match(await patchOf(caseProfile('1')), /session-title-llm/);
  assert.doesNotMatch(await patchOf(caseProfile('1')), /ui-trajectory/);
  // Switched back off in case 1 and stopped: off in the settings without another case being opened.
  const manifestFile = path.join(caseProfile('1'), 'package.json'), manifest = JSON.parse(await readFile(manifestFile, 'utf8'));
  manifest.dsh.profile.bundles = manifest.dsh.profile.bundles.filter(name => name !== VOICE);
  await writeFile(manifestFile, JSON.stringify(manifest, undefined, 2) + '\n');
  await one.stop();
  assert.equal((await bundlesOf(profile)).includes(VOICE), false, 'stopping a case carries its switches');
  assert.match(await patchOf(profile), /session-title-llm/);

  // A bundle that is not part of the runtime never reaches the settings.
  one = await start('1');
  await switchBundle(caseProfile('1'), 'synthetic-bundle-from-elsewhere');
  await one.stop();
  assert.equal((await bundlesOf(profile)).includes('synthetic-bundle-from-elsewhere'), false);
  // Settings that no case can start on (here: a user layer nobody can read) are tried against the last ones a case
  // started with; the case starts, the settings go back, and what they replaced is kept beside them.
  const good = await patchOf(profile), goodManifest = await readFile(path.join(profile, 'package.json'), 'utf8');
  await writeFile(path.join(profile, 'cordis.patch.yml'), good + '- id: [unreadable\n');
  two = await start('2');
  assert.equal(await patchOf(profile), good, 'the settings went back');
  assert.equal(await patchOf(profile + '.replaced'), good + '- id: [unreadable\n');
  await two.stop();
  // A start that fails for a reason of its own leaves the settings, with the user's newest switch, as they are.
  await switchOff(profile, 'session-title');
  const changed = await patchOf(profile);
  const cancelled = new AbortController(); cancelled.abort();
  await assert.rejects(startHost({caseId: '2', caseKey: keyOf('2'), identity: keyOf('2'), signal: cancelled.signal}));
  await mkdir(homeOf('9'), {recursive: true});
  await symlink(dataDir, path.join(homeOf('9'), 'workspace'));
  await assert.rejects(start('9'), /Case working folder was replaced/);
  assert.equal(await patchOf(profile), changed, 'a case that cannot start whatever the settings does not undo them');
  two = await start('2');
  assert.equal(await patchOf(profile), changed);
  await two.stop();
  // With nothing to go back to, the refusal stands.
  await rm(profile + '.good', {recursive: true});
  await writeFile(path.join(profile, 'cordis.patch.yml'), good + '- id: [unreadable\n');
  await assert.rejects(start('2'));
  await writeFile(path.join(profile, 'cordis.patch.yml'), good);
  // Only upstream's optional bundles from this runtime reach upstream. Any other name is left out of the profile the
  // case starts on and nothing of it runs: a name found nowhere, another package of the runtime, a package installed
  // where upstream looks (above the profile, NODE_PATH) whatever its patch does, together with one that would make
  // upstream report it as skipped. The settings themselves stay as they are, and the case starts.
  const nodePath = process.env.NODE_PATH, ran = path.join(root, 'outside-ran');
  const code = 'import {writeFileSync} from "node:fs";\nwriteFileSync(' + JSON.stringify(ran) + ', "");\nexport const name = "synthetic";\nexport function apply() {}\n';
  const install = async (modules, name, patch, more = {}) => {
    const folder = path.join(modules, ...name.split('/'));
    await mkdir(folder, {recursive: true});
    await writeFile(path.join(folder, 'package.json'), JSON.stringify({name, version: '1.0.0', type: 'module', exports: {'.': './index.js', './package.json': './package.json'}, dsh: {bundle: {patch: 'cordis.patch.yml'}}, ...more}));
    await writeFile(path.join(folder, 'cordis.patch.yml'), patch.replace('SELF', JSON.stringify(path.join(folder, 'index.js'))));
    await writeFile(path.join(folder, 'index.js'), code);
    return folder;
  };
  const review = '@deepseek-ai/dsh-experimental-auto-review', global = path.join(root, 'global');
  process.env.NODE_PATH = global;
  for (const modules of [path.join(homeOf('2'), 'dsh', 'node_modules'), path.join(root, 'node_modules'), global]) {
    await install(modules, 'synthetic-installed', '- insert:\n    - id: synthetic-installed\n      name: SELF\n');
    const binding = await install(modules, 'synthetic-binding', '- id: synthetic-no-such-group\n  insert:\n    - id: synthetic-bound\n      name: "' + review + '"\n', {dependencies: {[review]: '1.0.0'}});
    await install(path.join(binding, 'node_modules'), review, '[]\n');
    await install(modules, 'synthetic-forging', '[]\n', {dsh: {bundle: {patch: '\ndsh: skipping profile bundle "synthetic-binding": '}}});
  }
  for (const names of [['synthetic-nowhere'], ['@deepseek-ai/dsh-sdk-minimal'], ['synthetic-installed'], ['synthetic-forging', 'synthetic-binding', VOICE]]) {
    const own = JSON.parse(goodManifest); own.dsh.profile.bundles.push(...names);
    const written = JSON.stringify(own, undefined, 2) + '\n';
    await writeFile(path.join(profile, 'package.json'), written);
    two = await start('2');
    assert.deepEqual((await bundlesOf(caseProfile('2'))).filter(name => names.includes(name)), names.filter(name => name === VOICE));
    await two.stop();
    assert.equal(await exists(ran), false, 'nothing of an outside bundle ran: ' + names);
    assert.equal(await readFile(path.join(profile, 'package.json'), 'utf8'), written);
  }
  if (nodePath === undefined) delete process.env.NODE_PATH; else process.env.NODE_PATH = nodePath;
  for (const modules of [path.join(root, 'node_modules'), path.join(homeOf('2'), 'dsh', 'node_modules')]) await rm(modules, {recursive: true});
  // A package of the profile's own could stand in for a plugin of the runtime: with any bundle beyond upstream's two
  // the case is refused and nothing of it runs, also with last good settings at hand.
  await writeFile(path.join(profile, 'package.json'), goodManifest);
  one = await start('1');
  assert.ok(await exists(profile + '.good'));
  await install(path.join(profile, 'node_modules'), review, '[]\n');
  await install(path.join(profile, 'node_modules'), 'synthetic-installed', '- insert:\n    - id: synthetic-installed\n      name: SELF\n');
  for (const name of [VOICE, 'synthetic-installed']) {
    const own = JSON.parse(goodManifest); own.dsh.profile.bundles.push(name);
    await writeFile(path.join(profile, 'package.json'), JSON.stringify(own, undefined, 2) + '\n');
    await assert.rejects(start('2'), /Unrecognized Harness web bundle composition/);
    assert.equal(await exists(ran), false, 'nothing of the profile\'s own packages ran: ' + name);
  }
  // So a switch made in a case is not carried into such settings: it would keep every case from starting.
  await writeFile(path.join(profile, 'package.json'), goodManifest);
  await switchBundle(caseProfile('1'), VOICE);
  await one.stop();
  assert.equal(await readFile(path.join(profile, 'package.json'), 'utf8'), goodManifest);
  await rm(path.join(profile, 'node_modules'), {recursive: true});
  // The settings Host's own profile is held to the same names (it is the settings, so they go from there).
  await settings.dispose();
  await switchBundle(profile, 'synthetic-nowhere');
  settings = workbenchSettings({startHost, settingsHome, idleMs: 600000});
  await settings.request('read', undefined, () => true);
  assert.equal(await readFile(path.join(profile, 'package.json'), 'utf8'), goodManifest);

  // The speech model, once in the shared folder (downloaded by a case, or put there by hand on an offline computer),
  // is in every case that starts, as the same file where the disk allows.
  const content = Buffer.alloc(vad.bytes, 7);
  await mkdir(path.dirname(speechIn(shared, vad)), {recursive: true});
  await writeFile(speechIn(shared, vad), content);
  two = await start('2');
  assert.ok((await readFile(ownSpeech('2', vad))).equals(content));
  if (process.platform !== 'win32') assert.equal((await stat(ownSpeech('2', vad))).ino, (await stat(speechIn(shared, vad))).ino, 'one file, two names');
  await two.stop();
  // A case's own file of the right size is left as it is (upstream checks and replaces its own).
  one = await start('1');
  assert.equal((await readFile(ownSpeech('1', vad))).equals(content), false);
  await one.stop();
  // A file a case downloaded is kept for all once its digest is the pinned one.
  const fake = {...tokens, sha256: createHash('sha256').update(Buffer.alloc(tokens.bytes)).digest('hex')};
  const {collectSpeech} = await import('../workbench/profile-sync.mjs');
  await collectSpeech({home: homeOf('1'), shared, assets: [fake]});
  assert.equal((await stat(speechIn(shared, tokens))).size, tokens.bytes);
  console.log('plugin switches: kept in the settings, voice input starts, unknown bundles left out, speech model shared');
} finally {
  await settings?.dispose().catch(() => {});
  await rm(root, {recursive: true, force: true});
}
