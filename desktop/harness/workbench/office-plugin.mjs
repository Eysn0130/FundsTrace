// Case Host only. Three tools that make, change and read Office files in the case folder, and the program's own word on files:
// no call runs on a path that only looks like the case folder, and no answer says a file is saved when it is not.
import {createHash, randomUUID} from 'node:crypto';
import {copyFile, readFile, realpath, rename, stat, unlink, writeFile} from 'node:fs/promises';
import {createRequire} from 'node:module';
import path from 'node:path';
import {pathToFileURL} from 'node:url';
import {heard} from './command-text.mjs';
import {HARMLESS, atTheEnd} from './file-guard.mjs';
import {savedOutside} from './file-results.mjs';
import {claims} from './office-claims.mjs';
import {readOfficeFile} from './office-view.mjs';
import {below, listOutputs} from './outputs.mjs';
import {pathObjection} from './office-paths.mjs';
import {CannotTurn, FORMATS, OfficeFileError, auditOfficeFile, createOfficeFile, editOfficeFile, holdsAmounts, keptAs} from './office-files.mjs';
import {conditionsOf} from './office-books.mjs';
import {allMade, kindNamed, nameAsked, onlyFile, plainName, severalAsked} from './office-asked.mjs';
import {asksForFile, caseRows, officeTools, OFFICE, ordersFile, ordersOffice, turnFiles} from './office-case.mjs';

export const inject = ['tools', 'llm', 'agents'];
const [MAKE, EDIT, READ] = officeTools;

const table = {type:'object', additionalProperties:false, required:['columns','rows'], properties:{
  columns:{type:'array', description:'列名，或 {name,type}。type 可选 text、amount、integer、number、percent、date。账号、卡号、流水号一律是文字。', items:{}},
  rows:{type:'array', items:{type:'array', items:{}}, description:'每行一个数组，顺序同 columns，空格子写 ""。本案流水的姓名、笔数、金额不要写在这里，用 case_flows。不要写列名行和合计行。Excel 里可写公式，数据从第 2 行开始。'},
  total:{type:'array', items:{type:'string'}, description:'要合计的列名，合计行由程序算好写入。'}}};
const sections = {type:'array', items:{type:'object', additionalProperties:false, properties:{
  heading:{type:'string'}, text:{type:'string', description:'正文，换行分段。'}, table,
  case_flows:{type:'object', description:'放本案流水时用。写和 case_db_summary 相同的条件，如 {"party":"张三"}，全案写 {}。金额、明细和合计由程序从数据库取，不要抄写，也不要另写只有列名的 table。show 可选 both、sums、rows，columns 写要哪几列。'}}},
  description:'依次的内容。Excel 每个 table 一张工作表，PowerPoint 每节一页，heading 写这一页的内容，不写“第一页”。'};
const definitions = {
  [MAKE]:{description:'新建 Word、Excel、PowerPoint 或 PDF 文件，一次给全内容。程序排版、算合计、重新打开核对并存入本案文件夹。',
    inputSchema:{type:'object', additionalProperties:false, required:['file','sections'], properties:{
      file:{type:'string', description:'只写文件名，如 对账表.xlsx。扩展名决定类型：docx、xlsx、pptx、pdf。'}, title:{type:'string'}, sections}}},
  [EDIT]:{description:'修改本案文件夹里已有的 Word、Excel、PowerPoint 文件，其他内容不变，公式重新计算。也用来把它们转成 PDF。',
    inputSchema:{type:'object', additionalProperties:false, required:['file'], properties:{
      file:{type:'string', description:'文件名。'}, save_as:{type:'string', description:'用户要另存时写新文件名。转成 PDF 只写 file 和 save_as，如 合同.pdf，一次完成，不要先新建文件。'},
      changes:{type:'array', description:'Word、PowerPoint 写 {find,replace}，Excel 写 {sheet,cell,value}，value 可以是公式。', items:{type:'object', additionalProperties:false, properties:{
        find:{type:'string'}, replace:{type:'string'}, sheet:{type:'string'}, cell:{type:'string'}, value:{}}}},
      add:{...sections, description:'加在 Word 末尾的内容，写法同 ' + MAKE + '。'}, fix:{type:'boolean', description:'Excel 里金额存成了文字时写 true，程序改成数字并重算。'}}}},
  [READ]:{description:'读 Word、Excel、PowerPoint、PDF 的文字、表格和单元格，扫描页会识别。读不出的页或工作表会在结果里写明。',
    inputSchema:{type:'object', additionalProperties:false, required:['file'], properties:{
      file:{type:'string', description:'文件名。'}, sheet:{type:'string', description:'Excel 只读这张工作表。'}, from:{type:'string', description:'没读完时照上次结果写，接着读。'}}}},
};
const skillNote = '在循迹里，新建 Word、Excel、PowerPoint、PDF 直接用 ' + MAKE + '，修改和转成 PDF 用 ' + EDIT + '，读内容用 ' + READ + '，一次调用就完成，不要写脚本。只写文件名，不要写完整路径。'
  + '这些工具做不到时才用脚本，存完要再打开核对。';

