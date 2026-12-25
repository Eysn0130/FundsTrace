// Where a file of the Agent goes. The model names a file; the program finds the place. A small model that copies out a
// full path sets blanks of its own between Chinese and Latin letters, and a file tool then makes that other folder.
import { lstat } from 'node:fs/promises';
import { homedir } from 'node:os';
import path from 'node:path';

export class OfficeFileError extends Error {}

const slashes = text => text.replace(/[\\/]+/g, '/');
// One spelling for paths that look alike: no blanks (of any width), one letter case, one kind of slash.
const flat = text => slashes(text.normalize('NFKC')).replace(/\s+/g, '').toLowerCase();
const folded = (text, p) => p.sep === '\\' ? text.toLowerCase() : text;

/** `text` flattened as `flat` does, with the place in `text` each kept character came from. */
function flattened(text) {
  let out = '';
  const at = [];
  for (let i = 0; i < text.length;) {
    const char = String.fromCodePoint(text.codePointAt(i));
    for (const one of flat(char)) {
      if (one === '/' && out.endsWith('/')) continue;
      out += one;
      at.push(i);
    }
    i += char.length;
  }
  return {out, at};
}

/** The parts of `text` that read like `root` but are not it, as they are written there. */
export function lookalikes(text, root, p = path) {
  const wanted = flat(root), found = [];
  if (!text || !wanted) return found;
  const {out, at} = flattened(text), exact = folded(slashes(root), p);
  for (let from = out.indexOf(wanted); from >= 0; from = out.indexOf(wanted, from + 1)) {
    const next = out[from + wanted.length];
    // The start of a longer folder name is another folder, except where only blanks were put in.
    const last = at[from + wanted.length - 1];
    const raw = text.slice(at[from], last + String.fromCodePoint(text.codePointAt(last)).length);
    if (folded(slashes(raw), p) === exact) continue;
    if (next && !/[/"'`,;)\]}>|&:]/.test(next) && !/\s/.test(text[last + 1] ?? '')) continue;
    found.push(raw);
  }
  return found;
}

function distance(a, b, limit) {
  if (Math.abs(a.length - b.length) > limit) return limit + 1;
  let row = Array.from({length: b.length + 1}, (_, i) => i);
  for (let i = 1; i <= a.length; i++) {
    const next = [i];
    for (let j = 1; j <= b.length; j++) next[j] = Math.min(next[j - 1] + 1, row[j] + 1, row[j - 1] + (a[i - 1] !== b[j - 1]));
    if (Math.min(...next) > limit) return limit + 1;
    row = next;
  }
  return row[b.length];
}

const relativeTo = (root, file, p) => {
  const relative = p.relative(root, file);
  return relative && relative !== '..' && !relative.startsWith('..' + p.sep) && !p.isAbsolute(relative) ? relative.split(p.sep).join('/') : null;
};

/** A full path written nearly like the case folder's: what follows the folder in it, or null when it is another place. */
export function nearRelative(root, file, p = path) {
  const parts = slashes(file).split('/'), depth = slashes(root).split('/').length, wanted = flat(root);
  // A short path has no room for a slip: /tmp/a and /tmp/b are two places.
  const limit = Math.min(3, Math.floor(wanted.length / 12));
  let best = null;
  for (let n = Math.max(1, depth - 1); n <= Math.min(parts.length - 1, depth + 1); n++) {
    const off = distance(flat(parts.slice(0, n).join('/')), wanted, limit);
    if (off <= limit && (!best || off < best.off)) best = {off, rest: parts.slice(n).join('/')};
  }
  return best;
}

const places = {桌面: ['Desktop', 'OneDrive/Desktop', 'OneDrive/桌面', '桌面'], 下载: ['Downloads', '下载'], 文档: ['Documents', 'OneDrive/Documents', 'OneDrive/文档', '文档']};
// Told to put it there, not only naming a "Word 文档" or "下载的流水".
const PUT = '(?:存|放|保存|另存|导出|输出|写|生成|建|搁)[^，。；！？,;!?\\n]{0,12}?(?:到|在|至|进|入|往)\\s*(?:我的|电脑的?|本机的?|系统的?)?\\s*';
const putIn = {桌面: new RegExp(PUT + '桌面|(?:放|搁|存)\\s*桌面'), 下载: new RegExp(PUT + '["“「]?下载(?!的|了|过)'), 文档: new RegExp(PUT + '["“「]?(?:我的)?文档(?=["”」]?\\s*(?:$|[，。；！？,;!?]|文件夹|目录|里|下|中))', 'm')};

/** Whether the person's words name this very folder: its path whole, or its drive and every folder on the way. */
export function namesFolder(said, folder) {
  const tidy = text => slashes(text.normalize('NFC')).toLowerCase(), all = tidy(said), wanted = tidy(folder).replace(/\/$/, '');
  for (let at = all.indexOf(wanted); wanted && at >= 0; at = all.indexOf(wanted, at + 1)) {
    // D:\资料2024 does not name D:\资料.
    if (/^(?:\/?(?:$|[\s"'`“”‘’「」『』（）()\[\]，。；、！？,;!?]|[里下中内](?:$|[\s，。；、！？,;!?的]))|\/[^/\\\s"'<>|?*]+\.[a-z0-9]{2,5}(?![\w.]))/.test(all.slice(at + wanted.length))) return true;
  }
  const [, drive, rest] = /^([a-z]):(.*)$/.exec(wanted) ?? [];
  return !!drive && new RegExp(`(?<![a-z])${drive}\\s*盘`).test(all) && (rest ? rest.split('/').filter(Boolean).every(part => all.includes(part)) : !new RegExp(`(?<![a-z])${drive}\\s*盘的?(?!根)[^，。；\\s]{0,20}(?:文件夹|目录)`).test(all));
}
const isFolder = folder => lstat(folder).then(info => info.isDirectory() || info.isSymbolicLink(), () => false);
const RESERVED = /^(con|prn|aux|nul|com\d|lpt\d)(\.|$)/i;

function checkName(part) {
  if (!part || part === '.' || part === '..' || /[<>:"|?*\u0000-\u001f\u007f\u200b-\u200f\u202a-\u202e\u2066-\u2069]/.test(part)
      || /[. ]$/.test(part) || RESERVED.test(part)) throw new OfficeFileError(`文件名“${part}”不能用，请换一个简单的名字，如 报告.docx。`);
  if (part.startsWith('.') || part.startsWith('~$')) throw new OfficeFileError(`“${part}”是隐藏名称，本案文件里看不到，请换一个名字。`);
}

/**
 * The place for a file named by the model: {file, id, inside}. `id` is the name the case's file list uses.
 * Outside the case folder only where the person's own words (`said`) name the place, and never into a folder that
 * would have to be made there.
 */
export async function placeFile(root, name, {said = '', p = path, home = homedir(), folderExists = isFolder, reading = false} = {}) {
  name = String(name ?? '').trim().replace(/^["'“‘]+|["'”’]+$/g, '').trim();
  if (!name) throw new OfficeFileError('缺少文件名，如 报告.docx。');
  // A file is read where the person says it is, and written only where they say to put it.
  const told = word => reading ? said.includes(word) : putIn[word].test(said);
  let id = null, outside = null;
  if (p.isAbsolute(name) || /^[a-z]:[\\/]/i.test(name)) {
    const full = p.resolve(name);
    id = relativeTo(root, full, p);
    if (id === null) {
      const parent = p.dirname(full);
      const named = namesFolder(said, parent);
      const near = nearRelative(root, full, p);
      // Off by blanks alone it is the case folder, also where an earlier slip has left such a folder behind.
      if (near && !named && (near.off === 0 || !await folderExists(parent))) id = near.rest;
      else if (!named && !Object.keys(places).some(word => told(word) && places[word].some(one => p.resolve(home, one) === parent)))
        throw new OfficeFileError(reading ? '这个位置不在本案文件夹里，用户也没有提到它。请用户把文件放进本案文件夹。' : '这个位置不在本案文件夹里，用户也没有点名要存到那里。只写文件名即可，如 “' + p.basename(full) + '”。');
      else outside = {folder: parent, base: p.basename(full)};
    }
  } else {
    const parts = slashes(name).split('/').filter(part => part && part !== '.');
    const place = Object.keys(places).find(word => parts.length === 2 && parts[0] === word && told(word));
    if (place) {
      for (const one of places[place]) if (!outside && await folderExists(p.join(home, one))) outside = {folder: p.join(home, one), base: parts[1]};
      if (!outside) throw new OfficeFileError(`没有找到用户的“${place}”文件夹，请只写文件名，存到本案文件夹。`);
    } else {
      // The full path without its first slash or drive is still the case folder, not a tree inside it.
      const bare = slashes(root).split('/').slice(1), near = parts.length > bare.length && bare.length > 1 && nearRelative(bare.join('/'), parts.join('/'), p);
      id = near ? near.rest : parts.join('/');
    }
  }
  if (outside) {
    checkName(outside.base);
    if (!await folderExists(outside.folder)) throw new OfficeFileError('用户点名的文件夹不存在，没有新建。请核对位置，或只写本案文件夹里的文件名。');
    return {file: p.join(outside.folder, outside.base), id: null, inside: false};
  }
  const parts = id.split('/').filter(Boolean);
  if (!reading) parts.forEach(checkName);
  else if (parts.some(part => part === '..' || part.includes('\0'))) throw new OfficeFileError('只写本案文件夹里的文件名。');
  if (!parts.length) throw new OfficeFileError('缺少文件名，如 报告.docx。');
  if (parts.length > 6) throw new OfficeFileError('文件夹层级太深，本案文件里看不到，请直接存在本案文件夹。');
  const file = p.join(root, ...parts);
  // Word and Excel open no longer path on Windows, though the file itself could be written.
  if (Buffer.byteLength(parts.at(-1)) > 240 || p.sep === '\\' && file.length > 215) throw new OfficeFileError('文件名太长，存下后 Word、Excel 打不开，请换短一些的名字。');
  return {file, id: parts.join('/'), inside: true};
}

// What a file or a message says is not where it goes.
const CONTENT = new Set(['content', 'old_string', 'new_string', 'old_str', 'new_str', 'description', 'prompt', 'text', 'query', 'questions']);
const PATHS = new Set(['file_path', 'path', 'input', 'cwd', 'workdir', 'directory']);

/** Why a call of any file or command tool must not run as written, or null. */
export function pathObjection(args, root, said = '', p = path) {
  if (!args || typeof args !== 'object') return null;
  for (const [key, value] of Object.entries(args)) {
    if (typeof value !== 'string' || CONTENT.has(key)) continue;
    // Only the lines that name files in a patch.
    const text = key === 'patch' ? (value.match(/^\*\*\* (?:Add|Update|Delete|Move)[^\n]*/gm) ?? []).join('\n') : value;
    let wrong = lookalikes(text, root, p).find(one => !said.includes(one));
    if (!wrong && PATHS.has(key) && p.isAbsolute(value) && relativeTo(root, p.resolve(value), p) === null && p.resolve(value) !== p.resolve(root)) {
      const near = nearRelative(root, p.resolve(value), p);
      if (near?.off === 0 && !said.includes(value) && !lookalikes(value, root, p).some(one => said.includes(one))) wrong = value;
    }
    if (wrong) return '路径抄错了，没有执行，也没有新建文件夹。当前目录就是本案文件夹，只写文件名或相对路径，如 “'
      + (PATHS.has(key) && p.basename(value) !== p.basename(root) ? p.basename(value) : '报告.docx') + '”，不要写完整路径。';
  }
  return null;
}
