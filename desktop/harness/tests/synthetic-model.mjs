// Explicit test overlay only. The ordinary Harness composition never loads this adapter.
import assert from 'node:assert/strict';
import {access, writeFile} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {isAbsolute, join} from 'node:path';
import {setTimeout as delay} from 'node:timers/promises';
import {pathToFileURL} from 'node:url';

const installed = createRequire(process.argv[1]);
const {LlmAdapter} = await import(pathToFileURL(installed.resolve('@deepseek-ai/dsh-llm')).href);
const provider = 'fundstrace-synthetic';
const model = 'stream-check';

async function hold(gateDir, input, stage, signal) {
  const filename = join(gateDir, input + '.' + stage);
  await writeFile(filename, '', {flag: 'wx'});
  const deadline = Date.now() + 45_000;
  while (Date.now() < deadline) {
    signal?.throwIfAborted();
    try {
      await access(filename + '.release');
      return;
    } catch (error) {
      if (error.code !== 'ENOENT') throw error;
    }
    await delay(60, undefined, {signal});
  }
  throw Error('Synthetic acceptance driver did not release ' + stage);
}

function* textAnswer(text) {
  yield {type: 'block-start', index: 0, blockType: 'text'};
  yield {type: 'text-delta', index: 0, text};
  yield {type: 'block-end', index: 0, block: {type: 'text', text}};
  yield {type: 'usage', usage: {inputTokens: 7, outputTokens: 4}};
  yield {type: 'finish', reason: {kind: 'stop'}};
}

export const inject = ['llm'];

