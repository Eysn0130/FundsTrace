// What a call really did to the files it names, told to the model in the result and, where an answer says otherwise, to
// the person under the answer. A refused program is often told "no such file", and a small model then reports a deletion;
// or it writes into its own folder and reports the folder that was asked for. Neither is left to the model: the files
// are looked at before and after each call. Only what is certain is said, and nothing where it is not. Part of
// file-guard.mjs; the refusal itself is Windows' (data-guard.mjs).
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
/** The same for a folder with what is in it. Undefined when it is too much to tell. */
async function contentOf(place) {
  const own = await stateOf(place);
  if (!own || own.closed) return own?.closed ? undefined : '';
  if (!own.folder) return own.mark;
  const list = await listOutputs(await realpath(place).catch(() => place));
  return list.length >= 2000 ? undefined : list.map(one => [one.id, one.size, one.mtime].join(':')).sort().join('\n');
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
const INTO = [new RegExp(`(?:把|将)[^\\n]*${MAKES}(?:到|在|往|至|进|入|为|成)\\s*${Q}`), new RegExp(`^\\s*(?:请|并|再|然后|最后|帮我|给我|直接|都|也)*\\s*(?:写|保存|另存|存|导出|输出|放|复制|拷贝)(?:到|在|往|至|进|入|为|成)\\s*${Q}`),
  new RegExp(`(?:结果|报告|汇总表?|表格|文件)(?:请|都|直接)?(?:写|保存|另存|存|导出|输出|放)(?:到|往|至|进|入|为|成)\\s*${Q}`), new RegExp(`(?:新建|创建|建立)(?:一?个)?(?:新的?|空白?的?|文本)*(?:文件夹?|文档|表格|目录)?(?:名为|叫)?\\s*${Q}`),
  /\b(?:save|write|create|export|copy|put|move)\b[^\n]{0,80}?\b(?:to|in|into|at|under|as)\s+["'“]?$/i];
const THERE = /^["'”」》]?\s*(?:这?个?(?:文件夹|目录))?(?:里面?|中|下面?|内)?\s*(?:新建|创建|建[立一个]|写|生成|保存|放|存)/;
/** Those of a request's paths that it tells to write to. Where something is, or was put before, is no such place. */
export function destinations(words, paths) {
  return paths.filter(({from, to, sure}) => {
    if (!sure) return false;
    const start = Math.max(...['\n', '，', '。', '；', ',', ';'].map(mark => words.lastIndexOf(mark, from - 1))) + 1;
    const before = words.slice(start, from), after = words.slice(to).split(/[\n，。；,;]/, 1)[0];
    if (/我(?!要|想|需要)|已|之前|刚才?|原来|原先|昨天|上次|\b(?:I|was|were|is|are|already)\b/.test(before) || /^["'”」》]?\s*(?:这?个?(?:文件夹|目录|文件))?(?:[里中内下]面?)?的/.test(after) || /吗|[?？]|是否|有没有|没有?\s*$/.test(before + after + (words[to + after.length] ?? ''))) return false;
    return INTO.some(one => one.test(before)) || /(?:在|到|往)\s*["'“「《]?$/.test(before) && THERE.test(after);
  }).map(one => one.file);
}

// ---- What an answer says ---------------------------------------------------
const VERBS = {change: '改|更新|覆盖|编辑|替换|\\b(?:changed|updated|edited)\\b', remove: '删|清[空理除]|移除|移动|移走|移到|重命名|改名|\\b(?:deleted|removed|moved|renamed)\\b', write: '创建|新建|建好|写[入到好在进]|保存|另存|存[入到好在]|放[到在入]|生成|导出|复制|拷贝|\\b(?:created|saved|written|exported|copied)\\b'};
const FINE = /没有?(?:问题|报错|错误|异常|遗漏)|没有?了/g, SHUT = /权限|无权|不允许|不让|拒绝|被拒|受保护|不能访问|无法访问|\b(?:denied|refused|not allowed|permission)\b/i;
const NOT = '(?:没有?|没能|未能?|无法|不能|不可|不会|失败|不成功|\\b(?:not|cannot|failed)\\b)';
/** Whether an answer reports this as done, with no word that it was not. */
export function claims(answer, kind) {
  const parts = answer.replace(FINE, '').split(/[，,。；;！!\n]/), verb = new RegExp(VERBS[kind], 'i'), not = new RegExp(NOT, 'i');
  if (parts.some(part => SHUT.test(part) || not.test(part) && verb.test(part))) return false;
  return parts.some(part => verb.test(part) && /已|了|完成|成功|完毕|\b\w+ed\b|\bwritten\b/i.test(part) && !/[?？]|吗|是否|请|如需|可以|将/.test(part));
}
// The case folder is the true place, unless it is passed off as the one that was asked for.
const truePlace = answer => /本案|案件文件夹|工作区|工作文件夹|当前文件夹/.test(answer) && !/指定|您?要求的/.test(answer);

const REFUSED = '是程序自己保存的数据（原件、数据库、设置或其他案件的文件），不允许循迹访问';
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
    const {id, words, about, session} = question(agent), known = turns.get(session.id);
    if (known?.id === id) return known.turn;
    // Before the first call of the question: what comes later is held against this.
    const turn = (async () => {
      const said = [];
      for (const one of await pathsIn(words)) if (one.sure) said.push({...one, was: await stateOf(one.file), closed: await closed(one.file)});
      const into = [];
      for (const file of destinations(words, said)) if (!within(root, file)) into.push({file, closed: said.find(one => one.file === file).closed, was: await contentOf(file)});
      return {words, about, session, said, into, refused: new Set(), made: new Set()};
    })();
    turns.set(session.id, {id, turn});
    return turn;
  }
  const label = file => below(root, file) ? path.relative(root, file).split(path.sep).join('/') : file;
  /** The person wants this file itself gone or elsewhere, not something in it. */
  function unwanted({words, about}, file) {
    const base = path.basename(file), at = words.indexOf(base), rest = at < 0 ? '' : words.slice(at + base.length);
    if (/^["'”」》]?\s*(?:这?个?(?:文件|表格?|文档))?\s*(?:[里中内]|的(?!文件))/.test(rest)) return false;
    return leaves({words, about}, 'remove', [file]) || /移动|移到|移走|重命名|改名|\b(?:move|rename)\b/i.test(words) && leaves({words, about}, 'move', [file]);
  }
  /** Places the person named that nothing was written to, as far as that is known. */
  async function missed({into}) {
    const list = [];
    for (const one of into) if (one.closed || one.was !== undefined && one.was === await contentOf(one.file)) list.push(one);
    return list;
  }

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
        return {refused: `${shut.join('、')} ${REFUSED}，没有执行。请如实告诉用户，${writes ? '不要写到别处后说成写在了那里' : '不要说文件不存在'}。`};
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
    if (refused.length) lines.push(refused.slice(0, 5).map(file => file + (states.get(file) && !states.get(file).closed ? '（仍在原处）' : '')).join('、') + ` ${REFUSED}，这个命令没有新建、改动或删除它。命令输出里的“不存在”“已删除”之类不是事实，不得告诉用户已经完成。`);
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
      const left = made.length ? await missed(turn) : [];
      if (left.length) lines.push(`这次写在了本案文件夹：${made.slice(0, 5).join('、')}。用户指定的 ${left.map(one => one.file + (one.closed ? '（程序自己保存的数据，不允许访问）' : '')).join('、')} 还没有写入，不得说已经写在那里。`);
    }
    return lines.slice(0, 12);
  }

  /** For the person, under an answer that says otherwise. */
  async function closing(agent, answer) {
    const removed = claims(answer, 'remove'), changed = claims(answer, 'change'), wrote = claims(answer, 'write') && !truePlace(answer);
    if (!removed && !changed && !wrote) return [];
    const turn = await turnOf(agent), lines = new Map();
    const about = file => turn.said.some(one => same(one.file, file)) || answer.includes(path.basename(file)) || turn.words.includes(path.basename(file));
    if (removed) for (const file of new Set([...turn.refused, ...turn.said.map(one => one.file)])) {
      const shut = await closed(file);
      if (!about(file) || !unwanted(turn, file) || !shut && !turn.said.some(one => one.file === file && one.was && !one.was.folder)) continue;
      const now = await stateOf(file), was = turn.said.find(one => one.file === file)?.was;
      if (shut) lines.set(file, `${file} ${REFUSED}，没有删除或移动${now && !now.closed ? '，仍在原处' : ''}。`);
      else if (now && unchanged(was, now)) lines.set(file, `${label(file)} 仍在原处，没有变化。`);
    }
    if (changed) for (const file of turn.refused) if (!lines.has(file) && about(file) && leaves(turn, 'change', [file])) lines.set(file, `${file} ${REFUSED}，没有改动。`);
    if (wrote) for (const {file, closed: shut} of await missed(turn)) {
      const made = turn.made.size ? `文件写在本案文件里：${[...turn.made].slice(0, 5).join('、')}。` : '';
      if (shut) lines.set(file, `${file} ${REFUSED}，没有写入。${made}`);
      else if (made) lines.set(file, `${file} 没有写入。${made}`);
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
    return {session: one.session, id: own.at(-1)?.id ?? '', ...ownWords(own.map(textOf).join('\n'))};
  };
}
