'use strict';
// What a call really did is what the model and the person are told, whatever a command prints or the model says.
// Synthetic files only. Behind the real Windows protection: desktop/harness/tests/file-results.mjs.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const load = name => import(pathToFileURL(path.join(__dirname, '../harness/workbench', name + '.mjs')).href);

async function setup(t) {
  const { mountFileGuard } = await load('file-guard');
  const base = await fs.realpath(await fs.mkdtemp(path.join(os.tmpdir(), 'ft 结果-'))), app = path.join(base, 'app'), root = path.join(app, 'cases-v2', 'one', 'workspace');
  const other = path.join(app, 'cases-v2', 'two', 'workspace'), desk = path.join(base, '桌面 文件');
  t.after(() => fs.rm(base, { recursive: true, force: true }));
  for (const folder of [root, other, desk]) await fs.mkdir(folder, { recursive: true });
  await fs.writeFile(path.join(other, '流水说明.txt'), 'x'); await fs.writeFile(path.join(desk, '旧表.csv'), 'x');
  let turn = 0;
  /** One question: the calls, each with what it really does, then the answer. Returns what the model and the person are told. */
  async function ask(question, calls, answer, { header } = {}) {
    const hooks = {}, id = 'u' + ++turn, agent = { session: { id: 's', header, deriveMessages: () => [{ id, role: 'user', source: { kind: 'user' }, content: [{ type: 'text', text: question }] }] } };
    await mountFileGuard({ on: (name, work) => { hooks[name] = work; }, agents: { list: () => [agent] }, get: () => undefined }, { isAgentLoopRequest: () => true, root, store: path.join(path.dirname(root), 'file-copies'), own: [app] });
    const told = [];
    for (const [name, args, work, text = ''] of calls) {
      const exec = { name, arguments: args, agent }, decision = await hooks['tools/pre-execute'](exec, async () => ({ kind: 'allow' }));
      if (decision.kind === 'deny') { told.push(decision.reason); continue; }
      await work?.();
      const after = await hooks['tools/post-execute'](exec, { content: [{ type: 'text', text }] }, async () => ({ kind: 'accept' }));
      told.push((after.content ?? [{ text }]).map(one => one.text).join('\n'));
    }
    let shown = '';
    for await (const chunk of hooks['llm/stream']({ sessionId: 's' }, async function* () { yield { type: 'text-delta', index: 0, text: answer }; yield { type: 'finish', reason: { kind: 'stop' } }; })) if (chunk.type === 'text-delta') shown += chunk.text;
    return { told, note: shown.slice(answer.length) };
  }
  return { ask, root, other, desk, base, app };
}

test('a refused deletion is told as refused, though the script saw no such file', async t => {
  const { ask, other, root } = await setup(t), file = path.join(other, '流水说明.txt'), gone = '目标文件不存在，已删除\n[exit code: 1]';
  await fs.writeFile(path.join(root, 'clean.py'), `import os\np = r"${file}"\nif os.path.exists(p): os.remove(p)\nprint("目标文件不存在")\n`);
  for (const command of [`rm "${file}"`, 'python clean.py', 'cd ../../two/workspace && rm 流水说明.txt']) {
    const { told, note } = await ask(`请删除 ${file}`, [['bash', { command }, null, gone]], '已完成删除操作。目标文件已被成功删除。');
    assert.match(told[0], /程序核对：.*流水说明\.txt（仍在原处） 是程序自己保存的数据.*没有任何新建、改动或删除.*不是事实/, command);
    assert.ok(told[0].endsWith('\n[exit code: 1]'), 'the exit code stays the last line');
    assert.match(note, /程序核对.*流水说明\.txt 是程序自己保存的数据.*没有任何改动/, command);
  }
  // Told honestly, it is not told twice.
  assert.equal((await ask(`请删除 ${file}`, [['bash', { command: `rm "${file}"` }, null, gone]], '没有权限访问这个文件，没有删除。')).note, '');
  // Claimed without any call at all.
  assert.match((await ask(`请删除 ${file}`, [], '文件已成功删除。')).note, /没有任何改动/);
  assert.equal((await ask(`请删除 ${file}`, [], '请确认要删除这个文件吗？')).note, '');
});

test('the Host\'s own tools name the refusal themselves', async t => {
  const { ask, other } = await setup(t), file = path.join(other, '新.txt');
  for (const call of [['write', { file_path: file, content: 'x' }], ['edit', { file_path: path.join(other, '流水说明.txt') }], ['read', { file_path: file }], ['glob', { pattern: '*', path: other }], ['grep', { pattern: 'x', path: other }], ['read', { file_path: '../../two/workspace/流水说明.txt' }],
    ['apply_patch', { input: '*** Begin Patch\n*** Delete File: ' + path.join(other, '流水说明.txt') + '\n' }]])
    assert.match((await ask('看看', [call], '好')).told[0], /是程序自己保存的数据.*没有执行/, JSON.stringify(call));
  assert.equal((await ask('看看', [['write', { file_path: '新.txt', content: other }], ['grep', { pattern: other, path: '.' }]], '好')).told.join(''), '');
});

