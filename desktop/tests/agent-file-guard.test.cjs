'use strict';
// Files of the case that a tool of the Agent breaks, changes, moves or deletes. Synthetic content only.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const load = name => import(pathToFileURL(path.join(__dirname, '../harness/workbench', name + '.mjs')).href);

const W = 'xmlns:w="urn:w"';
async function setup(t) {
  const [{ mountFileGuard, textTargets }, { zip }, { listOutputs }] = await Promise.all(['file-guard', 'office-zip', 'outputs'].map(load));
  const base = await fs.realpath(await fs.mkdtemp(path.join(os.tmpdir(), 'fundstrace-guard-'))), root = path.join(base, 'workspace');
  t.after(() => fs.rm(base, { recursive: true, force: true }));
  await fs.mkdir(root);
  const word = (text, more = {}) => zip(Object.entries({ '[Content_Types].xml': '<Types/>', 'word/document.xml': `<w:document ${W}><w:body><w:p><w:r><w:t>标题</w:t></w:r></w:p><w:p><w:r><w:t>${text}</w:t></w:r></w:p></w:body></w:document>`,
    'word/comments.xml': '<w:comments/>', 'word/header1.xml': '<w:hdr/>', ...more }).filter(([, value]) => value !== null));
  const said = { text: '改一下' }, engine = { opens: true }, jobs = [];
  const agent = { session: { id: 's1', deriveMessages: () => [{ role: 'user', source: { kind: 'user' }, content: [{ type: 'text', text: said.text }] }] } };
  async function start() {
    const hooks = {};
    const ctx = { on: (name, work) => { hooks[name] = work; }, agents: { list: () => [agent] },
      get: name => name === 'jobs' ? { list: () => jobs } : ({ convertTo: async () => { if (!engine.opens) throw Object.assign(Error('x'), { code: 'invalid-document' }); } }) };
    await mountFileGuard(ctx, { isAgentLoopRequest: () => true, root, store: path.join(base, 'file-copies') });
    const begin = async (name, args = {}) => {
      const exec = { name, arguments: args, agent };
      const decision = await hooks['tools/pre-execute'](exec, async () => ({ kind: 'allow' }));
      return { refused: decision.kind === 'deny' ? decision.reason : null, cut: () => hooks['tools/result'](exec), end: async (text = '') => {
        const after = await hooks['tools/post-execute'](exec, { content: [{ type: 'text', text }] }, async () => ({ kind: 'accept' }));
        return (after.content ?? []).map(one => one.text).slice(1).join('');
      } };
    };
    const run = async (name, args, work, text) => { const call = await begin(name, args); assert.equal(call.refused, null); await work?.(); return call.end(text); };
    const answer = async () => {
      let out = '';
      for await (const chunk of hooks['llm/stream']({ sessionId: 's1' }, async function* () { yield { type: 'finish', reason: { kind: 'stop' } }; })) if (chunk.type === 'text-delta') out += chunk.text;
      return out;
    };
    return { begin, run, answer };
  }
  const file = name => path.join(root, name), put = (name, bytes) => fs.writeFile(file(name), bytes), get = name => fs.readFile(file(name));
  return { ...await start(), start, jobs, root, base, file, put, get, word, said, engine, zip, textTargets, names: async () => (await listOutputs(root)).map(one => one.id).sort() };
}

test('plain text is never written over or under the name of an Office file, a PDF, a picture or an archive', async t => {
  const { begin, put, textTargets } = await setup(t);
  await put('数据.bin', Buffer.from([1, 0, 2]));
  for (const name of ['说明.docx', 'a.DOC', 'b.xlsx', 'b.xlsm', 'c.pptx', 'd.pdf', 'e.png', 'f.zip', '数据.bin', 'C:\\案件 1\\说明.docx'])
    for (const tool of ['write', 'edit', 'str_replace_editor']) assert.match((await begin(tool, { file_path: name, path: name, content: 'x' })).refused ?? '', /没有执行/, tool + name);
  assert.match((await begin('apply_patch', { input: '*** Begin Patch\n*** Update File: a.md\n@@\n+x\n  *** Add File: 新 说明.docx\n+x\n*** End Patch' })).refused, /新 说明\.docx/);
  assert.match((await begin('apply_patch', { input: '*** Update File: a.md\n*** Move to: a.pdf\n' })).refused, /a\.pdf/);
  for (const [tool, args] of [['write', { file_path: 'a.md' }], ['write', { file_path: 'a.csv' }], ['write', { file_path: 'a.svg' }], ['str_replace_editor', { command: 'view', path: 'a.docx' }], ['read', { file_path: 'a.docx' }]]) {
    const call = await begin(tool, args); assert.equal(call.refused, null); await call.end();
  }
  assert.equal(textTargets('bash', { command: 'x' }), null);
});

