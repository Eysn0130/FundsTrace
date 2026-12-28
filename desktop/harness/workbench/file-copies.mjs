// Copies of the case folder's files, taken before a tool of the Agent may touch them. What a tool leaves is looked at
// afterwards: a file it broke is put back at once, and one it changed keeps its former version beside it, under the
// name 本案文件 shows. This holds whatever the model does, and changes nothing in what tools are allowed to do.
import {createHash, randomUUID} from 'node:crypto';
import {constants, createReadStream} from 'node:fs';
import {copyFile, link, lstat, mkdir, open, readFile, rename, rm, unlink, writeFile} from 'node:fs/promises';
import path from 'node:path';
import {listOutputs} from './outputs.mjs';
import {readDocx, readPptx, readXlsx} from './office-read.mjs';
import {unzip} from './office-zip.mjs';

// Larger files are compared by their parts' names only, and their changes are not listed.
const PARSED = 24 * 1024 * 1024, LISTED = 6 * 1024 * 1024, CELLS = 60_000;
const extension = name => path.extname(name).slice(1).toLowerCase();
const PICTURE = /^(?:png|jpe?g|gif|bmp|webp|tiff?|ico|heic|heif|avif)$/, ARCHIVE = /^(?:zip|rar|7z|gz|tgz|tar|bz2|xz|cab|iso)$/;
const family = ext => /^do[ct][xm]$/.test(ext) ? 'docx' : /^xl[st][xm]$/.test(ext) ? 'xlsx' : /^(?:ppt|pot|pps)[xm]$/.test(ext) ? 'pptx' : null;
/** What a file of this name is to a person, when plain text can never be it; null for everything else. */
export function binaryKind(name) {
  const ext = extension(String(name).replace(/[. ]+$/, ''));
  if (family(ext) === 'docx' || /^(?:doc|odt|wps)$/.test(ext)) return 'Word 文件';
  if (family(ext) === 'xlsx' || /^(?:xls|xlsb|xlt|ods|et)$/.test(ext)) return 'Excel 文件';
  if (family(ext) === 'pptx' || /^(?:ppt|pps|odp|dps)$/.test(ext)) return 'PowerPoint 文件';
  if (ext === 'pdf') return 'PDF 文件';
  if (PICTURE.test(ext)) return '图片';
  if (ARCHIVE.test(ext)) return '压缩包';
  return null;
}
const packed = ext => family(ext) !== null || /^(?:xlsb|odt|ods|odp|zip|epub)$/.test(ext);
/** Whether the bytes begin as a file of that name must. Null where the name promises nothing. */
export function begins(name, head) {
  const ext = extension(name), hex = head.subarray(0, 16).toString('hex'), text = head.toString('latin1');
  // An Office file with a password is an old container under the new name.
  const container = hex.startsWith('d0cf11e0'), zipped = hex.startsWith('504b0304') || hex.startsWith('504b0506');
  if (packed(ext)) return zipped || container && ext !== 'zip';
  // Old names are also given to new files and web pages.
  if (/^(?:doc|xls|ppt|et|wps|dps|xlt|pps)$/.test(ext)) return container || zipped || /^\s*(?:<|\{\\rtf)/.test(text);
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
  const files = unzip(bytes), main = MAIN[family(ext)];
  if (main && !files.has(main)) throw Error('missing main part');
  return files;
}
// Word gives every document notes that only draw the line above notes.
const written = ([part, data]) => !/notes\.xml$/.test(part) || !part.startsWith('word/') || /<(?:\w+:)?(?:foot|end)note\b(?![^>]*\btype=)/.test(data.toString('utf8'));
const PAGES = ['工作表', '幻灯片'];
/** Kinds of content that `before` holds more of than `after`. Fewer pages are a choice that is seen, and what was on them goes too. */
function dropped(before, after) {
  const count = (files, name) => [...files].filter(one => name.test(one[0]) && written(one)).length;
  const lost = KINDS.filter(([, name]) => count(before, name) > count(after, name)).map(([kind]) => kind);
  return lost.some(kind => PAGES.includes(kind)) ? {pages:lost.filter(kind => PAGES.includes(kind)), silent:lost.filter(kind => kind === '宏')} : {pages:[], silent:lost};
}

// Every text, or every cell by its place, with how often it stands there.
function contents(kind, bytes) {
  const out = new Map();
  if (kind === 'xlsx') {
    for (const sheet of readXlsx(bytes)) for (const cell of sheet.cells.values()) {
      if (cell.value !== null || cell.formula !== null) out.set(sheet.name + '!' + cell.ref, cell.formula !== null ? '=' + cell.formula : cell.value);
    }
  } else {
    const add = text => out.set(text, (out.get(text) ?? 0) + 1);
    for (const one of kind === 'docx' ? readDocx(bytes) : readPptx(bytes).flat()) if (one.table) one.table.flat().forEach(add); else one.text.split('\n').filter(Boolean).forEach(add);
  }
  return out;
}
const brief = text => { const line = text.replace(/\s+/g, ' ').trim(); return '“' + (line.length > 40 ? line.slice(0, 40) + '…' : line) + '”'; };
/** What is different to a reader between two versions, in a few words; '' when it cannot be told. */
export function difference(name, before, after) {
  const kind = family(extension(name));
  if (!kind || before.length + after.length > LISTED) return '';
  try {
    const [was, now] = [before, after].map(bytes => unzip(bytes)), {pages} = dropped(was, now), fewer = pages.length ? `少了原来的${pages.join('、')}。` : '';
    // The size of what is packed decides how long reading takes.
    for (const files of [was, now]) if ([...files].reduce((n, [part, data]) => n + (/\.xml$/.test(part) ? data.length : 0), 0) > CELLS * 200) return fewer;
    const a = contents(kind, before), b = contents(kind, after), lines = [];
    let count = 0;
    const say = text => { count++; if (lines.length < 8) lines.push(text()); };
    for (const key of new Set([...a.keys(), ...b.keys()])) {
      if (a.get(key) === b.get(key)) continue;
      if (kind === 'xlsx') say(() => `${key}：${brief(a.get(key) ?? '')}改为${brief(b.get(key) ?? '')}`);
      else say(() => ((a.get(key) ?? 0) > (b.get(key) ?? 0) ? '去掉' : '加上') + brief(key));
    }
    return fewer + (count ? `内容改动 ${count} 处：${lines.join('；')}${count > lines.length ? '；……' : ''}。` : '文字和单元格内容没有变化。');
  } catch { return ''; }
}

const digest = (file, size) => new Promise((done, fail) => { const hash = createHash('sha256'); createReadStream(file, size ? {end:size - 1} : {}).on('error', fail).on('data', part => hash.update(part)).on('end', () => done(hash.digest('hex'))); });
const statOf = info => [info.dev, info.ino, info.size, info.mtimeNs, info.ctimeNs].join(':');
// File times move in steps, on Windows of some milliseconds and on some drives of two seconds: details taken this soon
// after a change can stay the same through the next one. The content decides, for every file up to WHOLE and for a
// larger one whose details are that new.
const STEP = 2100, WHOLE = 32 * 1024 * 1024;
const RECOVERY = '未采用文件恢复';
const generated = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const fileKey = info => [info.dev, info.ino, info.birthtimeNs].join(':');
const fresh = stat => { const [, , , modified, changed] = stat.split(':'); return Date.now() - Number((BigInt(modified) > BigInt(changed) ? BigInt(modified) : BigInt(changed)) / 1000000n) < STEP; };
const detailsOf = file => lstat(file, {bigint:true}).then(info => info.isFile() ? statOf(info) : null, error => { if (['ENOENT', 'ENOTDIR'].includes(error?.code)) return null; throw error; });
const again = async work => {
  for (let tries = 0; ; tries++) {
    try { return await work(); }
    catch (error) { if (!['EPERM', 'EBUSY', 'EACCES'].includes(error?.code) || tries > 4) throw error; await new Promise(done => setTimeout(done, 100 * (tries + 1))); }
  }
};

/**
 * `root`: the case folder. `store`: a private folder beside it. `opens(name, bytes)`: whether the office engine opens
 * the file, or null when it cannot say.
 *
 * Every file has one record: the version last seen while no tool was at work. A record is replaced only once what
 * became of it is dealt with, so the last good version is never given up for a damaged one.
 */
export function fileCopies(root, store, {opens = async () => null, look = detailsOf} = {}) {
  // own: versions that are the Agent's by name. made: versions that came while only the Agent was at work.
  const kept = new Map(), own = new Map(), made = new Map(), marker = path.join(store, 'pending.json');
  const retired = path.join(store, 'settled.json'), links = path.join(store, 'recovery-links.json');
  const recoveryLinks = new Map();
  let turn = Promise.resolve();
  const inTurn = work => { const next = turn.then(work); turn = next.catch(() => {}); return next; };
  const at = id => path.join(root, ...id.split('/'));
  async function save(target, records) {
    const temp = path.join(store, randomUUID() + '.pending');
    await writeFile(temp, JSON.stringify(records), {flag:'wx'});
    try { await rename(temp, target); }
    catch (error) { await rm(temp, {force:true}).catch(() => {}); throw error; }
  }
  async function read(target) {
    try { return JSON.parse(await readFile(target, 'utf8')); }
    catch (error) { if (error?.code !== 'ENOENT') throw error; return []; }
  }
  // Do not attribute a recovery link to the tool as a newly created file.
  // It still needs a backup before the next tool, just like any user save.
  async function workingFiles() {
    const files = [], remaining = new Set(recoveryLinks.keys());
    for (const file of await listOutputs(root)) {
      if (recoveryLinks.has(file.id)) {
        remaining.delete(file.id);
        const current = await lstat(at(file.id), {bigint:true}).catch(() => null);
        if (current?.isFile() && current.ino && fileKey(current) === recoveryLinks.get(file.id)) continue;
        recoveryLinks.delete(file.id);
      }
      files.push(file);
    }
    for (const id of remaining) recoveryLinks.delete(id);
    return files;
  }
  const sure = record => !record.fresh && record.size > WHOLE;
  const drop = async (id, record) => { kept.delete(id); await rm(record.copy, {force:true}).catch(() => {}); };

  async function hold(id, saved) {
    const stat = await look(at(id)), old = kept.get(id);
    if (!stat) return;
    const soon = fresh(stat);
    if (old?.stat === stat && await detailsOf(old.copy) && (sure(old) || await digest(at(id)) === old.hash)) { old.fresh &&= soon; return; }
    const copy = path.join(store, randomUUID());
    try {
      await copyFile(at(id), copy, constants.COPYFILE_EXCL | constants.COPYFILE_FICLONE);
      // Written to while it was copied: the copy may be half of each.
      if (await look(at(id)) !== stat) throw Object.assign(Error('changed'), {code:'EBUSY'});
      // A process that outlived its call may have broken the file since: then the last good version is not given up.
      if (old && await detailsOf(old.copy) && (old.size && !(await lstat(copy)).size || await broken(id, old, {file:copy}))) saved.push({id, copy:await beside(id, old.copy, old.hash)});
      kept.set(id, {stat, copy, hash:await digest(copy), fresh:soon, size:(await lstat(copy)).size});
    } catch (error) { await rm(copy, {force:true}); if (error?.code === 'ENOENT') return; throw error; }
    if (old) await rm(old.copy, {force:true}).catch(() => {});
  }

  /**
   * Before a tool runs: a copy of each file as it is now. `more`: files it names that the list may not show. `mentions`:
   * whether the call names a file; such a file must be copied, while another one that is busy does not stop the call.
   * While `busy()`, something else is at work: only what has no copy yet is added. `begin` runs as soon as the copies
   * are there, before any other call has its turn. Returns [{id, copy}] of versions that had to be put beside a file.
   */
  const take = ({more = [], mentions = () => true, busy = () => false, begin = () => {}} = {}) => inTurn(async () => {
    if ([...kept.values()].some(record => record.displaced)) throw Error('An interrupted restore still needs its copies');
    const running = busy(), saved = [];
    await mkdir(store, {recursive:true, mode:0o700});
    const ids = new Set([...(await listOutputs(root)).map(one => one.id), ...more]);
    for (const id of ids) {
      if (running && kept.has(id)) continue;
      const needed = more.includes(id) || mentions(id);
      try { await (needed ? again(() => hold(id, saved)) : hold(id, saved)); }
      catch (error) {
        // An unchanged file that is temporarily locked already has its copy. Never run an
        // unrestricted command past a file we have no permission to back up.
        if (needed || ['ENOSPC', 'EDQUOT', 'EMFILE'].includes(error?.code)) throw error;
        if (error?.code === 'EACCES' && kept.get(id)?.stat !== await look(at(id))) throw error;
      }
    }
    if (!running) for (const [id, record] of [...kept]) if (!await look(at(id))) await drop(id, record);
    await save(marker, [...kept].map(([id, {stat, copy, hash, fresh, size}]) => [id, {stat, copy:path.basename(copy), hash, fresh, size}]));
    begin();
    return saved;
  });

  // The name the case's own editor gives its copies.
  async function beside(id, from, hash, word = '保存前') {
    const {dir, name:full, ext} = path.parse(at(id)), name = full.replace(/（保存前-[0-9a-f]+）$/, '');
    let last;
    for (const folder of dir === root ? [root] : [dir, root]) for (const length of [12, 64]) {
      const file = path.join(folder, `${name.slice(0, 48)}（${word}-${hash.slice(0, length)}）${ext}`);
      try {
        await mkdir(folder, {recursive:true});
        try { await copyFile(from, file, constants.COPYFILE_EXCL); }
        catch (error) { if (error?.code !== 'EEXIST' || await digest(file) !== hash) throw error; }
        return path.relative(root, file).split(path.sep).join('/');
      } catch (error) { last = error; }
    }
    throw last;
  }
  /** Why the new version must not stay, or ''. A file that was already unlike its name is left to the person. */
  async function broken(id, record, {file = at(id), mayDrop = true, engine = false} = {}) {
    const ext = extension(id);
    if (begins(id, await headOf(record.copy)) === false) return '';
    const head = await headOf(file);
    if (begins(id, head) === false) return `已不是${binaryKind(id) ?? '原来的格式'}`;
    if (!packed(ext) || head[0] !== 0x50 || (await lstat(record.copy)).size > PARSED || (await lstat(file)).size > PARSED) return '';
    const before = await readFile(record.copy), after = await readFile(file);
    let was, now;
    try { was = partsOf(ext, before); } catch { return ''; }
    try { now = partsOf(ext, after); } catch (error) { return error.unread ? '' : '已经打不开'; }
    const lost = family(ext) && !mayDrop ? dropped(was, now).silent : [];
    if (lost.length) return `丢了原来的${lost.join('、')}`;
    // The engine can fail for a reason of its own: the former version must open, and the new one fail twice.
    if (engine && family(ext) && await opens(id, after) === false && await opens(id, before) && await opens(id, after) === false) return '已经打不开';
    return '';
  }
  async function recoveryFolder() {
    const folder = path.join(root, RECOVERY);
    await mkdir(folder, {recursive:true, mode:0o700});
    if (!(await lstat(folder)).isDirectory()) throw Error('The recovery folder is unavailable');
    return folder;
  }

  // An editor can still write through a handle opened before the move, even after every
  // digest matched. Keep the inode itself under a visible, non-document name. Equal bytes
  // on another inode are not interchangeable. A retry reuses exactly this same link.
  async function retain(id, displaced) {
    const info = await lstat(displaced, {bigint:true});
    if (!info.isFile() || (process.platform !== 'win32' && (info.mode & 0o111n))) throw Error('Not a regular data file');
    const folder = await recoveryFolder();
    const key = createHash('sha256').update([path.basename(displaced), info.dev, info.ino, info.birthtimeNs].join(':')).digest('hex').slice(0, 24);
    const name = path.basename(id).slice(0, 48) + '（恢复副本-' + key + '）.ft-recovery';
    const target = path.join(folder, name);
    try { await link(displaced, target); }
    catch (error) {
      if (error?.code !== 'EEXIST') throw error;
      const existing = await lstat(target, {bigint:true});
      if (!existing.isFile() || !info.ino || info.dev !== existing.dev || info.ino !== existing.ino) throw error;
    }
    const alias = RECOVERY + '/' + name;
    recoveryLinks.set(alias, fileKey(info));
    await save(links, [...recoveryLinks]);
    await unlink(displaced);
    return alias;
  }

  async function release(id, record) {
    const alias = await retain(id, record.copy + '.displaced');
    record.displaced = false;
    return alias;
  }

  // A user may have saved just before the move, just after it, or both. Restore a
  // vacant name without coupling subsequent edits of that name to the recovery link.
  async function recover(id, record) {
    const file = at(id), displaced = record.copy + '.displaced';
    if (!await look(file)) {
      const temp = record.copy + '.returning';
      // A crash during the copy, or a save through a still-open handle,
      // may have left a different version here. Preserve it before retry.
      if (await detailsOf(temp)) await retain(id, temp);
      await copyFile(displaced, temp, constants.COPYFILE_EXCL | constants.COPYFILE_FICLONE);
      try { await link(temp, file); }
      catch (error) { if (error?.code !== 'EEXIST') throw error; }
      finally { await unlink(temp); }
    }
    await release(id, record);
  }

  /** Move first and check what actually moved. Publishing a complete file with link never
   * replaces a concurrent save. The private copy stays independent of subsequent in-place edits. */
  async function putBack(id, record, judged, content) {
    const file = at(id), temp = path.join(path.dirname(file), '.' + randomUUID() + '.tmp');
    const ready = record.copy + '.ready', displaced = record.copy + '.displaced';
    await copyFile(record.copy, ready, constants.COPYFILE_EXCL);
    try {
      // Check hard-link support across the two folders before moving anything out of the way.
      await link(ready, temp);
      try { if (await look(file) !== judged || await digest(file) !== content || await look(file) !== judged) return null; }
      finally { await unlink(temp); }
      if (await digest(ready) !== record.hash) throw Error('The prepared file changed');
      await recoveryFolder();
      const source = await lstat(file);
      if (!source.isFile() || (process.platform !== 'win32' && (source.mode & 0o111))) throw Error('Not a regular data file');
      if (await lstat(displaced).catch(error => { if (error?.code !== 'ENOENT') throw error; })) throw Error('A prior restore is still pending');
      await again(() => rename(file, displaced));
      record.displaced = true;
      if (await digest(displaced) !== content) return null;
      const refused = begins(id, await headOf(displaced)) === false ? '' : await beside(id, displaced, content, '未采用');
      try { await link(ready, file); }
      catch (error) { if (error?.code === 'EEXIST') return null; throw error; }
      if (await digest(file) !== record.hash || await digest(displaced) !== content) return null;
      const recovery = await release(id, record);
      return {refused:refused || recovery, recovery};
    } finally {
      await rm(ready, {force:true}).catch(() => {});
      if (record.displaced) await recover(id, record);
    }
  }

  async function one(id, record, {certain, mayDrop, mentions, arrived}) {
    if (record.displaced) { await recover(id, record); certain = false; }
    const file = at(id), stat = await look(file);
    if (stat === record.stat && sure(record)) return null;
    const soon = stat && fresh(stat);
    let hash = null;
    // By its details nothing happened, and another program keeps it from being read: looked at again next time.
    if (stat === record.stat) { try { hash = await digest(file); } catch (error) { if (['EBUSY', 'EPERM', 'EACCES'].includes(error?.code)) return null; throw error; } }
    else if (stat) hash = await again(() => digest(file));
    if (hash === record.hash) { record.stat = stat; record.fresh = soon; return null; }
    const mine = own.get(id) === record.hash;
    if (!stat) {
      // Moved or renamed, it is all still there.
      const moved = (await arrived()).find(([, other]) => other === record.hash);
      if (moved && mine) own.set(moved[0], record.hash);
      const copy = moved || mine ? '' : await beside(id, record.copy, record.hash);
      await drop(id, record);
      return moved ? null : {id, gone:true, copy};
    }
    if (certain) {
      const why = await broken(id, record, {mayDrop:mayDrop || made.get(id) === record.hash, engine:true});
      if (why) {
        // On failure the next check runs with uncertain authorship. Even the Agent's
        // own last good file must then be kept beside what could not be restored.
        own.delete(id);
        const back = await putBack(id, record, stat, hash);
        // Saved again meanwhile: looked at anew.
        if (!back) return one(id, record, {certain:false, mayDrop, mentions, arrived});
        record.stat = await look(file);
        record.fresh = true;
        return {id, restored:true, why, copy:back.refused,
          change:back.refused === back.recovery ? '' : `若其他程序仍在保存这份文件，请一并核对：${back.recovery}`};
      }
    }
    // Only written on, as a log is: the former version is still all there.
    const {size} = await lstat(record.copy);
    if (!binaryKind(id) && (await lstat(file)).size > size && (!size || await digest(file, size) === record.hash)) {
      if (mine) own.set(id, hash);
      await drop(id, record);
      return {id, change:''};
    }
    const small = size + (await lstat(file)).size <= LISTED;
    const change = small ? difference(id, await readFile(record.copy), await readFile(file)) : '';
    // The Agent's own last version is no loss. Any other is kept where the person can see it.
    const copy = mine ? '' : await beside(id, record.copy, record.hash);
    if (certain && mentions(id)) own.set(id, hash); else own.delete(id);
    if (certain) made.set(id, hash);
    await drop(id, record);
    return {id, copy, change};
  }
  /**
   * After a tool ran. `certain`: what changed did so while the tool was at work and nothing else is, so a broken file
   * is put back. Otherwise it may be the person's: it stays, and the former version is kept beside it. `mayDrop`: the
   * person asked for something to be taken out. Only files the call names count as the Agent's own afterwards.
   * Returns [{id, restored, why, copy, gone, change}]; `failed` is set where a file could not be dealt with.
   */
  const settle = ({certain = true, mayDrop = false, mentions = () => false} = {}) => inTurn(async () => {
    const done = [];
    let list;
    const arrived = () => list ??= workingFiles().then(files => Promise.all(files.filter(file => !kept.has(file.id)).map(async file => [file.id, await digest(at(file.id)).catch(() => '')])));
    for (const [id, record] of [...kept]) {
      try { const result = await one(id, record, {certain, mayDrop, mentions, arrived}); if (result) done.push(result); }
      catch { done.push({id, failed:true}); }
    }
    // Files that are new since the copies were taken. `invalid`: not what their names say.
    const changed = new Set(done.map(file => file.id)), copies = new Set(done.map(file => file.copy));
    for (const {id} of await workingFiles()) {
      if (kept.has(id) || changed.has(id) || copies.has(id)) continue;
      if (certain) { const hash = await digest(at(id)).catch(() => ''); made.set(id, hash); if (mentions(id)) own.set(id, hash); }
      if (binaryKind(id) && begins(id, await headOf(at(id)).catch(() => Buffer.alloc(0))) === false) done.push({id, invalid:true});
    }
    return done;
  });
  /** Nothing is at work any more. */
  const rest = () => inTurn(() => rename(marker, retired));

  /** Take up an interrupted restore before allowing new work. Clean only registered,
   * unchanged private copies. A file's mere presence in the store grants no ownership. */
  const resume = () => inTurn(async () => {
    for (const [id, key] of await read(links)) {
      if (typeof id === 'string' && id.startsWith(RECOVERY + '/') && id.endsWith('.ft-recovery')) recoveryLinks.set(id, key);
    }
    for (const [id, {stat, copy, hash, fresh, size}] of await read(marker)) {
      if (!generated.test(copy) || typeof id !== 'string' || path.isAbsolute(id)
          || id.split('/').some(part => !part || part === '.' || part === '..' || (path.sep === '\\' && part.includes('\\')))) throw Error('Invalid pending file copy');
      const file = path.join(store, copy);
      const displaced = !!await detailsOf(file + '.displaced');
      // A completed item can already have dropped its copy. A temporarily unreadable
      // one must not be treated as completed and removed by the cleanup below.
      if (!displaced && !await detailsOf(file)) continue;
      if (await digest(file) !== hash) throw Error('The pending file copy has changed');
      kept.set(id, {stat, copy:file, hash, fresh, size, displaced});
      // A crash between link and unlink can leave an extra name for the
      // live file. Its contents may have changed through an editor since.
      for (const suffix of ['.ready', '.returning']) {
        const temp = file + suffix;
        if (!await detailsOf(temp)) continue;
        const info = await lstat(temp, {bigint:true});
        const live = await lstat(at(id), {bigint:true}).catch(error => {
          if (!['ENOENT', 'ENOTDIR'].includes(error?.code)) throw error;
        });
        if (info.ino && live?.isFile() && fileKey(info) === fileKey(live)) await unlink(temp);
        else if (suffix === '.ready' ? await digest(temp) === hash
                 : displaced && await digest(temp) === await digest(file + '.displaced')) await unlink(temp);
        else await retain(id, temp);
      }
    }
    const used = new Set([...kept.values()].map(record => path.basename(record.copy)));
    for (const [, {copy, hash}] of await read(retired)) {
      if (used.has(copy) || !generated.test(copy)) continue;
      const file = path.join(store, copy);
      if (!await detailsOf(file + '.displaced') && await detailsOf(file) && await digest(file) === hash) await unlink(file);
    }
    return kept.size > 0;
  });
  return {take, settle, rest, resume};
}
