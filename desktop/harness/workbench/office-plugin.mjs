// Case Host only. Two tools that make and change Office files in the case folder, and the program's own word on files:
// no call runs on a path that only looks like the case folder, and no answer says a file is saved when it is not.
import {createHash, randomUUID} from 'node:crypto';
import {lstat, readFile, realpath, unlink} from 'node:fs/promises';
import {createRequire} from 'node:module';
import path from 'node:path';
import {pathToFileURL} from 'node:url';
import {listOutputs} from './outputs.mjs';
import {pathObjection} from './office-paths.mjs';
import {FORMATS, OfficeFileError, auditOfficeFile, createOfficeFile, editOfficeFile} from './office-files.mjs';
import {caseRows, officeTools} from './office-case.mjs';

export const inject = ['tools', 'llm', 'agents'];
const [MAKE, EDIT] = officeTools;

const table = {type:'object', additionalProperties:false, required:['columns','rows'], properties:{
  columns:{type:'array', description:'列名，或 {name,type}。type 可选 text、amount、integer、number、percent、date。账号、卡号、流水号一律是文字。', items:{}},
  rows:{type:'array', items:{type:'array', items:{}}, description:'每行一个数组，顺序同 columns，空格子写 ""。不要写列名行和合计行。Excel 里可写公式，数据从第 2 行开始。'},
  total:{type:'array', items:{type:'string'}, description:'要合计的列名，合计行由程序算好写入。'}}};
const sections = {type:'array', items:{type:'object', additionalProperties:false, properties:{
  heading:{type:'string'}, text:{type:'string', description:'正文，换行分段。'}, table,
  case_flows:{type:'object', description:'放本案流水时用。写和 case_db_summary 相同的条件，如 {"party":"张三"}，全案写 {}。金额、明细和合计由程序从数据库取，不要抄写。show 可选 both、sums、rows。'}}},
  description:'依次的内容。Excel 每个 table 一张工作表，PowerPoint 每节一页起。'};
const definitions = {
  [MAKE]:{description:'新建 Word、Excel、PowerPoint 或 PDF 文件，一次给全内容。程序排版、算合计、重新打开核对并存入本案文件夹。',
    inputSchema:{type:'object', additionalProperties:false, required:['file','sections'], properties:{
      file:{type:'string', description:'只写文件名，如 对账表.xlsx。扩展名决定类型：docx、xlsx、pptx、pdf。'}, title:{type:'string'}, sections}}},
  [EDIT]:{description:'修改本案文件夹里已有的 Word、Excel、PowerPoint 文件，其他内容不变，公式重新计算。',
    inputSchema:{type:'object', additionalProperties:false, required:['file'], properties:{
      file:{type:'string', description:'文件名。'}, save_as:{type:'string', description:'用户要另存时写新文件名。'},
      changes:{type:'array', description:'Word、PowerPoint 写 {find,replace}，Excel 写 {sheet,cell,value}，value 可以是公式。', items:{type:'object', additionalProperties:false, properties:{
        find:{type:'string'}, replace:{type:'string'}, sheet:{type:'string'}, cell:{type:'string'}, value:{}}}},
      add:{...sections, description:'加在 Word 末尾的内容，写法同 ' + MAKE + '。'}, fix:{type:'boolean', description:'Excel 里金额存成了文字时写 true，程序改成数字并重算。'}}}},
};
const skillNote = '在循迹里，新建 Word、Excel、PowerPoint、PDF 直接用 ' + MAKE + '，修改用 ' + EDIT + '，一次调用就完成排版、计算、核对和保存，不要写脚本。只写文件名，不要写完整路径。'
  + '这两个工具做不到时才用脚本，存完要再打开核对。';

// Driving another program's window writes whatever that program likes, on computers that have it.
const DRIVES = /(?:New-Object\s+-Com|CreateObject|GetActiveObject|Dispatch(?:Ex)?|ActiveXObject|EnsureDispatch)[^\n]{0,40}?(?:Word|Excel|PowerPoint|KWPS|KWPP|KET|WPS|WPP|ET)\.Application/i;
const SCRIPT = /\.(?:py|ps1|js|mjs|cjs|vbs|bat|cmd|sh)$/i, ABOUT = /docx|pptx|xlsx|openpyxl|reportlab|\.pdf\b/i;
const digest = data => createHash('sha256').update(data).digest('hex');
const textOf = content => (Array.isArray(content) ? content : []).filter(block => block.type === 'text').map(block => block.text).join('\n');
const own = new Set([...officeTools, 'write', 'edit', 'apply_patch', 'str_replace_editor', 'present']);

