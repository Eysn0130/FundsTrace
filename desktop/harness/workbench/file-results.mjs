// What a call really did to the files it names, told to the model in the result and, where an answer says otherwise, to
// the person under the answer. A refused program is often told "no such file", and a small model then reports a deletion;
// or it writes into its own folder and reports the folder that was asked for. Neither is left to the model: the files
// are looked at before and after each call. Part of file-guard.mjs; the refusal itself is Windows' (data-guard.mjs).
import {lstat, readFile, realpath} from 'node:fs/promises';
import {homedir} from 'node:os';
import path from 'node:path';
import {MOVES, REMOVES, SCRIPT, WRITES, continues, leaves, locate, ownWords, standing, unquote} from './ask-guard.mjs';
import {below, listOutputs} from './outputs.mjs';

/** When a call of a conversation last left a new or changed file outside the case folder: session -> time. */
export const savedOutside = new WeakMap();
const SHELL = /^(?:bash|pwsh|terminal_open|terminal_send|run_code)$/;
const WRITERS = /^(?:write|edit|str_replace_editor|apply_patch|document_convert|document_recalculate|make_office_file|edit_office_file)$/;
const READERS = /^(?:read|read_image|read_office_file|glob|grep|present|document_render)$/;
const windows = process.platform === 'win32', same = (a, b) => windows ? a.toLowerCase() === b.toLowerCase() : a === b;
const within = (folder, file) => same(folder, file) || below(folder, file);

/** What stands at a path itself: null for nothing, `closed` where not even that may be asked. */
export async function stateOf(file) {
  try { const info = await lstat(file); return {folder: info.isDirectory(), mark: [info.ino, info.size, info.mtimeMs].join(':')}; }
  catch (error) { return ['ENOENT', 'ENOTDIR', 'EINVAL', 'ENAMETOOLONG'].includes(error?.code) ? null : {closed: true, mark: ''}; }
}
const unchanged = (a, b) => (a?.mark ?? null) === (b?.mark ?? null);
/** Where a path leads, also when its last parts do not exist. */
async function leadsTo(file) {
  try { return await realpath(file); }
  catch { const up = path.dirname(file); return up === file ? file : path.join(await leadsTo(up), path.basename(file)); }
}

