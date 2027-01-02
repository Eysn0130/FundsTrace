// Case Host only, on the Harness's public tool hooks. An existing file of the case is never lost to a mistake of the
// model: plain text is not written over Office files, PDFs, pictures or archives, and file-copies.mjs holds the former
// version of anything a tool can change. Permissions and the tools themselves stay as upstream has them.
import {open, realpath} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {createHash, randomUUID} from 'node:crypto';
import path from 'node:path';
import {pathToFileURL} from 'node:url';
import {binaryKind, fileCopies} from './file-copies.mjs';
import {caseRelative} from './outputs.mjs';
import {mountAsk} from './ask-guard.mjs';
import {fileResults, questions, withNote} from './file-results.mjs';
import * as shareGuard from './share-guard.mjs';

export const inject = ['tools', 'llm', 'agents', 'systemPrompt'];
// Tools that change no file of the case, or whose own calls pass here one by one. All others are looked after, also
// the ones a later version or a plugin brings.
export const HARMLESS = /^(?:mcp__fundstrace__.*|read|read_image|read_office_file|glob|grep|skill|todo_write|ask_user_question|present|web_\w+|job_\w+|terminal_(?:list|read|close|signal)|schedule_\w+|session_\w+|team_\w+|\w*goal|list_\w+|send_message|wait_agent|interrupt_agent|load_workspace_dependencies|cordis_inspect|(?:sub)?agent\w*|spawn_\w+|workflow\w*|ralph)$/;
const TEXT = new Set(['write', 'edit', 'str_replace_editor', 'apply_patch']);
const REMOVES = /删|去掉|去除|移除|清空|清除|合并|[只仅]\s*(?:保留|留|要)|不要(?!.{0,4}[动改变碰影])|remove|delete/i;

/** The files a plain-text tool is about to write, or null when the tool is another one. */
export function textTargets(name, args) {
  if (!TEXT.has(name) || name === 'str_replace_editor' && args?.command === 'view') return null;
  if (name !== 'apply_patch') return [{file:String(args?.file_path ?? args?.path ?? '')}];
  // Upstream trims each header line.
  return [...String(args?.input ?? args?.patch ?? '').matchAll(/^[^\S\n]*\*\*\* (?:(Add|Update|Delete) File|Move to):(.*)$/gm)].map(one => ({file:one[2].trim(), removes:one[1] === 'Delete'}));
}
async function holdsNoText(file) {
  let handle;
  try { handle = await open(file, 'r'); const {buffer, bytesRead} = await handle.read(Buffer.alloc(8192), 0, 8192, 0); return buffer.subarray(0, bytesRead).includes(0) && !/^(?:fffe|feff)/.test(buffer.toString('hex', 0, 2)); }
  catch { return false; }
  finally { await handle?.close(); }
}

/** Let `words(sessionId, answer)` add a last block of text to an answer, once it is known to be the last step of a turn. */
export function atTheEnd(ctx, isAgentLoopRequest, words) {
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
        if (chunk.type === 'finish' && !calls && ['stop', 'max-tokens'].includes(chunk.reason.kind)) {
          const note = await words(request.sessionId, [...parts.values()].join('\n'));
          const text = typeof note === 'string' ? note : note?.text;
          if (text) {
            const index = last + 1;
            let sent = false;
            try {
              yield {type:'block-start', index, blockType:'text'};
              yield {type:'text-delta', index, text};
              yield {type:'block-end', index, block:{type:'text', text}};
              sent = true;
            } finally { if (note?.settle) await note.settle(sent); }
          }
        }
        yield chunk;
      }
    })();
  }, {prepend:true});
}

export async function apply(ctx, {guarded = false, own = [], readable = ''} = {}) {
  const load = name => import(pathToFileURL(createRequire(process.argv[1]).resolve(name)).href);
  const {isAgentLoopRequest} = await load('@deepseek-ai/dsh-llm'), {scopeTarget} = await load('@deepseek-ai/dsh-scope');
  const root = await realpath(process.cwd());
  let declined = () => [];
  await mountFileGuard(ctx, {declined:(...given) => declined(...given), isAgentLoopRequest, root, store:path.join(path.dirname(root), 'file-copies'), own:guarded ? own : [], readable});
  // Mounted here, one after another: the last is asked first. A way around the data guard is refused before anything
  // opens the file, and the person is asked before copies are taken.
  declined = mountAsk(ctx, {scopeTarget, root});
  if (guarded) shareGuard.apply(ctx);
}

