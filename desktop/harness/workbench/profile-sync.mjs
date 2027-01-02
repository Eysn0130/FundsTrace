// What a case's Agent panel changes in its own copy of the settings goes back to the settings, and what every case
// would otherwise download again is kept once.
//
// A case Host starts from a copy of the settings profile (host.mjs). Upstream's plugin manager, opened inside a case,
// writes that copy: a plugin's switch is a `disabled` row in cordis.patch.yml, a bundle's switch (voice input) is the
// bundle list in package.json. carryBack() takes the switches and bundles the case changed since it was last in step
// and puts them into the settings, leaving alone whatever the settings changed meanwhile. Nothing else a case writes
// into its layer travels (a model chosen in one case is not every case's default). Only upstream's optional bundles
// that ship in the reviewed runtime are carried, never a package installed into a case or a row FundsTrace keeps off.
//
// The local speech model (about 240 MB) is downloaded by upstream into the case's own DSH home. collectSpeech() keeps
// the verified files once in a folder all cases share, and seedSpeech() gives a case hard links to them (a copy where
// links are not possible), so nothing is downloaded twice and files put there by hand work without a network.
import {createHash, randomUUID} from 'node:crypto';
import {createReadStream} from 'node:fs';
import {copyFile, link, lstat, mkdir, readFile, realpath, rename, rm, stat, writeFile} from 'node:fs/promises';
import path from 'node:path';

const SYNCED = 'profile-synced.json';
const absent = error => { if (error?.code === 'ENOENT') return null; throw error; };
const text = file => readFile(file, 'utf8').catch(absent);
/** Take away what lies under a name in a case home: a link is removed, never followed, and a folder is moved aside. */
export async function clear(file) {
  if ((await lstat(file).catch(absent))?.isDirectory()) await rename(file, file + '.' + randomUUID());
  else await rm(file, {force: true});
}
async function replace(file, content) {
  const incoming = file + '.incoming';
  await clear(incoming);
  await writeFile(incoming, content, {mode: 0o600, flag: 'wx'});
  if ((await lstat(file).catch(absent))?.isDirectory()) await clear(file);
  await rename(incoming, file);
}

