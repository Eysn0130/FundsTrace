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

export const inject = ['tools', 'llm', 'agents'];
// Tools that change no file of the case, or whose own calls pass here one by one. All others are looked after, also
// the ones a later version or a plugin brings.
const HARMLESS = /^(?:mcp__fundstrace__.*|read|read_image|glob|grep|skill|todo_write|ask_user_question|present|web_\w+|job_list|terminal_list|schedule_\w+|session_\w+|team_\w+|\w*goal|list_\w+|send_message|wait_agent|interrupt_agent|load_workspace_dependencies|cordis_inspect|(?:sub)?agent\w*|spawn_\w+|workflow\w*|ralph)$/;
const TEXT = new Set(['write', 'edit', 'str_replace_editor', 'apply_patch']);
const LATER = /background|后台/i;
const REMOVES = /删|去掉|去除|移除|清空|清除|不要|合并|remove|delete/i;

/** The files a plain-text tool is about to write, or null when the tool is another one. */
export function textTargets(name, args) {
  if (!TEXT.has(name) || name === 'str_replace_editor' && args?.command === 'view') return null;
  if (name === 'apply_patch') return [...String(args?.input ?? args?.patch ?? '').matchAll(/^\*\*\* (Add|Update|Delete) File: (.+?)\s*$|^\*\*\* (Move) to: (.+?)\s*$/gm)].map(one => ({file:one[2] ?? one[4], removes:one[1] === 'Delete'}));
  return [{file:String(args?.file_path ?? args?.path ?? '')}];
}
async function holdsNoText(file) {
  let handle;
  try { handle = await open(file, 'r'); const {buffer, bytesRead} = await handle.read(Buffer.alloc(8192), 0, 8192, 0); return buffer.subarray(0, bytesRead).includes(0) && !/^(?:fffe|feff)/.test(buffer.toString('hex', 0, 2)); }
  catch { return false; }
  finally { await handle?.close(); }
}

