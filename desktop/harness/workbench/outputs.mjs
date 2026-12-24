// 本案文件 lists only the files in the case's private working folder and acts on
// them for Main. Identifiers are workspace-relative paths; absolute paths stay
// in Main. Hidden, temporary and linked entries are never listed or acted on.
import { createHash, randomUUID } from 'node:crypto';
import { link, lstat, open, readFile, readdir, realpath, rename, unlink } from 'node:fs/promises';
import path from 'node:path';

const LIMIT = 2000, DEPTH = 6;
const kinds = {
  document: ['md','markdown','txt','docx','doc','pdf','rtf','html','htm','pptx','ppt','json'],
  spreadsheet: ['xlsx','xls','csv','tsv'],
  image: ['png','jpg','jpeg','gif','webp','svg','bmp'],
};
export function kindOf(name) {
  const ext = path.extname(name).slice(1).toLowerCase();
  for (const [kind, list] of Object.entries(kinds)) if (list.includes(ext)) return kind;
  return 'other';
}
const hidden = part => part.startsWith('.') || part.startsWith('~$') || /\.(tmp|temp|swp|part|crdownload)$/i.test(part) || part.endsWith('~');

// The working folder itself must be a real folder: a link planted in its place never leads Main elsewhere.
async function realFolder(work) {
  const info = await lstat(work).catch(() => null);
  return Boolean(info && !info.isSymbolicLink() && info.isDirectory());
}

export async function listOutputs(work) {
  const files = [];
  if (!await realFolder(work)) return files;
  async function walk(dir, rel, depth) {
    if (depth > DEPTH || files.length >= LIMIT) return;
    const entries = await readdir(dir, {withFileTypes: true}).catch(() => []);
    for (const entry of entries) {
      if (files.length >= LIMIT || hidden(entry.name)) continue;
      const relative = rel ? rel + '/' + entry.name : entry.name;
      if (entry.isDirectory()) await walk(path.join(dir, entry.name), relative, depth + 1);
      else if (entry.isFile()) {
        const info = await lstat(path.join(dir, entry.name)).catch(() => null);
        if (info?.isFile()) files.push({id: relative, name: entry.name, path: relative, kind: kindOf(entry.name), size: info.size, mtime: Math.round(info.mtimeMs)});
      }
    }
  }
  await walk(work, '', 0);
  return files.sort((a, b) => b.mtime - a.mtime);
}

/** Whether `file` lies below `root`, as the platform compares paths (separators, and on Windows letter case). */
export function below(root, file, p = path) {
  const relative = p.relative(root, file);
  return !!relative && relative !== '..' && !relative.startsWith('..' + p.sep) && !p.isAbsolute(relative);
}

/** A file named as the Host names it (absolute, with either separator) becomes its listed identifier inside the
 *  working folder, and '' when it lies outside; a relative name is already one and is checked where it is used. */
export function caseRelative(work, id, p = path) {
  if (typeof id !== 'string' || !p.isAbsolute(id)) return id;
  const file = p.resolve(id);
  return below(work, file, p) ? p.relative(work, file).split(p.sep).join('/') : '';
}

/** Resolve a listed identifier back to a regular file inside the working folder, refusing links and traversal. */
export async function resolveOutput(work, id) {
  if (!await realFolder(work)) return null;
  if (typeof id !== 'string' || !id || id.length > 1024 || id.includes('\\') || id.includes('\0')) return null;
  const parts = id.split('/');
  if (parts.some(part => !part || part === '.' || part === '..' || hidden(part))) return null;
  let current = work;
  for (const part of parts) {
    current = path.join(current, part);
    const info = await lstat(current).catch(() => null);
    if (!info || info.isSymbolicLink()) return null;
  }
  const info = await lstat(current);
  if (!info.isFile()) return null;
  // Re-check the resolved location so a folder swapped for a link meanwhile cannot lead outside the working folder.
  const [root, real] = await Promise.all([realpath(work), realpath(current).catch(() => '')]);
  return below(root, real) ? real : null;
}

/** Rename a listed file in place (same folder); the new name must be a plain, visible file name that is not taken.
 *  The new name is created as a hard link first, so an existing file is never replaced. */
