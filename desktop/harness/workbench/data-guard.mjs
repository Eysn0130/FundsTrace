// The app's own data (case databases, originals, settings, every other case's folder) opens only to the app: Windows
// itself refuses the Agent, its commands and whatever they start, in every permission mode. agent-guard.exe
// (desktop/agent-guard) writes the access lists and starts each Host; this module says which folder is whose.
// How it works and what it cannot stop: docs/agent-data-guard.md.
import {execFile} from 'node:child_process';
import {hostname, networkInterfaces} from 'node:os';
import {mkdir} from 'node:fs/promises';
import {randomInt} from 'node:crypto';
import path from 'node:path';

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

/**
 * What agent-guard said, as an error. When one thing in a case's own files stopped it, the user can help: `advice`
 * names it and says how. Its path stands nowhere else, so that it does not reach a log.
 */
export function unprotected(said) {
  const at = /^at\t(.*?)\r?$/m.exec(said)?.[1], detail = said.replace(/^at\t.*\r?\n?/gm, '').trim().slice(0, 200);
  if (!at || !/[\\/]cases-v2[\\/][^\\/]+[\\/](?:workspace[\\/].|[0-9A-Z]{8}\.![0-9A-Z]{2}$)/.test(at)) return new DataUnprotected(detail);
  // STATUS_SHARING_VIOLATION, or a rename that something open in the folder holds up.
  return /0xC0000043|^agent-guard: Replacing .*0xC0000022/.test(detail) ? new DataUnprotected(detail, `“${at}”正在被其他程序使用，请先关闭那个程序`) : unprotectable(at, detail);
}
const unprotectable = (at, detail) => new DataUnprotected(detail, `“${at}”不能设置访问保护，请把它移到案件文件夹以外，例如桌面`);
export class DataUnprotected extends Error {
  constructor(detail, advice) { super('The app data could not be protected: ' + detail); this.code = 'data_unprotected'; if (advice) this.advice = advice; }
}

/**
 * exe: agent-guard.exe. userData: everything the app keeps. dataDir: its databases and originals. scratch: the data
 * service's own temporary folder and `empty`, which prepares it. cases: where each case has its folder. speech: the speech files all cases read. Both folders
 * lie in userData itself: nothing can put another folder in their place there.
 */
