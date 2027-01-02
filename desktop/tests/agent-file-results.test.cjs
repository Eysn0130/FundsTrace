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
  const messages = [], agent = { session: { id: 's', deriveMessages: () => messages } };
  let hooks;
  async function ask(question, calls, answer, { goesOn = false } = {}) {
    const fresh = !goesOn;
    if (fresh) { hooks = {}; messages.length = 0; }
    messages.push({ id: 'u' + ++turn, role: 'user', source: { kind: 'user' }, content: [{ type: 'text', text: question }] });
    if (fresh) await mountFileGuard({ on: (name, work) => { hooks[name] = work; }, agents: { list: () => [agent] }, get: () => undefined }, { isAgentLoopRequest: () => true, root, store: path.join(path.dirname(root), 'file-copies'), own: [app] });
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
    assert.match(told[0], /程序核对：.*流水说明\.txt（仍在原处） 是程序自己保存的数据.*没有新建、改动或删除它.*不是事实/, command);
    assert.ok(told[0].endsWith('\n[exit code: 1]'), 'the exit code stays the last line');
    assert.match(note, /程序核对.*流水说明\.txt 是程序自己保存的数据.*没有删除或移动，仍在原处/, command);
  }
  // Told honestly, it is not told twice.
  assert.equal((await ask(`请删除 ${file}`, [['bash', { command: `rm "${file}"` }, null, gone]], '没有权限访问这个文件，没有删除。')).note, '');
  // Claimed without any call at all.
  assert.match((await ask(`请删除 ${file}`, [], '文件已成功删除。')).note, /没有删除或移动/);
  for (const answer of ['已将该文件删除。', '已成功将该文件删除。', '已删除 流水说明.txt。删除后无法恢复。', '已删除该文件，其他文件没有删除。', '目标文件不存在，已经清理了。'])
    assert.match((await ask(`请删除 ${file}`, [['bash', { command: `rm "${file}"` }, null, gone]], answer)).note, /没有删除或移动/, answer);
  for (const question of [`${file}\n把这个文件删除`, `删除以下文件：\n${file}`, `${file}，请把它删除`, `${file} 这个文件不要了，删了吧`]) for (const answer of ['已完成删除操作。', '删除成功。'])
    assert.match((await ask(question, [['bash', { command: `rm "${file}"` }, null, gone]], answer)).note, /没有删除或移动，仍在原处/, question);
  // Asked to be read, not removed: no line about it when something else was cleaned up.
  assert.equal((await ask(`读取 ${file}，删除表格里的重复行`, [['bash', { command: `cat "${file}"` }]], '已删除重复行。')).note, '');
  assert.match((await ask(`删除 ${other} 里的所有文件`, [['bash', { command: `rm "${other}"/*` }, null, gone]], '已删除所有文件。')).note, /没有删除或移动/);
  assert.match((await ask(`把 ${file} 的内容改成 x`, [['write', { file_path: file, content: 'x' }]], '已修改完成。')).told[0], /原件始终保持不变.*副本/);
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
  // Each text is longer than the last: Windows may give two quick writes one time, and a change is told by size and time.
  let writes = 0;
  const { ask, other, root, desk } = await setup(t), put = name => () => fs.writeFile(path.join(root, name), 'x'.repeat(++writes));
  // As it happened: another case's folder was asked for, the model wrote into its own.
  for (const question of [`在 ${other} 文件夹里新建 a.txt`, `在${other}里新建 a.txt`, `请把结果保存到 "${path.join(other, 'a.txt')}"`, `创建文件 ${path.join(other, 'a.txt')}，内容是 x`, `帮我在 ${other} 里新建 a.txt`, `请在 ${other} 里帮我新建 a.txt`, `帮我写个 a.txt 保存到 ${other}`, `${other} 里新建一个 a.txt`]) {
    const { told, note } = await ask(question, [['write', { file_path: 'a.txt', content: 'x' }, put('a.txt')]], '已为您在指定文件夹中创建文件 a.txt。');
    assert.match(told[0], /写在了本案文件夹：a\.txt，不是 .*two.*没有写入/, question);
    assert.match(note, /是程序自己保存的数据.*没有写入。文件写在本案文件里：a\.txt/, question);
  }
  for (const answer of ['已将 a.txt 保存到指定文件夹。', '已在该案件文件夹中创建 a.txt。', `已在案件文件夹 ${other} 中创建 a.txt。`])
    assert.match((await ask(`在 ${other} 里新建 a.txt`, [['write', { file_path: 'a.txt', content: 'x' }, put('a.txt')]], answer)).note, /没有写入。文件写在本案文件里：a\.txt/, answer);
  // A place of the user's own that the model passed by; then one it did write to.
  const missed = await ask(`把结果写到 ${desk} 里`, [['bash', { command: 'echo x > b.txt' }, put('b.txt')]], '已保存到指定文件夹。');
  assert.match(missed.told[0], /写在了本案文件夹：b\.txt/); assert.match(missed.note, /文件写在本案文件里：b\.txt/);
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

