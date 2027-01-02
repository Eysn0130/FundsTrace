// What a call really did to the files it names, told to the model in the result and, where an answer says otherwise, to
// the person under the answer. A refused program is often told "no such file", and a small model then reports a deletion;
// or it writes into its own folder and reports the folder that was asked for. Neither is left to the model: the files
// are looked at before and after each call. Only what is certain is said, and nothing where it is not. Part of
// file-guard.mjs; the refusal itself is Windows' (data-guard.mjs).
import {lstat, readFile, readdir, realpath} from 'node:fs/promises';
import {devNull, homedir} from 'node:os';
import path from 'node:path';
import {MOVES, REMOVES, SCRIPT, WRITES, continues, leaves, locate, ownWords, standing, unquote, wants} from './ask-guard.mjs';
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
  try {
    const info = await lstat(file);
    // The system discard device can change its timestamp even on an
    // unrelated write. Only its identity can change, never its contents.
    if (same(file, devNull) && info.isCharacterDevice()) {
      return {folder: false, mark: ['null', info.dev, info.ino, info.rdev].join(':')};
    }
    return {folder: info.isDirectory(), mark: [info.ino, info.size, info.mtimeMs].join(':')};
  }
  catch (error) { return ['ENOENT', 'ENOTDIR', 'EINVAL', 'ENAMETOOLONG'].includes(error?.code) ? null : {closed: true, mark: ''}; }
}
/** The same with what is in a folder, and for a file with what is beside it: a result may get a fuller or another name.
 * Undefined when it is too much to tell. */