export function dataGuard({exe, userData, dataDir, cases, scratch, empty = async () => {}, speech, call = guardCall(exe)}) {
  let ready, emptied, slots = [], app = [], spare = [];
  // One at a time: two stamps never cross in one folder, and two cases never look for a slot together.
  const inTurn = () => { let turn = Promise.resolve(); return work => { const next = turn.then(work); turn = next.catch(() => {}); return next; }; };
  const stamping = inTurn(), entering = inTurn();
  const stamp = lines => stamping(() => call(['stamp'], lines.map(line => line.join('\t') + '\n').join('')))
    .catch(error => { throw refused(error); });
  const refused = error => error instanceof DataUnprotected ? error : unprotected(String(error?.message));
  const own = 'app=' + APP;
  // Windows lets nobody protect some things that another account left in a case. agent-guard sets them apart in their
  // case, under a name that only the app and the user learn, and that case's Host does not start while they are there.
  // Its form keeps Windows from giving it a second, short name that can be guessed (is_apart in agent-guard).
  const secret = () => { const some = count => Array.from({length: count}, () => randomInt(36).toString(36)).join('').toUpperCase(); return some(8) + '.!' + some(2); };
  const inside = folder => folder && path.dirname(folder) === userData;
  const shared = async () => { if (speech) { await mkdir(speech, {recursive: true, mode: 0o700}); return [[own + ';read;links', speech]]; } return []; };
  /** Before the data service starts working in it. */
  const openScratch = () => emptied ??= (async () => {
    if (!scratch) return;
    if (!inside(scratch)) throw Error('not in the app folder');
    await empty(scratch);
    await stamp([[own + ';links', scratch]]);
  })().catch(error => { emptied = undefined; throw refused(error); });
  /** Before any Host: the app's groups are there, and all its data carries the stamp. Repeated at every start, since a
   * file moved in from elsewhere keeps its old access list, and an earlier start may have been cut short. */
  const protect = () => ready ??= (async () => {
    const groups = new Set((await call(['groups'])).split(/\r?\n/).filter(Boolean));
    app = APP.filter(sid => groups.has(sid)); spare = SPARE.filter(sid => groups.has(sid));
    if (!app.length || !spare.length) throw new DataUnprotected('this sign-in lacks the groups');
    await openScratch();
    // Stamped on their own; a data folder the user keeps on another disk is not in here.
    const apart = [dataDir, scratch].filter(inside).map(folder => path.basename(folder));
    await stamp([[own + (apart.length ? ';skip=' + apart : '')
      + (cases ? ';cases=' + secret() + ':' + path.relative(userData, cases).replaceAll('/', '\\') : ''), userData], [own + ';links', dataDir], ...await shared()]);
    slots = caseSlots(spare);
  })().catch(error => { ready = undefined; throw refused(error); });
  const wrap = off => (command, args) => [exe, ['run', off.join(','), '--', command, ...args]];
  // A program that a closed case left behind, in this run or an earlier one, still has that case's groups. Its slot
  // waits until the program has ended.
  const take = async () => {
    const left = (await call(['held', APP.join(',')])).split(/\r?\n/).filter(Boolean).map(line => new Set(line.split(',')));
    const index = slots.findIndex(slot => !left.some(groups => slot.on.every(sid => groups.has(sid))));
    if (index < 0) throw Object.assign(Error('Too many cases are open'), {code: 'too_many_cases'});
    return slots.splice(index, 1)[0];
  };
  return {
    // Told to a case's Host, so that a refusal there is named as one (file-results.mjs).
    own: [...new Set([userData, dataDir])], readable: speech ?? '',
    openScratch,
    protect,
    /** A case's Host: its folder opens to it, no other case's does. The slot left longest ago is taken first. */
    enter: home => entering(async () => {
      await protect();
      const slot = await take();
      let left;
      // A folder that could not be closed keeps its slot for good: no other case's Host may open it.
      const leave = () => left ??= (async () => {
        const close = async () => stamp([[own + ';case=' + secret(), home], ...await shared()]);
        await close().catch(close);
        slots.push(slot);
      })();
      try {
        const told = /^apart\t.*?\t(.*?)\r?$/m.exec(await stamp([[own + ';host=' + slot.on + ';case=' + secret(), home], ...await shared()]))?.[1];
        if (told) throw unprotectable(told, 'something in the case was set apart');
      }
      catch (error) { await leave().catch(() => {}); throw refused(error); }
      return {wrap: wrap([...app, ...slot.off]), leave};
    }),
    /** 浏览器 and 终端 belong to no case: a plain folder, and no way into any other. */
    async outside(home) {
      await protect();
      await stamp([[own + ';open;case=' + secret(), home]]);
      return {wrap: wrap([...app, ...spare]), leave: async () => {}};
    },
    /** The speech files after a case added one. */
    shared: async () => { const lines = await shared(); if (lines.length) await stamp(lines); },
  };
}

function guardCall(exe) {
  return (args, input = '') => new Promise((resolve, reject) => {
    const child = execFile(exe, args, {windowsHide: true, maxBuffer: 1024 * 1024, timeout: args[0] === 'stamp' ? 0 : 30000},
      (error, stdout, stderr) => error ? reject(Error(String(stderr || error.message).trim())) : resolve(stdout));
    child.stdin.on('error', () => {});
    child.stdin.end(input);
  });
}

/**
 * For the Host's own tools (share-guard.mjs): why a call is refused, or null. A visit to this computer over its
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
    for (const [, host] of text.matchAll(/(?:^|[\s"'`=(,])(?:file:)?[\\/]{2,}(?:[?.][\\/]+UNC[\\/]+)?([^\\/\s"'`?*|<>]+)[\\/]+[^\\/\s]/gi)) {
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