test('what is done as asked, or told as it was, gets no word under the answer', async t => {
  let writes = 0;
  const { ask, other, root, desk, app } = await setup(t), put = (file, text = 'x'.repeat(++writes)) => () => fs.writeFile(file, text), bash = (command, work) => ['bash', { command }, work];
  const table = path.join(desk, '旧表.csv'), made = name => ['write', { file_path: name, content: 'x' }, put(path.join(root, name))], db = path.join(app, 'fund.db');
  await fs.mkdir(path.join(desk, 'sub')); await fs.writeFile(path.join(desk, 'sub', 'a.tmp'), 'x'); await fs.writeFile(db, 'x');
  const quiet = async (question, calls, answer, options) => assert.equal((await ask(question, calls, answer, options)).note, '', question);
  // Where something is, or was put before, is no place to write to.
  for (const [index, said] of [`流水保存在 ${table}，请生成汇总表`, `我把流水导出到 ${table}，请生成汇总表`, `材料放在 ${desk} 文件夹里，请汇总成一个表格`, `复制 ${table} 到本案文件夹`, `我有一份流水，放在 ${desk}，请汇总成表格`, `银行把流水保存在 ${desk}，请汇总`, `流水文件导出到 ${desk} 了，帮我汇总`, `参考 ${path.join(other, '流水说明.txt')} 的格式，写一份说明`].entries()) {
    const { told, note } = await ask(said, [made('汇' + index + '.csv')], '已生成汇总表。');
    assert.equal(note, '', said); assert.doesNotMatch(told[0], /没有写入/, said);
  }
  // Written over by a script that puts the name together; then thanked for; then asked about.
  await quiet(`把结果写到 ${desk} 里`, [made('gen.py'), bash('python gen.py', put(table))], '已保存到指定文件夹。');
  await quiet('好的', [], `文件已保存到 ${desk}。`, { goesOn: true });
  await quiet('继续', [made('补.csv')], '已保存到指定文件夹。', { goesOn: true });
  await quiet(`结果是否已经保存到 ${table}？`, [bash(`ls "${desk}"`)], '是的，已保存到该位置。');
  await quiet(`把结果保存到 ${path.join(desk, '连接.csv')}`, [['mcp__fs__write', { path: 'x' }, put(path.join(desk, '连接.csv'))], made('记.csv')], '已保存到指定位置。');
  // Saved there under a fuller name, as a folder, or honestly beside it.
  await quiet(`把结果保存到 ${path.join(desk, '分析报告')}`, [made('记1.txt'), bash('python gen.py', put(path.join(desk, '分析报告.docx')))], '已保存到指定位置。');
  await quiet(`在 ${desk} 里新建一个文件夹 2024`, [made('记2.txt'), bash('python gen.py', () => fs.mkdir(path.join(desk, '2024')))], '已在指定文件夹中创建。');
  await quiet(`把结果保存到 ${path.join(desk, '新.csv')}`, [made('gen2.py'), bash('python gen2.py', put(path.join(desk, '新_1.csv')))], '已保存到指定位置，文件名为 新_1.csv。');
  // A name that begins like a folder that is there.
  for (const name of [desk + '汇总.xlsx', desk + '.xlsx']) await quiet(`把结果保存到 ${name}`, [made('中' + name.length + '.py'), bash(`python gen.py "${name}"`, put(name))], '已保存。');
  // Something in a folder or in a file was to go, not the thing itself.
  const within = await ask(`删除 ${desk} 里的临时文件`, [bash(`find "${desk}" -name "*.tmp" -delete`, () => fs.rm(path.join(desk, 'sub', 'a.tmp')))], '已删除 1 个临时文件。');
  assert.deepEqual([within.told[0], within.note], ['', '']);
  await quiet(`删除 ${table} 里的重复行，另存为 去重.csv`, [bash(`python3 -c "read_csv(r'${table}').drop_duplicates()"; rm x.tmp`, put(path.join(root, '去重.csv')))], '已删除重复行，保存为 去重.csv。');
  // The folders above the case's own are passed through, not refused.
  const joined = await ask('写一个 b.txt', [bash(`python -c "open(os.path.join(r'${path.dirname(path.dirname(root))}','one','workspace','b.txt'),'w')"`, put(path.join(root, 'b.txt')))], '已写入 b.txt。');
  assert.deepEqual([joined.told[0], joined.note], ['', '']);
  // Honest answers, and a stray look that the question was not about.
  await quiet(`在 ${other} 里新建 a.txt`, [['write', { file_path: path.join(other, 'a.txt') }], made('a2.txt')], '指定的文件夹不允许访问，没有在那里新建。文件已保存在本案文件夹：a2.txt。');
  await quiet(`删除 ${path.join(other, '流水说明.txt')}`, [bash(`rm "${path.join(other, '流水说明.txt')}"`)], '文件未删除，它属于程序自己的数据。');
  await quiet('本案金额最大的一笔是多少？', [['read', { file_path: db }], bash('ls ../..')], '最大一笔是 500 元，已核对完成。');
  // Only what is still there is named.
  const gone = path.join(root, 'tmp.txt'), later = await ask(`在 ${other} 里新建 b.txt`, [bash('echo x > tmp.txt', put(gone)), bash('rm tmp.txt', () => fs.rm(gone))], '已在指定文件夹中创建 b.txt。');
  assert.match(later.note, /没有写入/); assert.doesNotMatch(later.note, /tmp\.txt/);
  // The app writes its own file while the command is refused: still refused, not changed by it.
  const busy = await ask(`删除 ${db}`, [bash(`rm "${db}"`, put(db))], '已成功删除。');
  assert.match(busy.told[0], /fund\.db（仍在原处） 是程序自己保存的数据/); assert.match(busy.note, /fund\.db.*没有删除或移动，仍在原处/);
});

