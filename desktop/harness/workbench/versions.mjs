// A binding owns its snapshots. Renderers can name an already captured version,
// never supply replacement bytes. Office previews can be PDFs; retain the real
// Office file and bind it to the precise revision observed in the preview.
import {createHash, randomUUID} from 'node:crypto';
import {link, open, unlink} from 'node:fs/promises';
import {linkSync, lstatSync, renameSync, unlinkSync} from 'node:fs';
import path from 'node:path';
import {resolveOutput} from './outputs.mjs';

const LIMIT = 64 * 1024 * 1024;
const writing = new Set();
const supported = /\.(docx?|pptx?|xlsx?|csv|tsv|md|markdown|html?|png|jpe?g|webp|gif|bmp|svg|pdf|txt)$/i;
const digest = bytes => createHash('sha256').update(bytes).digest('hex');
// The reviewed local filesystem provider's versionOf(BigIntStats).
const revision = s => [s.dev,s.ino,s.size,s.mtimeNs,s.ctimeNs].join(':');

async function snapshot(work, id, expected) {
  const file = await resolveOutput(work,id);
  if (!file || !supported.test(file)) return null;
  const handle = await open(file,'r');
  try {
    const stat = await handle.stat({bigint:true}), version = revision(stat);
    if (!stat.isFile() || stat.nlink !== 1n || stat.size > LIMIT || (expected && version !== expected)) return null;
    const bytes = await handle.readFile();
    if (version !== revision(await handle.stat({bigint:true})) || await resolveOutput(work,id) !== file) return null;
    return {id,file,bytes,version,hash:digest(bytes),mode:Number(stat.mode & 0o777n)};
  } finally { await handle.close(); }
}

async function writeNew(file,bytes,mode) {
  const handle = await open(file,'wx',mode);
  try {
    try { await handle.writeFile(bytes); await handle.sync(); }
    finally { await handle.close(); }
  } catch (error) {
    await unlink(file).catch(() => {});
    throw error;
  }
}

export function fileVersions(work, active, confirm) {
  const records = new Map();
  let total = 0;
  function retain(record) {
    const token = randomUUID();
    total += record.bytes.length;
    records.set(token,record);
    while (total > LIMIT || records.size > 80) {
      const first = records.keys().next().value;
      total -= records.get(first).bytes.length;
      records.delete(first);
    }
    return {token,hash:record.hash};
  }
  return async ({id,version,base,token,closing},save,connected = () => true) => {
    if (!active() || typeof id !== 'string' || !supported.test(id)) return {error:'unavailable'};
    if (!save) {
      if (typeof version !== 'string' || !version) return {error:'unavailable'};
      const record = await snapshot(work,id,version);
      if (!record || !active()) return {error:'unavailable'};
      return retain(record);
    }
    const target = records.get(token), latest = records.get(base);
    if (!target || !latest || target.id !== id || latest.id !== id || target.file !== latest.file) {
      if (closing === true && await confirm(id,null,true)==='discard') return {discarded:true};
      return {error:'expired'};
    }
    const {file} = latest;
    if (writing.has(file)) return {error:'busy'};
    writing.add(file);
    try {
      const valid = async () => {
        const current = await snapshot(work,id,latest.version);
        return current?.file === file && current.hash === latest.hash && active() && connected();
      };
      if (!await valid()) {
        if (closing === true && active() && await confirm(id,null,true)==='discard') return {discarded:true};
        return {error:'conflict'};
      }
      if (target.hash === latest.hash) return {saved:true,unchanged:true};
      const {dir,name,ext} = path.parse(file);
      const suffix = randomUUID().slice(0,12);
      const backup = name.slice(0,48) + '（保存前-' + suffix + '）' + ext;
      const choice = await confirm(id,backup,closing === true);
      if (choice === 'discard' && closing === true) return {discarded:true};
      if (choice !== true) return {cancelled:true};
      if (!await valid()) return {error:'conflict'};
      const temp = path.join(dir,'.'+randomUUID()+'.tmp');
      const backupPath = path.join(dir,backup);
      const backupId = id.split('/').slice(0,-1).concat(backup).join('/');
      await writeNew(temp,target.bytes,latest.mode);
      try {
        if (!await valid()) return {error:'conflict'};
        // Reserve the sibling name and verify hard-link support before moving
        // the original. No data reads or async waits between move and install.
        await link(temp,backupPath);
        let moved=false;
        try {
          if (!active() || !connected()) return {error:'conflict'};
          renameSync(file,backupPath);
          moved=true;
          // A rename updates ctime. Check the actual displaced file's identity,
          // size and mtime, then install only into a still vacant name.
          const displaced=revision(lstatSync(backupPath,{bigint:true}));
          if (displaced.split(':',4).join(':') !== latest.version.split(':',4).join(':')) throw Error('Changed file');
          linkSync(temp,file);
        } catch {
          if (!moved) return {error:'unavailable'};
          try {
            linkSync(backupPath,file);
            unlinkSync(backupPath);
            return {error:'conflict'};
          } catch {
            // Another writer claimed the path. Neither version is overwritten.
            return {error:'preserved',backup};
          }
        } finally {
          if (!moved) unlinkSync(backupPath);
        }
      } finally { await unlink(temp).catch(() => {}); }
      const prior = await snapshot(work,backupId);
      if (prior?.hash !== latest.hash) return {error:'preserved',backup};
      const saved = await snapshot(work,id);
      if (saved?.hash !== target.hash || !active()) return {error:'verify'};
      return {saved:true,backup,...retain(saved)};
    } finally { writing.delete(file); }
  };
}