export async function mountFileGuard(ctx, {isAgentLoopRequest, root, store, own = [], readable = '', declined = () => []}) {
  // The Harness's own LibreOffice, by its public service: false only when it takes the file and cannot open it.
  async function opens(name, bytes) {
    const kit = ctx.get('officeKit'), version = createHash('sha256').update(bytes).digest('hex');
    if (!kit) return null;
    try {
      await kit.convertTo({extension:path.extname(name).slice(1).toLowerCase(), source:{key:'fundstrace-guard-' + version, version, bytes:bytes.length, read:async () => ({bytes:new Uint8Array(bytes), version})},
        format:'pdf', output:{owner:'fundstrace-guard', name:randomUUID() + '.pdf'}}, AbortSignal.timeout(60_000));
      return true;
    } catch (error) { return ['invalid-document', 'failed'].includes(error?.code) ? false : null; }
  }
  const copies = fileCopies(root, store, {opens}), results = fileResults({root, own, readable, question:questions(ctx)}), plans = new WeakMap(), running = new Set(), terminals = new Set(), notes = new Map();
  const report = (what, error) => ctx.logger?.warn?.(what + ': ' + String(error?.code ?? error?.message).slice(0, 100));
  // A command can go on after its call has ended: what changes until it stops may be its work or the person's.
  const working = () => {
    try { return terminals.size > 0 || ctx.agents.list().some(agent => ctx.get('jobs')?.list(agent.id).some(job => job.status === 'running')); }
    catch (error) { report('Background commands could not be listed', error); return false; }
  };
  // `open`: something was at work since the copies were taken.
  let open = await copies.resume(), loose = open;
  const said = agent => { try { return agent.session.deriveMessages().filter(one => one.role === 'user' && (['user', 'retry'].includes(one.source?.kind) || one.source?.kind === 'agent-message' && agent.session.header?.origin === 'subagent')).slice(-3)
    .flatMap(one => one.content).filter(one => one.type === 'text').map(one => one.text).join('\n'); } catch { return ''; } };
  // A sub-agent's answer is not what the person reads: its notes wait for the next one that is.
  const key = agent => agent?.session.header?.origin === 'subagent' ? '' : agent?.session.id ?? '';
  const restored = ({id, why, copy}) => `${id} 改后${why}，已恢复成改之前的文件。${copy ? `没有采用的一份在：${copy}` : ''}`;

  async function look(agent, {certain = false, mentions} = {}) {
    if (!open || running.size) return [];
    const lines = [], results = await copies.settle({certain, mentions, session:key(agent), mayDrop:REMOVES.test(agent ? said(agent) : '')});
    for (const one of results) {
      if (one.late) continue; // claimed at the user-visible end, independently of tool delivery
      const person = one.failed ? `${one.id} 没能核对，改之前的内容程序仍留着，请关闭正在使用它的程序。`
        : one.separate ? `${one.id} 所在磁盘不能安全恢复原文件，已保留现有文件，改之前的版本在：${one.copy}。`
        : one.concurrent ? `${one.id} 在核对时又有改动，改之前的文件在：${one.copy}。${one.extra ? `另一份改动在：${one.extra}` : ''}`
        : one.restored ? restored(one)
        : one.copy ? `${one.id} ${one.gone ? '已不在原处' : '已改动'}，改之前的文件留在本案文件里：${one.copy}` : '';
      if (person && !one.queued) notes.set(key(agent), [...notes.get(key(agent)) ?? [], person]);
      if (one.invalid) lines.push(`${one.id} 不是有效的${binaryKind(one.id)}，用户打不开。`);
      else if (person || certain) lines.push([person || `${one.id} ${one.gone ? '已删除。' : '已改动。'}`, one.change].filter(Boolean).join('\n'));
    }
    // What could not be dealt with keeps its copy and is tried again.
    if (!results.some(one => one.failed)) { open = false; loose = working(); if (loose) { await copies.take({mentions:() => false, busy:() => true}); open = true; } else await copies.rest(); }
    return lines;
  }
  if (open) await look().catch(error => report('Files could not be checked at the start', error));

  ctx.on('tools/pre-execute', async (exec, next) => {
    const targets = textTargets(exec.name, exec.arguments);
    // A look at the files that fails never stops a call.
    const plan = await results.before(exec, targets).catch(error => { report('The files a call names could not be looked at', error); return {}; });
    if (plan.refused) return {kind:'deny', reason:plan.refused};
    if (HARMLESS.test(exec.name)) return next();
    plans.set(exec, plan);
    const named = JSON.stringify(exec.arguments ?? '').normalize('NFC');
    const cwd = exec.agent?.session.header?.cwd ?? root, more = [];
    for (const {file, removes} of targets ?? []) {
      if (!file) continue;
      // A link leads to another file; that one is written.
      const full = path.resolve(cwd, file), real = await realpath(full).catch(async () => path.join(await realpath(path.dirname(full)).catch(() => path.dirname(full)), path.basename(full)));
      const id = caseRelative(root, real);
      if (id) more.push(id);
      if (removes) continue;
      const name = path.basename(file.replaceAll('\\', '/')), kind = binaryKind(name) ?? binaryKind(real) ?? (await holdsNoText(real) ? '二进制文件' : null);
      if (kind) return {kind:'deny', reason:`${name} 是${kind}，${exec.name} 只能写纯文本，会毁掉这个文件，没有执行。`
        + (/Word|Excel|PowerPoint/.test(kind) ? '新建用 make_office_file，修改用 edit_office_file。' : '请用能处理这种文件的程序，另存成新文件。')};
    }
    const mentions = id => more.includes(id) || named.includes(path.posix.basename(id).normalize('NFC'));
    try {
      // First what is still open from before: a call that was cut off, a check that failed, a command that went on.
      if (open && !running.size) await look(exec.agent);
      if (open && !running.size && !loose) throw Error('An earlier change is not dealt with');
      const saved = await copies.take({more, mentions, busy:() => running.size > 0 || loose, begin:() => { running.add(exec); open = true; }});
      for (const {id, copy} of saved) notes.set(key(exec.agent), [...notes.get(key(exec.agent)) ?? [], `${id} 被写坏了，之前完好的一份留在本案文件里：${copy}`]);
    } catch (error) {
      report('Files could not be copied before a tool', error);
      return {kind:'deny', reason:'程序没能先给本案文件留副本（文件正被其他程序使用，或磁盘空间不足），没有执行。请稍后再试。'};
    }
    try {
      const decision = await next();
      if (decision?.kind === 'deny') running.delete(exec);
      return decision;
    } catch (error) { running.delete(exec); throw error; }
  }, {prepend:true});
  ctx.on('tools/post-execute', async (exec, result, next) => {
    if (exec.name === 'terminal_open' && !result.isError) terminals.add(exec);
    if (exec.name === 'terminal_close') terminals.delete([...terminals].at(-1));
    let decision;
    try { decision = await next(); } catch (error) { running.delete(exec); throw error; }
    if (!running.delete(exec)) return decision;
    const named = JSON.stringify(exec.arguments ?? '').normalize('NFC');
    const facts = await results.after(plans.get(exec), {going:working()}).catch(error => { report('The files a call named could not be looked at', error); return []; });
    const lines = await look(exec.agent, {certain:!loose && !working(), mentions:id => named.includes(path.posix.basename(id).normalize('NFC'))})
      .catch(error => { report('Files could not be checked after a tool', error); return ['程序没能核对本案文件，不能告诉用户已改好。']; });
    lines.push(...facts);
    if (!lines.length || decision.kind !== 'accept' || decision.value !== undefined) return decision;
    return {...decision, content:withNote(decision.content ?? result.content, '程序核对：' + lines.join('\n'))};
  });
  // A call that was cut off has no second hook.
  ctx.on('tools/result', exec => { running.delete(exec); });
  atTheEnd(ctx, isAgentLoopRequest, async (id, text) => {
    // Lines the program has already added are not the model's words.
    const answer = text.split('\n\n**程序核对**')[0];
    const agent = ctx.agents.list().find(one => one.session.id === id);
    await look(agent).catch(() => {});
    if (key(agent) === '') return '';
    const lines = await results.closing(agent, answer).catch(error => { report('An answer could not be held to the files', error); return []; });
    lines.push(...declined(agent, answer));
    const late = await copies.reportLate(id, {busy:running.size > 0 || working()}).catch(() => {
      lines.push('有一份后来保存的文件未能核对，程序仍保留恢复记录。');
      return null;
    });
    if (late) lines.unshift(...late.restored.map(restored));
    if (late?.unresolved) lines.push('有一份后来保存的文件未能核对，程序仍保留恢复记录。');
    for (const {id,copy} of late?.files ?? []) lines.push(id + ' 后来又保存了一份，已单独保留在：' + copy + '。');
    // Claim each batch only for this stream. If it stops before the final
    // block is consumed, put the notices back ahead of any newer ones.
    const claimed = [id, ''].filter(key => notes.has(key)).map(key => [key, notes.get(key)]);
    for (const [key] of claimed) notes.delete(key);
    lines.unshift(...claimed.flatMap(([, batch]) => batch));
    if (!lines.length) return '';
    return {
      text:'\n\n**程序核对**：' + [...new Set(lines)].join('\n'),
      settle:async sent => {
        if (!sent) for (const [key, batch] of claimed) notes.set(key, [...batch, ...notes.get(key) ?? []]);
        if (late) await late.settle(sent).catch(() => report('Editor notice remains pending', {}));
      }
    };
  });
  ctx.on('agent/disposed', ({agent}) => { results.forget(agent.session.id); });
  ctx.on('agent/status', ({agent, status}) => { if (status === 'idle') void look(agent).catch(() => {}); });
}