// The user layer is a YAML sequence written one top-level item after another; an item is told by its id (the n-th
// item of that id when one id has several), anything else by its own text.
function items(source) {
  const parts = source.split(/^(?=- )/m);
  const head = /^- /.test(parts[0]) ? '' : parts.shift() ?? '';
  const seen = new Map();
  return {head, rows: parts.map(part => {
    const id = /^- id: *(["']?)([^"'\s#]+)\1[ \t]*$/m.exec(part.split('\n', 1)[0])?.[2];
    const nth = id === undefined ? 0 : (seen.set(id, (seen.get(id) ?? 0) + 1), seen.get(id));
    return {key: id === undefined ? 'text:' + part : 'id:' + id + '#' + nth, id, text: part.endsWith('\n') ? part : part + '\n'};
  })};
}
// A plugin's switch: the literal `disabled` of the last top-level row of its id (rows inside an `insert` list and
// everything else a row says are not switches). undefined: the row does not say, so the bundles' own default holds.
const SWITCH = /^ {2}disabled: *(true|false)[ \t]*\r?$/m;
function switches(source) {
  const found = new Map();
  for (const row of items(source).rows) if (row.id !== undefined) found.set(row.id, SWITCH.exec(row.text)?.[1]);
  return found;
}
const onlySwitch = row => row.text.split('\n').filter(line => line.trim()).every((line, index) => index === 0 || SWITCH.test(line));
/**
 * The settings' user layer with the plugin switches this case changed since `base`; null when there are none to take.
 * Only switches travel: a model, a provider or a permission chosen inside a case stays in that case. A switch the
 * settings changed themselves meanwhile stays as the settings have it.
 */
export function mergePatch(base, current, settings, keptOff = []) {
  const was = typeof base === 'string' ? switches(base) : base, now = switches(current), has = switches(settings);
  const target = items(settings);
  let changed = false;
  for (const id of new Set([...was.keys(), ...now.keys()])) {
    const wanted = now.get(id);
    if (was.get(id) === wanted || keptOff.includes(id) || has.get(id) !== was.get(id)) continue;
    const at = target.rows.findLastIndex(row => row.id === id);
    if (at < 0) {
      if (wanted === undefined) continue;
      target.rows.push({id, text: '- id: ' + id + '\n  disabled: ' + wanted + '\n'});
    } else if (wanted === undefined) {
      if (onlySwitch(target.rows[at])) target.rows.splice(at, 1);
      else target.rows[at] = {...target.rows[at], text: target.rows[at].text.replace(new RegExp(SWITCH.source + '\\n?', 'm'), '')};
    } else if (SWITCH.test(target.rows[at].text)) {
      target.rows[at] = {...target.rows[at], text: target.rows[at].text.replace(SWITCH, '  disabled: ' + wanted)};
    } else {
      const [first, ...rest] = target.rows[at].text.split('\n');
      target.rows[at] = {...target.rows[at], text: [first, '  disabled: ' + wanted, ...rest].join('\n')};
    }
    changed = true;
  }
  if (!changed) return null;
  // An empty sequence is written `[]`; it cannot stay in front of rows, and must be there when none are left.
  let head = target.head.replace(/^\[\][ \t]*\r?\n?/m, '');
  if (head && !head.endsWith('\n')) head += '\n';
  return head + (target.rows.length ? target.rows.map(row => row.text).join('') : '[]\n');
}
const bundlesOf = manifest => Array.isArray(manifest?.dsh?.profile?.bundles) ? manifest.dsh.profile.bundles.filter(name => typeof name === 'string') : [];
/** The settings' package.json with the shipped bundles this case switched on or off since `base`; null when none. */
export function mergeBundles(base, current, settings, shipped) {
  const was = base, now = bundlesOf(JSON.parse(current)), manifest = JSON.parse(settings);
  const list = bundlesOf(manifest);
  const added = now.filter(name => !was.includes(name) && !list.includes(name) && shipped(name));
  const removed = was.filter(name => !now.includes(name) && list.includes(name) && shipped(name));
  if (!added.length && !removed.length) return null;
  manifest.dsh = {...manifest.dsh, profile: {...manifest.dsh?.profile, bundles: [...list.filter(name => !removed.includes(name)), ...added]}};
  return JSON.stringify(manifest, undefined, 2) + '\n';
}

// A case home is the Agent's to write: a file it turned into a link is not read, and the record, which the Agent can
// read, names switches only and never holds the text itself.
const own = async (home, ...names) => {
  const file = path.join(home, ...names), real = await realpath(file).catch(absent);
  if (real !== null && real !== path.join(await realpath(home), ...names)) throw Error('Not a file of this case: ' + names.at(-1));
  return real === null ? null : text(file);
};
const recorded = (patch, bundles) => JSON.stringify({switches: [...switches(patch)].map(([id, value]) => [id, value ?? null]), bundles});

/** Remember what this case's profile was when it was last in step with the settings (right after the copy). */
export async function markSynced(home) {
  // Settings that are a link themselves are copied as one: such a case starts, and carries nothing back.
  const [patch, manifest] = await Promise.all(KEPT.map(name => own(home, 'dsh', 'profiles', 'web', name))).catch(() => []);
  await replace(path.join(home, SYNCED), patch === undefined ? '{}' : recorded(patch ?? '', manifest === null ? [] : bundlesOf(JSON.parse(manifest))));
}
/**
 * Put what the case changed into the settings profile. `shipped(name)`: the bundle is part of the reviewed runtime.
 * `valid(patch)` refuses a user layer upstream could not read. `quiet(work)` runs work while no settings Host is
 * using the profile. Returns whether the settings changed. A case never in step (no record) carries nothing.
 */
export async function carryBack({home, settings, shipped, keptOff, valid, quiet = work => work()}) {
  const record = await own(home, SYNCED).then(value => value && JSON.parse(value), () => null);
  if (!record || !Array.isArray(record.switches) || !Array.isArray(record.bundles)) return false;
  const patch = await own(home, 'dsh', 'profiles', 'web', 'cordis.patch.yml'), manifest = await own(home, 'dsh', 'profiles', 'web', 'package.json');
  if (patch === null || manifest === null) return false;
  let bundles;
  try { bundles = bundlesOf(JSON.parse(manifest)); } catch { return false; }
  const now = recorded(patch, bundles);
  if (now === JSON.stringify({switches: record.switches, bundles: record.bundles})) return false;
  const base = new Map(record.switches.map(([id, value]) => [id, value ?? undefined]));
  let wrote = false;
  await quiet(async () => {
    const patchFile = path.join(settings, 'cordis.patch.yml'), manifestFile = path.join(settings, 'package.json');
    const [settingsPatch, settingsManifest] = [await text(patchFile), await text(manifestFile)];
    if (settingsManifest === null) return;
    const nextPatch = mergePatch(base, patch, settingsPatch ?? '', keptOff);
    // Settings with packages of their own take no bundle: a Host would refuse the two together (host.mjs).
    const packages = Object.keys(JSON.parse(settingsManifest).dependencies ?? {}).length > 0
      || await lstat(path.join(settings, 'node_modules')).then(() => true, () => false);
    const nextManifest = packages ? null : mergeBundles(record.bundles, manifest, settingsManifest, shipped);
    if (packages && JSON.stringify(bundles) !== JSON.stringify(record.bundles)) console.warn('[agent-workbench] bundle switches not taken: the settings have packages of their own');
    if (nextPatch !== null && !await valid(nextPatch)) console.warn('[agent-workbench] plugin switches not taken: the settings layer would not be readable');
    else if (nextPatch !== null) { await replace(patchFile, nextPatch); wrote = true; }
    if (nextManifest !== null) { await replace(manifestFile, nextManifest); wrote = true; }
  });
  // In step again whether or not anything was taken: the same difference is not offered twice.
  await replace(path.join(home, SYNCED), now);
  return wrote;
}

// The settings a case Host last started with, kept beside the profile: if a later change keeps Hosts from starting,
// the settings go back to these.
const KEPT = ['cordis.patch.yml', 'package.json'];
export async function readKept(profile) {
  return Promise.all(KEPT.map(name => text(path.join(profile, name))));
}
export async function keepGood(settings, kept) {
  const good = settings + '.good';
  await mkdir(good, {recursive: true, mode: 0o700});
  for (const [index, name] of KEPT.entries()) if (kept[index] !== null) await replace(path.join(good, name), kept[index]);
}
const same = (one, other) => one.every((content, index) => content === other[index]);
/** The last settings a Host started with, as [content per kept file]; null when there are none or `tried` (the settings the refused start had) are those. */
export async function goodSettings(settings, tried) {
  const kept = await readKept(settings + '.good');
  return !tried || kept.some(content => content === null) || same(kept, tried) ? null : kept;
}
/**
 * Write `kept` over the settings, if they still are the ones that were refused (`tried`): changed meanwhile, they are
 * the user's newer choice. What was there is kept beside them (web.replaced) for whoever wants it back.
 */
export async function restoreGood(settings, kept, tried, quiet = work => work()) {
  await quiet(async () => {
    const present = await readKept(settings);
    if (!same(present, tried)) return;
    await mkdir(settings + '.replaced', {recursive: true, mode: 0o700});
    for (const [index, name] of KEPT.entries()) {
      if (present[index] !== null) await replace(path.join(settings + '.replaced', name), present[index]);
      if (present[index] !== kept[index]) await replace(path.join(settings, name), kept[index]);
    }
  });
}
/** Lay `kept` over a case's own copy of the profile (a start tried on the last good settings). */
export async function layKept(profile, kept) {
  for (const [index, name] of KEPT.entries()) await replace(path.join(profile, name), kept[index]);
}

const SPEECH = ['speech-to-text', 'sensevoice', 'models'];
/** The speech files upstream pins for this runtime: [{folder, name, bytes, sha256}], or [] when it ships none. */
export async function speechAssets(runtimeDir) {
  const lock = await text(path.join(runtimeDir, 'node_modules', '@deepseek-ai', 'dsh-experimental-speech-to-text-sensevoice', 'runtime', 'assets.json'));
  if (lock === null) return [];
  const {models = {}, tokens, vad} = JSON.parse(lock);
  const sound = asset => asset && /^[A-Za-z0-9._-]+$/.test(asset.name) && Number.isSafeInteger(asset.bytes) && /^[a-f0-9]{64}$/.test(asset.sha256);
  return [...Object.values(models).map(asset => ({...asset, folder: 'sensevoice-onnx'})), {...tokens, folder: 'sensevoice-onnx'}, {...vad, folder: 'silero'}]
    .filter(sound).map(({folder, name, bytes, sha256}) => ({folder, name, bytes, sha256}));
}
const sized = (file, bytes) => stat(file).then(info => info.isFile() && info.size === bytes, error => { if (error?.code === 'ENOENT' || error?.code === 'ENOTDIR') return false; throw error; });
async function digest(file) {
  const hash = createHash('sha256');
  for await (const chunk of createReadStream(file)) hash.update(chunk);
  return hash.digest('hex');
}
async function place(from, to) {
  await mkdir(path.dirname(to), {recursive: true, mode: 0o700});
  const incoming = to + '.incoming';
  await rm(incoming, {force: true});
  // One file under two names where the disk allows it; a copy otherwise (another volume, a file system without links).
  try { await link(from, incoming); } catch { await copyFile(from, incoming); }
  await rename(incoming, to);
}
/** Keep the speech files a case has finished downloading (their digest checked here) in the shared folder. */
export async function collectSpeech({home, shared, assets}) {
  for (const asset of assets) {
    const kept = path.join(shared, 'sensevoice', 'models', asset.folder, asset.name);
    const own = path.join(home, 'dsh', ...SPEECH, asset.folder, asset.name);
    if (!await sized(own, asset.bytes)) continue;
    // Already the same file under two names: nothing to do. A shared file that is another one is replaced by a
    // case's file with the pinned digest (a file put there by hand that upstream would not accept heals this way).
    const [mine, theirs] = [await stat(own, {bigint: true}), await stat(kept, {bigint: true}).catch(absent)];
    if (theirs && theirs.size === mine.size && theirs.ino === mine.ino && theirs.dev === mine.dev && mine.ino !== 0n) continue;
    if (theirs && theirs.size === mine.size && mine.mtimeMs <= theirs.mtimeMs) continue;
    if (await digest(own) === asset.sha256) await place(own, kept);
  }
}
/** Give a case the shared speech files it does not have (upstream checks their digest itself before using them). */
export async function seedSpeech({home, shared, assets}) {
  for (const asset of assets) {
    const kept = path.join(shared, 'sensevoice', 'models', asset.folder, asset.name);
    const own = path.join(home, 'dsh', ...SPEECH, asset.folder, asset.name);
    if (await sized(kept, asset.bytes) && !await sized(own, asset.bytes)) await place(kept, own);
  }
}