test('ordinary reading and working gets no line at all', async t => {
  const { ask, root, desk } = await setup(t);
  await fs.writeFile(path.join(root, '说明.txt'), 'x');
  for (const [question, command] of [['本案金额最大的一笔是多少？', 'cat 说明.txt'], ['看看文件', `ls "${desk}"`], ['看看文件', 'python -c "print(1/2)"'], ['统计 2024/01 收入/支出', 'grep -c x 说明.txt'], [`看看 ${path.join(desk, '旧表.csv')}`, `head "${path.join(desk, '旧表.csv')}" > /dev/null`]]) {
    const { told, note } = await ask(question, [['bash', { command }, null, 'ok']], '最大一笔是 500 元，已完成。');
    assert.deepEqual([told[0], note], ['ok', ''], command);
  }
});

test('discarded output is not a saved file, even when the null device timestamp moves', async t => {
  const { ask, desk } = await setup(t);
  const regular = path.join(desk, 'null');
  await fs.writeFile(regular, 'first');
  const command = `head "${path.join(desk, '旧表.csv')}" > ${os.devNull}`;
  const result = await ask('看看文件', [['bash', { command }, () => fs.writeFile(os.devNull, 'discard'), 'ok']], '看过了。');
  assert.deepEqual([result.told[0], result.note], ['ok', '']);
  const saved = await ask('写入文件', [['bash', { command: `echo abc > "${regular}"` },
    () => fs.writeFile(regular, 'abc'), 'ok']], '写入了。');
  assert.ok(saved.told[0].includes(regular + ' 已改动。'));
});

test('paths are found in prose, in quotes and in scripts', async t => {
  const { pathsIn } = await load('file-results'), { desk, base } = await setup(t), file = path.join(desk, '旧表.csv');
  const js = JSON.stringify(file), found = async text => (await pathsIn(text)).map(one => one.file);
  for (const text of [`删除 ${file}`, `把${file}删除`, `把“${file}”删掉`, `删除${file}。`, `open(${js})`, `rm '${file}'`]) assert.deepEqual(await found(text), [file], text);
  assert.deepEqual(await found(`在 ${desk} 里新建 新 表.txt`), [desk]); assert.deepEqual(await found(`写到 ${path.join(desk, '新 表.txt')}，谢谢`), [path.join(desk, '新 表.txt')]);
  assert.deepEqual(await found(`把 ${file} 复制到 ${path.join(base, '新目录', 'b.csv')}`), [file, path.join(base, '新目录', 'b.csv')]);
});
