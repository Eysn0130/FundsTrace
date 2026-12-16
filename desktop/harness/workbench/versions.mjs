// A binding owns its snapshots. Renderers can name an already captured version,
// or submit an edit against the current revision. Office previews can be PDFs; retain the real
// Office file and bind it to the precise revision observed in the preview.
import {createHash, randomUUID} from 'node:crypto';
import {link, open, unlink} from 'node:fs/promises';
import {linkSync, lstatSync, renameSync, unlinkSync} from 'node:fs';
import path from 'node:path';
import {wordCount} from './word-count.mjs';
import {officeEditor} from './office-editor.mjs';
import {resolveOutput} from './outputs.mjs';

const LIMIT = 64 * 1024 * 1024;
const writing = new Set();
const supported = /\.(docx?|pptx?|xlsx?|csv|tsv|md|markdown|html?|png|jpe?g|webp|gif|bmp|svg|pdf|txt|json|log|xml|css|yaml|yml)$/i;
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

export function fileVersions(work, active, confirm, {runtime,signal}={}) {
  let editor;
  async function closeEditor(current) {
    if(!current || current!==editor)return;
    editor=null;
    await current.engine?.close().catch(()=>{});
  }
  signal?.addEventListener('abort',()=>void closeEditor(editor),{once:true});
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
    return {token,hash:record.hash,characters:record.characters};
  }
  return async ({id,version,base,token,closing,edit},save,connected = () => true,editing=false) => {
    if (!active() || typeof id !== 'string' || !supported.test(id)) return {error:'unavailable'};
    let draft;
    if (editing) {
      closing=edit?.closing===true;
      if (edit?.op==='open') {
        if (editor) return {error:'busy'};
        const record=records.get(base);
        if (!record || record.id!==id) return {error:'expired'};
        const format=path.extname(id).slice(1).toLowerCase();
        const current=editor={record,key:randomUUID(),base};
        try {
          const fresh=await snapshot(work,id,record.version);
          if (!fresh || fresh.hash!==record.hash || !active() || !connected()) throw Error('Stale');
          if (['docx','xlsx','pptx'].includes(format)) {
            if (!runtime) throw Error('No engine');
            current.engine=officeEditor(runtime);
            const info=await current.engine.call({op:'open',format,bytes:record.bytes});
            if (!active() || !connected()) throw Error('Closed');
            return {key:current.key,info};
          }
          if (!/^(txt|md|markdown|html?|csv|tsv|json|log|xml|css|ya?ml)$/.test(format) ||
              record.bytes.length>2*1024*1024 || record.bytes.includes(0)) throw Error('Unsupported');
          const text=new TextDecoder('utf-8',{fatal:true}).decode(record.bytes);
          current.bom=record.bytes.subarray(0,3).equals(Buffer.from([239,187,191]));
          current.eol=text.match(/\r\n|\r|\n/)?.[0] || '\n';
          if (text.split(current.eol).some(line=>/[\r\n]/.test(line)))throw Error('Mixed line endings');
          return {key:current.key,text};
        } catch { await closeEditor(current);return {error:'unavailable'}; }
      }
      const current=editor;
      if (!current || current.key!==edit?.key || current.base!==base || current.record.id!==id) return {error:'expired'};
      if (edit.op==='close') {await closeEditor(current);return {closed:true};}
      if (current.saving && edit.op!=='paint') return {error:'busy'};
      if (edit.op==='discard' && edit.closing===true) {
        return await confirm(id,null,true,true)==='discard'?{discarded:true}:{cancelled:true};
      }
      if (current.engine && ['part','paint','input','selection'].includes(edit.op)) return current.engine.call(edit);
      if (edit.op!=='save') return {error:'unsupported'};
      current.saving=true;
      try {
        let bytes;
        if (current.engine) bytes=Buffer.from(await current.engine.call({op:'export'}));
        else {
          if (typeof edit.text!=='string' || edit.text.includes('\0')) return {error:'unsupported'};
          bytes=Buffer.from((current.bom?'\ufeff':'')+edit.text.replace(/\r\n?|\n/g,current.eol));
          if (bytes.length>2*1024*1024) return {error:'large'};
        }
        if (bytes.length>LIMIT || !active() || !connected() || current!==editor) return {error:'expired'};
        draft={...current.record,bytes,hash:digest(bytes)};
      } finally {current.saving=false;}
    } else if (!save) {
      if (typeof version !== 'string' || !version) return {error:'unavailable'};
      const record = await snapshot(work,id,version);
      if (!record || !active()) return {error:'unavailable'};
      if(runtime && /\.docx$/i.test(id))record.characters=await wordCount(record.bytes,runtime.runtimeDir);
      return active() ? retain(record) : {error:'expired'};
    }
    const target = draft || records.get(token), latest = editing ? editor?.record : records.get(base);
    if (!target || !latest || target.id !== id || latest.id !== id || target.file !== latest.file) {
      if (closing === true && await confirm(id,null,true,editing)==='discard') return {discarded:true};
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
        if (closing === true && active()) return await confirm(id,null,true,editing)==='discard' ? {discarded:true} : {cancelled:true};
        return {error:'conflict'};
      }
      if (target.hash === latest.hash) return {saved:true,unchanged:true};
      const {dir,name,ext} = path.parse(file);
      const suffix = randomUUID().slice(0,12);
      const backup = name.slice(0,48) + '（保存前-' + suffix + '）' + ext;
      const choice = await confirm(id,backup,closing === true,editing);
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
