// What a case's Agent panel changes in its own copy of the settings goes back to the settings, and what every case
// would otherwise download again is kept once.
//
// A case Host starts from a copy of the settings profile (host.mjs). Upstream's plugin manager, opened inside a case,
// writes that copy: a plugin's switch is a `disabled` row in cordis.patch.yml, a bundle's switch (voice input) is the
// bundle list in package.json. carryBack() takes the rows and bundles the case changed since it was last in step and
// puts them into the settings, leaving alone whatever the settings changed meanwhile. Only bundles that ship in the
// reviewed runtime are carried, never a package installed into a case, and never a row FundsTrace keeps off.
//
// The local speech model (about 240 MB) is downloaded by upstream into the case's own DSH home. collectSpeech() keeps
// the verified files once in a folder all cases share, and seedSpeech() gives a case hard links to them (a copy where
// links are not possible), so nothing is downloaded twice and files put there by hand work without a network.
import {createHash} from 'node:crypto';
import {createReadStream} from 'node:fs';
import {copyFile, link, mkdir, readFile, rename, rm, stat, writeFile} from 'node:fs/promises';
import path from 'node:path';

const SYNCED = 'profile-synced.json';
const absent = error => { if (error?.code === 'ENOENT') return null; throw error; };
const text = file => readFile(file, 'utf8').catch(absent);
async function replace(file, content) {
  const incoming = file + '.incoming';
  await writeFile(incoming, content, {mode: 0o600});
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
/** The settings' user layer with the rows this case changed since `base`; null when the case changed none of them. */
export function mergePatch(base, current, settings, keptOff = []) {
  const was = new Map(items(base).rows.map(row => [row.key, row])), now = items(current);
  const is = new Map(now.rows.map(row => [row.key, row]));
  const target = items(settings);
  let changed = false;
  for (const key of new Set([...was.keys(), ...is.keys()])) {
    const before = was.get(key), after = is.get(key);
    if (before?.text === after?.text || keptOff.includes((after ?? before).id)) continue;
    const at = target.rows.findIndex(row => row.key === key);
    if (after) {
      if (at >= 0 && target.rows[at].text === after.text) continue;
      if (at >= 0) target.rows[at] = after; else target.rows.push(after);
    } else {
      // Removed in the case: removed from the settings too, unless the settings have since changed that row.
      if (at < 0 || target.rows[at].text !== before.text) continue;
      target.rows.splice(at, 1);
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

/** Remember what this case's profile was when it was last in step with the settings (right after the copy). */
export async function markSynced(home) {
  const profile = path.join(home, 'dsh', 'profiles', 'web');
  const patch = await text(path.join(profile, 'cordis.patch.yml')), manifest = await text(path.join(profile, 'package.json'));
  await replace(path.join(home, SYNCED), JSON.stringify({patch: patch ?? '', bundles: manifest === null ? [] : bundlesOf(JSON.parse(manifest))}));
}
/**
 * Put what the case changed into the settings profile. `shipped(name)`: the bundle is part of the reviewed runtime.
 * `valid(patch)` refuses a user layer upstream could not read. `quiet(work)` runs work while no settings Host is
 * using the profile. Returns whether the settings changed. A case never in step (no record) carries nothing.
 */
export async function carryBack({home, settings, shipped, keptOff, valid, quiet = work => work()}) {
  const record = await text(path.join(home, SYNCED)).then(value => value && JSON.parse(value), () => null);
  if (!record || typeof record.patch !== 'string' || !Array.isArray(record.bundles)) return false;
  const profile = path.join(home, 'dsh', 'profiles', 'web');
  const patch = await text(path.join(profile, 'cordis.patch.yml')), manifest = await text(path.join(profile, 'package.json'));
  if (patch === null || manifest === null) return false;
  let bundles;
  try { bundles = bundlesOf(JSON.parse(manifest)); } catch { return false; }
  if (patch === record.patch && JSON.stringify(bundles) === JSON.stringify(record.bundles)) return false;
  let wrote = false;
  await quiet(async () => {
    const patchFile = path.join(settings, 'cordis.patch.yml'), manifestFile = path.join(settings, 'package.json');
    const [settingsPatch, settingsManifest] = [await text(patchFile), await text(manifestFile)];
    if (settingsManifest === null) return;
    const nextPatch = mergePatch(record.patch, patch, settingsPatch ?? '', keptOff);
    const nextManifest = mergeBundles(record.bundles, manifest, settingsManifest, shipped);
    if (nextPatch !== null && !await valid(nextPatch)) return;
    if (nextPatch !== null) { await replace(patchFile, nextPatch); wrote = true; }
    if (nextManifest !== null) { await replace(manifestFile, nextManifest); wrote = true; }
  });
  // In step again whether or not anything was taken: the same difference is not offered twice.
  await replace(path.join(home, SYNCED), JSON.stringify({patch, bundles}));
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
/** Put the last settings a Host started with back. Returns false when there are none, or they are what is there. */
export async function restoreGood(settings, quiet = work => work()) {
  const good = settings + '.good';
  const kept = await Promise.all(KEPT.map(name => text(path.join(good, name))));
  if (kept.some(content => content === null)) return false;
  let restored = false;
  await quiet(async () => {
    for (const [index, name] of KEPT.entries()) {
      if (await text(path.join(settings, name)) === kept[index]) continue;
      await replace(path.join(settings, name), kept[index]);
      restored = true;
    }
  });
  return restored;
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
    if (await sized(kept, asset.bytes) || !await sized(own, asset.bytes)) continue;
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