test('a file a command breaks is put back whole, and the answer says so', async t => {
  const { run, answer, put, get, word, names, engine, said } = await setup(t), original = word('金额 4,321.00');
  await put('说明.docx', original);
  const broken = [['text', '说明.docx'], ['empty', ''], ['half', original.subarray(0, 200)], ['no comments', word('金额 5,432.10', { 'word/comments.xml': null })], ['no header', word('金额 5,432.10', { 'word/header1.xml': null })]];
  for (const [what, bytes] of broken) {
    assert.match(await run('pwsh', { command: 'python x.py' }, () => put('说明.docx', bytes)), /已恢复成改之前的文件/, what);
    assert.deepEqual(await get('说明.docx'), original, what);
  }
  assert.match(await answer(), /程序核对.*说明\.docx 改后.*已恢复/);
  assert.equal(await answer(), '', 'said once');
  // What was turned down but may be somebody's work can still be opened.
  assert.equal((await names()).filter(name => name.includes('未采用')).length, 3);
  assert.ok(!(await names()).some(name => name.includes('保存前')));
  // The bytes look right and the office engine still cannot open them. The engine is only asked about changed files.
  let asked = 0;
  Object.defineProperty(engine, 'opens', { get: () => asked++ % 2 === 1 });
  assert.match(await run('bash', {}, () => put('说明.docx', word('坏'))), /已经打不开，已恢复/);
  Object.defineProperty(engine, 'opens', { value: true });
  said.text = '把批注都删掉';
  assert.match(await run('bash', {}, () => put('说明.docx', word('金额 4,321.00', { 'word/comments.xml': null }))), /改之前的文件留在本案文件里/, 'taken out as asked');
});

test('a change that is in order stays, with what changed and the former version beside it', async t => {
  const { run, answer, put, get, word, names } = await setup(t), original = word('金额 4,321.00');
  await put('说明.docx', original); await put('笔记.md', 'mine');
  const named = { command: 'python fix.py 说明.docx' };
  const text = await run('bash', named, () => put('说明.docx', word('金额 5,432.10')));
  assert.match(text, /内容改动 2 处：去掉“金额 4,321\.00”；加上“金额 5,432\.10”/);
  const copy = (await names()).find(name => /^说明（保存前-[0-9a-f]{12}）\.docx$/.test(name));
  assert.ok(copy); assert.deepEqual(await get(copy), original);
  assert.match(await answer(), new RegExp(copy.replace(/[（）.]/g, '\\$&')));
  // The Agent's own next version needs no further copy; a version of the person in between does.
  await run('bash', named, () => put('说明.docx', word('金额 6')));
  assert.equal((await names()).filter(name => name.includes('保存前')).length, 1);
  await put('说明.docx', word('手改'));
  await run('bash', named, () => put('说明.docx', word('金额 7')));
  assert.equal((await names()).filter(name => name.includes('保存前')).length, 2);
  // Text files too, through the text tools as well as commands.
  await run('write', { file_path: '笔记.md' }, () => put('笔记.md', 'new'));
  assert.equal((await get((await names()).find(name => name.startsWith('笔记（')))).toString(), 'mine');
});

test('a deleted file leaves its copy, a renamed one does not, and new files need none', async t => {
  const { run, put, names, file, root } = await setup(t);
  await put('a.md', 'a'); await put('b.md', 'b'); await fs.mkdir(path.join(root, '夹')); await put('夹/c.md', 'c');
  await run('bash', {}, async () => { await fs.rm(file('a.md')); await fs.rename(file('b.md'), file('b2.md')); await fs.rm(path.join(root, '夹'), { recursive: true }); });
  assert.deepEqual((await names()).map(name => name.replace(/-[0-9a-f]{12}/, '')).sort(), ['a（保存前）.md', 'b2.md', '夹/c（保存前）.md'].sort());
  assert.match(await run('bash', {}, () => put('新.pptx', 'text')), /新\.pptx 不是有效的PowerPoint 文件/);
});