/** The person's words, and what the model was given to read, with the books apart. Null for `given`: pictures too. */
export function wordsOf(messages) {
  const calls = new Map(), said = [], given = [], books = [];
  let pictures = false;
  for (const message of messages) {
    for (const block of Array.isArray(message.content) ? message.content : []) {
      if (block.type === 'tool-call') calls.set(block.id ?? block.callId ?? block.toolCallId, block.name);
      if (block.type === 'image' || block.type === 'file') pictures = true;
    }
    if (message.role === 'user') {
      if (['user','retry'].includes(message.source?.kind)) said.push(textOf(message.content));
      given.push(textOf(message.content));
    }
    if (message.role === 'tool') {
      const name = calls.get(message.toolCallId) ?? '';
      if (name.startsWith('mcp__fundstrace__')) books.push(textOf(message.content));
      // What the model wrote itself, and what it was told of that, is no source.
      else if (!own.has(name)) given.push(textOf(message.content));
    }
  }
  return {said:said.join('\n'), sources:pictures ? null : {given:given.join('\n'), books:books.join('\n')}};
}

const NAME = /[^\s"“”'‘’`《》<>|*?:：,，。；;！!()（）[\]【】]+\.(?:docx|xlsx|pptx|pdf)/gi;
const flat = text => text.normalize('NFKC').replace(/\s+/g, '').toLowerCase();
/** Files an answer says were saved that are not in the case folder. */
export function unsaved(text, files) {
  const there = files.map(one => flat(one.name)), missing = [];
  for (const sentence of text.split(/[。！？!?\n]/)) {
    if (!/(?:保存|存入|存到|存放|存好|存在|生成|创建|写入|导出|做好|放在|新建|另存)/.test(sentence) || /没有|未能|无法|不能|失败|没能|是否|如果|需要|可以|请|要不要|将会?/.test(sentence)) continue;
    for (const [name] of sentence.matchAll(NAME)) {
      const last = flat(name.split(/[\\/]/).at(-1));
      if (!there.some(one => one === last || one.endsWith(last)) && !missing.includes(name)) missing.push(name.split(/[\\/]/).at(-1));
    }
  }
  return missing;
}

export async function apply(ctx) {
  const load = name => import(pathToFileURL(createRequire(process.argv[1]).resolve(name)).href);
  const {createMcpToolDefinition} = await load('@deepseek-ai/dsh-mcp-client');
  const {isAgentLoopRequest} = await load('@deepseek-ai/dsh-llm');
  mountOfficeFiles(ctx, {createMcpToolDefinition, isAgentLoopRequest, root:await realpath(process.cwd())});
}

export function mountOfficeFiles(ctx, {createMcpToolDefinition, isAgentLoopRequest, root}) {
  const made = new WeakMap(), saved = new WeakMap(), before = new WeakMap(), doubtful = new Map(), scripts = new Map();
  const words = agent => { try { return wordsOf(agent.session.deriveMessages()); } catch { return {said:'', sources:null}; } };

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
    if (!made.has(agent.session)) made.set(agent.session, new Set());
    const carry = reader && (async params => {
      const result = await reader(params, exec);
      if (result?.isError) throw new OfficeFileError('case_flows 的条件写法不对，请照 case_db_summary 的写法。');
      return JSON.parse(result.content[0].text);
    });
    try {
      const result = await work(args, {root, ...words(agent), carry, own:made.get(agent.session), ...engine(exec)});
      saved.set(exec, result.file);
      if (result.id) doubtful.delete(result.id);
      return {content:[{type:'text', text:result.text}]};
    } catch (error) {
      if (!(error instanceof OfficeFileError)) throw error;
      return {isError:true, content:[{type:'text', text:'文件没有保存。' + error.message}]};
    }
  }
  for (const [name, work] of [[MAKE, createOfficeFile], [EDIT, editOfficeFile]])
    ctx.tools.register(createMcpToolDefinition(ctx, {name, rawName:name, ...definitions[name], call:(args, exec) => call(work, args, exec)}));

  // A script written on the way to an Office file is no result. It goes when the answer is done, unless it was asked for.
  async function helper(exec, said) {
    const {file_path:name, content} = exec.arguments ?? {};
    if (typeof name !== 'string' || typeof content !== 'string' || !SCRIPT.test(name) || !ABOUT.test(content) || /脚本|代码|程序|script|python|\.py|\.js/i.test(said)) return;
    const file = path.resolve(root, name), {id} = exec.agent.session, kept = scripts.get(id) ?? new Map();
    if (path.relative(root, file).startsWith('..') || !kept.has(file) && await lstat(file).catch(() => null)) return;
    scripts.set(id, kept.set(file, digest(content)));
  }
  async function tidy(id) {
    const kept = scripts.get(id);
    scripts.delete(id);
    for (const [file, hash] of kept ?? []) if (digest(await readFile(file).catch(() => '')) === hash) await unlink(file).catch(() => {});
  }
  const office = async () => (await listOutputs(root)).filter(one => FORMATS.includes(path.extname(one.name).slice(1).toLowerCase()));
  const commands = /^(?:bash|pwsh|run_code|job_|terminal)/;
  ctx.on('tools/pre-execute', async (exec, next) => {
    if (exec.name.startsWith('mcp__fundstrace__') || officeTools.includes(exec.name)) return next();
    const said = exec.agent ? words(exec.agent).said : '';
    const target = exec.name === 'write' && /\.(docx|xlsx|pptx|pdf)$/i.exec(String(exec.arguments?.file_path ?? ''));
    const reason = target ? `write 只能写纯文本，写不出 ${target[0]} 文件。请用 ${MAKE}。`
      : pathObjection(exec.arguments, root, said)
        ?? (Object.values(exec.arguments ?? {}).some(value => typeof value === 'string' && DRIVES.test(value)) && !/wps|microsoft|本机|电脑上的/i.test(said)
          ? `不能改用电脑上的 WPS 或 Office 来做文件，用户的电脑不一定有。请用 ${MAKE} 或 ${EDIT}。` : null);
    if (reason) return {kind:'deny', reason};
    if (exec.name === 'write' && exec.agent) await helper(exec, said);
    if (commands.test(exec.name)) before.set(exec, new Map((await office().catch(() => [])).map(one => [one.id, one.mtime + ':' + one.size])));
    return next();
  }, {prepend:true});
  ctx.on('tools/post-execute', async (exec, result, next) => {
    const decision = await next(), known = before.get(exec);
    before.delete(exec);
    if (decision.kind !== 'accept' || decision.value !== undefined) return decision;
    const notes = [];
    if (exec.name === 'skill' && exec.arguments?.name === 'office' && !result.isError) notes.push(skillNote);
    if (known) for (const one of await office().catch(() => [])) {
      if (known.get(one.id) === one.mtime + ':' + one.size || one.size > 50 * 1024 * 1024) continue;
      const wrong = auditOfficeFile(one.name, await readFile(path.join(root, one.id)).catch(() => Buffer.alloc(0)));
      if (wrong.length) { doubtful.set(one.id, exec.agent?.session.id); notes.push(`程序核对：${one.id} ${wrong.join('')}` + (/存成了文字/.test(wrong.join('')) || /没有计算结果/.test(wrong.join('')) ? `请用 ${EDIT}，写 file 和 fix:true。` : '')); }
      else doubtful.delete(one.id);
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
    return (async function* () {
      let last = -1, calls = false;
      const parts = new Map();
      for await (const chunk of next()) {
        if (chunk.index > last) last = chunk.index;
        if (chunk.type === 'text-delta') parts.set(chunk.index, (parts.get(chunk.index) ?? '') + chunk.text);
        if (chunk.type === 'block-end' && chunk.block.type === 'text') parts.set(chunk.index, chunk.block.text);
        if (chunk.type === 'tool-call-delta' || (chunk.block?.type ?? chunk.blockType) === 'tool-call') calls = true;
        if (chunk.type === 'finish' && !calls && ['stop','max-tokens'].includes(chunk.reason.kind)) {
          const text = await verdict([...parts.values()].join('\n'), request.sessionId).catch(() => '');
          if (text) {
            const index = last + 1;
            yield {type:'block-start', index, blockType:'text'};
            yield {type:'text-delta', index, text};
            yield {type:'block-end', index, block:{type:'text', text}};
          }
        }
        yield chunk;
      }
    })();
  }, {prepend:true});
  async function verdict(text, sessionId) {
    await tidy(sessionId);
    const files = await listOutputs(root), agent = ctx.agents.list?.().find(one => one.session.id === sessionId);
    const outside = agent ? [...made.get(agent.session) ?? []].map(file => ({name:path.basename(file)})) : [];
    const said = unsaved(text, [...files, ...outside]).map(name => `本案文件里没有“${name}”，这个文件没有存成。`);
    for (const [id, owner] of doubtful) {
      if (owner !== sessionId) continue;
      doubtful.delete(id);
      const wrong = files.some(one => one.id === id) ? auditOfficeFile(id, await readFile(path.join(root, id))) : [];
      if (wrong.length) said.push(`${id} ${wrong.join('')}`);
    }
    return said.length ? '\n\n**程序核对**：' + said.join('\n') : '';
  }
}