// ---- Paths in a text -------------------------------------------------------
const STOP = '\\n\\r\\t"\'`<>|*?;:，。；：！？“”‘’《》「」【】、';
const PART = new RegExp(`[^\\\\/${STOP}]*`, 'y'), WHOLE = {'"': /[^\\/"\n]*/y, "'": /[^\\/'\n]*/y, '`': /[^\\/`\n]*/y, '“': /[^\\/”\n]*/y, '「': /[^\\/」\n]*/y, '《': /[^\\/》\n]*/y};
const START = windows ? /(?:[\\/]{2,4}[?.][\\/]{1,2})?(?<![A-Za-z])[A-Za-z]:[\\/]+/g : /(?<![\w.\/:$}%-])\/(?=[^\s\/])/g;
const NAMED = /^.*?\.[A-Za-z]\w{0,7}(?![\w.])/, GOES_ON = /(?:\s|[里中内下])[^.]*?(?:新建|创建|建[立一个]|写|生成|保存|存|放|删|改)/;
const variables = text => text.replace(/\$\{?env:(\w+)\}?|%(\w+)%|\$\{?(HOME)\}?(?=[\\/])|(?<=^|[\s"'`(=，。：])~(?=[\\/])/gi, (all, a, b, c) => a || b ? process.env[a ?? b] ?? all : homedir());
/** The full paths a text names, with the place each stands at: [{file, from, to}]. Prose may run on right behind one. */
export async function pathsIn(text) {
  const found = [], there = file => lstat(file).then(info => info, () => null);
  for (const start of text.matchAll(START)) {
    if (start.index < (found.at(-1)?.to ?? 0) || found.length >= 40) continue;
    const quote = WHOLE[text[start.index - 1]];
    let at = windows ? start[0].match(/[A-Za-z]:/)[0] + '\\' : '/', pos = start.index + start[0].length, known = true;
    for (let depth = 0; depth < 60; depth++) {
      const part = quote ?? PART;
      part.lastIndex = pos;
      const name = part.exec(text)[0], end = pos + name.length, more = /[\\/]/.test(text[end] ?? '');
      if (!name.trim()) break;
      if (quote || more && (known && await there(path.join(at, name)) || !/\s/.test(name))) {
        known = known && Boolean(await there(at = path.join(at, name)));
        pos = end;
        if (!more) break;
        while (/[\\/]/.test(text[pos] ?? '')) pos++;
        continue;
      }
      // The last part: as much of it as exists, or else what looks like a file's name.
      let length = 0, info = null;
      for (let n = Math.min(name.length, 255); known && n > 0 && !info; n--) if (!/\s/.test(name[n - 1]) && (info = await there(path.join(at, name.slice(0, n))))) length = n;
      const file = NAMED.exec(name)?.[0], whole = info && !/^\w/.test(name.slice(length));
      let last = whole && (info.isDirectory() || !file || file.length <= length) ? name.slice(0, length) : file ?? /^\S*/.exec(name)[0];
      if (!whole) { const on = GOES_ON.exec(last); if (on) last = last.slice(0, on.index); }
      at = path.join(at, last); pos += last.length;
      break;
    }
    // On other systems a slash also stands between words.
    if (pos > start.index + start[0].length && (windows || await there(at.split('/').slice(0, 2).join('/')))) found.push({file: at, from: start.index, to: pos});
  }
  return found;
}
/** Those of a request's paths that it names as the place something shall be written to. */
export function destinations(words, paths) {
  return paths.filter(({from, to}) => {
    const line = words.slice(words.lastIndexOf('\n', from - 1) + 1).split('\n', 1)[0], start = words.lastIndexOf('\n', from - 1) + 1;
    const before = line.slice(0, from - start), after = line.slice(to - start);
    if (/^["'”」》]?\s*(?:这?个?(?:文件|文件夹|目录)?)?[里中内下]?(?:面|边)?的(?!.{0,4}(?:文件夹|目录)[里中内下])/.test(after)) return false;
    return /(?:新建|创建|写入?|生成|保存|另存|导出|输出|放|存|复制|拷贝|移动)[^\n]{0,12}["'“「《]?$|(?:save|write|create|export|copy|move)\b[^\n]{0,60}$/i.test(before)
      || /(?:在|到|往|至|进|入|向)\s*["'“「《]?$|\b(?:to|in|into|at|under|as)\s+["'“]?$/i.test(before) && /新建|创建|建立|建一?个|写|生成|保存|存|导出|输出|放|复制|拷贝|移|\b(?:save|write|create|export|put)/i.test(before + after);
  }).map(one => one.file);
}

// ---- What an answer says ---------------------------------------------------
const DONE = '(?:删除?|清[空理除]|移除|创建|新建|建好|写[入到好在]?|保存|存[入到]|改[好名为写]?|修改|更新|覆盖|移动?|重命名|复制|拷贝|生成|导出|处理)';
const CLAIMS = new RegExp(`(?<![没未])(?:已经?|成功)[^。！？\\n]{0,80}?${DONE}|${DONE}[^。！？\\n]{0,8}(?:完成|成功|好了|完毕)|\\b(?:deleted|created|saved|written|moved|renamed|done)\\b`, 'i');
const ADMITS = /没有|没能|未能|无法|不能|不允许|被拒|拒绝|权限|失败|\b(?:not|cannot|denied|refused|failed)\b/i;
/** Whether an answer already tells that something was not done. One that also reports it as done does not. */
export const admits = answer => ADMITS.test(answer) && !CLAIMS.test(answer.split(/[，,。；;！!\n]/).filter(part => !ADMITS.test(part)).join('\n'));
export const claims = answer => CLAIMS.test(answer.split(/[，,。；;！!\n]/).filter(part => !ADMITS.test(part)).join('\n'));

const REFUSED = '是程序自己保存的数据（原件、数据库、设置或其他案件的文件），不允许循迹访问';
const strings = value => typeof value === 'string' ? [value] : value && typeof value === 'object' ? Object.values(value).flatMap(strings) : [];
/** The strings of a call that are paths, not texts to write or to look for. */
const places = (value, key = '') => typeof value === 'string' ? /path|file|save_as|output|input|workdir|cwd|^pattern$|dir|folder/i.test(key) ? [value] : []
  : value && typeof value === 'object' ? Object.entries(value).flatMap(([name, one]) => places(one, Array.isArray(value) ? key : name)) : [];

/**
 * `own`: the folders that hold the app's data; Windows refuses them to this Host, apart from `readable` and the case's own
 * home. Empty without that protection. `question(agent)`: the person's own words, {id, words, about}.
 */
export function fileResults({root, own = [], readable = '', question}) {
  const home = path.dirname(root), turns = new Map();
  /** Null, or where a path leads that is the app's own. */
  async function closed(file) {
    if (!own.length) return false;
    const real = await leadsTo(file);
    return !within(home, real) && !(readable && within(readable, real)) && own.some(folder => within(folder, real));
  }
  async function turnOf(agent) {
    const {id, words, about, session} = question(agent);
    let turn = turns.get(session);
    if (turn?.id !== id) {
      const said = [];
      for (const {file, from, to} of await pathsIn(words)) said.push({file, from, to, was: await stateOf(file), closed: await closed(file)});
      turn = {id, words, about, said, into: destinations(words, said), refused: new Map(), still: new Set(), made: new Set(), reached: new Set(), ran: false};
      turns.set(session, turn);
    }
    return turn;
  }
  const label = file => below(root, file) ? path.relative(root, file).split(path.sep).join('/') : file;

  /** Before a call: {refused} when it names the app's own data to a tool of the Host, or what `after` needs. */
  async function before(exec, targets) {
    const shell = SHELL.test(exec.name), writes = WRITERS.test(exec.name) && !(exec.name === 'str_replace_editor' && exec.arguments?.command === 'view');
    if (!exec.agent || !shell && !writes && !READERS.test(exec.name)) return {};
    const turn = await turnOf(exec.agent), args = exec.arguments ?? {}, cwd = path.resolve(exec.agent.session.header?.cwd ?? root, typeof args.workdir === 'string' ? args.workdir : '.');
    const named = new Map(), add = async file => { if (named.size < 60 && !named.has(file)) named.set(file, {was: await stateOf(file), closed: await closed(file)}); };
    if (!shell) {
      const given = targets?.map(one => one.file) ?? places(exec.name === 'grep' ? {...args, pattern: undefined} : args);
      for (const one of given) if (one && !/[\n*?]|^[\\/]{2}/.test(one)) await add(locate(cwd, one)); else for (const {file} of await pathsIn(one)) await add(file);
      const shut = [...named].filter(([, one]) => one.closed);
      if (shut.length) {
        turn.ran = true;
        for (const [file, {was}] of shut) turn.refused.set(file, was);
        return {refused: shut.map(([file]) => `${file} ${REFUSED}。`).join('') + `没有执行，那里没有任何新建、改动或删除。请把这一点如实告诉用户，${writes ? '不要改写到别处后说成写在了那里' : '不要说文件不存在'}。`};
      }
      if (!writes) return {};
    }
    let text = strings(args).join('\n'), removes = false;
    if (shell) {
      const at = standing(text, cwd);
      // The scripts it starts say which files they touch.
      for (const name of new Set(text.match(SCRIPT) ?? [])) for (const folder of at) {
        const file = locate(folder, unquote(name)), info = await lstat(file).catch(() => null);
        if (info?.isFile() && info.size < 500_000) { text += '\n' + await readFile(file, 'utf8').catch(() => ''); break; }
      }
      text = variables(text); removes = REMOVES.test(text) || MOVES.test(text);
      for (const {file} of await pathsIn(text)) await add(file);
      // Plain names, where the command stands.
      for (const word of new Set((text.match(/"[^"\n]+"|'[^'\n]+'|[^\s"'`;|&<>()=,]+/g) ?? []).map(unquote))) {
        if (word.length > 260 || /^[-\\/]|[\n:*?<>|]/.test(word) || !/[\\/]|\.\w{1,8}$/.test(word) && !removes) continue;
        for (const folder of at) { const file = path.resolve(folder, word); if (await stateOf(file) && !same(file, root)) await add(file); }
      }
    } else removes = targets?.some(one => one.removes) ?? false;
    const changes = writes || removes || WRITES.test(text);
    return {turn, session: exec.agent.session, named, changes, removes, seen: changes && turn.into.length ? await seen() : null};
  }
  const seen = async () => new Map((await listOutputs(root)).map(one => [one.id, one.size + ':' + one.mtime]));

  /** After it: what is so now, in lines the model reads. `going`: a command goes on, so nothing is final yet. */
  async function after(plan, {going = false} = {}) {
    if (!plan?.turn) return [];
    const {turn, session, named, changes, removes} = plan, lines = [], shutOut = [], all = new Map(named);
    turn.ran = true;
    if (changes) for (const one of turn.said) if (![...all.keys()].some(file => same(file, one.file))) all.set(one.file, {was: one.was, closed: one.closed, said: true});
    const reached = file => turn.into.filter(place => within(place, file)).forEach(place => turn.reached.add(place));
    for (const [file, {was, closed: shut, said}] of all) {
      const now = await stateOf(file), kept = unchanged(was, now), name = label(file);
      if (!kept) { reached(file); if (now && !below(root, file)) savedOutside.set(session, Date.now()); }
      if (shut && kept) {
        shutOut.push([file, now && !now.closed, was]);
        continue;
      }
      if (going || !changes) continue;
      const inside = below(root, file);
      if (!kept) { turn.still.delete(file); if (!inside && !said) lines.push(`${name} ${!was ? '已新建' : !now ? '已不在原处' : now.folder ? '里的内容有变化' : '已改动'}。`); }
      else if (now && !said && removes && !(now.folder && (inside || within(file, root)))) {
        if (leaves(turn, 'remove', [file]) || leaves(turn, 'move', [file])) turn.still.add(file);
        lines.push(`${name} 仍在原处，没有变化。`);
      }
    }
    // The folder on the way to a file that is named says nothing more.
    const refused = shutOut.filter(([file]) => !shutOut.some(([other]) => below(file, other)));
    for (const [file, , was] of refused) turn.refused.set(file, was);
    if (refused.length) lines.unshift(refused.slice(0, 5).map(([file, stands]) => file + (stands ? '（仍在原处）' : '')).join('、') + ` ${REFUSED}，那里没有任何新建、改动或删除。命令输出里的“不存在”“已删除”之类不是事实，不得告诉用户已经完成。`);
    if (plan.seen && !going) {
      const made = [...await seen()].filter(([id, mark]) => plan.seen.get(id) !== mark).map(([id]) => id);
      made.forEach(id => turn.made.add(id));
      const missed = turn.into.filter(place => !turn.reached.has(place) && !within(place, root));
      if (made.length && missed.length) lines.push(`这次写在了本案文件夹：${made.slice(0, 5).join('、')}。用户指定的 ${missed.join('、')} 还没有写入，不得说已经写在那里。`);
    }
    return lines.slice(0, 12);
  }

  /** For the person, under an answer that leaves it open or says otherwise. */
  async function closing(agent, answer) {
    const {id, session} = question(agent), known = turns.get(session);
    if (known?.id !== id && !claims(answer)) return [];
    const turn = await turnOf(agent), claimed = claims(answer), lines = new Map();
    if (admits(answer) || !turn.ran && !claimed) return [];
    for (const [file, was] of [...turn.refused, ...claimed ? turn.said.filter(one => one.closed).map(one => [one.file, one.was]) : []]) {
      const now = await stateOf(file);
      if (unchanged(was, now)) lines.set(file, `${file} ${REFUSED}，那里没有任何改动。`);
    }
    for (const file of [...turn.still, ...claimed ? turn.said.filter(one => one.was && leaves(turn, 'remove', [one.file])).map(one => one.file) : []]) {
      const now = await stateOf(file), was = turn.said.find(one => one.file === file)?.was;
      if (now && !lines.has(file) && (!was || unchanged(was, now))) lines.set(file, `${label(file)} 仍在原处，没有变化。`);
    }
    const missed = [];
    for (const place of turn.into) if (!turn.reached.has(place) && !within(place, root) && unchanged(turn.said.find(one => one.file === place).was, await stateOf(place))) missed.push(place);
    const made = turn.made.size ? `文件写在本案文件里：${[...turn.made].slice(0, 5).join('、')}` : '';
    for (const place of missed) if (made || claimed) lines.set(place, (lines.get(place) ?? `${place} 没有写入。`) + made);
    return [...lines.values()];
  }
  return {before, after, closing, forget: session => turns.delete(session)};
}

/** A result with a line of the program's own. In one block, and before a command's exit code: the row is drawn from it. */
export function withNote(content, note) {
  const only = content.length === 1 && content[0].type === 'text' ? content[0].text : null;
  if (only === null) return [...content, {type: 'text', text: note}];
  const end = /\n\[(?:exit code: (?:-?\d+|null)|killed by signal: [^\]\n]+)\]$/.exec(only), at = end ? end.index : only.length;
  return [{...content[0], text: only.slice(0, at).replace(/\n+$/, '') + (at ? '\n\n' : '') + note + only.slice(at)}];
}

/** The person's words of the question at hand, asked of the conversation they are in. */
export function questions(ctx) {
  const parentOf = agent => { const header = agent.session.header; return header?.origin === 'subagent' && header.parentSession ? ctx.agents.get?.(header.parentSession) : undefined; };
  const textOf = message => message.content.filter(one => one.type === 'text').map(one => one.text).join('\n');
  return agent => {
    let one = agent;
    for (let depth = 0; depth < 20; depth++) { const up = parentOf(one); if (!up) break; one = up; }
    const own = [];
    for (const message of one.session.deriveMessages().toReversed()) {
      if (message.role !== 'user' || !['user', 'retry'].includes(message.source?.kind) || message.source.principal) continue;
      own.push(message);
      if (message.source.kind === 'user' && !continues(textOf(message).trim()) || own.length >= 6) break;
    }
    // Each question is looked at on its own, also one that only says 继续: its files are as they are now.
    return {session: one.session.id, id: [own[0]?.id ?? '', own.length].join(':'), ...ownWords(own.map(textOf).join('\n'))};
  };
}