export function apply(ctx) {
  const gateDir = process.env.FT_HARNESS_TEST_GATE;
  if (!gateDir || !isAbsolute(gateDir)) throw Error('Missing isolated acceptance directory');

  class SyntheticModel extends LlmAdapter {
    async listModels() {
      return [{provider, id: model, name: model, inputModalities:['text','image']}];
    }

    async resolveModel() {
      return {provider, id: model, name: model, inputModalities:['text','image']};
    }

    async *stream(options) {
      const blocks = options.messages.filter(message => message.role === 'user')
        .flatMap(message => message.content);
      const input = blocks.findLast(block => block.type === 'text' && /^(?:FT164|FT-ORB|FT-BASH)-[a-f0-9]{12}$/u.test(block.text))?.text;
      if (options.purpose) {
        yield* textAnswer('Synthetic session title');
        return;
      }
      // File-access check: "FT-WRITE <absolute path>" asks upstream's write tool to create that file, then reports.
      const lastUser = options.messages.findLast(message => message.role === 'user')?.content || [];
      // The first turn may have a context injection after the human message.
      const marked = options.messages.findLast(message => message.role === 'user' && message.content.some(
        block => block.type === 'text' && /FT-(?:FILE-ANNOTATION|WEB-PICK|ANNOTATION-RECEIPT|BROWSER-LINK|OUTSIDE-PICTURE|WRITE|PROBE|ORB-|BASH-)|FT164-/.test(block.text)));
      const currentText = marked?.content.filter(block => block.type === 'text').map(block => block.text).join('\n');
      if (currentText?.includes('FT-WEB-PICK')) {
        const fields = ['元素可见文字：查看明细','来源网页：月度简报','button','#FFFFFF','#175CD3','12px 18px','圆角 9px','字重 600','网页截图','请核对这个按钮'];
        const images = marked.content.filter(block => block.type === 'image');
        const ok = fields.every(field => currentText.includes(field)) && images.length === 1 && !currentText.includes('excluded-secret');
        yield* textAnswer(ok ? '网页检查与框选图均已收到' : '缺少选区内容');
        return;
      }
      if (currentText?.includes('FT-ANNOTATION-RECEIPT')) {
        const fields = ['合成样本甲为 43', '合成样本乙为 26', '第二处评论', '/article', 'FT-ANNOTATION-RECEIPT'];
        yield* textAnswer('引用到达模型 ' + fields.map(field => currentText.includes(field) ? '1' : '0').join(''));
        return;
      }
      if (currentText?.includes('FT-FILE-ANNOTATION')) {
        const fields = ['A distinct synthetic', 'A2 = 成都', '000042', '仅显示标签', '查看这个区域', 'Synthetic file text'];
        const images = marked.content.filter(block => block.type === 'image');
        const flags = [...fields.map(field => currentText.includes(field)), !currentText.includes('987654'), images.length === 1];
        yield* textAnswer('文件选区送达 ' + flags.map(value => value ? '1' : '0').join(''));
        return;
      }
      // Fixed test-only loopback links render through the ordinary Markdown delegate.
      const probeInput = blocks.findLast(block => block.type === 'text' && block.text.startsWith('FT'))?.text;
      if (/^FT-BROWSER-LINK http:\/\/127\.0\.0\.1:\d+\/article$/u.test(probeInput)) {
        const url = probeInput.slice('FT-BROWSER-LINK '.length);
        yield* textAnswer('[合成网页](' + url + ') · [不允许嵌入](' + new URL('/no-embed', url).href + ')');
        return;
      }
      // Pictures and a link whose addresses carry a synthetic account number.
      if (/^FT-OUTSIDE-PICTURE http:\/\/127\.0\.0\.1:\d+$/u.test(probeInput)) {
        const local = probeInput.slice('FT-OUTSIDE-PICTURE '.length);
        yield* textAnswer(['http://62220001.pic.invalid/answer.png', 'https://pic.invalid/answer.png?q=62220001', local + '/answer/62220001.png']
          .map((url, i) => '![答复图片' + i + '](' + url + ')').join('\n\n') + '\n\n![本地图片](pic.png)\n\n[合成链接](' + local + '/link/62220001?name=synthetic)');
        return;
      }
      // "FT-PROBE" writes an HTML page into the case folder that tries to read the app's API when previewed.
      const probe = lastUser.some(block => block.type === 'text' && block.text.startsWith('FT-PROBE'));
      const writeAsk = probe ? 'FT-WRITE probe.html'
        : lastUser.findLast(block => block.type === 'text' && /^FT-WRITE \/\S+$/u.test(block.text))?.text;
      if (writeAsk) {
        const target = writeAsk.slice('FT-WRITE '.length), writeId = 'write-' + Buffer.from(target).toString('hex').slice(-24);
        const done = options.messages.findLast(message => message.role === 'tool' && message.toolCallId === writeId);
        if (done) {
          const text = done.content.filter(block => block.type === 'text').map(block => block.text).join(' ');
          yield* textAnswer((done.isError ? 'write-denied ' : 'write-ok ') + text.slice(0, 200));
          return;
        }
        const content = probe
          ? '<!doctype html><title>probe</title><body>probe<script>fetch("/api/cases").then(r=>document.body.dataset.cases="status-"+r.status,()=>document.body.dataset.cases="blocked")</script></body>\n'
          : 'synthetic file-access check\n';
        const args = JSON.stringify({file_path: target, content});
        yield {type: 'block-start', index: 0, blockType: 'tool-call'};
        yield {type: 'tool-call-delta', index: 0, id: writeId, name: 'write', argumentsDelta: args};
        yield {type: 'block-end', index: 0, block: {type: 'tool-call', id: writeId, name: 'write', arguments: args}};
        yield {type: 'finish', reason: {kind: 'tool-calls'}};
        return;
      }
      assert.ok(input, 'Expected a generated acceptance message');
      if (input.startsWith('FT-BASH-')) {
        if (options.messages.some(m => m.role === 'tool' && m.toolCallId === input)) {
          yield* textAnswer('complete-' + input);
          return;
        }
        const args = JSON.stringify({command: 'echo synthetic-command-output', description: '合成命令输出'});
        yield {type: 'block-start', index: 0, blockType: 'tool-call'};
        yield {type: 'tool-call-delta', index: 0, id: input, name: 'bash', argumentsDelta: args};
        yield {type: 'block-end', index: 0, block: {type: 'tool-call', id: input, name: 'bash', arguments: args}};
        yield {type: 'finish', reason: {kind: 'tool-calls'}};
        return;
      }
      // The icon regression observes quiet thinking, streamed tool arguments,
      // a real pending question and streamed text through the same composer.
      if (input.startsWith('FT-ORB-')) {
        const id = 'question-' + input;
        if (options.messages.some(m => m.role === 'tool' && m.toolCallId === id)) {
          for (const chunk of textAnswer('已收到合成答复')) {
            if (chunk.type === 'text-delta') {
              yield {...chunk, text: '已收到'};
              await hold(gateDir, input, 'composing', options.signal);
              yield {...chunk, text: '合成答复'};
              await hold(gateDir, input, 'composing-tail', options.signal);
            } else yield chunk;
          }
          return;
        }
        await hold(gateDir, input, 'thinking', options.signal);
        const name = 'ask_user_question';
        const args = JSON.stringify({questions: [{id: 'choice', question: '选择一个合成验收选项',
          options: [{label: '合成选项甲'}, {label: '合成选项乙'}]}]});
        yield {type: 'block-start', index: 0, blockType: 'tool-call'};
        yield {type: 'tool-call-delta', index: 0, id, name, argumentsDelta: args};
        await hold(gateDir, input, 'searching', options.signal);
        yield {type: 'block-end', index: 0, block: {type: 'tool-call', id, name, arguments: args}};
        yield {type: 'finish', reason: {kind: 'tool-calls'}};
        return;
      }
      const callId = 'todo-' + input;
      const result = options.messages.findLast(message => message.role === 'tool' && message.toolCallId === callId);
      if (result) {
        assert.notEqual(result.isError, true);
        assert.ok(result.content.some(block => block.type === 'text'
          && block.text === 'Updated todo list: 0 pending, 0 in progress, 1 completed.'));
        await hold(gateDir, input, 'tool-result', options.signal);
        yield* textAnswer('complete-' + input);
        return;
      }
      assert.ok(options.tools?.some(tool => tool.name === 'todo_write'));
      const opening = 'opening-' + input;
      yield {type: 'block-start', index: 0, blockType: 'text'};
      yield {type: 'text-delta', index: 0, text: opening};
      await hold(gateDir, input, 'stream-open', options.signal);
      const suffix = ' suffix-' + input;
      yield {type: 'text-delta', index: 0, text: suffix};
      yield {type: 'block-end', index: 0, block: {type: 'text', text: opening + suffix}};

      const args = JSON.stringify({todos: [{content: callId, status: 'completed'}]});
      yield {type: 'block-start', index: 1, blockType: 'tool-call'};
      yield {type: 'tool-call-delta', index: 1, id: callId, name: 'todo_write', argumentsDelta: args};
      yield {type: 'block-end', index: 1, block: {type: 'tool-call', id: callId, name: 'todo_write', arguments: args}};
      yield {type: 'usage', usage: {inputTokens: 7, outputTokens: 4}};
      yield {type: 'finish', reason: {kind: 'tool-calls'}};
    }
  }

  ctx.llm.registerAdapter([provider], new SyntheticModel());
}