// Driving another program's window writes whatever that program likes, on computers that have it.
const DRIVES = /(?:New-Object\s+-Com|CreateObject|GetActiveObject|Dispatch(?:Ex)?|ActiveXObject|EnsureDispatch)[^\n]{0,40}?(?:Word|Excel|PowerPoint|KWPS|KWPP|KET|WPS|WPP|ET)\.Application/i;
// The tools that write a file which is no Office file.
const WRITERS = /^(?:write|edit|str_replace_editor|apply_patch)$/;
const SCRIPT = /\.(?:py|ps1|js|mjs|cjs|vbs|bat|cmd|sh)$/i, ABOUT = /docx|pptx|xlsx|openpyxl|reportlab|\.pdf\b/i;
// 合同临时.docx, made on the way to 合同.pdf: the same name with a mark behind it. 临时用电合同.docx is a contract.
const stem = file => path.basename(file, path.extname(file)), PASSING = /[-_ （(]*(?:临时|中间|过渡|te?mp)(?:版本?|文件|稿)?[)）]?$/i, MARKED = /临时|中间|过渡|草稿|te?mp|word[^。；\n]{0,12}(?:都要|也要|各)|(?:word|docx)\s*(?:和|、|与|跟|及|以及)|(?:和|、|与|跟|及)\s*(?:一份)?\s*word/i;
// 与流水核对一致, 核对无误, 经核对数据准确: said to be checked. Asked to check it themselves, the person is told nothing wrong.
const CHECKED = /(?:核对|核实|校验|比对)[^。；\n]{0,14}(?:一致|无误|准确|相符|吻合)|与[^。；\n]{0,12}流水[^。；\n]{0,8}(?:一致|相符|吻合)/, OF_MONEY = /金额|合计|总额|数额|笔数|数据|流水|账/;
// Held against the books by name, with other words around it.
const BOOKS = /(?:金额|合计|数据)[^，。；]{0,6}(?:与|和)[^，。；]{0,6}流水[^，。；]{0,8}(?:一致|相符|吻合)/;
const NOT_COMPARED = /(?:没有|没|未|尚未)[^，。]{0,8}(?:核对|核实|校验|比对)/;
const UNCHECKED = /请\s*(?:您|你)?(?:自行|再|先|对照|打开)?\s*(?:核对|核实)|自行|建议|是否|(?:没有|没|未|尚未)[^，。]{0,8}(?:核对|核实|校验|比对|一致)|不一致/;
// Held against the file it was made from, which the program does compare.
const ORIGINAL = /原(?:来|件|稿|表)?(?:文件|文档|\s*(?:word|excel|ppt|pdf))|(?:其他|其余)[^，。]{0,12}(?:一致|相符|无误)/i;
const COPY = /（(?:保存前|未采用)-[0-9a-f]{6,}）/;
// Times of files move in steps.
const TICK = 50;
const digest = data => createHash('sha256').update(data).digest('hex');
const textOf = content => (Array.isArray(content) ? content : []).filter(block => block.type === 'text').map(block => block.text).join('\n');
const own = new Set([MAKE, EDIT, 'write', 'edit', 'apply_patch', 'str_replace_editor', 'present']);