export async function renameOutput(work, id, name) {
  const file = await resolveOutput(work, id);
  if (!file || typeof name !== 'string') return null;
  name = name.trim();
  if (!name || name.length > 255 || /[\\/:*?"<>|]|[\u0000-\u001f\u007f\u200e\u200f\u202a-\u202e\u2066-\u2069]/.test(name) || hidden(name) || name === '.' || name === '..') return null;
  const target = path.join(path.dirname(file), name);
  if (target === file) return id;
  const next = id.split('/').slice(0, -1).concat(name).join('/');
  // Case-only renames on case-insensitive volumes refer to the same file: rename directly.
  const [a, b] = await Promise.all([lstat(file), lstat(target).catch(() => null)]);
  if (b) {
    if (b.ino !== a.ino || b.dev !== a.dev || name.toLowerCase() !== path.basename(file).toLowerCase()) return null;
    await rename(file, target);
    return next;
  }
  try { await link(file, target); }
  catch (error) {
    if (!['EPERM', 'ENOTSUP', 'EOPNOTSUPP', 'ENOSYS', 'EXDEV', 'EISDIR'].includes(error?.code)) return null;
    // Volumes without hard links (FAT, exFAT, some network shares): claim the name exclusively, then move onto it.
    try { await (await open(target, 'wx')).close(); } catch { return null; }
    try { await rename(file, target); } catch { await unlink(target).catch(() => {}); return null; }
    return next;
  }
  // If the old name cannot be removed (a file held open on Windows), undo the new name instead of leaving two.
  try { await unlink(file); }
  catch (error) { if (error?.code !== 'ENOENT') { await unlink(target).catch(() => {}); return null; } }
  return next;
}


/** Move a listed file to the system trash through the host's trash function (recoverable there). */
export async function trashOutput(work, id, trash) {
  const file = await resolveOutput(work, id);
  if (!file) return false;
  await trash(file);
  return true;
}

// ---- 白板 (JSON Canvas files) ------------------------------------------------
const CANVAS_LIMIT = 8 * 1024 * 1024;
const canvasName = name => typeof name === 'string' && /\.canvas$/i.test(name);
// Each save replaces the whole file through a sibling temporary name (a reader never sees half a board).
async function writeWhole(file, text) {
  const temp = path.join(path.dirname(file), '.' + path.basename(file) + '.' + randomUUID() + '.tmp');
  const handle = await open(temp, 'wx', 0o644);
  try { await handle.writeFile(text); await handle.sync(); } finally { await handle.close(); }
  // On Windows a file someone is reading at that instant cannot be replaced: the reader is gone a moment later.
  for (let tries = 0; ; tries++) {
    try { await rename(temp, file); return; }
    catch (error) {
      if (tries < 5 && ['EPERM', 'EBUSY', 'EACCES'].includes(error?.code)) { await new Promise(done => setTimeout(done, 20 * (tries + 1))); continue; }
      await unlink(temp).catch(() => {}); throw error;
    }
  }
}
// Saves of one file take turns: the check against the base and the write that follows are one step, so of two saves
// from the same base the second finds the first one's content and is a conflict, never a second writer.
const turns = new Map();
function inTurn(file, work) {
  const run = (turns.get(file) || Promise.resolve()).then(work, work);
  const settled = run.catch(() => {});
  turns.set(file, settled);
  settled.then(() => { if (turns.get(file) === settled) turns.delete(file); });
  return run;
}
/** Save a board the user edited: an existing .canvas file in the case folder, with JSON Canvas content. */
const digest = text => createHash('sha256').update(text).digest('hex');
/**
 * Replace a board whole. `base` is the hash of the text the board last read or wrote: a file changed elsewhere since
 * (or a save without a base) is left alone and reported as a conflict, so no change made elsewhere is overwritten.
 */
export async function saveCanvas(work, id, text, base) {
  if (!canvasName(id) || typeof text !== 'string' || Buffer.byteLength(text) > CANVAS_LIMIT) return {saved: false};
  let doc;
  try { doc = JSON.parse(text); } catch { return {saved: false}; }
  if (!doc || typeof doc !== 'object' || Array.isArray(doc)) return {saved: false};
  const file = await resolveOutput(work, id);
  if (!file) return {saved: false};
  // A base is required: a write that has not read the file first could overwrite a change it never saw.
  return inTurn(file, async () => {
    if (typeof base !== 'string' || digest(await readFile(file)) !== base) return {saved: false, conflict: true};
    await writeWhole(file, text);
    return {saved: true, hash: digest(Buffer.from(text))};
  });
}
/** A board's current text and its hash (see saveCanvas). */
export async function readCanvas(work, id) {
  if (!canvasName(id)) return null;
  const file = await resolveOutput(work, id);
  if (!file) return null;
  const bytes = await readFile(file);
  if (bytes.length > CANVAS_LIMIT) return null;
  return {text: bytes.toString('utf8'), hash: digest(bytes)};
}
/** Create an empty board in the case folder (新建白板); a name already taken gets a number. */
export async function createCanvas(work, base = '白板') {
  if (!await realFolder(work)) return null;
  const stem = typeof base === 'string' && base.trim() && !/[\\/:*?"<>|]|[\u0000-\u001f\u007f]/.test(base) && !hidden(base.trim()) ? base.trim().slice(0, 120) : '白板';
  for (let n = 1; n < 1000; n++) {
    const name = (n === 1 ? stem : stem + ' ' + n) + '.canvas';
    try {
      const handle = await open(path.join(work, name), 'wx', 0o644);
      try { await handle.writeFile(JSON.stringify({nodes: [], edges: []}, null, '\t') + '\n'); } finally { await handle.close(); }
      return name;
    } catch (error) { if (error?.code !== 'EEXIST') throw error; }
  }
  return null;
}