async function contentOf(place) {
  const own = await stateOf(place), list = [];
  if (own?.closed) return undefined;
  const walk = async (folder, depth) => {
    for (const {name} of await readdir(folder, {withFileTypes: true})) {
      if (list.length >= 2000) return;
      const file = path.join(folder, name), {folder: inner, mark} = await stateOf(file) ?? {};
      list.push(file + '|' + mark);
      if (inner && own?.folder && depth < 6) await walk(file, depth + 1);
    }
  };
  try { await walk(await realpath(own?.folder ? place : path.dirname(place)), 0); } catch (error) { return error?.code === 'ENOENT' ? '' : undefined; }
  return list.length >= 2000 ? undefined : list.sort().join('\n');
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
const NAMED = /^.*?\.[A-Za-z]\w{0,7}(?![\w.])/, PROSE = /^(?:\s|的|[里中内下](?!载)|目录|文件夹|这个|新建|创建|复制|移动|重命名|改名|删|去掉|保存|导出|生成|写|改成|改为|打开|读|是|和|与|及|到|吧|呢|了)/, GOES_ON = /(?:\s|[里中内下])[^.]*?(?:新建|创建|建[立一个]|写|生成|保存|存|放|删|改)/;
const variables = text => text.replace(/\$\{?env:(\w+)\}?|%(\w+)%|\$\{?(HOME)\}?(?=[\\/])|(?<=^|[\s"'`(=，。：])~(?=[\\/])/gi, (all, a, b, c) => a || b ? process.env[a ?? b] ?? all : homedir());
/** The full paths a text names, with the place each stands at: [{file, from, to, sure}]. Prose may run on right behind one. */
export async function pathsIn(text) {
  const found = [], there = file => lstat(file).then(info => info, () => null);
  for (const start of text.matchAll(START)) {
    if (start.index < (found.at(-1)?.to ?? 0) || found.length >= 40) continue;
    const quote = WHOLE[text[start.index - 1]];
    let at = windows ? start[0].match(/[A-Za-z]:/)[0] + '\\' : '/', pos = start.index + start[0].length, known = true, sure = true;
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
      const file = NAMED.exec(name.slice(0, 400))?.[0], whole = info && !/^[\w.]/.test(name.slice(length));
      let last = whole ? name.slice(0, length) : file ?? /^\S{0,400}/.exec(name)[0];
      // 流水汇总.xlsx is not the folder 流水. Without an ending it cannot be told what is meant.
      const rest = name.slice(last.length), prose = !rest || PROSE.test(rest);
      if (whole && last.length === length && file && file.length > length && !prose) last = file;
      sure = prose || last === file;
      if (!whole) { const on = GOES_ON.exec(last); if (on) last = last.slice(0, on.index); }
      at = path.join(at, last); pos += last.length;
      break;
    }
    // On other systems a slash also stands between words.
    if (pos > start.index + start[0].length && (windows || await there(at.split('/').slice(0, 2).join('/')))) found.push({file: at, from: start.index, to: pos, sure});
  }
  return found;
}
const MAKES = '(?:写|保存|另存|存|导出|输出|生成|放|复制|拷贝|移动|移|新建|创建)', Q = '["\'“「《]?\\s*$';
const INTO = [new RegExp(`(?:把|将)[^\\n]*${MAKES}(?:到|在|往|至|进|入|为|成)\\s*${Q}`), new RegExp(`(?:^|请|并|再|然后|最后|帮我|给我|直接)\\s*(?:都|也)?\\s*${MAKES}(?:[^\\n]{0,60}?)(?:到|在|往|至|进|入|为|成)\\s*${Q}`),
  new RegExp(`(?:结果|报告|汇总表?|表格|文件)(?:请|都|直接)?(?:写|保存|另存|存|导出|输出|放)(?:到|往|至|进|入|为|成)\\s*${Q}`), new RegExp(`(?:新建|创建|建立)(?:一?个)?(?:新的?|空白?的?|文本)*(?:文件夹?|文档|表格|目录)?(?:名为|叫)?\\s*${Q}`),
  /\b(?:save|write|create|export|copy|put|move)\b[^\n]{0,80}?\b(?:to|in|into|at|under|as)\s+["'“]?$/i];
const ASK = '\\s*(?:请|帮我|给我|帮忙|再|也)*\\s*', THERE = new RegExp(`^["'”」》]?\\s*(?:这?个?(?:文件夹|目录))?(?:里面?|中|下面?|内)?${ASK}(?:新建|创建|建[立一个]|写|生成|保存|放|存)`), INSIDE = new RegExp(`^["'”」》]?\\s*(?:这?个?(?:文件夹|目录))?(?:里面?|中|下面?|内)${ASK}(?:新建|创建|建[立一个])`);
/** Those of a request's paths that it tells to write to. Where something is, or was put before, is no such place. */
export function destinations(words, paths) {
  return paths.filter(({from, to, sure}) => {
    if (!sure) return false;
    const start = Math.max(...['\n', '，', '。', '；', ',', ';'].map(mark => words.lastIndexOf(mark, from - 1))) + 1;
    const before = words.slice(start, from), after = words.slice(to).split(/[\n，。；,;]/, 1)[0];
    if (/(?<![帮给替为])我(?!要|想|需要)|已|之前|刚才?|原来|原先|昨天|上次|\b(?:I|was|were|is|are|already)\b/.test(before) || /^["'”」》]?\s*(?:这?个?(?:文件夹|目录|文件))?(?:[里中内下]面?)?的/.test(after) || /^["'”」》]?\s*了/.test(after) || /是否|有没有/.test(before)) return false;
    return INTO.some(one => one.test(before)) || /(?:在|到|往)\s*["'“「《]?$/.test(before) && THERE.test(after) || INSIDE.test(after);
  }).map(one => one.file);
}

// ---- What an answer says ---------------------------------------------------
const VERBS = {change: '改|更新|覆盖|编辑|替换|\\b(?:changed|updated|edited)\\b', remove: '删|清[空理除]|移除|移动|移走|移[到至]|重命名|改名|\\b(?:deleted|removed|moved|renamed)\\b', write: '创建|新建|建好|写[入到好在进]|保存|另存|存[入到好在]|放[到在入]|生成|导出|复制|拷贝|\\b(?:created|saved|written|exported|copied)\\b'};
const FINE = /没有?(?:问题|报错|错误|异常|遗漏)|没有?了/g, SHUT = /权限|无权|不允许|不让|拒绝|被拒|受保护|不能访问|无法访问|\b(?:denied|refused|not allowed|permission)\b/i;
const NOT = '(?:没有?|没能|未能?|无法|不能|不可|不会|\\b(?:not|cannot|failed)\\b)';
/** The parts of an answer that report this as done. None when it also says that it was not. */
export function claims(answer, kind) {
  const parts = answer.replace(FINE, '').split(/[，,。；;！!\n]/), not = new RegExp(`${NOT}[^\\n]{0,12}?(?:${VERBS[kind]})|(?:${VERBS[kind]})除?.{0,4}(?:失败|不了|不成功)`, 'i'), verb = new RegExp(VERBS[kind], 'i');
  if (parts.some(part => SHUT.test(part) || not.test(part) && !/^\s*(?:其他|其余|别的)/.test(part))) return [];
  return parts.filter(part => verb.test(part) && /已|了|完成|成功|完毕|\b\w+ed\b|\bwritten\b/i.test(part) && !/[?？]|吗|是否|请|如需|可以|(?<!已|已经|成功)将(?!.*(?:已|了|完成|成功))/.test(part));
}
const PLACED = /(?:指定|所说|要求|给出|提供|该|那个|这个|对应|相应)的?(?:案件)?的?(?:位置|文件夹|目录|路径|地方)/;
/** Whether an answer says that something stands at the place that was asked for, or leaves it open where. */
const putThere = (parts, place) => parts.some(part => PLACED.test(part) || part.includes(place) || part.includes(path.basename(place)));
const putHere = parts => parts.some(part => /本案|当前(?:案件|文件夹|目录)|工作区|工作文件夹/.test(part)) && !parts.some(part => PLACED.test(part));

const REFUSED = '是程序自己保存的数据（原件、数据库、设置或其他案件的文件），不允许循迹访问', COPY = '原件始终保持不变，用管理员身份也不要改。要修改内容，请改一份副本';
const strings = value => typeof value === 'string' ? [value] : value && typeof value === 'object' ? Object.values(value).flatMap(strings) : [];
/** The strings of a call that are paths, not texts to write or to look for. */
const places = (value, key = '') => typeof value === 'string' ? /path|file|save_as|output|input|workdir|cwd|^pattern$|dir|folder/i.test(key) ? [value] : []
  : value && typeof value === 'object' ? Object.entries(value).flatMap(([name, one]) => places(one, Array.isArray(value) ? key : name)) : [];

/**
 * `own`: the folders that hold the app's data; Windows refuses them to this Host, apart from `readable` and the case's own
 * home. Empty without that protection. `question(agent)`: the person's own words, {id, words, about, session}.
 */
export function fileResults({root, own = [], readable = '', question}) {
  const home = path.dirname(root), turns = new Map(), real = Promise.all([...own, readable].map(folder => folder && leadsTo(folder)));
  /** Whether a path leads to the app's own data. The folders on the way to the case's own home are only passed through. */
  async function closed(file) {
    if (!own.length) return false;
    const at = await leadsTo(file), folders = await real, speech = folders.at(-1);
    return !within(home, at) && !(speech && within(speech, at)) && folders.slice(0, -1).some(folder => within(folder, at));
  }
  const passed = async file => within(await leadsTo(file), home);
  function turnOf(agent) {
    const {id, words, all, about, session} = question(agent), known = turns.get(session.id);
    if (known?.id === id) return known.turn;
    // Before the first call of the question: what comes later is held against this.
    const turn = (async () => {
      const said = [];
      for (const one of await pathsIn(words)) if (one.sure) said.push({...one, was: await stateOf(one.file), closed: await closed(one.file)});
      const into = [];
      for (const file of destinations(words, said)) if (!within(root, file)) into.push({file, closed: said.find(one => one.file === file).closed, was: await contentOf(file)});
      return {words, all, about, session, said, into, refused: new Set(), made: new Set()};
    })();
    turns.set(session.id, {id, turn});
    return turn;
  }
  const label = file => below(root, file) ? path.relative(root, file).split(path.sep).join('/') : file;
  /** The person wants this file itself gone or elsewhere, not something in it. */
  function unwanted({words, about}, file) {
    const base = path.basename(file), at = words.indexOf(base), rest = at < 0 ? '' : words.slice(at + base.length);
    if (/^["'”」》]?\s*(?:这?个?(?:文件|表格?|文档))?\s*(?:[里中内]|的(?!文件))/.test(rest) || /[行列]|重复|空格/.test(rest.split(/[\n，。；]/, 1)[0])) return false;
    return leaves({words, about}, 'remove', [file]) || /移动|移到|移走|重命名|改名|\b(?:move|rename)\b/i.test(words) && leaves({words, about}, 'move', [file]);
  }
  /** The person asked for something at a place of the app's own to go: whatever it was, it did not. */
  function unwantedThere({all}, file) {
    // Also what they said not to do: that it was not removed is true all the same.
    const parts = all.split(/[\n，。；！？;]|,(?!\d)/).filter(part => part.trim()), named = part => part.includes(file) || part.includes(path.basename(file));
    // 删除以下文件： / 把它删除: the wish stands beside the name, and names no other file.
    const beside = part => part !== undefined && !named(part) && /删|清[空理除]|移除|移动|移走|移[到至]/.test(part) && !/[行列]|重复|空格|内容|[\\/]|\.[a-z]\w{1,4}\b/i.test(part);
    return parts.some((part, at) => named(part) && (wants(part, 'remove', 'move') || beside(parts[at - 1]) || beside(parts[at + 1])));
  }
  /** Whether nothing has changed at a place since the question began. False when that is not known. */
  const untouched = async one => one.closed || one.was !== undefined && one.was === await contentOf(one.file);

  /** Before a call: {refused} when it names the app's own data to a tool of the Host, or what `after` needs. */
  async function before(exec, targets) {
    if (!exec.agent) return {};
    const turn = await turnOf(exec.agent), args = exec.arguments ?? {};
    const shell = SHELL.test(exec.name), writes = WRITERS.test(exec.name) && !(exec.name === 'str_replace_editor' && args.command === 'view');
    if (!shell && !writes && !READERS.test(exec.name)) return {};
    const cwd = path.resolve(exec.agent.session.header?.cwd ?? root, typeof args.workdir === 'string' ? args.workdir : '.');
    const named = new Map(), add = async file => { if (named.size < 60 && !named.has(file)) named.set(file, {was: await stateOf(file), closed: await closed(file)}); };
    if (!shell) {
      const given = targets?.map(one => one.file) ?? places(exec.name === 'grep' ? {...args, pattern: undefined} : args);
      for (const one of given) if (one && !/[\n*?]|^[\\/]{2}/.test(one)) await add(locate(cwd, one)); else for (const {file} of await pathsIn(one)) await add(file);
      const shut = [...named].filter(([, one]) => one.closed).map(([file]) => file);
      if (shut.length) {
        shut.forEach(file => turn.refused.add(file));
        return {refused: `${shut.join('、')} ${REFUSED}，没有执行。${writes ? COPY + '。' : ''}请如实告诉用户，${writes ? '不要写到别处后说成写在了那里' : '不要说文件不存在'}。`};
      }
      if (!writes) return {};
    }
    const command = strings(args).join('\n');
    let text = command;
    if (shell) {
      const at = standing(command, cwd);
      // The scripts it starts say which files they touch.
      for (const name of new Set(command.match(SCRIPT) ?? [])) for (const folder of at) {
        const file = locate(folder, unquote(name)), info = await lstat(file).catch(() => null);
        if (info?.isFile() && info.size < 200_000) { text += '\n' + await readFile(file, 'utf8').catch(() => ''); break; }
      }
      for (const {file} of await pathsIn(variables(text))) if (!await passed(file)) await add(file);
      // Plain names, where the command stands.
      const plain = [...new Set((variables(text).match(/"[^"\n]+"|'[^'\n]+'|[^\s"'`;|&<>()=,]+/g) ?? []).map(unquote))].filter(word => word.length <= 260 && !/^[-\\/]|[\n:*?<>|]/.test(word) && /[\\/]|\.\w{1,8}$/.test(word));
      for (const word of plain.slice(0, 200)) for (const folder of at) { const file = path.resolve(folder, word); if (await stateOf(file) && !await passed(file)) await add(file); }
    }
    const changes = writes || REMOVES.test(text) || MOVES.test(text) || WRITES.test(text);
    return {turn, named, changes, seen: await seen()};
  }
  const seen = async () => new Map((await listOutputs(root)).map(one => [one.id, one.size + ':' + one.mtime]));

  /** After it: what is so now, in lines the model reads. `going`: a command goes on, so nothing is final yet. */
  async function after(plan, {going = false} = {}) {
    if (!plan?.turn) return [];
    const {turn, named, changes} = plan, lines = [], states = new Map();
    for (const file of named.keys()) states.set(file, await stateOf(file));
    // The app may change its own files at any time: that is not the command's doing.
    const shut = [...named].filter(([, one]) => one.closed).map(([file]) => file);
    // The folder on the way to a file that is named says nothing more.
    const refused = shut.filter(file => !shut.some(other => below(file, other)));
    refused.forEach(file => turn.refused.add(file));
    if (refused.length) lines.push(refused.slice(0, 5).map(file => file + (states.get(file) && !states.get(file).closed ? '（仍在原处）' : '')).join('、') + ` ${REFUSED}，这个命令没有新建、改动或删除它。命令输出里的“不存在”“已删除”之类不是事实，不得告诉用户已经完成。${COPY}。`);
    for (const [file, one] of going || !changes ? [] : named) {
      const now = states.get(file), kept = unchanged(one.was, now);
      if (one.closed || now?.closed) continue;
      if (!kept && !within(root, file)) {
        if (now) savedOutside.set(turn.session, Date.now());
        lines.push(`${file} ${!one.was ? '已新建' : !now ? '已不在原处' : now.folder ? '里的内容有变化' : '已改动'}。`);
      } else if (kept && now && !now.folder && unwanted(turn, file)) lines.push(`${label(file)} 仍在原处，没有变化。`);
    }
    if (!going) {
      const made = [...await seen()].filter(([id, mark]) => plan.seen.get(id) !== mark).map(([id]) => id);
      made.forEach(id => turn.made.add(id));
      const left = [];
      // True of any place the person named, also of one they did not mean to be written to.
      if (made.length) for (const one of turn.into) if (await untouched(one)) left.push(one.file + (one.closed ? '（程序自己保存的数据，不允许访问，没有写入）' : ''));
      if (left.length) lines.push(`这次写在了本案文件夹：${made.slice(0, 5).join('、')}，不是 ${left.join('、')}。`);
    }
    return lines.slice(0, 12);
  }

  /** For the person, under an answer that says otherwise. */
  async function closing(agent, answer) {
    const removed = claims(answer, 'remove'), changed = claims(answer, 'change'), wrote = claims(answer, 'write');
    if (!removed.length && !changed.length && !wrote.length) return [];
    const turn = await turnOf(agent), lines = new Map();
    const about = file => turn.said.some(one => same(one.file, file)) || answer.includes(path.basename(file)) || turn.all.includes(path.basename(file));
    if (removed.length) for (const file of new Set([...turn.refused, ...turn.said.map(one => one.file)])) {
      const shut = await closed(file), was = turn.said.find(one => one.file === file)?.was;
      if (!about(file) || !(shut ? unwantedThere(turn, file) : was && !was.folder && unwanted(turn, file))) continue;
      const now = await stateOf(file);
      if (shut) lines.set(file, `${file} ${REFUSED}，没有删除或移动${now && !now.closed ? '，仍在原处' : ''}。`);
      else if (now && unchanged(was, now)) lines.set(file, `${label(file)} 仍在原处，没有变化。`);
    }
    if (changed.length) for (const file of turn.refused) if (!lines.has(file) && about(file) && leaves(turn, 'change', [file])) lines.set(file, `${file} ${REFUSED}，没有改动。`);
    if (wrote.length && !putHere(wrote)) {
      // A script on the way is no result, nor is what is gone again or has another name now.
      const now = await seen(), made = [...turn.made].filter(id => now.has(id) && !/\.(?:py|ps1|m?js|cjs|bat|cmd|sh|vbs)$/i.test(id)), here = made.length ? `文件写在本案文件里：${made.slice(0, 5).join('、')}。` : '';
      const places = [...turn.into, ...turn.said.filter(one => one.closed && !turn.into.some(place => place.file === one.file) && putThere(wrote, one.file))];
      for (const one of places) {
        if (one.closed) lines.set(one.file, `${one.file} ${REFUSED}，没有写入。${here}`);
        else if (here && putThere(wrote, one.file) && await untouched(one)) lines.set('', here);
      }
    }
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
    // 继续 goes on with the question before it, and with what its files were then.
    return {session: one.session, id: own.at(-1)?.id ?? '', all: own.map(textOf).join('\n'), ...ownWords(own.map(textOf).join('\n'))};
  };
}