const cell = text => String(text ?? '').replace(/[\r\n]+/g, ' ').replace(/([\\|*_`\[\]<>])/g, '\\$1');
/** What a file holds, in the words and tables that were found in it when it was opened again after it was written. */
function contents(name, size, {tables, said, added, more, missing = []}) {
  const parts = [`文件已存好：${name}（${size < 1024 ? size + ' 字节' : Math.round(size / 1024) + ' KB'}）。${added ? '下面是这次加进去的内容。' : '下面是从文件里读回的内容。'}${more ? '另外加进或改过的文字没有列在下面。' : ''}`];
  for (const {name:title, columns, rows, total} of tables) {
    const body = total ? rows.slice(0, -1) : rows, shown = body.slice(0, 20), line = row => `| ${row.map(cell).join(' | ')} |`;
    parts.push([`**${cell(title || '表格')}**，${body.length} 行${total ? '，最后一行是合计' : ''}`, '', line(columns), line(columns.map(() => '---')).replaceAll('\\', ''), ...shown.map(line), ...(total ? [line(rows.at(-1))] : [])].join('\n')
      + (body.length > shown.length ? `\n\n只显示前 ${shown.length} 行，其余在文件里。` : ''));
  }
  if (missing.length) parts.push(`你要求的这些没有做到文件里：${missing.map(cell).join('、')}。`);
  return [...parts, ...said.flatMap(one => one.split('\n')).filter(Boolean).map(cell)].join('\n\n');
}

/** The person's words, the conditions this question has read the books by, the last first, and what the model was given to read, with the books apart. Null for `given`: pictures too. */
export function wordsOf(messages) {
  const calls = new Map(), said = [], given = [], books = [];
  let asked = [];
  let pictures = false;
  for (const message of messages) {
    for (const block of Array.isArray(message.content) ? message.content : []) {
      if (block.type === 'tool-call') calls.set(block.id ?? block.callId ?? block.toolCallId, block.name);
      if (block.type === 'tool-call' && block.name === 'mcp__fundstrace__case_db_summary') try {
        const one = conditionsOf(typeof block.arguments === 'string' ? JSON.parse(block.arguments) : block.arguments);
        asked = [one, ...asked.filter(other => JSON.stringify(other) !== JSON.stringify(one))].slice(0, 4);
      } catch { /* Not a call that read anything. */ }
      if (block.type === 'image' || block.type === 'file') pictures = true;
    }
    if (message.role === 'user') {
      if (['user','retry'].includes(message.source?.kind)) { said.push(textOf(message.content)); asked = []; }
      // Not the Harness's own notes: its reminder of a repeated call quotes that call with every amount in it.
      given.push(heard(message));
    }
    if (message.role === 'tool') {
      const name = calls.get(message.toolCallId) ?? '';
      if (name.startsWith('mcp__fundstrace__')) books.push(textOf(message.content));
      // What the model wrote itself, and what it was told of that, is no source.
      else if (!own.has(name)) given.push(textOf(message.content));
    }
  }
  return {said:said.join('\n'), last:said.findLast(one => one.trim()) ?? '', recent:said.slice(-2).join('\n'), sources:pictures ? null : {given:given.join('\n'), books:books.join('\n'), asked}};
}

/** The messages of a conversation. What was shortened within the open turn is read from the log again: a file is held to
 * the question of its turn and to what that turn has read, also when the model no longer has them before it. */
export function turnMessages(session, start) {
  const live = session.deriveMessages();
  if (!Number.isSafeInteger(start) || typeof session.eventAt !== 'function' || !live.some(one => one.source?.kind === 'compact-checkpoint')) return live;
  const found = new Map(), key = one => one.toolCallId ?? one.id;
  for (let seq = start; seq < session.seq; seq++) {
    const event = session.eventAt(seq), message = event?.type === 'user/message' ? event.data : ['assistant/message', 'tool/result'].includes(event?.type) ? event.data.message : null;
    if (!message || message.source?.kind === 'compact-checkpoint') continue;
    // Taken back or withdrawn is not shortened.
    if (event.surfaceOp?.op === 'replace') for (const one of event.sourceEventSeqs ?? []) found.delete(one);
    found.set(seq, message);
  }
  const turn = [...found.values()], keys = new Set(turn.map(key));
  return [...live.filter(one => !keys.has(key(one))), ...turn];
}

export async function apply(ctx) {
  const load = name => import(pathToFileURL(createRequire(process.argv[1]).resolve(name)).href);
  const {createMcpToolDefinition} = await load('@deepseek-ai/dsh-mcp-client');
  const {isAgentLoopRequest} = await load('@deepseek-ai/dsh-llm');
  mountOfficeFiles(ctx, {createMcpToolDefinition, isAgentLoopRequest, root:await realpath(process.cwd()), channel:process});
}

export function mountOfficeFiles(ctx, {createMcpToolDefinition, isAgentLoopRequest, root, channel}) {
  // Contents whose amounts all came from the books by the program.
  const checked = new Set();
  const made = new WeakMap(), saved = new WeakMap(), before = new WeakMap(), doubtful = new Map(), scripts = new Map();
  // Session -> when its turn began, the Office files that came of it, each with its content before and now, and the
  // names of those that were to be turned into another.
  const turns = new Map(), turn = id => { if (!turns.has(id)) turns.set(id, {since:Date.now() - TICK, files:false, made:new Map(), kept:new Map(), after:0, changes:[], calls:new Set(), again:new Set(), turned:new Set(), other:new Set(), removed:false}); return turns.get(id); };
  ctx.effect?.(() => () => turnFiles.clear());

  // The knowledge base's reader, reached over Main.
  const asked = new Map();
  const answered = message => { if (message?.type === 'ftfile.words') asked.get(message.id)?.(message.result); };
  channel?.on('message', answered);
  ctx.effect?.(() => () => { channel?.off('message', answered); for (const done of asked.values()) done(null); });
  async function wordsIn({kind, from, bytes}, signal) {
    if (bytes.length > 12 * 1024 * 1024) throw new OfficeFileError('文件超过 12 MB，读不了。请用户拆成几份。');
    const id = randomUUID(), found = Promise.withResolvers(), stop = () => found.resolve(null);
    asked.set(id, found.resolve);
    signal.addEventListener('abort', stop, {once:true});
    try {
      if (!channel?.connected) stop(); else channel.send({type:'ftfile.read', id, kind, from, data:bytes.toString('base64')}, error => { if (error) stop(); });
      const result = await found.promise;
      signal.throwIfAborted();
      if (!result) throw new OfficeFileError('现在读不了这个文件，请稍后再试一次。不能猜文件里的内容。');
      return result;
    } finally { asked.delete(id); signal.removeEventListener('abort', stop); }
  }
  const opened = session => { try { return ctx.agents.turnBoundaryOf(session).openTurnStartSeq; } catch { return null; } };
  const words = agent => { try { return wordsOf(turnMessages(agent.session, opened(agent.session))); } catch { return {said:'', last:'', sources:null}; } };

  // The Harness's own LibreOffice, by its public service.
  function engine(exec) {
    const owner = exec.agent.session.id;
    const run = async (work) => {
      const kit = ctx.get('officeKit');
      if (!kit) throw new OfficeFileError('文档引擎没有就绪，不能核对文件，没有保存。请稍后再试。');
      try { return await readFile((await work(kit)).path); }
      catch (error) {
        exec.signal.throwIfAborted();
        if (error?.name !== 'OfficeKitError' && !error?.code) throw error;
        throw new OfficeFileError('文档引擎没能打开写好的文件，没有保存。' + (error.code === 'busy' ? '请稍后再试。' : ''));
      }
    };
    const source = bytes => ({key:'fundstrace-' + randomUUID(), version:digest(bytes), bytes:bytes.length,
      read:async () => ({bytes:new Uint8Array(bytes), version:digest(bytes)})});
    return {recalculate:bytes => run(kit => kit.recalculate({extension:'xlsx', source:source(bytes), format:'xlsx', output:{owner, name:'check.xlsx'}}, exec.signal)),
      convert:(bytes, from, to) => run(kit => kit.convertTo({extension:from, source:source(bytes), format:to, output:{owner, name:'check.' + to}}, exec.signal))};
  }
  async function call(work, args, exec) {
    const {agent} = exec, reader = caseRows.get(agent);
    if (!agent) throw Error('Office files are made in a conversation only.');
    if (!made.has(agent.session)) made.set(agent.session, new Map());
    const carry = reader && (async params => {
      const result = await reader(params, exec);
      if (result?.isError) throw new OfficeFileError('case_flows 的条件写法不对，请照 case_db_summary 的写法。');
      return JSON.parse(result.content[0].text);
    });
    try {
      if (work === createOfficeFile) args = await oneFile(args, agent);
      const result = await work(args, {root, kept:file => keptOf(agent, file), ...words(agent), carry, once:what => { const {again} = turn(agent.session.id), key = '\0' + what; return !again.has(key) && !!again.add(key); }, own:made.get(agent.session), words:one => wordsIn(one, exec.signal), ...engine(exec)});
      if (!result.file) return {content:[{type:'text', text:result.text}]};
      const now = turn(agent.session.id), hash = digest(await readFile(result.file)), fresh = work === createOfficeFile;
      if (!fresh && /\.pdf$/i.test(result.file)) now.turned.add(stem(result.file));
      // What the program took from the books stays so in a PDF, and through a change to other words.
      const loose = fresh ? result.loose : result.amounts && (result.touched || !checked.has(result.former));
      if ((!loose || fresh && result.unchecked === '') && (fresh ? result.carried : result.amounts)) checked.add(hash);
      if (!PASSING.test(stem(result.file)) || MARKED.test(words(agent).said)) saved.set(exec, result.file);
      now.files = true;
      // Until the person asks again, what the program wrote from the books is changed by no tool, nor is it in a copy.
      const old = fresh ? null : keptOf(agent, result.from), earlier = !fresh && now.made.get(result.from), told = earlier?.hash === result.former ? earlier.holds : null;
      const added = result.carried ? result.holds : null, more = !!(result.changed || told?.more || !fresh && !added && !/\.pdf$/i.test(result.file));
      const holds = fresh ? added : told ? {...told, missing:[], tables:[...told.tables, ...added?.tables ?? []], said:[...told.said, ...added?.said ?? []], more} : added && {...added, added:true, more:result.changed};
      now.made.set(result.file, {hash, loose, fresh, unchecked:fresh ? result.unchecked : result.touched && earlier?.unchecked !== 'all' ? 'part' : earlier?.unchecked, renamed:!!result.renamed, holds:loose ? null : holds});
      if (result.carried || old) now.kept.set(result.file, {bytes:await readFile(result.file), hash, last:words(agent).last, loose:!!(loose || old?.loose), wrote:[...old?.wrote ?? [], ...result.carried ? [{bytes:await readFile(result.file), own:result.own, free:result.free}] : []]});
      if (result.id) doubtful.delete(result.id);
      return {content:[{type:'text', text:result.text}]};
    } catch (error) {
      if (!(error instanceof OfficeFileError)) throw error;
      if (error instanceof CannotTurn) turn(agent.session.id).cannot = true;
      return {isError:true, content:[{type:'text', text:(work === readOfficeFile ? '没有读到。' : '文件没有保存。') + error.message}]};
    }
  }
  const keptOf = (agent, file) => { const one = turns.get(agent.session.id)?.kept.get(file); return one?.last === words(agent).last ? one : null; };
  /** Takes over a file in which all that the program wrote is still as it was. */
  function takeOver(now, file, kept, bytes, as) {
    const hash = digest(bytes), one = now.made.get(file) ?? {}, {unchecked} = [...now.made.values()].find(other => other.hash === kept.hash) ?? {}, holds = one.holds ?? [...now.made.values()].find(other => other.hash === kept.hash)?.holds ?? null;
    now.kept.set(file, {...kept, bytes, hash, loose:kept.loose || as === 'amounts'});
    if (as !== 'amounts' && checked.has(kept.hash)) checked.add(hash);
    now.made.set(file, {...one, hash, loose:!!one.loose || kept.loose || as === 'amounts', unchecked:as === 'amounts' ? 'part' : unchecked, holds:as === 'amounts' ? null : holds && {...holds, missing:[], more:holds.more || as === 'more'}});
  }
  /** Puts back what a script or another tool made of the files the program wrote, and says so. What was found there may be
   * the person's own work, so it stays beside it, and the person is told. */
  async function putBack(agent) {
    const notes = [], now = turns.get(agent.session.id);
    for (const [file, kept] of now?.kept ?? []) {
      const found = await readFile(file).catch(error => error?.code === 'ENOENT' ? null : undefined);
      if (!keptOf(agent, file) || found && digest(found) === kept.hash) continue;
      const as = found ? keptAs(file, kept, found) : null, name = path.basename(file), {dir, name:plain, ext} = path.parse(file), temp = path.join(dir, '.' + randomUUID() + '.tmp');
      if (as !== null) { takeOver(now, file, kept, found, as); continue; }
      try {
        if (found === undefined) throw Error('It cannot be read');
        const beside = found?.length ? `${plain.slice(0, 48)}（未采用-${digest(found).slice(0, 12)}）${ext}` : '';
        await writeFile(temp, kept.bytes);
        if (beside) { await copyFile(file, path.join(dir, beside)); now.changes.push(`${name} 在处理中被改动，已恢复成程序从本案流水写的内容。改动的一份没有核对，留在：${beside}`); }
        await rename(temp, file);
        notes.push(`${name} 由程序从本案流水写成，这一问里不能用别的办法改动或删除其中的内容，已恢复。没有别的要求就直接结束。`);
      } catch { await unlink(temp).catch(() => {}); notes.push(`${name} 被改动了，没能恢复，请关闭正在使用它的程序。里面的内容没有和本案流水核对。`); now.changes.push(notes.at(-1)); }
    }
    return notes;
  }
  // One request leaves one file, under the name it gives: what is made again takes the place of what this turn has made.
  // Without a name in the request nothing is replaced on a guess: another file is asked about once.
  async function oneFile(args, agent) {
    const {last} = words(agent), ending = name => path.extname(name).toLowerCase(), name = path.basename(String(args?.file ?? '').trim()), kind = ending(name);
    if (!name || severalAsked(last)) return args;
    const now = turn(agent.session.id), named = nameAsked(last), asked = named && ending(named) === kind ? named : null, before = [];
    for (const [file, one] of now.made) if (one.fresh && (await stat(file).catch(() => null))?.size) before.push([file, one]);
    const alike = before.filter(([file]) => ending(file) === kind);
    for (const [file, {renamed}] of alike) {
      if (path.basename(file).toLowerCase() === name.toLowerCase()) return args;
      // Saved under the next number, it is still the file that was asked for.
      if ((asked || renamed) && plainName(file) === plainName(name)) return {...args, file:path.relative(root, file).startsWith('..') ? file : path.relative(root, file)};
    }
    if (before.length && (alike.length || !kindNamed(last, kind)) && (alike.length && asked || !now.again.has(name))) {
      now.again.add(name);
      throw new OfficeFileError(`用户只要一个文件，已经存好 ${path.basename((alike[0] ?? before[0])[0])}。内容要改就用这个文件名重做一次，会直接替换。没有要改的就直接结束，不要再做别的文件。${alike.length && asked ? '' : '用户确实要几个文件，才照原样再做一次。'}`);
    }
    if (asked && !alike.length && asked.toLowerCase() !== name.toLowerCase()) return {...args, file:args.file.slice(0, args.file.lastIndexOf(name)) + asked};
    return args;
  }
  for (const [name, work] of [[MAKE, createOfficeFile], [EDIT, editOfficeFile], [READ, readOfficeFile]])
    ctx.tools.register(createMcpToolDefinition(ctx, {name, rawName:name, ...definitions[name], call:(args, exec) => call(work, args, exec)}));

  // A script written on the way to an Office file is no result. Once it has run and the file is there, it goes with the
  // answer, unless it was asked for or the answer offers it.
  function helper(agent, name, content) {
    if (typeof name !== 'string' || typeof content !== 'string' || !SCRIPT.test(name) || !ABOUT.test(content) || /脚本|代码|程序|批处理|工具|宏|script|python|powershell|\.(?:py|js|bat|ps1|vbs)/i.test(words(agent).said)) return null;
    const file = path.resolve(root, name), {id} = agent.session, kept = scripts.get(id) ?? new Map();
    if (!below(root, file)) return null;
    scripts.set(id, kept);
    kept.set(file, {hash:digest(content), ran:false});
    return kept.get(file);
  }
  async function tidy(id, answer) {
    const kept = scripts.get(id);
    scripts.delete(id);
    if (turns.get(id)?.files) for (const [file, {hash, ran}] of kept ?? [])
      if (ran && !answer.includes(path.basename(file)) && digest(await readFile(file).catch(() => '')) === hash) await unlink(file).catch(() => {});
    // Made here for nothing but the PDF of the same name, under a mark that says so, and spoken of by nobody.
    const agent = agentOf(id), {made:mine = new Map(), turned} = turns.get(id) ?? {};
    if (!agent) return;
    for (const [file, {hash, fresh}] of mine) {
      const name = stem(file);
      if (fresh && PASSING.test(name) && !MARKED.test(words(agent).said) && turned.has(name.replace(PASSING, '')) && !answer.includes(name) && digest(await readFile(file).catch(() => '')) === hash) { await unlink(file).catch(() => {}); mine.delete(file); }
    }
  }
  const agentOf = id => ctx.agents.list?.().find(one => one.session.id === id);
  const isOffice = one => FORMATS.includes(path.extname(one.name).slice(1).toLowerCase()), marks = async () => new Map((await listOutputs(root).catch(() => [])).map(one => [one.id, one.mtime + ':' + one.size]));
  const sums = async () => { const found = new Map(); for (const one of await listOutputs(root).catch(() => [])) if (isOffice(one) && one.size <= 50 * 1024 * 1024) found.set(one.id, digest(await readFile(path.join(root, one.id)).catch(() => ''))); return found; };
  const commands = /^(?:bash|pwsh|run_code|job_|terminal)/;
  ctx.on('tools/pre-execute', async (exec, next) => {
    // Changed while no tool was at work, a file is as the person has saved it, and theirs.
    const mine = exec.agent && turns.get(exec.agent.session.id);
    if (mine && !mine.open) for (const [file, {hash}] of mine.kept) if (digest(await readFile(file).catch(() => '')) !== hash) mine.kept.delete(file);
    if (exec.name.startsWith('mcp__fundstrace__') || officeTools.includes(exec.name)) return next();
    const said = exec.agent ? words(exec.agent).said : '';
    const reason = pathObjection(exec.arguments, root, said)
        ?? (Object.values(exec.arguments ?? {}).some(value => typeof value === 'string' && DRIVES.test(value)) && !/wps|microsoft|本机|电脑上的/i.test(said)
          ? `不能改用电脑上的 WPS 或 Office 来做文件，用户的电脑不一定有。请用 ${MAKE} 或 ${EDIT}。` : null);
    if (reason) return {kind:'deny', reason};
    if (exec.agent && (exec.name === 'write' || commands.test(exec.name))) before.set(exec, Object.assign(await marks(), {sums:exec.name === 'write' ? new Map() : await sums()}));
    // What goes on after its call has ended may write at any time.
    if (exec.agent && (/^(?:job_|terminal)/.test(exec.name) || exec.arguments?.run_in_background || exec.arguments?.background)) turn(exec.agent.session.id).open = true;
    const line = commands.test(exec.name) && JSON.stringify(exec.arguments ?? '');
    if (line) for (const [file, one] of scripts.get(exec.agent?.session.id) ?? []) if (line.includes(path.basename(file))) one.ran = true;
    return next();
  }, {prepend:true});
  ctx.on('tools/post-execute', async (exec, result, next) => {
    // Before anything else looks at the files.
    const back = exec.agent && !HARMLESS.test(exec.name) && !officeTools.includes(exec.name) ? await putBack(exec.agent) : [], decision = await next(), known = before.get(exec);
    before.delete(exec);
    // Whatever is done for the first time is a step on the way.
    if (exec.agent && !result.isError) { const now = turn(exec.agent.session.id), done = exec.name + JSON.stringify(exec.arguments ?? ''); if (!now.calls.has(done)) { now.calls.add(done); now.after = 0; } }
    if (decision.kind !== 'accept' || decision.value !== undefined) return decision;
    const notes = [...back];
    if (exec.name === 'skill' && exec.arguments?.name === 'office' && !result.isError) notes.push(skillNote);
    if (exec.agent && !result.isError && WRITERS.test(exec.name)) turn(exec.agent.session.id).other.add(path.basename(String(exec.arguments?.file_path ?? exec.arguments?.path ?? '')));
    if (known && exec.name === 'write' && !result.isError) {
      const {file_path:name, content} = exec.arguments ?? {}, id = typeof name === 'string' && path.relative(root, path.resolve(root, name)).split(path.sep).join('/');
      if (!known.has(id) || scripts.get(exec.agent.session.id)?.has(path.resolve(root, name))) helper(exec.agent, name, content);
    } else if (known) {
      const now = await listOutputs(root).catch(() => null);
      const mine = turn(exec.agent.session.id);
      // What this turn wrote itself and takes away again is no deletion that was asked for.
      if (now && [...known.keys()].some(id => !now.some(one => one.id === id) && !mine.other.has(path.basename(id)) && !mine.made.has(path.join(root, id)))) mine.removed = true;
      for (const one of now ?? []) {
        if (known.get(one.id) === one.mtime + ':' + one.size) continue;
        const file = path.join(root, one.id);
        if (!known.has(one.id) && SCRIPT.test(one.name) && one.size < 1024 * 1024) { const made = helper(exec.agent, one.id, await readFile(file, 'utf8').catch(() => '')); if (made) made.ran = true; }
        if (!isOffice(one)) { turn(exec.agent.session.id).other.add(one.name); continue; }
        if (COPY.test(one.name)) continue;
        const now = turn(exec.agent.session.id);
        now.files = true;
        const bytes = one.size <= 50 * 1024 * 1024 && await readFile(file).catch(() => null);
        const loose = !bytes || !checked.has(digest(bytes)) && holdsAmounts(one.name, bytes);
        if (!keptOf(exec.agent, file)) now.made.set(file, {was:now.made.get(file) ? now.made.get(file).was : known.sums.get(one.id), loose, unchecked:loose ? 'unknown' : ''});
        if (one.size > 50 * 1024 * 1024) continue;
        // A copy of a file the program wrote is held to the same.
        for (const [other, kept] of bytes && !keptOf(exec.agent, file) ? now.kept : []) {
          const as = path.extname(other).toLowerCase() === path.extname(file).toLowerCase() && keptOf(exec.agent, other) ? keptAs(file, kept, bytes) : null;
          if (as !== null) { takeOver(now, file, kept, bytes, as); break; }
        }
        const wrong = auditOfficeFile(one.name, await readFile(file).catch(() => Buffer.alloc(0)));
        if (wrong.length) { doubtful.set(one.id, exec.agent?.session.id); notes.push(`程序核对：${one.id} ${wrong.join('')}` + (/存成了文字/.test(wrong.join('')) || /没有计算结果/.test(wrong.join('')) ? `请用 ${EDIT}，写 file 和 fix:true。` : '')); }
        else doubtful.delete(one.id);
      }
    }
    return notes.length ? {...decision, content:[...(decision.content ?? result.content), {type:'text', text:notes.join('\n')}]} : decision;
  });
  // The person gets the file itself with the answer, as from the Harness's own `present`.
  ctx.on('tools/result', (exec, result) => {
    const file = saved.get(exec);
    saved.delete(exec);
    if (!file || result.isError || !exec.agent) return;
    try {
      const {session} = exec.agent, boundary = ctx.agents.turnBoundaryOf(session);
      if (boundary.openTurnStartSeq !== null) session.append('deliverables/presented', {turn:boundary.lastTurn, callId:exec.callId, files:[{path:file}]});
    } catch (error) { ctx.logger?.warn?.('The finished file could not be shown as a deliverable: ' + String(error?.message).slice(0, 200)); }
  });

  // The last words of a turn: a file they call saved is looked for, and one that is not there is said to be missing.
  ctx.on('llm/stream', (request, next) => {
    if (request.purpose || !isAgentLoopRequest(request)) return next();
    const id = request.sessionId;
    // What a turn that was cut off left behind belongs to no other. A word the person adds meanwhile begins none.
    let begun;
    try { begun = ctx.agents.turnBoundaryOf(agentOf(id).session).openTurnStartSeq; } catch { /* The one that is open goes on. */ }
    if (![undefined, begun].includes(turns.get(id)?.begun)) turns.delete(id);
    turn(id).begun = begun ?? undefined;
    turnFiles.set(id, {
      // Asked for a file and none is there: what the model is told, once, before the person is answered.
      missing:async () => {
        const now = turn(id), agent = agentOf(id);
        return !now.cannot && agent && ordersFile(words(agent).last) && nothing(agent, now) && !(await present(id)).length ? NOT_YET : null;
      },
      // The model said nothing: what is on the disk is still an answer.
      words:async () => {
        const files = await present(id), agent = agentOf(id);
        if (!files.length && !(agent && ordersFile(words(agent).last) && nothing(agent, turn(id)))) return '';
        turn(id).told = true;
        return files.length ? files.map(({name, size}) => `文件已存好：${name}（${size < 1024 ? size + ' 字节' : Math.round(size / 1024) + ' KB'}）。`).join('\n') : nothing(agent, turn(id));
      },
      // Where all that came of the turn are files the program filled from the books, their contents are the answer. What
      // the model or an earlier result says beside them could be told of something the file does not hold.
      holds:async () => {
        const now = turn(id), agent = agentOf(id);
        if (agent && now.open) await putBack(agent);
        const files = await present(id);
        if (!files.length || !agent || now.other.size || now.open || now.removed || !ordersFile(words(agent).last)) return '';
        const said = [];
        for (const {name, size} of files) {
          const file = [...now.made.keys()].find(one => (below(root, one) ? path.relative(root, one).split(path.sep).join('/') : path.basename(one)) === name), one = now.made.get(file);
          if (!one?.holds || digest(await readFile(file).catch(() => '')) !== one.hash) return '';
          said.push(contents(name, size, one.holds));
        }
        now.told = true;
        return said.join('\n\n');
      },
      // The file is stored and nothing else was asked: the turn is over, whatever the model would still do. Where more was
      // asked it has a few steps for that.
      finished:async question => {
        const now = turns.get(id), agent = agentOf(id);
        let begun;
        try { begun = ctx.agents.turnBoundaryOf(agent.session).openTurnStartSeq ?? undefined; } catch { return null; }
        if (!now?.kept.size || now.begun !== begun || ![...now.kept.keys()].every(file => keptOf(agent, file))) return null;
        const only = onlyFile(question, ordersFile) && allMade(words(agent).last, [...now.made.keys()].map(file => path.extname(file).toLowerCase()), ordersFile);
        if (!only && ++now.after <= 6) return null;
        const holds = await turnFiles.get(id).holds();
        return holds ? {holds, note:only ? '' : '如还有没做完的，请再问一次。'} : null;
      },
      // The model goes on: these were not the last words.
      goesOn:() => { turn(id).goesOn = true; },
    });
    return next();
  });
  const NONE = '这次没有生成或改动任何文件。', NOT_YET = `用户要的文件还没有做出来。现在就调用 ${MAKE} 做，一次写全内容，本案流水用 case_flows 由程序取数。修改已有文件或转成 PDF 用 ${EDIT}。做不了就用一句话说明原因。`;
  /** Whether another tool left a file outside the case folder in this turn, as file-results.mjs saw it. */
  const elsewhere = (agent, since) => savedOutside.get(agent.session) >= since;
  /** What can be said when no Office file came of a turn, or '': a script, a text file or one saved elsewhere is a file,
   * too, and what was to be deleted is gone. */
  const nothing = (agent, {since, other, removed, open}) => {
    const {last} = words(agent);
    if (elsewhere(agent, since)) return '';
    // Nothing is missing where no new Office file was ordered. Else the line below is true, whatever else was done.
    if (!ordersOffice(last) && (removed && /删|去掉|移|改名|重命名/.test(last) || [...other].some(name => name && last.includes(name)))) return '';
    return !other.size && !removed && !open ? NONE : OFFICE.test(last) ? '这次没有做成 Word、Excel、PPT 或 PDF 文件。' : '';
  };
  /** The files of this turn, as they are on the disk now. */
  async function present(id) {
    const {since, made:mine, open} = turn(id), found = [];
    for (const [file, {was}] of mine) {
      const {size} = await stat(file).catch(() => ({}));
      // Changed, broken and put back is not changed.
      if (!(size > 0) || was && size <= 50 * 1024 * 1024 && digest(await readFile(file).catch(() => '')) === was) continue;
      found.push({file, size});
    }
    if (open) for (const one of await listOutputs(root).catch(() => [])) { const file = path.join(root, one.id); if (isOffice(one) && !COPY.test(one.name) && one.mtime >= since && one.size > 0 && !found.some(other => other.file === file)) found.push({file, size:one.size}); }
    return found.map(({file, size}) => ({name:below(root, file) ? path.relative(root, file).split(path.sep).join('/') : path.basename(file), size}));
  }
  atTheEnd(ctx, isAgentLoopRequest, (id, answer) => verdict(answer, id).catch(() => ''));
  async function verdict(text, sessionId) {
    const now = turn(sessionId);
    if (now.goesOn) { now.goesOn = false; return ''; }
    await tidy(sessionId, text);
    const agent = agentOf(sessionId), came = await present(sessionId), loose = [...now.made.values()].some(one => one.loose);
    const {told} = now;
    now.told = false;
    // A word the person adds now goes on in the same turn, with the same files.
    if (now.begun === undefined) turns.delete(sessionId);
    const files = await listOutputs(root);
    const outside = agent ? [...made.get(agent.session)?.keys() ?? []].map(file => ({name:path.basename(file)})) : [];
    const {missing, nameless} = claims(text, [...files, ...outside]);
    const said = now.changes.splice(0).concat(missing.map(({name, elsewhere}) => elsewhere ? `本案文件夹里没有“${name}”，程序也没有存到别处的记录，请到所说的位置核对。` : `本案文件里没有“${name}”，这个文件没有存成。`));
    const orders = agent && ordersFile(words(agent).last);
    if (!came.length && !told && !said.length && agent && (orders || nameless && asksForFile(words(agent).said))) said.push(...[nothing(agent, now)].filter(Boolean));
    if (came.length && loose && text.split(/[。；\n]/).some(one => CHECKED.test(one) && OF_MONEY.test(one) && (!UNCHECKED.test(one) || BOOKS.test(one)) && (!ORIGINAL.test(one) || /流水/.test(one)))) said.push('文件里的金额没有和本案流水核对，核对一致的说法不是程序核对的结果。');
    // Read beside the case's books, a table the model has written itself is not taken for theirs.
    else if (came.length && agent && words(agent).sources?.books.trim() && !NOT_COMPARED.test(text)) {
      const kinds = [...now.made.values()].map(one => one.unchecked).filter(Boolean), some = kinds.length === now.made.size && !kinds.includes('part') ? '的' : '有的';
      // Where a script's amounts are from nobody can tell.
      if (kinds.includes('unknown')) said.push(`文件里${some}金额没有和本案流水核对。`);
      else if (kinds.length) said.push(`文件里${some}金额不是程序从本案流水取得的，没有和流水核对。`);
    }
    for (const [id, owner] of doubtful) {
      if (owner !== sessionId) continue;
      doubtful.delete(id);
      const wrong = files.some(one => one.id === id) ? auditOfficeFile(id, await readFile(path.join(root, id))) : [];
      if (wrong.length) said.push(`${id} ${wrong.join('')}`);
    }
    return said.length ? '\n\n**程序核对**：' + said.join('\n') : '';
  }
}
