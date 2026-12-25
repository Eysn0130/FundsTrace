// Copies of the case folder's files, taken before a tool of the Agent may touch them. What a tool leaves is looked at
// afterwards: a file it broke is put back at once, and one it changed keeps its former version beside it, under the
// name 本案文件 shows. This holds whatever the model does, and changes nothing in what tools are allowed to do.
import {createHash, randomUUID} from 'node:crypto';
import {constants, createReadStream} from 'node:fs';
import {copyFile, lstat, mkdir, open, readFile, readdir, rename, rm, unlink, writeFile} from 'node:fs/promises';
import path from 'node:path';
import {listOutputs} from './outputs.mjs';
import {readDocx, readPptx, readXlsx} from './office-read.mjs';
import {unzip} from './office-zip.mjs';

const PARSED = 24 * 1024 * 1024;
const extension = name => path.extname(name).slice(1).toLowerCase();
const PACKED = /^(?:docx|docm|dotx|xlsx|xlsm|xltx|pptx|pptm|potx|odt|ods|odp|zip|epub)$/, LEGACY = /^(?:doc|xls|ppt|et|wps|dps)$/;
const PICTURE = /^(?:png|jpe?g|gif|bmp|webp|tiff?|ico|heic|heif|avif)$/, ARCHIVE = /^(?:zip|rar|7z|gz|tgz|tar|bz2|xz|cab|iso)$/;
/** What a file of this name is to a person, when plain text can never be it; null for everything else. */
export function binaryKind(name) {
  const ext = extension(String(name));
  if (/^(?:doc|dot|odt|wps)[xm]?$/.test(ext)) return 'Word 文件';
  if (/^(?:xls|xlt|ods|et)[xmb]?$/.test(ext)) return 'Excel 文件';
  if (/^(?:ppt|pot|pps|odp|dps)[xm]?$/.test(ext)) return 'PowerPoint 文件';
  if (ext === 'pdf') return 'PDF 文件';
  if (PICTURE.test(ext)) return '图片';
  if (ARCHIVE.test(ext)) return '压缩包';
  return null;
}
/** Whether the bytes begin as a file of that name must. Null where the name promises nothing. */
export function begins(name, head) {
  const ext = extension(name), hex = head.subarray(0, 16).toString('hex'), text = head.toString('latin1');
  if (PACKED.test(ext)) return hex.startsWith('504b0304') || hex.startsWith('504b0506');
  // Old Office names are also given to web pages and new files; only plain bytes under them are looked for.
  if (LEGACY.test(ext)) return hex.startsWith('d0cf11e0') || hex.startsWith('504b0304') || /^\s*(?:<|\{\\rtf)/.test(text) || head.length > 64;
  if (ext === 'pdf') return text.includes('%PDF-');
  if (ext === 'png') return hex.startsWith('89504e47');
  if (/^jpe?g$/.test(ext)) return hex.startsWith('ffd8ff');
  if (ext === 'gif') return text.startsWith('GIF8');
  if (ext === 'bmp') return text.startsWith('BM');
  if (ext === 'webp') return text.startsWith('RIFF') && text.slice(8, 12) === 'WEBP';
  if (/^tiff?$/.test(ext)) return /^(?:49492a00|4d4d002a|49492b00|4d4d002b)/.test(hex);
  if (ext === 'rar') return text.startsWith('Rar!');
  if (ext === '7z') return hex.startsWith('377abcaf');
  if (/^t?gz$/.test(ext)) return hex.startsWith('1f8b');
  return null;
}
async function headOf(file, size = 1024) {
  const handle = await open(file, 'r');
  try { const {buffer, bytesRead} = await handle.read(Buffer.alloc(size), 0, size, 0); return buffer.subarray(0, bytesRead); }
  finally { await handle.close(); }
}

const MAIN = {docx:'word/document.xml', xlsx:'xl/workbook.xml', pptx:'ppt/presentation.xml'};
// What scripts drop without a word when they write a whole file anew.
const KINDS = [['批注', /\/(?:comments\d*|comments\/comment\d*)\.xml$/], ['页眉', /^word\/header\d*\.xml$/], ['页脚', /^word\/footer\d*\.xml$/], ['脚注', /^word\/(?:foot|end)notes\.xml$/],
  ['图片', /\/media\//], ['图表', /\/charts\/chart\d*\.xml$/], ['嵌入文件', /\/embeddings\//], ['宏', /vbaProject\.bin$/], ['数据透视表', /\/pivotTables\//],
  ['工作表', /^xl\/worksheets\/[^/]+\.xml$/], ['幻灯片', /^ppt\/slides\/slide\d+\.xml$/], ['备注页', /^ppt\/notesSlides\/[^/]+\.xml$/]];
function partsOf(ext, bytes) {
  const files = unzip(bytes);
  if (MAIN[ext] && !files.has(MAIN[ext])) throw Error('missing main part');
  return files;
}
/** Kinds of content that `before` holds more of than `after`. */
const dropped = (before, after) => KINDS.filter(([, name]) => [...before.keys()].filter(one => name.test(one)).length > [...after.keys()].filter(one => name.test(one)).length).map(([kind]) => kind);

function contents(ext, bytes) {
  const out = new Map();
  if (ext === 'xlsx') for (const sheet of readXlsx(bytes)) for (const cell of sheet.cells.values()) {
    if (cell.value !== null || cell.formula !== null) out.set(sheet.name + '!' + cell.ref, cell.formula !== null ? '=' + cell.formula : cell.value);
  } else {
    const add = text => { let key = text; for (let n = 2; out.has(key); n++) key = text + '\0' + n; out.set(key, text); };
    const blocks = ext === 'docx' ? readDocx(bytes) : readPptx(bytes).flat();
    for (const one of blocks) if (one.table) one.table.flat().forEach(add); else one.text.split('\n').filter(Boolean).forEach(add);
  }
  return out;
}
const brief = text => { const line = text.replace(/\s+/g, ' ').trim(); return '“' + (line.length > 40 ? line.slice(0, 40) + '…' : line) + '”'; };
/** What is different to a reader between two versions, in a few words; '' when it cannot be told. */
export function difference(name, before, after) {
  const ext = extension(name);
  if (!MAIN[ext] || before.length + after.length > PARSED) return '';
  try {
    const a = contents(ext, before), b = contents(ext, after), lines = [];
    if (ext === 'xlsx') for (const key of new Set([...a.keys(), ...b.keys()])) { if (a.get(key) !== b.get(key)) lines.push(`${key}：${brief(a.get(key) ?? '')}改为${brief(b.get(key) ?? '')}`); }
    else { for (const [key, text] of a) if (!b.has(key)) lines.push('去掉' + brief(text)); for (const [key, text] of b) if (!a.has(key)) lines.push('加上' + brief(text)); }
    return lines.length ? `内容改动 ${lines.length} 处：${lines.slice(0, 8).join('；')}${lines.length > 8 ? '；……' : ''}。` : '文字和单元格内容没有变化。';
  } catch { return ''; }
}

const digest = file => new Promise((done, fail) => { const hash = createHash('sha256'); createReadStream(file).on('error', fail).on('data', part => hash.update(part)).on('end', () => done(hash.digest('hex'))); });
const statOf = info => [info.dev, info.ino, info.size, info.mtimeNs, info.ctimeNs].join(':');
const look = file => lstat(file, {bigint:true}).then(info => info.isFile() ? statOf(info) : null, error => { if (['ENOENT', 'ENOTDIR'].includes(error?.code)) return null; throw error; });
const again = async work => {
  for (let tries = 0; ; tries++) {
    try { return await work(); }
    catch (error) { if (!['EPERM', 'EBUSY', 'EACCES'].includes(error?.code) || tries > 4) throw error; await new Promise(done => setTimeout(done, 100 * (tries + 1))); }
  }
};

/**
 * `root`: the case folder. `store`: a private folder beside it. `opens(name, bytes)`: whether the office engine opens
 * the file, or null when it cannot say.
 */
export function fileCopies(root, store, {opens = async () => null} = {}) {
  const kept = new Map(), left = new Map(), marker = path.join(store, 'pending.json');
  let turn = Promise.resolve();
  const inTurn = work => { const next = turn.then(work); turn = next.catch(() => {}); return next; };
  const at = id => path.join(root, ...id.split('/'));

  async function hold(id) {
    const stat = await look(at(id)), old = kept.get(id);
    if (!stat || old?.stat === stat) return;
    const copy = path.join(store, randomUUID());
    try {
      await copyFile(at(id), copy, constants.COPYFILE_EXCL | constants.COPYFILE_FICLONE);
      // Written to while it was copied: the copy may be half of each.
      if (await look(at(id)) !== stat) throw Object.assign(Error('changed'), {code:'EBUSY'});
    } catch (error) { await rm(copy, {force:true}); if (error?.code === 'ENOENT') return; throw error; }
    kept.set(id, {stat, copy, hash:await digest(copy)});
    if (old) await rm(old.copy, {force:true});
  }
  const remember = () => writeFile(marker, JSON.stringify([...kept].map(([id, {stat, copy, hash}]) => [id, {stat, copy:path.basename(copy), hash, own:left.get(id) === hash}])));

  /** Before a tool runs: a copy of each file as it is now, or of the ones named. */
  const take = ids => inTurn(async () => {
    await mkdir(store, {recursive:true, mode:0o700});
    for (const id of ids ?? (await listOutputs(root)).map(one => one.id)) await again(() => hold(id));
    await remember();
  });

  async function beside(id, record) {
    const {dir, name, ext} = path.parse(at(id));
    for (const length of [8, 16, 64]) {
      const label = `${name.slice(0, 48)}（修改前-${record.hash.slice(0, length)}）${ext}`, file = path.join(dir, label);
      await mkdir(dir, {recursive:true});
      try { await copyFile(record.copy, file, constants.COPYFILE_EXCL); }
      catch (error) { if (error?.code !== 'EEXIST') throw error; if (await digest(file).catch(() => '') !== record.hash) continue; }
      return id.split('/').slice(0, -1).concat(label).join('/');
    }
    throw Error('No free name for the copy');
  }
  async function putBack(id, record) {
    const file = at(id), temp = path.join(path.dirname(file), '.' + randomUUID() + '.tmp');
    try { await copyFile(record.copy, temp, constants.COPYFILE_EXCL); await again(() => rename(temp, file)); }
    finally { await rm(temp, {force:true}); }
    if (await digest(file) !== record.hash) throw Error('The former file could not be put back');
  }
  /** Why the new version must not stay, or ''. A file that was already unlike its name is left to the person. */
  async function broken(id, record, mayDrop) {
    const file = at(id), ext = extension(id);
    if (begins(id, await headOf(record.copy)) === false) return '';
    if (begins(id, await headOf(file)) === false) return `已不是${binaryKind(id) ?? '原来的格式'}`;
    if (!PACKED.test(ext)) return '';
    if ((await lstat(record.copy)).size > PARSED * 4 || (await lstat(file)).size > PARSED * 4) return '';
    const before = await readFile(record.copy), after = await readFile(file);
    let was, now;
    try { was = partsOf(ext, before); } catch { return ''; }
    try { now = partsOf(ext, after); } catch { return '已经打不开'; }
    const lost = MAIN[ext] && !mayDrop ? dropped(was, now) : [];
    if (lost.length) return `丢了原来的${lost.join('、')}`;
    if (MAIN[ext] && await opens(id, after) === false && await opens(id, before) !== false) return '已经打不开';
    return '';
  }

  /**
   * After a tool ran. `alone`: nothing else that writes is running, so what is there now is finished. `mayDrop`: the
   * person asked for something to be taken out. Returns what was done: [{id, restored, why} | {id, copy, change}].
   */
  const settle = ({alone = true, mayDrop = false} = {}) => inTurn(async () => {
    const done = [];
    if (!kept.size) return done;
    let gone = null;
    for (const [id, record] of [...kept]) {
      const stat = await look(at(id));
      if (stat === record.stat) continue;
      const hash = stat && await again(() => digest(at(id)));
      if (hash === record.hash) { record.stat = stat; continue; }
      if (!alone) continue;
      if (stat) {
        let why = await broken(id, record, mayDrop);
        // Another program may be halfway through saving it.
        if (why) { await new Promise(next => setTimeout(next, 700)); why = await look(at(id)) ? await broken(id, record, mayDrop) : ''; }
        if (why) {
          try { await putBack(id, record); done.push({id, restored:true, why}); record.stat = await look(at(id)); }
          catch { done.push({id, copy:await beside(id, record), why}); kept.delete(id); await rm(record.copy, {force:true}); }
          continue;
        }
      } else {
        // Moved or renamed, it is all still there.
        gone ??= await Promise.all((await listOutputs(root)).filter(one => !kept.has(one.id)).map(async one => [one.id, await digest(at(one.id)).catch(() => '')]));
        const moved = gone.find(([, other]) => other === record.hash);
        if (moved) { if (left.get(id) === record.hash) left.set(moved[0], record.hash); kept.delete(id); await rm(record.copy, {force:true}); continue; }
      }
      const change = stat ? difference(id, await readFile(record.copy), await readFile(at(id))) : '';
      // The Agent's own earlier version is no loss. A version of anyone else is kept where the person can see it.
      done.push({id, gone:!stat, change, ...(left.get(id) === record.hash ? {} : {copy:await beside(id, record)})});
      kept.delete(id);
      await rm(record.copy, {force:true});
      if (stat) { left.set(id, hash); await again(() => hold(id)); }
    }
    return done;
  });
  /** Files there now that were not when copies were taken, as the Agent's own. `bad`: not what their names say. */
  const added = () => inTurn(async () => {
    const bad = [];
    for (const {id} of await listOutputs(root)) {
      if (kept.has(id) || left.has(id)) continue;
      left.set(id, await digest(at(id)).catch(() => ''));
      if (binaryKind(id) && begins(id, await headOf(at(id)).catch(() => Buffer.alloc(0))) === false) bad.push(id);
    }
    return bad;
  });
  const settled = () => inTurn(() => rm(marker, {force:true}));

  /** A Host that ended while a tool was at work: what that tool did is looked at now. Then the store starts empty. */
  const resume = () => inTurn(async () => {
    let records = [];
    try { records = JSON.parse(await readFile(marker, 'utf8')); } catch { /* Nothing was running. */ }
    for (const [id, {stat, copy, hash, own}] of records) {
      const file = path.join(store, path.basename(copy));
      if (await digest(file).catch(() => '') === hash) { kept.set(id, {stat, copy:file, hash}); if (own) left.set(id, hash); }
    }
    const used = new Set([...kept.values()].map(one => path.basename(one.copy)));
    for (const name of await readdir(store).catch(() => [])) if (!used.has(name)) await unlink(path.join(store, name)).catch(() => {});
    return kept.size > 0;
  });
  return {take, settle, added, settled, resume};
}
