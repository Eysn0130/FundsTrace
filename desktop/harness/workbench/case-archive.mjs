// A case's own list of archived conversations (upstream's workspace registry: <home>/dsh/storages/workspace.json).
// While the case's Host runs, only that Host changes it: Main asks it over the child pipe, which the plugin below
// answers. With no Host, the file is changed in place, in upstream's own form.
import {randomUUID} from 'node:crypto';
import {lstat, readFile, realpath, rename, rm, writeFile} from 'node:fs/promises';
import path from 'node:path';

const VERSION = 2;
const text = value => typeof value === 'string';
const refuse = code => { throw Object.assign(Error(code), {code}); };

/** The registry as upstream wrote it, or null before a Host has made one. Another version or form is refused. */
export async function readRegistry(home) {
  const file = path.join(home, 'dsh', 'storages', 'workspace.json');
  let info;
  try { info = await lstat(file); } catch (error) { if (error?.code === 'ENOENT') return null; throw error; }
  // The Host writes in this folder: a link planted there is not followed.
  if (!info.isFile() || await realpath(file) !== path.join(await realpath(home), 'dsh', 'storages', 'workspace.json')) throw Error('Case registry was replaced');
  const document = JSON.parse(await readFile(file, 'utf8')), archived = document?.global?.archivedSessionIds ?? [];
  const spaces = document?.tables?.workspaces;
  if (document?.unit?.name !== 'workspace' || document.unit.version !== VERSION || !document.global || !Array.isArray(archived) || !archived.every(text)
    || !spaces || typeof spaces !== 'object' || !Object.values(spaces).every(row => text(row?.path) && Array.isArray(row.sessionIds))) throw Error('Unknown case registry');
  return {file, document, archived, spaces: Object.values(spaces)};
}

/** Take a conversation out of the archive of a case no Host is running for. */
export async function unarchiveStored(home, sessionId) {
  const found = await readRegistry(home);
  if (!found?.archived.includes(sessionId)) refuse('DSH_CONFLICT');
  found.document.global.archivedSessionIds = found.archived.filter(id => id !== sessionId);
  const temporary = found.file + '.' + randomUUID() + '.tmp';
  try {
    await writeFile(temporary, JSON.stringify(found.document, null, 2) + '\n', {mode: 0o600, flag: 'wx'});
    await rename(temporary, found.file);
  } finally { await rm(temporary, {force: true}); }
}

/** The same for a running case, by its own Host. */
export function unarchiveLive(child, sessionId, timeoutMs = 8000) {
  const id = randomUUID();
  return new Promise((resolve, reject) => {
    const done = code => {
      clearTimeout(timer);
      child.off('message', answer); child.off('exit', gone);
      if (code) reject(Object.assign(Error(code), {code})); else resolve();
    };
    const answer = message => { if (message?.type === 'fundstrace-unarchived' && message.id === id) done(message.ok === true ? null : 'DSH_REJECTED'); };
    const gone = () => done('DSH_DISCONNECTED');
    const timer = setTimeout(() => done('DSH_TIMEOUT'), timeoutMs);
    child.on('message', answer); child.once('exit', gone);
    child.send({type: 'fundstrace-unarchive', id, sessionId}, error => { if (error) gone(); });
  });
}

export const inject = ['workspaceRegistry'];
export function apply(ctx) {
  const receive = async message => {
    if (message?.type !== 'fundstrace-unarchive' || !text(message.id) || !text(message.sessionId)) return;
    let ok = false;
    try { await ctx.workspaceRegistry.unarchiveSession(message.sessionId); ok = true; } catch { /* answered as refused */ }
    if (process.connected) process.send({type: 'fundstrace-unarchived', id: message.id, ok}, () => {});
  };
  ctx.effect(() => {
    process.on('message', receive);
    return () => { process.off('message', receive); };
  });
}
