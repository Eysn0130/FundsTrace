// The app's own data (case databases, originals, settings, every other case's folder) opens only to the app: Windows
// itself refuses the Agent, its commands and whatever they start, in every permission mode. agent-guard.exe
// (desktop/agent-guard) writes the access lists and starts each Host; this module says which folder is whose.
// How it works and what it cannot stop: docs/agent-data-guard.md.
import {execFile} from 'node:child_process';
import {hostname, networkInterfaces} from 'node:os';
import {mkdir} from 'node:fs/promises';

// "This Organization" or "Other Organization": every sign-in has one of the two. The app keeps it, a Host does not.
const APP = ['S-1-5-15', 'S-1-5-1000'];
// Groups Windows adds by the way of signing in, and that nothing grants rights to. A case's Host lacks some of them,
// and the folder of another case asks for exactly those.
const SPARE = ['S-1-2-0', 'S-1-2-1', 'S-1-5-14', 'S-1-5-113', 'S-1-5-64-10', 'S-1-5-64-36', 'S-1-18-1'];

/** Every way to leave out half of the groups: none contains another, so no Host has all that another's folder asks. */
export function caseSlots(spare) {
  const size = Math.floor(spare.length / 2), found = [];
  const choose = (from, off) => {
    if (off.length === size) { found.push({off, on: spare.filter(sid => !off.includes(sid))}); return; }
    for (let index = from; index < spare.length; index++) choose(index + 1, [...off, spare[index]]);
  };
  if (spare.length) choose(0, []);
  return found;
}

export class DataUnprotected extends Error {
  constructor(detail) { super('The app data could not be protected: ' + detail); this.code = 'data_unprotected'; }
}

/**
 * exe: agent-guard.exe. userData: everything the app keeps. dataDir: its databases and originals. scratch: the data
 * service's own temporary folder. speech: the speech files all cases read.
 */
export function dataGuard({exe, userData, dataDir, scratch, speech, call = guardCall(exe)}) {
  let ready, free = [], app = [], spare = [];
  // One at a time: two stamps never cross in one folder.
  let turn = Promise.resolve();
  const stamp = lines => {
    const next = turn.then(() => call(['stamp'], lines.map(line => line.join('\t') + '\n').join('')));
    turn = next.catch(() => {});
    return next;
  };
  const own = 'app=' + APP;
  const shared = async () => { if (speech) { await mkdir(speech, {recursive: true, mode: 0o700}); return [[own + ';read;links', speech]]; } return []; };
  /** Before any Host: the app's groups are there, and all its data carries the stamp. Repeated at every start, since a
   * file moved in from elsewhere keeps its old access list, and an earlier start may have been cut short. */
  const protect = () => ready ??= (async () => {
    const groups = new Set((await call(['groups'])).split(/\r?\n/).filter(Boolean));
    app = APP.filter(sid => groups.has(sid)); spare = SPARE.filter(sid => groups.has(sid));
    if (!app.length || !spare.length) throw new DataUnprotected('this sign-in lacks the groups');
    await stamp([[own, userData], [own + ';links', dataDir], ...(scratch ? [[own + ';links', scratch]] : []), ...await shared()]);
    free = caseSlots(spare);
  })().catch(error => {
    ready = undefined;
    throw error instanceof DataUnprotected ? error : new DataUnprotected(String(error?.message).slice(0, 200));
  });
  const wrap = off => (command, args) => [exe, ['run', off.join(','), '--', command, ...args]];
  return {
    protect,
    /** A case's Host: its folder opens to it, no other case's does. The slot left longest ago is taken first. */
    async enter(home) {
      await protect();
      const slot = free.shift();
      if (!slot) throw Object.assign(Error('Too many cases are open'), {code: 'too_many_cases'});
      let left = false;
      const leave = async () => { if (left) return; left = true; try { await stamp([[own, home], ...await shared()]); } finally { free.push(slot); } };
      try { await stamp([[own + ';host=' + slot.on, home], ...await shared()]); }
      catch (error) { await leave().catch(() => {}); throw new DataUnprotected(String(error?.message).slice(0, 200)); }
      return {wrap: wrap([...app, ...slot.off]), leave};
    },
    /** 浏览器 and 终端 belong to no case: a plain folder, and no way into any other. */
    async outside(home) {
      await protect();
      await stamp([[own + ';open', home]]);
      return {wrap: wrap([...app, ...spare]), leave: async () => {}};
    },
    /** The speech files after a case added one. */
    shared: async () => { const lines = await shared(); if (lines.length) await stamp(lines); },
  };
}

function guardCall(exe) {
  return (args, input = '') => new Promise((resolve, reject) => {
    const child = execFile(exe, args, {windowsHide: true, maxBuffer: 1024 * 1024},
      (error, stdout, stderr) => error ? reject(Error(String(stderr || error.message).trim())) : resolve(stdout));
    child.stdin.on('error', () => {});
    child.stdin.end(input);
  });
}

/**
 * For the Host's own file tools (file-guard.mjs): why a call is refused, or null. A visit to this computer over its
 * own network share is made with the user's whole sign-in, so the access lists above do not see the Host there. A
 * shared folder of another computer stays open.
 */
export function outsideObjection(exec, {names = ownNames()} = {}) {
  const wanted = [];
  const walk = value => {
    if (typeof value === 'string') wanted.push(value);
    else if (value && typeof value === 'object') Object.values(value).forEach(walk);
  };
  walk(exec?.arguments);
  for (const text of wanted) {
    for (const [, host] of text.matchAll(/(?:^|[\s"'`=(:,])(?:file:)?[\\/]{2,}(?:[?.][\\/]+UNC[\\/]+)?([^\\/\s"'`?*|<>]+)[\\/]+[^\\/\s]/gi)) {
      const name = host.replace(/@.*$/, '').replace(/^\[|\]$/g, '').replace(/\.+$/, '').toLowerCase();
      if (names.has(name) || /^127\.|^0*(?:2130706433|0x7f)/.test(name) || /^(?:0*:)*:?0*1$|^0*1\.ipv6-literal|^[0-]*-+1\.ipv6-literal\.net$/.test(name)) {
        return '这个地址经网络共享绕回本机，没有执行。本机文件请直接用盘符路径。';
      }
    }
  }
  return null;
}
function ownNames() {
  const name = hostname().toLowerCase(), found = new Set(['localhost', '.', name, name.split('.')[0]]);
  for (const list of Object.values(networkInterfaces())) for (const one of list ?? []) {
    found.add(one.address.toLowerCase());
    if (one.family === 'IPv6') found.add(one.address.toLowerCase().replace('%', 's').replaceAll(':', '-') + '.ipv6-literal.net');
  }
  return found;
}