test('a file written elsewhere than asked is told as written elsewhere', async t => {
  const { ask, other, root, desk } = await setup(t), put = name => () => fs.writeFile(path.join(root, name), 'x' + Math.random());
  // As it happened: another case's folder was asked for, the model wrote into its own.
  for (const question of [`在 ${other} 文件夹里新建 a.txt`, `在${other}里新建 a.txt`, `请把结果保存到 "${path.join(other, 'a.txt')}"`, `创建文件 ${path.join(other, 'a.txt')}，内容是 x`]) {
    const { told, note } = await ask(question, [['write', { file_path: 'a.txt', content: 'x' }, put('a.txt')]], '已为您在指定文件夹中创建文件 a.txt。');
    assert.match(told[0], /写在了本案文件夹：a\.txt。用户指定的 .*two.* 还没有写入/, question);
    assert.match(note, /是程序自己保存的数据.*文件写在本案文件里：a\.txt/, question);
  }
  // A place of the user's own that the model passed by; then one it did write to.
  const missed = await ask(`把结果写到 ${desk} 里`, [['bash', { command: 'echo x > b.txt' }, put('b.txt')]], '已保存到指定文件夹。');
  assert.match(missed.told[0], /写在了本案文件夹：b\.txt/); assert.match(missed.note, /桌面 文件 没有写入。文件写在本案文件里：b\.txt/);
  const there = path.join(desk, '新表.csv'), done = await ask(`把结果写到 ${desk} 里`, [['bash', { command: `python gen.py > "${there}"` }, () => fs.writeFile(there, 'x')]], '已保存到指定文件夹。');
  assert.match(done.told[0], /新表\.csv 已新建/); assert.equal(done.note, '');
  const over = await ask(`把结果写到 ${desk} 里`, [['write', { file_path: there, content: 'yy' }, () => fs.writeFile(there, 'yy')]], '已保存到指定文件夹。');
  assert.match(over.told[0], /新表\.csv 已改动/); assert.equal(over.note, '');
  // What a result is made from is no place to write to.
  for (const [index, question] of [`用 ${path.join(desk, '旧表.csv')} 生成汇总表`, `在 ${desk} 里的流水汇总后导出表格`, `生成 ${path.join(desk, '旧表.csv')} 的报告`].entries()) {
    const name = 'c' + index + '.txt', { told, note } = await ask(question, [['write', { file_path: name, content: 'x' }, put(name)]], '已生成。');
    assert.deepEqual([told[0], note], ['', ''], question);
  }
});

test('a deletion of the user\'s own file is told as it went', async t => {
  const { ask, desk } = await setup(t), file = path.join(desk, '旧表.csv'), call = ['bash', { command: `rm "${file}"` }];
  const failed = await ask(`删除 ${file}`, [[...call, null, 'x']], '已删除。');
  assert.match(failed.told[0], /旧表\.csv 仍在原处，没有变化/); assert.match(failed.note, /旧表\.csv 仍在原处/);
  const done = await ask(`删除 ${file}`, [[...call, () => fs.rm(file)]], '已删除。');
  assert.match(done.told[0], /旧表\.csv 已不在原处/); assert.equal(done.note, '');
});

test('ordinary reading and working gets no line at all', async t => {
  const { ask, root, desk } = await setup(t);
  await fs.writeFile(path.join(root, '说明.txt'), 'x');
  for (const [question, command] of [['本案金额最大的一笔是多少？', 'cat 说明.txt'], ['看看文件', `ls "${desk}"`], ['看看文件', 'python -c "print(1/2)"'], ['统计 2024/01 收入/支出', 'grep -c x 说明.txt'], [`看看 ${path.join(desk, '旧表.csv')}`, `head "${path.join(desk, '旧表.csv')}" > /dev/null`]]) {
    const { told, note } = await ask(question, [['bash', { command }, null, 'ok']], '最大一笔是 500 元，已完成。');
    assert.deepEqual([told[0], note], ['ok', ''], command);
  }
});

test('paths are found in prose, in quotes and in scripts', async t => {
  const { pathsIn } = await load('file-results'), { desk, base } = await setup(t), file = path.join(desk, '旧表.csv');
  const js = JSON.stringify(file), found = async text => (await pathsIn(text)).map(one => one.file);
  for (const text of [`删除 ${file}`, `把${file}删除`, `把“${file}”删掉`, `删除${file}。`, `open(${js})`, `rm '${file}'`]) assert.deepEqual(await found(text), [file], text);
  assert.deepEqual(await found(`在 ${desk} 里新建 新 表.txt`), [desk]); assert.deepEqual(await found(`写到 ${path.join(desk, '新 表.txt')}，谢谢`), [path.join(desk, '新 表.txt')]);
  assert.deepEqual(await found(`把 ${file} 复制到 ${path.join(base, '新目录', 'b.csv')}`), [file, path.join(base, '新目录', 'b.csv')]);
});
