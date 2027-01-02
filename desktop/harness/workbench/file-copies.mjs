// Copies of the case folder's files, taken before a tool of the Agent may touch them. What a tool leaves is looked at
// afterwards: a file it broke is put back at once, and one it changed keeps its former version beside it, under the
// name 本案文件 shows. This holds whatever the model does, and changes nothing in what tools are allowed to do.
import {createHash, randomUUID} from 'node:crypto';
import {constants, createReadStream} from 'node:fs';
import {copyFile, link, lstat, mkdir, open, readFile, readdir, rename, rm, unlink} from 'node:fs/promises';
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
  let kept = new Map();
  const retired = new Set(), own = new Map(), made = new Map(), marker = path.join(store, 'pending.json');
  let turn = Promise.resolve();
  const inTurn = work => { const next = turn.then(work); turn = next.catch(() => {}); return next; };
  const at = id => path.join(root, ...id.split('/'));
  const sure = record => !record.fresh && record.size > WHOLE;
  // During settlement the old marker is still the recovery authority. Its
  // copies may be retired only after that marker is removed or replaced.
  const drop = (id, record) => { kept.delete(id); retired.add(record.copy); };
  const retire = async () => {
    for (const file of retired) {
      try { await rm(file, {force:true}); retired.delete(file); } catch { /* try at the next checkpoint */ }
    }
  };

  // A pathname alone says nothing about the contents. Check a changed backup
  // against the saved digest without re-reading large untouched copies on every call.
  async function retained(record) {
    const stamp = await detailsOf(record.copy);
    if (!stamp) return false;
    if (record.copyStat === stamp) return true;
    if (await digest(record.copy) !== record.hash || await detailsOf(record.copy) !== stamp) return false;
    record.copyStat = stamp;
    return true;
  }

  async function hold(id, saved, needed, prepared) {
    const stat = await look(at(id)), old = kept.get(id);
    if (!stat) return;
    const soon = fresh(stat);
    const usable = old && await retained(old);
    if (usable && old.stat === stat) {
      if (sure(old)) return;
      try {
        if (await digest(at(id)) === old.hash) { old.fresh &&= soon; return; }
      } catch (error) {
        // An unrelated, locked original can wait only with its prior copy and
        // matching details. Once the bytes differ, a failed new copy must stop us.
        if (!needed && ['EBUSY', 'EPERM', 'EACCES'].includes(error?.code) && await look(at(id)) === stat) return;
        throw error;
      }
    }
    const copy = path.join(store, randomUUID());
    try {
      await copyFile(at(id), copy, constants.COPYFILE_EXCL | constants.COPYFILE_FICLONE);
      // Written to while it was copied: the copy may be half of each.
      if (await look(at(id)) !== stat) throw Object.assign(Error('changed'), {code:'EBUSY'});
      // A process that outlived its call may have broken the file since: then the last good version is not given up.
      if (usable && (old.size && !(await lstat(copy)).size || await broken(id, old, {file:copy}))) saved.push({id, copy:await beside(id, old.copy, old.hash)});
      const copyStat = await detailsOf(copy), hash = await digest(copy);
      if (!copyStat || await detailsOf(copy) !== copyStat || await look(at(id)) !== stat) throw Object.assign(Error('changed'), {code:'EBUSY'});
      prepared.set(id, {stat, copy, copyStat, hash, fresh:soon, size:(await lstat(copy)).size});
    } catch (error) { await rm(copy, {force:true}); if (error?.code === 'ENOENT' && !await look(at(id))) return; throw error; }
  }

  /**
   * Before a tool runs: a copy of each file as it is now. `more`: files it names that the list may not show. `mentions`:
   * whether the call names a file; such a file must be copied, while another one that is busy does not stop the call.
   * While `busy()`, something else is at work: only what has no copy yet is added. `begin` runs as soon as the copies
   * are there, before any other call has its turn. Returns [{id, copy}] of versions that had to be put beside a file.
   */
  const take = ({more = [], mentions = () => true, busy = () => false, begin = () => {}} = {}) => inTurn(async () => {
    const running = busy(), saved = [];
    await mkdir(store, {recursive:true, mode:0o700});
    if (await interrupted()) throw Error('A previous repair still needs attention');
    const ids = new Set([...(await listOutputs(root)).map(one => one.id), ...more]);
    const prepared = new Map(kept), staging = path.join(store, randomUUID() + '.partial');
    try {
      for (const id of ids) {
        if (running && kept.has(id)) {
          if (!await retained(kept.get(id))) throw Error('The active copy is unavailable');
          continue;
        }
        if (more.includes(id) || mentions(id)) await again(() => hold(id, saved, true, prepared));
        else await hold(id, saved, false, prepared);
      }
      if (!running) for (const id of prepared.keys()) if (!await look(at(id))) prepared.delete(id);
      const file = await open(staging, 'wx', 0o600);
      try {
        await file.writeFile(JSON.stringify([...prepared].map(([id, {stat, copy, hash, fresh, size}]) =>
          [id, {stat, copy:path.basename(copy), hash, fresh, size}])));
        await file.sync();
      } finally { await file.close(); }
      await rename(staging, marker);
    } catch (failure) {
      await rm(staging, {force:true}).catch(() => {});
      for (const [id, row] of prepared) if (row !== kept.get(id)) await rm(row.copy, {force:true}).catch(() => {});
      throw failure;
    }
    for (const [id, row] of kept) if (prepared.get(id) !== row) retired.add(row.copy);
    kept = prepared;
    begin();
    await retire();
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
        catch (error) { if (error?.code !== 'EEXIST') throw error; }
        if (!await matches(file, hash)) throw Error('Unverified sibling');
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
  // Only this private journal names a displaced file. The original backup
  // stays under the ordinary pending marker until recovery is reconciled.
  const repair = path.join(store, 'restoring.json');
  const jobFolder = token => path.join(store, 'restore-' + token);

  async function durable(file, row) {
    const dest = await open(file, 'wx', 0o600);
    try { await dest.writeFile(JSON.stringify(row)); await dest.sync(); }
    finally { await dest.close(); }
  }

  // A writer may legitimately keep its original handle after a name
  // change. Reconcile a later save even after the tool marker was retired.
  // The displaced file itself remains private and is never an agent output.
  // Publishing a verified sibling and delivering the notice are independent.
  // Only completed displacements need watching. A new host also replays any
  // unacknowledged notices retained by its predecessor, including older saves.
  const journals = new Map(), notices = new Map(), delivering = new Set();
  let inventoryNeeded = true, sawStore = false;

  async function publishNotice(receipt, value) {
    const fresh = path.join(path.dirname(receipt), randomUUID() + '.partial');
    await durable(fresh, value);
    await rename(fresh, receipt);
  }

  const localCopy = copy => typeof copy === 'string' && copy && copy !== '.' && copy !== '..'
    && !/[/\\:\0]/.test(copy) && path.basename(copy) === copy;
  async function matches(file, hash) {
    const prior = await detailsOf(file);
    return !!prior && await digest(file) === hash && await detailsOf(file) === prior;
  }
  // Keep a private, immutable copy while the UI delivery is outstanding. Both
  // the displaced handle and the visible sibling can change independently.
  const pendingFile = (dir, actual) => path.join(dir, 'pending-' + actual);
  async function retainSave(dir, source, actual) {
    const pending = pendingFile(dir, actual);
    if (await matches(pending, actual)) return pending;
    const partial = path.join(dir, randomUUID() + '.partial');
    await copyFile(source, partial, constants.COPYFILE_EXCL);
    try {
      if (!await matches(partial, actual)) throw Error('An editor save changed while being collected');
      const handle = await open(partial, 'r+');
      try { await handle.sync(); } finally { await handle.close(); }
      await link(partial, pending); // Never replace an earlier retained copy.
    } finally { await unlink(partial).catch(() => {}); }
    return pending;
  }

  const saveEntry = /^(?:saved|pending)-[0-9a-f]{64}$/;
  const validDigest = value => typeof value === 'string' && /^[0-9a-f]{64}$/.test(value);
  const caseName = id => typeof id === 'string' && id.split('/').every(part =>
    part && part !== '.' && part !== '..' && !/[\\:\u0000-\u001f]/.test(part));
  // A valid-looking name or digest can also be from the wrong repair. Bind
  // new results to the plan without copying a case path into another record.
  const journalCheck = ({token, id, content, restore, owner, why, refused}, {live, final, restored}) =>
    createHash('sha256').update(JSON.stringify([token, id, content, restore, owner, why, refused, live, final, restored])).digest('hex');
  // The empty key is the guard's shared queue for a subagent's work.
  const ownerOf = session => typeof session === 'string' ? session && createHash('sha256').update(session).digest('hex') : undefined;

  async function editorJournal(dir) {
    const planFile = path.join(dir, 'plan.json'), resultFile = path.join(dir, 'result.json');
    if (!(await lstat(dir)).isDirectory() || !await detailsOf(planFile) || !await detailsOf(resultFile))
      throw Error('Incomplete editor recovery record');
    const plan = JSON.parse(await readFile(planFile, 'utf8')), result = JSON.parse(await readFile(resultFile, 'utf8'));
    const {id, token, content, restore} = plan, {final, live, restored} = result;
    if (!caseName(id) || typeof token !== 'string' || 'restore-' + token !== path.basename(dir)
        || ![content, restore, live, final].every(validDigest)
        || typeof restored !== 'boolean' || restored && (final !== content || live !== restore))
      throw Error('Cannot identify a retained editor save');
    // Older journals have no check. Pin their verified fields for this mount.
    const check = journalCheck(plan, result), known = journals.get(dir);
    const legacy = result.check === undefined && plan.owner === undefined;
    if ((!legacy && result.check !== check) || (known && known.check !== check))
      throw Error('The editor recovery record changed');
    if (known) return known;
    const job = {id, final, check, displaced:path.join(dir, 'displaced')};
    if (restored && plan.owner !== undefined) {
      const {owner, why, refused:copy} = plan, receipt = path.join(dir, 'reported-' + check);
      if ((owner !== '' && !validDigest(owner)) || typeof why !== 'string' || (copy !== '' && !caseName(copy)))
        throw Error('Invalid restore notice');
      if (!await detailsOf(receipt)) job.notice = {owner, receipt, details:{id, why, copy}};
    }
    return job;
  }

  async function inventory() {
    let dirs;
    try { dirs = await readdir(store, {withFileTypes:true}); }
    catch (error) {
      // A read-only question need not have created the recovery folder.
      // Check again next turn without inventing an editor save. A folder
      // we have seen disappear while recovery is pending remains an error.
      if (error?.code === 'ENOENT' && !sawStore && !journals.size && !notices.size) return false;
      throw error;
    }
    sawStore = true;
    let retry = false;
    for (const entry of dirs) {
      if (!entry.isDirectory() || !/^restore-[a-f0-9-]{36}$/i.test(entry.name)) continue;
      const dir = path.join(store, entry.name);
      try {
        const files = new Set(await readdir(dir));
        // Preparation may stop before the move. Once there is a displaced file,
        // a retained save or a receipt, a missing index must stay visible and
        // retryable. Never infer a destination from the private files.
        if (!files.has('result.json') && !files.has('displaced') && ![...files].some(name => saveEntry.test(name))) continue;
        const job = await editorJournal(dir), {id} = job;
        journals.set(dir, job);
        for (const name of files) {
          if (!saveEntry.test(name)) continue;
          const actual = name.slice(name.indexOf('-') + 1), receipt = path.join(dir, 'saved-' + actual);
          if (notices.has(receipt)) continue;
          if (name.startsWith('pending-')) {
            // A restart can fall between retaining the bytes and publishing a sibling.
            if (!files.has('saved-' + actual)) notices.set(receipt, {id, actual});
            continue;
          }
          try {
            if (!await detailsOf(receipt)) throw Error('Invalid editor receipt');
            const previous = JSON.parse(await readFile(receipt, 'utf8'));
            if (actual !== previous.actual || !localCopy(previous.copy)) throw Error('Invalid editor receipt');
            if (previous.delivered !== true) notices.set(receipt, {id, actual, copy:previous.copy});
          } catch { retry = true; } // A single unusable notice cannot suppress unrelated saves.
        }
      } catch { retry = true; }
    }
    inventoryNeeded = retry;
    return retry;
  }

  async function collectSave(dir, job) {
    const {id, displaced} = job, stat = await detailsOf(displaced);
    if (!stat || job.checked === stat && !fresh(stat)) return;
    const live = await detailsOf(at(id));
    if (live && live.split(':').slice(0,2).join(':') === stat.split(':').slice(0,2).join(':')) return;
    const actual = await digest(displaced);
    if (stat !== await detailsOf(displaced)) throw Error('Editor is still saving');
    const receipt = path.join(dir, 'saved-' + actual);
    if (actual !== job.final && !notices.has(receipt) && !await detailsOf(receipt)) {
      await retainSave(dir, displaced, actual);
      notices.set(receipt, {id, actual});
    }
    job.checked = stat;
  }

  async function lateSaves() {
    const ready = [];
    let unresolved = inventoryNeeded && await inventory();
    for (const [dir, job] of journals) {
      try { await collectSave(dir, job); } catch { unresolved = true; }
    }
    for (const [receipt, record] of notices) {
      if (delivering.has(receipt)) continue;
      const dir = path.dirname(receipt);
      const {id, actual} = record;
      try {
        // An interrupted answer can outlive the records used at first publication.
        const job = await editorJournal(dir);
        const present = record.copy && await matches(at(record.copy), actual);
        const retained = pendingFile(dir, actual);
        if (!await matches(retained, actual)) {
          // Earlier installations only kept a receipt. Recover the exact
          // version if possible. A later save must never stand in for it.
          const source = present ? at(record.copy) : job.displaced;
          if (!await matches(source, actual)) throw Error('Retained save needs review');
          await retainSave(dir, source, actual);
        }
        if (!present) {
          const copy = await beside(path.basename(id), retained, actual, '另次保存');
          if (!await matches(at(copy), actual)) throw Error('Editor copy changed during publication');
          await publishNotice(receipt, {copy, actual});
          record.copy = copy;
        }
        ready.push([receipt, record]);
      } catch { unresolved = true; }
    }
    return {ready, unresolved};
  }

  const reportLate = (session, {busy = false} = {}) => inTurn(async () => {
    // Collect no new bytes during a command or repair. An already completed
    // restoration can still be reported to its session.
    let {ready, unresolved} = busy || await interrupted() ? {ready:[], unresolved:false} : await lateSaves();
    // An ordinary restoration also has to reach the answer. It has no
    // pending payload of its own, so acknowledge the completed repair itself.
    const restored = [], owner = ownerOf(session);
    for (const [dir, job] of journals) {
      if (!job.notice || delivering.has(dir) || (job.notice.owner && job.notice.owner !== owner)) continue;
      try { await editorJournal(dir); restored.push([dir, job]); }
      catch { unresolved = true; }
    }
    if (!ready.length && !restored.length && !unresolved) return null;
    for (const [receipt] of ready) delivering.add(receipt);
    for (const [dir] of restored) delivering.add(dir);
    return {
      unresolved,
      files: ready.map(([, {id,copy}]) => ({id,copy})),
      restored: restored.map(([, job]) => job.notice.details),
      settle: sent => inTurn(async () => {
        let failed = false;
        for (const [dir, job] of restored) {
          try {
            if (!sent) continue;
            await editorJournal(dir);
            await publishNotice(job.notice.receipt, {});
            delete job.notice;
          } catch { failed = true; }
          finally { delivering.delete(dir); }
        }
        for (const [receipt, {copy,actual}] of ready) {
          try {
            if (!sent || !await matches(at(copy),actual)) continue;
            await editorJournal(path.dirname(receipt));
            await publishNotice(receipt, {copy, actual, delivered:true});
            notices.delete(receipt);
            if (await matches(at(copy),actual))
              await unlink(pendingFile(path.dirname(receipt),actual)).catch(() => {});
          } catch { failed = true; }
          finally { delivering.delete(receipt); }
        }
        if (failed) throw Error('An editor notice remains pending');
      })
    };
  });

  async function interrupted() {
    let job;
    try { job = JSON.parse(await readFile(repair, 'utf8')); }
    catch (error) { if (error?.code === 'ENOENT') return null; throw error; }
    const record = kept.get(job.id);
    if (typeof job.id !== 'string' || job.id.split('/').some(part => !part || part === '.' || part === '..' || /[\\:]/.test(part)))
      throw Error('Invalid repair location');
    if (!record || typeof job.token !== 'string' || !/^[0-9a-f-]{36}$/.test(job.token)
      || job.copy !== path.basename(record.copy) || record.hash !== job.restore || !await retained(record))
      throw Error('The pending repair cannot be verified');
    return job;
  }

  async function finish(job) {
    const {id, content, restore, token} = job, file = at(id);
    const dir = jobFolder(token), moved = path.join(dir, 'displaced'), ready = path.join(dir, 'ready');
    if (!(await lstat(dir)).isDirectory()) throw Error('The recovery directory changed');
    let info;
    try { info = await lstat(moved); }
    catch (error) { if (error?.code !== 'ENOENT') throw error; }
    if (!info) {
      // The intent reached disk before the move. Leave the working entry
      // exactly as found, including any unrelated edit or intentional deletion.
      await unlink(repair);
      return null;
    }
    if (!info.isFile()) throw Error('The displaced object is not a file');
    const actual = await digest(moved);
    const previous = actual === content;
    let installed = false;
    try {
      // On recovery the live name can already exist. In particular it may
      // alias the staged inode and have been edited in place after publish.
      // Never replace the name if somebody has since saved to it. No
      // streaming copy to a live name, even on a volume without hard links.
      if (!await detailsOf(file)) {
        if (previous && (!await detailsOf(ready) || await digest(ready) !== restore))
          throw Error('The staged recovery copy changed');
        await again(() => link(previous ? ready : moved, file));
        installed = true;
      }
    } catch (error) { if (error?.code !== 'EEXIST') throw error; }
    if (!await detailsOf(file)) throw Error('Cannot resolve the working entry');
    const live = await digest(file), final = await digest(moved);
    const restored = installed && previous && live === restore && final === actual;
    // Do not unlink the displaced inode. An editor holding it across the
    // rename may still finish a write. Preserve its journal outside outputs.
    const extra = final !== content && live !== final ? await beside(id, moved, final, '另次保存') : '';
    const copy = restored ? job.refused : await beside(id, atCopy(job), restore);
    const completed = path.join(dir, randomUUID() + '.partial');
    const result = {live, final, restored, copy, extra};
    await durable(completed, {...result, check:journalCheck(job, result)});
    await rename(completed, path.join(dir, 'result.json'));
    inventoryNeeded = true;
    await unlink(repair);
    // "ready" can now alias a live document. It is never a separate backup.
    await unlink(ready).catch(() => {});
    own.delete(id);
    made.delete(id);
    return {id, restored, queued:restored && job.owner !== undefined, why:job.why, copy, concurrent:!restored, extra};
  }

  function atCopy(job) {
    const record = kept.get(job.id);
    if (!record || path.basename(record.copy) !== job.copy || record.hash !== job.restore)
      throw Error('The initial file copy is missing');
    return record.copy;
  }

  /** Restore only the exact observed entry. Never overwrite a concurrent save. */
  async function putBack(id, record, judged, content, why, owner) {
    const file = at(id), token = randomUUID(), dir = jobFolder(token);
    const temp = path.join(path.dirname(file), '.' + token + '.tmp');
    const refused = begins(id, await headOf(file)) === false ? '' : await beside(id, file, content, '未采用');
    const job = {token, id, content, judged, copy:path.basename(record.copy), restore:record.hash, why, refused, owner};
    await mkdir(dir, {mode:0o700});
    await copyFile(record.copy, temp, constants.COPYFILE_EXCL);
    try {
      if (await digest(temp) !== record.hash) throw Error('The recovery copy has changed');
      // Validate same-volume atomic publication before moving anything.
      try { await link(temp, path.join(dir, 'ready')); }
      catch (error) {
        if (!['EXDEV', 'EPERM', 'EACCES', 'ENOTSUP', 'EOPNOTSUPP', 'ENOSYS'].includes(error?.code)) throw error;
        return {id, separate:true, copy:await beside(id, record.copy, record.hash)};
      }
      if (await look(file) !== judged || await digest(file) !== content || await look(file) !== judged) return null;
      const plan = path.join(dir, 'plan.json');
      await durable(plan, job);
      await link(plan, repair);
      await again(() => rename(file, path.join(dir, 'displaced')));
      return await finish(job);
    } finally { await rm(temp, {force:true}); }
  }

  async function one(id, record, {certain, mayDrop, mentions, arrived, owner}) {
    const file = at(id), stat = await look(file);
    if (stat === record.stat && sure(record)) return null;
    const soon = stat && fresh(stat);
    let hash = null;
    // By its details nothing happened, and another program keeps it from being read: looked at again next time.
    if (stat === record.stat) { try { hash = await digest(file); } catch (error) { if (['EBUSY', 'EPERM', 'EACCES'].includes(error?.code)) return null; throw error; } }
    else if (stat) hash = await again(() => digest(file));
    if (hash === record.hash) { record.stat = stat; record.fresh = soon; return null; }
    if (!await retained(record)) throw Error('The recovery copy is unavailable');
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
        const back = await putBack(id, record, stat, hash, why, owner);
        // Saved again meanwhile: looked at anew.
        if (!back) return one(id, record, {certain, mayDrop, mentions, arrived, owner});
        if (back.restored) { record.stat = await look(file); record.fresh = true; }
        else { own.delete(id); made.delete(id); await drop(id, record); }
        return back;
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
   * A session queues its restore notices for reportLate. Without a session, the caller reports them itself.
   * Returns [{id, restored, why, copy, gone, change}]; `failed` is set where a file could not be dealt with.
   */
  const settle = ({certain = true, mayDrop = false, mentions = () => false, session} = {}) => inTurn(async () => {
    const done = [];
    const job = await interrupted();
    if (job) {
      const result = await finish(job);
      if (result) {
        done.push(result);
        await drop(job.id, kept.get(job.id));
      }
    }
    let list;
    const arrived = () => list ??= listOutputs(root).then(files => Promise.all(files.filter(file => !kept.has(file.id)).map(async file => [file.id, await digest(at(file.id)).catch(() => '')])));
    const owner = ownerOf(session);
    for (const [id, record] of [...kept]) {
      try { const result = await one(id, record, {certain, mayDrop, mentions, arrived, owner}); if (result) done.push(result); }
      catch {
        done.push({id, failed:true});
        if (await interrupted()) return done;
      }
    }
    if (!await interrupted()) {
      const {ready} = await lateSaves();
      for (const [, {id,copy}] of ready) done.push({id,late:true,copy});
    }
    // Files that are new since the copies were taken. `invalid`: not what their names say.
    const changed = new Set(done.map(file => file.id)), copies = new Set(done.flatMap(file => [file.copy, file.extra]));
    for (const {id} of await listOutputs(root)) {
      if (kept.has(id) || changed.has(id) || copies.has(id)) continue;
      if (certain) { const hash = await digest(at(id)).catch(() => ''); made.set(id, hash); if (mentions(id)) own.set(id, hash); }
      if (binaryKind(id) && begins(id, await headOf(at(id)).catch(() => Buffer.alloc(0))) === false) done.push({id, invalid:true});
    }
    return done;
  });
  /** Nothing is at work any more. */
  const rest = () => inTurn(async () => {
    if (await interrupted()) throw Error('A previous repair still needs attention');
    await rm(marker, {force:true});
    await retire();
  });

  /** A Host that ended while a tool was at work: the copies of then are taken up again. Any others are cleared away. */
  const resume = () => inTurn(async () => {
    let records = [];
    try { records = JSON.parse(await readFile(marker, 'utf8')); }
    catch (error) { if (error?.code !== 'ENOENT') throw error; }
    // Validate the entire checkpoint before publishing any part or removing
    // any earlier copy. A corrupt marker must remain available for recovery.
    const ready = new Map(), used = new Set();
    if (!Array.isArray(records)) throw Error('The previous file recovery record is unreadable');
    for (const pair of records) {
      if (!Array.isArray(pair) || pair.length !== 2 || !pair[1]) throw Error('Incomplete file recovery record');
      const [id, {stat, copy, hash, fresh, size}] = pair;
      if (typeof id !== 'string' || !id || ready.has(id) || typeof copy !== 'string' || path.basename(copy) !== copy
        || used.has(copy) || typeof stat !== 'string' || typeof fresh !== 'boolean' || !Number.isSafeInteger(size) || size < 0)
        throw Error('Invalid file recovery record');
      const record = {stat, copy:path.join(store, copy), hash, fresh, size};
      if (!await retained(record)) throw Error('A recovery copy no longer matches its record');
      used.add(copy);
      ready.set(id, record);
    }
    kept = ready;
    if (!await interrupted()) await lateSaves();
    for (const name of await readdir(store).catch(() => [])) {
      if (!used.has(name) && /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}(?:\.partial)?$/i.test(name))
        await unlink(path.join(store, name)).catch(() => {});
    }
    return kept.size > 0 || notices.size > 0;
  });
  return {take, settle, rest, resume, reportLate};
}