test('calls that overlap, commands that go on, and a Host that stopped midway lose nothing', async t => {
  const { begin, run, start, jobs, put, get, word, names } = await setup(t), original = word('原');
  const former = async () => { const name = (await names()).find(one => one.startsWith('说明（保存前')); return name && get(name); };
  await put('说明.docx', original);
  const text = await begin('write', { file_path: 'n.md' }), slow = await begin('bash'); await put('说明.docx', 'half');
  assert.equal(await text.end(), '', 'the other call is still writing');
  assert.match(await slow.end(), /已恢复/); assert.deepEqual(await get('说明.docx'), original);
  // A command that goes on after its call, or a Host that ended: the change may be the person's, so both versions stay.
  jobs.push({ status: 'running' });
  await run('bash', { run_in_background: true }); await put('说明.docx', 'half'); await run('bash', {});
  assert.equal((await get('说明.docx')).toString(), 'half'); assert.deepEqual(await former(), original);
  jobs.pop(); await run('bash', {});
  await put('说明.docx', original); await begin('bash'); await put('说明.docx', 'half');
  await start(); assert.deepEqual(await former(), original);
});

test('work the person saves between calls is never replaced, and everything of theirs has its copy', async t => {
  const { begin, run, put, get, word, names, file, engine } = await setup(t), original = word('原'), theirs = word('手改', { 'word/comments.xml': null });
  const holds = async bytes => { for (const name of await names()) if ((await get(name)).equals(Buffer.from(bytes))) return true; return false; };
  await put('说明.docx', original); await put('夹', 'x');
  // The first call is a text tool on another file.
  await run('write', { file_path: 'n.md' }, () => put('n.md', 'b'));
  await run('bash', {}, () => fs.rm(file('说明.docx')));
  assert.ok(await holds(original));
  // Even the copy, when the Agent tidies it away.
  await run('bash', {}, async () => { for (const name of await names()) if (name.includes('保存前')) await fs.rm(file(name)); });
  assert.ok(await holds(original));
  await put('说明.docx', original); await run('bash', {});
  await put('说明.docx', theirs); await run('write', { file_path: 'n.md' }, () => put('n.md', 'c'), 'background: #fff');
  assert.deepEqual(await get('说明.docx'), theirs);
  // A call that was cut off, then another.
  await begin('bash').then(async call => { await put('说明.docx', 'x'); await call.cut(); });
  await run('bash', {}); assert.ok(await holds(theirs));
  // Saved again while the program was looking.
  await put('说明.docx', original);
  let asked = 0;
  Object.defineProperty(engine, 'opens', { get: () => { asked++; if (asked === 3) require('node:fs').writeFileSync(file('说明.docx'), theirs); return asked === 2 || asked > 3; } });
  await run('bash', {}, () => put('说明.docx', word('坏')));
  assert.equal(asked, 3); assert.ok(await holds(theirs)); assert.ok(await holds(original));
});

test('the Agent may rework its own file, and a log that only grows needs no copy', async t => {
  const { run, put, names, zip } = await setup(t);
  const book = sheets => zip([['[Content_Types].xml', '<a/>'], ['xl/workbook.xml', '<workbook/>'], ...Array.from({ length: sheets }, (_, n) => [`xl/worksheets/sheet${n + 1}.xml`, '<worksheet/>'])]);
  await run('bash', { command: 'make 报告.xlsx' }, () => put('报告.xlsx', book(2)));
  assert.doesNotMatch(await run('bash', { command: 'make 报告.xlsx' }, () => put('报告.xlsx', book(1))), /恢复|留在/);
  await put('out.log', 'a\n'); await run('bash', {}, () => put('out.log', 'a\nb\n'));
  assert.deepEqual(await names(), ['out.log', '报告.xlsx']);
  // Too large to unpack is not broken.
  await put('a.zip', zip([['a', 'a']]));
  assert.match(await run('bash', {}, () => put('a.zip', zip([['a', 'a'], ['b', Buffer.alloc(125e6)]]))), /已改动/);
});

test('nothing runs when the copy cannot be made', { skip: process.platform === 'win32' || process.getuid?.() === 0 }, async t => {
  const { begin, put, file } = await setup(t);
  await put('a.md', 'a'); await fs.chmod(file('a.md'), 0);
  assert.match((await begin('bash')).refused, /没有执行/);
});
