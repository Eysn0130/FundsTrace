// The 成果 page reads only the files Agent turns leave in the case's private
// working folder. Identifiers are workspace-relative paths; absolute paths stay
// in Main. Hidden, temporary and linked entries are never listed or served.
import { lstat, open, readdir, unlink } from 'node:fs/promises';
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

export async function listOutputs(work) {
  const files = [];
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

/** Resolve a listed identifier back to a regular file inside the working folder, refusing links and traversal. */
export async function resolveOutput(work, id) {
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
  return info.isFile() ? current : null;
}

export async function readOutput(work, id) {
  const file = await resolveOutput(work, id);
  if (!file) return null;
  const handle = await open(file, 'r');
  try { return {name: path.basename(file), bytes: await handle.readFile()}; } finally { await handle.close(); }
}

export async function deleteOutput(work, id) {
  const file = await resolveOutput(work, id);
  if (!file) return false;
  await unlink(file);
  return true;
}
