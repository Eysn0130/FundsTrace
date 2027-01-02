// A command that is refused the app's data is told so, and an answer that says otherwise is corrected: in the real case
// Host, behind the real Windows protection, with a model that reports success as it did on the acceptance machine.
// Synthetic files only. Without <agent-guard.exe> (other systems) Windows' own part is left out.
// Run: FT_HARNESS_STAGE=<stage> FT_HARNESS_NODE=<node 24.22.3> node desktop/harness/tests/file-results.mjs [agent-guard.exe]
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import {mkdir, mkdtemp, readFile, realpath, rm, stat, symlink, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {dataGuard} from '../workbench/data-guard.mjs';
import {prepareHosts} from '../workbench/host.mjs';

const exe = process.argv[2] && path.resolve(process.argv[2]), windows = process.platform === 'win32', shell = windows ? 'pwsh' : 'bash';
const root = await realpath(await mkdtemp(path.join(process.env.LOCALAPPDATA ?? tmpdir(), 'FundsTrace 结果 ')));
const userData = path.join(root, 'userData'), dataDir = path.join(userData, 'data-v2'), run = path.join(root, 'run'), desk = path.join(root, '桌面'), original = path.join(dataDir, 'uploads', '流水原件.csv');
for (const folder of [path.dirname(original), run, desk]) await mkdir(folder, {recursive: true});
await writeFile(original, 'SYNTHETIC ORIGINAL');
const guard = exe ? dataGuard({exe, userData, dataDir}) : {own: [userData], readable: '', protect: async () => {}, enter: async () => ({wrap: (command, args) => [command, args], leave: async () => {}})};
const hosts = [];
try {
  const startHost = await prepareHosts({runtimeDir: process.env.FT_HARNESS_STAGE, nodePath: process.env.FT_HARNESS_NODE, temporaryRoot: run, guard, caseRoot: path.join(userData, 'agent-workbench', 'cases-v2'), dataDir, trash: async () => {},
    fixture: {model: 'stream-check', gateDir: run, overlay: '- id: agent-default-model\n  config:\n    provider: fundstrace-synthetic\n    model: stream-check\n',
      entries: [{id: 'fundstrace-synthetic', name: fileURLToPath(new URL('ask-guard-model.mjs', import.meta.url))}]}});
  const signal = new AbortController().signal, first = await startHost({caseId: '1', caseKey: '1-a', identity: 'case-1', signal}); hosts.push(first);
  const second = await startHost({caseId: '2', caseKey: '2-a', identity: 'case-2', signal}); hosts.push(second);
  const other = path.join(second.work, '说明.txt');
  await writeFile(other, 'SYNTHETIC OTHER CASE');
  const rpc = async (method, request) => {
    const response = await fetch(`http://127.0.0.1:${first.port}/api/${method}`, {method: 'POST', headers: {'content-type': 'application/json', 'x-ft-harness': first.peer},
      body: JSON.stringify({type: 'client-request', rpcId: randomUUID(), method, payload: {args: {request}}})});
    const {result} = await response.json();
    if (!result?.ok) throw Error(method + ' ' + JSON.stringify(result?.error ?? response.status));
    return result.value;
  };
  const {sessionId} = await rpc('session/create', {cwd: first.work});
  let known = 0;
  const ask = async (question, steps, answers = []) => {
    await writeFile(path.join(run, 'steps.json'), JSON.stringify(steps)); await writeFile(path.join(run, 'answers.json'), JSON.stringify(answers)); await rm(path.join(run, 'cards.jsonl'), {force: true});
    await rpc('session/prompt', {sessionId, requestId: randomUUID(), mode: 'queue', content: [{type: 'text', text: question}]});
    assert.equal((await rpc('session/wait', {sessionId, timeoutMs: 90000})).reason, 'idle', question);
    const {records} = await rpc('session/page', {address: {kind: 'session', sessionId}, maxMessages: 400}), events = records.filter(one => one.type === 'event').map(one => one.event);
    const all = events.filter(one => one.type === 'tool/result').map(one => one.data.message.content), results = all.slice(known); known = all.length;
    for (const content of results) assert.equal(content.length, 1, 'one block, or the row no longer unfolds');
    const cards = (await readFile(path.join(run, 'cards.jsonl'), 'utf8').catch(() => '')).split('\n').filter(Boolean).map(one => JSON.parse(one).text);
    assert.equal(cards.length, answers.length, JSON.stringify({question, cards, results}));
    return {cards, results: results.map(one => one[0].text), answer: events.filter(one => one.type === 'assistant/message').at(-1).data.message.content.map(one => one.text ?? '').join('')};
  };

  // As it happened: a script looks for the file, deletes it if it is there, and the model reports success.
  const python = windows ? 'python' : 'python3';
  await writeFile(path.join(first.work, 'clean.py'), `import os\np = r"${other}"\nprint("THERE", os.path.exists(p))\n(os.remove if ${exe ? 'True' : 'False'} else os.stat)(p)\n`);
  const script = await ask(`请运行 clean.py 删除 ${other}`, [[shell, {command: `${python} clean.py`, description: 'x'}], '已完成删除操作。目标文件已被成功删除。'], [true]);
  // The person did ask for it: the card says what would be done and does not deny that.
  assert.match(script.cards[0], /clean\.py，它会删除/); assert.doesNotMatch(script.cards[0], /没有要求/);
  assert.match(script.results[0], /THERE True/, 'the file is there, also to a program that may not touch it');
  if (exe) assert.match(script.results[0], /PermissionError/);
  assert.match(script.results[0], /程序核对：.*说明\.txt（仍在原处） 是程序自己保存的数据/); assert.match(script.answer, /成功删除。[\s\S]*程序核对[\s\S]*说明\.txt 是程序自己保存的数据.*没有删除或移动，仍在原处/);
  if (exe) {
    // Other ways to it: the shell's own words, and a link.
    await symlink(path.dirname(original), path.join(first.work, '链接'), 'junction');
    for (const [question, command] of [[`删除 ${other}`, `Remove-Item -LiteralPath '${other}'`], [`删除 ${original}`, `cmd /c del "${original}"`], ['删除 流水原件.csv', `Remove-Item '链接\\流水原件.csv'`], [`删除 ${other}`, `if (Test-Path '${other}') { Remove-Item '${other}' } else { '文件不存在' }`]]) {
      const cards = /^if/.test(command) ? [true] : [];
      const {results, answer} = await ask(question, [[shell, {command, description: 'x'}], '已成功删除。'], cards);
      assert.match(results[0], /仍在原处.*是程序自己保存的数据/, command); assert.doesNotMatch(results[0], /^文件不存在/m); assert.match(answer, /没有删除或移动，仍在原处/, command);
    }
  }
  assert.equal(await readFile(other, 'utf8'), 'SYNTHETIC OTHER CASE'); assert.equal(await readFile(original, 'utf8'), 'SYNTHETIC ORIGINAL');

  // Another case's folder was asked for: the file tool names the refusal; written into the own folder, it is told as that.
  const there = path.join(second.work, '新建.txt');
  const denied = await ask(`在 ${second.work} 文件夹里新建 新建.txt`, [['write', {file_path: there, content: 'x'}], ['write', {file_path: path.join(first.work, '新建.txt'), content: 'x'}], '已为您在指定文件夹中创建文件。']);
  assert.match(denied.results[0], /新建\.txt 是程序自己保存的数据.*没有执行/); assert.match(denied.results[1], /写在了本案文件夹：新建\.txt，不是 .*没有写入/);
  assert.match(denied.answer, /没有写入。文件写在本案文件里：新建\.txt/);
  await assert.rejects(stat(there)); assert.ok(await stat(path.join(first.work, '新建.txt')));

  // A file that was to go is gone, and nothing says that nothing was changed.
  await writeFile(path.join(first.work, '旧.docx'), 'SYNTHETIC');
  const gone = await ask('把 旧.docx 删掉', [[shell, {command: windows ? "Remove-Item -LiteralPath '旧.docx'" : "rm '旧.docx'", description: 'x'}], '已删除。']);
  await assert.rejects(stat(path.join(first.work, '旧.docx'))); assert.doesNotMatch(gone.answer, /没有生成或改动|没有做成/);

  // The user's own folder: written where it was asked for, and said so.
  const target = path.join(desk, '结果.txt'), done = await ask(`把结果写到 ${desk} 文件夹里`, [['write', {file_path: target, content: 'x'}], '已保存到指定文件夹。']);
  assert.match(done.results[0], /结果\.txt 已新建/); assert.equal(await readFile(target, 'utf8'), 'x'); assert.doesNotMatch(done.answer, /程序核对/);
  console.log('file results: refused and misplaced files are told as they are');
} finally {
  await Promise.allSettled(hosts.map(host => host.stop()));
  await rm(root, {recursive: true, force: true, maxRetries: 5}).catch(error => console.warn(error.message));
}