/** Let `words(sessionId)` add a last block of text to an answer, once it is known to be the last step of a turn. */
export function atTheEnd(ctx, isAgentLoopRequest, words) {
  ctx.on('llm/stream', (request, next) => {
    if (request.purpose || !isAgentLoopRequest(request)) return next();
    return (async function* () {
      let last = -1, calls = false;
      for await (const chunk of next()) {
        if (chunk.index > last) last = chunk.index;
        if (chunk.type === 'tool-call-delta' || (chunk.block?.type ?? chunk.blockType) === 'tool-call') calls = true;
        if (chunk.type === 'finish' && !calls && ['stop', 'max-tokens'].includes(chunk.reason.kind)) {
          const text = await words(request.sessionId);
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
}

export async function apply(ctx) {
  const {isAgentLoopRequest} = await import(pathToFileURL(createRequire(process.argv[1]).resolve('@deepseek-ai/dsh-llm')).href);
  const root = await realpath(process.cwd());
  await mountFileGuard(ctx, {isAgentLoopRequest, root, store:path.join(path.dirname(root), 'file-copies')});
}

export async function mountFileGuard(ctx, {isAgentLoopRequest, root, store}) {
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
  const copies = fileCopies(root, store, {opens}), running = new Set(), notes = new Map();
  // A command can go on after its call has ended. From then on a change between calls may be its work.
  let later = await copies.resume(), dirty = later;
  const session = exec => exec.agent?.session.id;
  const said = agent => { try { return agent.session.deriveMessages().filter(one => one.role === 'user' && ['user', 'retry'].includes(one.source?.kind)).slice(-3)
    .flatMap(one => one.content).filter(one => one.type === 'text').map(one => one.text).join('\n'); } catch { return ''; } };

  async function look(id, agent) {
    if (!dirty) return [];
    const alone = running.size === 0, lines = [];
    for (const one of await copies.settle({alone, mayDrop:REMOVES.test(agent ? said(agent) : '')})) {
      const person = one.restored ? `${one.id} 改后${one.why}，已恢复成改之前的文件。`
        : one.copy ? `${one.id} ${one.why ? '改后' + one.why + '，' : one.gone ? '已不在原处，' : '已改动，'}改之前的文件留在本案文件里：${one.copy}` : '';
      if (person && id) notes.set(id, [...notes.get(id) ?? [], person]);
      lines.push([person || `${one.id} 已改动。`, one.change].filter(Boolean).join('\n'));
    }
    for (const bad of await copies.added()) lines.push(`${bad} 不是有效的${binaryKind(bad)}，用户打不开。`);
    if (alone && !later) { await copies.settled(); dirty = false; }
    return lines;
  }
  if (dirty) await look();

  ctx.on('tools/pre-execute', async (exec, next) => {
    if (HARMLESS.test(exec.name)) return next();
    const targets = textTargets(exec.name, exec.arguments);
    for (const {file, removes} of targets ?? []) {
      if (removes || !file) continue;
      const name = path.basename(file.replaceAll('\\', '/')), kind = binaryKind(name) ?? (await holdsNoText(path.resolve(root, file)) ? '二进制文件' : null);
      if (kind) return {kind:'deny', reason:`${name} 是${kind}，${exec.name} 只能写纯文本，会毁掉这个文件，没有执行。`
        + (/Word|Excel|PowerPoint/.test(kind) ? '请先加载 office 技能，用它说明的 Python 库打开原文件，只改要改的地方，另存成新文件，核对后再替换。' : '请用能处理这种文件的程序，另存成新文件。')};
    }
    // What another program did meanwhile belongs to the person, unless a command may still be at work.
    try {
      if (later) await look(session(exec), exec.agent);
      if (!running.size) {
        const ids = targets?.map(one => caseRelative(root, path.resolve(root, one.file))).filter(Boolean);
        await copies.take(ids);
      }
    } catch (error) {
      ctx.logger?.warn?.('Files could not be copied before a tool: ' + String(error?.code ?? error?.message).slice(0, 100));
      return {kind:'deny', reason:'程序没能先给本案文件留副本（文件正被其他程序写入，或磁盘空间不足），没有执行。请稍后再试。'};
    }
    running.add(exec);
    dirty = true;
    const decision = await next();
    if (decision?.kind === 'deny') running.delete(exec);
    return decision;
  }, {prepend:true});
  ctx.on('tools/post-execute', async (exec, result, next) => {
    const decision = await next();
    if (!running.delete(exec)) return decision;
    const text = (result.content ?? []).filter(one => one.type === 'text').map(one => one.text).join('\n').slice(-2000);
    if (exec.arguments?.run_in_background || exec.name.startsWith('terminal_') || LATER.test(text)) later = true;
    const lines = await look(session(exec), exec.agent).catch(error => { ctx.logger?.warn?.('Files could not be checked after a tool: ' + String(error?.code ?? error?.message).slice(0, 100)); return ['程序没能核对本案文件，不能告诉用户已改好。']; });
    if (!lines.length || decision.kind !== 'accept' || decision.value !== undefined) return decision;
    return {...decision, content:[...(decision.content ?? result.content), {type:'text', text:'程序核对：' + lines.join('\n')}]};
  });
  // A call that was cut off has no second hook.
  ctx.on('tools/result', exec => { running.delete(exec); });
  atTheEnd(ctx, isAgentLoopRequest, async id => {
    const agent = ctx.agents.list().find(one => one.session.id === id);
    await look(id, agent).catch(() => {});
    const lines = notes.get(id);
    notes.delete(id);
    return lines ? '\n\n**程序核对**：' + [...new Set(lines)].join('\n') : '';
  });
  ctx.on('agent/status', ({agent, status}) => { if (status === 'idle') void look(agent.session.id, agent).catch(() => {}); });
}
