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
        const all = (after.content ?? []).map(one => one.text).join('\n');
        assert.ok((after.content ?? []).length < 2, 'one block, or the row no longer unfolds');
        return all.slice(Math.max(0, all.indexOf('程序核对：')));
      } };
    };
    const run = async (name, args, work, text) => { const call = await begin(name, args); assert.equal(call.refused, null); await work?.(); return call.end(text); };
    const answer = async () => {
      let out = '';
      for await (const chunk of hooks['llm/stream']({ sessionId: 's1' }, async function* () { yield { type: 'finish', reason: { kind: 'stop' } }; })) if (chunk.type === 'text-delta') out += chunk.text;
      return out;
    };
    const interruptAnswer = async () => {
      for await (const chunk of hooks['llm/stream']({sessionId:'s1'}, async function* () {
        yield {type:'finish', reason:{kind:'stop'}};
      })) if (chunk.type==='text-delta') return chunk.text;
      return '';
    };
    return { begin, run, answer, interruptAnswer };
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

test('nothing at work beside a call takes the only good copy with it', async t => {
  const { begin, run, jobs, put, get, word, names, answer } = await setup(t);
  const holds = async bytes => { for (const name of await names()) if ((await get(name)).equals(Buffer.from(bytes))) return true; return false; };
  // Two agents that start in the same moment.
  for (let n = 0; n < 10; n++) {
    await put('n.md', 'mine ' + n); await put('big.md', 'x'.repeat(1e6 + n));
    const first = begin('bash').then(async call => { await put('n.md', 'new'); return call; }), second = begin('bash');
    for (const call of [await first, await second]) await call.end();
    assert.ok(await holds('mine ' + n), String(n));
  }
  // A background job that goes on through two calls.
  for (let n = 0; n < 30; n++) await put(`f${n}.md`, 'was ' + n);
  jobs.push({ status: 'running' });
  await run('bash', { run_in_background: true });
  const job = (async () => { for (let n = 0; n < 30; n++) await put(`f${n}.md`, 'now'); })();
  await run('bash', {}); await run('bash', {}); await job; jobs.pop(); await run('bash', {});
  for (let n = 0; n < 30; n++) assert.ok(await holds('was ' + n), String(n));
  // A process nobody lists, writing after its call.
  await put('说明.docx', word('原')); await run('bash', {}); await answer(); await put('说明.docx', 'text'); await run('bash', {});
  assert.ok(await holds(word('原'))); assert.match(await answer(), /被写坏了/);
  // The output of a call names what the person added meanwhile.
  await run('bash', { command: 'ls' }, () => put('新.md', 'theirs'), '新.md'); await run('bash', {}, () => put('新.md', 'gone'));
  assert.ok(await holds('theirs'));
});

test('fewer slides or sheets are a choice; comments, headers and macros do not go silently', async t => {
  const { run, put, zip } = await setup(t);
  const deck = (slides, more = []) => zip([['[Content_Types].xml', '<a/>'], ['ppt/presentation.xml', '<a/>'], ...Array.from({ length: slides }, (_, n) => [`ppt/slides/slide${n + 1}.xml`, '<a/>']), ...Array.from({ length: slides }, (_, n) => [`ppt/media/${n}.png`, 'x']), ...more]);
  await put('汇报.pptx', deck(5));
  assert.match(await run('bash', {}, () => put('汇报.pptx', deck(3))), /已改动[\s\S]*少了原来的幻灯片/);
  await put('宏.pptm', deck(5, [['ppt/vbaProject.bin', 'x']]));
  assert.match(await run('bash', {}, () => put('宏.pptm', deck(3))), /丢了原来的宏，已恢复/);
  const notes = inner => zip([['[Content_Types].xml', '<a/>'], ['word/document.xml', '<w:document/>'], ...inner ? [['word/footnotes.xml', inner]] : []]);
  await put('a.docx', notes('<w:footnotes><w:footnote w:type="separator" w:id="-1"/></w:footnotes>')); await put('b.docx', notes('<w:footnotes><w:footnote w:id="1"/></w:footnotes>'));
  const text = await run('bash', {}, async () => { await put('a.docx', notes()); await put('b.docx', notes()); });
  assert.match(text, /a\.docx 已改动/); assert.match(text, /b\.docx 改后丢了原来的脚注/);
});

test('a change that leaves size and times as they were is seen', async t => {
  const { root, base, put, get } = await setup(t), { fileCopies } = await load('file-copies');
  // As on Windows, where file times move in steps: nothing but the content tells the two apart.
  const look = file => fs.lstat(file).then(() => '1:1:4:0:0', () => null), copies = fileCopies(root, path.join(base, 'other'), { look });
  await put('n.md', 'mine'); await copies.take(); await put('n.md', 'new!');
  const [done] = await copies.settle();
  assert.equal((await get(done.copy)).toString(), 'mine');
  // Between calls too: the person's own save is what the next call must keep.
  await put('n.md', 'save'); await copies.take(); await put('n.md', 'lost');
  const [again] = await copies.settle();
  assert.equal((await get(again.copy)).toString(), 'save');
});

test('a save during the restore wins, and a file another program locks stops nobody else', async t => {
  const { run, put, get, file, root, word, names } = await setup(t), raw = require('node:fs'), { syncBuiltinESMExports } = require('node:module'), { Readable } = require('node:stream');
  const read = raw.createReadStream, copy = raw.promises.copyFile, busy = () => Object.assign(Error('locked'), { code: 'EBUSY' });
  const patch = (stream, copying = copy) => { raw.createReadStream = stream; raw.promises.copyFile = copying; syncBuiltinESMExports(); };
  t.after(() => patch(read));
  // The former version is ready to go back, and the broken file is read a last time: now the person saves theirs.
  await put('说明.docx', word('原')); await run('bash', {});
  let saved = false;
  patch((name, options) => {
    const stream = read(name, options);
    if (!saved && name === file('说明.docx') && raw.readdirSync(root).some(one => one.endsWith('.tmp'))) {
      saved = true;
      // Written in place: Windows lets nobody replace a file that is open.
      stream.once('end', () => raw.writeFileSync(file('说明.docx'), word('手改')));
    }
    return stream;
  });
  await run('bash', {}, () => put('说明.docx', 'text'));
  assert.ok(saved); assert.deepEqual(await get('说明.docx'), word('手改'));
  // Unchanged by its details and held by another program: other work goes on, and nothing false is said.
  await put('锁.md', 'locked'); await run('bash', {});
  patch((name, options) => name === file('锁.md') ? new Readable({ read() { this.destroy(busy()); } }) : read(name, options),
    async (from, ...rest) => { if (from === file('锁.md')) throw busy(); return copy(from, ...rest); });
  for (const text of ['1', '22']) assert.doesNotMatch(await run('write', { file_path: 'a.md' }, () => put('a.md', text)), /锁/);
  patch(read);
  await run('bash', {}, () => put('锁.md', 'change'));
  assert.ok((await names()).some(name => name.startsWith('锁（保存前')));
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

test('a locked, unrelated file can wait only while its current copy is retained', async t => {
  const { begin, put, file, get, base } = await setup(t);
  const raw = require('node:fs'), { syncBuiltinESMExports } = require('node:module');
  const copy = raw.promises.copyFile, name = 'report.md';
  let code = 'EBUSY';
  t.after(() => { raw.promises.copyFile = copy; syncBuiltinESMExports(); });
  await put(name, 'first');
  raw.promises.copyFile = async (from, ...args) => {
    if (from === file(name) && code) throw Object.assign(Error('copy failed'), { code });
    return copy(from, ...args);
  };
  syncBuiltinESMExports();
  const attempt = () => begin('write', { file_path: 'other.md' });
  for (code of ['EBUSY', 'EACCES', 'EIO', 'ENOSPC']) assert.match((await attempt()).refused, /没有执行/, code);
  code = null;
  await (await attempt()).end();
  code = 'EBUSY';
  await put(name, 'second version');
  assert.match((await attempt()).refused, /没有执行/);
  assert.equal((await get(name)).toString(), 'second version');
  code = null;
  await (await attempt()).end();
  const store = path.join(base, 'file-copies');
  const snapshot = (await fs.readdir(store)).filter(id => id !== 'pending.json');
  assert.equal(snapshot.length, 1);
  const previous = path.join(store, snapshot[0]);
  await fs.writeFile(previous, 'damaged backup');
  code = 'EBUSY';
  assert.match((await attempt()).refused, /没有执行/);
  await fs.rm(previous);
  assert.match((await attempt()).refused, /没有执行/);
  assert.equal((await get(name)).toString(), 'second version');
});

test('a failed copy must not reuse a known different version with the same file times', async t => {
  const { root, base, put, file } = await setup(t), { fileCopies } = await load('file-copies');
  const raw = require('node:fs'), { syncBuiltinESMExports } = require('node:module'), copy = raw.promises.copyFile;
  const look = name => fs.lstat(name).then(() => '1:1:4:0:0', () => null);
  const copies = fileCopies(root, path.join(base, 'coarse'), { look });
  await put('a.md', 'mine'); await copies.take(); await copies.settle();
  await put('a.md', 'save');
  t.after(() => { raw.promises.copyFile = copy; syncBuiltinESMExports(); });
  raw.promises.copyFile = async (source, ...args) => {
    if (source === file('a.md')) throw Object.assign(Error('busy'), { code: 'EBUSY' });
    return copy(source, ...args);
  };
  syncBuiltinESMExports();
  let started = false;
  await assert.rejects(copies.take({ mentions: () => false, begin: () => { started = true; } }), { code: 'EBUSY' });
  assert.equal(started, false);
});

test('a recovery cannot replace the current file from a damaged backup', async t => {
  const { root, base, put, get, word } = await setup(t), { fileCopies } = await load('file-copies');
  const store = path.join(base, 'during'), copies = fileCopies(root, store);
  await put('a.docx', word('原件')); await copies.take();
  const [id] = (await fs.readdir(store)).filter(id => id !== 'pending.json');
  await put('a.docx', 'user save');
  await fs.writeFile(path.join(store, id), word('wrong'));
  const [record] = await copies.settle();
  assert.equal(record.failed, true);
  assert.equal((await get('a.docx')).toString(), 'user save');
});

test('a later backup failure preserves every byte named by the earlier pending record', async t => {
  const { root, base, put } = await setup(t), { fileCopies } = await load('file-copies');
  const native = require('node:fs'), { syncBuiltinESMExports } = require('node:module');
  const originalCopy = native.promises.copyFile, originalRename = native.promises.rename;
  const restore = () => { native.promises.copyFile = originalCopy; native.promises.rename = originalRename; syncBuiltinESMExports(); };
  t.after(restore);
  const store = path.join(base, 'two'), copies = fileCopies(root, store);
  const marker = path.join(store, 'pending.json');
  await put('a.md', 'one'); await put('b.md', 'two');
  await copies.take();
  const pending = await fs.readFile(marker, 'utf8');
  const check = async () => {
    assert.equal(await fs.readFile(marker, 'utf8'), pending);
    for (const [id, { copy }] of JSON.parse(pending)) {
      assert.equal(await fs.readFile(path.join(store, copy), 'utf8'), id === 'a.md' ? 'one' : 'two');
    }
  };
  await put('a.md', 'first change'); await put('b.md', 'second change');
  let count = 0, starts = 0;
  native.promises.copyFile = async (...args) => {
    if (++count === 2) throw Object.assign(Error('second copy'), { code: 'EIO' });
    return originalCopy(...args);
  };
  syncBuiltinESMExports();
  await assert.rejects(copies.take({ begin: () => { starts++; } }), /second copy/);
  await check(); restore();
  native.promises.rename = async (from, to) => {
    if (to === marker) throw Object.assign(Error('publish'), { code: 'EIO' });
    return originalRename(from, to);
  };
  syncBuiltinESMExports();
  await assert.rejects(copies.take({ begin: () => { starts++; } }), /publish/);
  await check(); restore();
  assert.equal(starts, 0);
  const again = fileCopies(root, store);
  assert.equal(await again.resume(), true);
  await check();
  const saved = await again.settle({ certain: false });
  assert.equal(saved.length, 2);
  for (const record of saved) {
    assert.equal(await fs.readFile(path.join(root, record.copy), 'utf8'), record.id === 'a.md' ? 'one' : 'two');
  }
  await again.rest();
  assert.equal(await fs.readFile(path.join(root, 'a.md'), 'utf8'), 'first change');
  assert.equal(await fs.readFile(path.join(root, 'b.md'), 'utf8'), 'second change');
});

test('unreadable or corrupt recovery information does not discard the original backup', async t => {
  const { root, base, put } = await setup(t), { fileCopies } = await load('file-copies');
  const store = path.join(base, 'damaged'), marker = path.join(store, 'pending.json');
  await put('唯一.md', 'only copy'); await fileCopies(root, store).take();
  const prior = await fs.readFile(marker, 'utf8'), [[, { copy }]] = JSON.parse(prior);
  for (const bad of ['[', '{}', '[null]', '["missing"]']) {
    await fs.writeFile(marker, bad);
    await assert.rejects(fileCopies(root, store).resume());
    assert.equal(await fs.readFile(path.join(store, copy), 'utf8'), 'only copy');
    assert.equal(await fs.readFile(marker, 'utf8'), bad);
  }
  await fs.writeFile(marker, prior);
  assert.equal(await fileCopies(root, store).resume(), true);
  await fs.writeFile(path.join(store, copy), 'unverified');
  await assert.rejects(fileCopies(root, store).resume());
  assert.equal(await fs.readFile(path.join(store, copy), 'utf8'), 'unverified');
  assert.equal(await fs.readFile(marker, 'utf8'), prior);
});

test('a completed save at the restore rename boundary stays current', async t => {
  const {root, base, put, get, file, word} = await setup(t);
  const {fileCopies} = await load('file-copies');
  const id = '保留.docx', before = word('先前版本'), current = word('编辑器刚保存');
  const copies = fileCopies(root, path.join(base, 'during'));
  await put(id, before);
  await copies.take();
  await put(id, 'not a document');
  const native = require('node:fs'), {syncBuiltinESMExports} = require('node:module');
  const rename = native.promises.rename;
  let raced = false;
  t.after(() => { native.promises.rename = rename; syncBuiltinESMExports(); });
  native.promises.rename = async (src, dst) => {
    if (!raced && (dst === file(id) || src === file(id))) {
      await put(id, current);
      raced = true;
    }
    return rename(src, dst);
  };
  syncBuiltinESMExports();
  const [result] = await copies.settle();
  assert.ok(raced);
  assert.ok((await get(id)).equals(current), 'a later save cannot be overwritten');
  assert.ok(!result.restored && !result.failed && result.copy);
  assert.deepEqual(await get(result.copy), before);
});

test('saving to the original name while restoration publishes never replaces that save', async t => {
  const {root, base, file, get, put, word} = await setup(t);
  const {fileCopies} = await load('file-copies');
  const id = '并发.docx', before = word('先前版本'), current = word('发布时保存');
  const copies = fileCopies(root, path.join(base, 'during'));
  await put(id, before); await copies.take(); await put(id, 'damaged');
  const native = require('node:fs'), {syncBuiltinESMExports} = require('node:module');
  const link = native.promises.link;
  let raced = false;
  t.after(() => { native.promises.link = link; syncBuiltinESMExports(); });
  native.promises.link = async (src, dst) => {
    if (!raced && dst === file(id)) {
      await put(id, current);
      raced = true;
    }
    return link(src, dst);
  };
  syncBuiltinESMExports();
  const [result] = await copies.settle();
  assert.ok(raced);
  assert.deepEqual(await get(id), current);
  assert.ok(!result.restored && !result.failed && result.copy);
  assert.deepEqual(await get(result.copy), before);
});

test('an unsupported atomic publication leaves the live name and a separate verified original', async t => {
  const {root, base, get, put, word} = await setup(t);
  const {fileCopies} = await load('file-copies');
  const id = '原名.docx', before = word('先前版本');
  const copies = fileCopies(root, path.join(base, 'during'));
  await put(id, before); await copies.take(); await put(id, 'still occupied');
  const native = require('node:fs'), {syncBuiltinESMExports} = require('node:module');
  const link = native.promises.link;
  t.after(() => { native.promises.link = link; syncBuiltinESMExports(); });
  native.promises.link = async () => { throw Object.assign(Error('no hard links'), {code:'ENOTSUP'}); };
  syncBuiltinESMExports();
  const [result] = await copies.settle();
  assert.equal(result.separate, true);
  assert.equal((await get(id)).toString(), 'still occupied');
  assert.deepEqual(await get(result.copy), before);
});

for (const phase of ['after move', 'after publish', 'after result']) {
  test('an interrupted recovery is idempotent ' + phase, async t => {
    const {root, base, file, get, put, word} = await setup(t);
    const {fileCopies} = await load('file-copies');
    const store = path.join(base, 'during'), id = '草稿.docx';
    const before = word('先前版本'), first = word('第一次手工保存'), later = word('第二次手工保存');
    const copies = fileCopies(root, store);
    await put(id, before); await copies.take(); await put(id, 'bad');
    const native = require('node:fs'), {syncBuiltinESMExports} = require('node:module');
    const {rename, link, unlink} = native.promises;
    const stop = () => { throw Object.assign(Error('synthetic power interruption'), {code:'EIO'}); };
    const unpatch = () => { Object.assign(native.promises, {rename, link, unlink}); syncBuiltinESMExports(); };
    t.after(unpatch);
    native.promises.rename = async (src, dst) => {
      if (src !== file(id)) return rename(src, dst);
      await put(id, first);
      await rename(src, dst);
      if (phase === 'after move') stop();
    };
    native.promises.link = async (src, dst) => {
      await link(src, dst);
      if (dst === file(id) && phase === 'after publish') stop();
    };
    native.promises.unlink = async name => {
      if (path.basename(name) === 'restoring.json' && phase === 'after result') stop();
      await unlink(name);
    };
    syncBuiltinESMExports();
    const [unsettled] = await copies.settle();
    unpatch();
    assert.ok(unsettled.failed && !unsettled.restored);
    await assert.rejects(copies.take(), /previous repair/i);
    await assert.rejects(copies.rest(), /previous repair/i);
    const marker = path.join(store, 'restoring.json');
    const job = JSON.parse(await fs.readFile(marker, 'utf8'));
    const moved = path.join(store, 'restore-' + job.token, 'displaced');
    assert.deepEqual(await fs.readFile(moved), first);
    if (phase === 'after move') await assert.rejects(get(id), {code:'ENOENT'});
    else {
      assert.deepEqual(await get(id), first);
      const pending = file('second.tmp');
      await fs.writeFile(pending, later);
      await fs.rename(pending, file(id));
    }
    const fresh = fileCopies(root, store);
    assert.ok(await fresh.resume());
    const [recovered] = await fresh.settle({certain:false});
    assert.ok(recovered.concurrent && !recovered.restored && !recovered.failed);
    assert.deepEqual(await get(id), phase === 'after move' ? first : later);
    assert.deepEqual(await get(recovered.copy), before);
    if (phase !== 'after move') assert.deepEqual(await get(recovered.extra), first);
    await fresh.rest();
    assert.equal(await fileCopies(root, store).resume(), false);
    assert.deepEqual(await get(id), phase === 'after move' ? first : later);
    assert.deepEqual(await fs.readFile(moved), first);
  });
}

test('a save by the old open handle survives completion of recovery', async t => {
  const {root, base, file, get, put, names, word} = await setup(t);
  const {fileCopies} = await load('file-copies');
  const store = path.join(base, 'during'), id = '打开的文件.docx';
  const before = word('先前版本'), late = word('后台写入的版本');
  const copies = fileCopies(root, store);
  await put(id, before); await copies.take(); await put(id, 'bad');
  const handle = await fs.open(file(id), 'r+');
  let outcome;
  try {
    [outcome] = await copies.settle();
    await handle.truncate(0);
    await handle.write(late, 0, late.length, 0);
    await handle.sync();
  } finally { await handle.close(); }
  if (outcome.failed) {
    assert.equal(process.platform, 'win32');
    assert.deepEqual(await get(id), late);
    assert.ok(await fileCopies(root, store).resume());
    return;
  }
  assert.equal(outcome.restored, true);
  await copies.rest();
  assert.deepEqual(await get(id), before);
  const folders = (await fs.readdir(store)).filter(name => name.startsWith('restore-'));
  assert.equal(folders.length, 1);
  assert.deepEqual(await fs.readFile(path.join(store, folders[0], 'displaced')), late);
  await fileCopies(root, store).resume();
  const visible = (await names()).filter(name => name.includes('另次保存'));
  assert.equal(visible.length, 1);
  assert.deepEqual(await get(visible[0]), late);
  await fileCopies(root, store).resume();
  assert.deepEqual((await names()).filter(name => name.includes('另次保存')), visible);
});

test('an in-place save to an already published restoration remains readable after interruption', async t => {
  const {root, base, file, get, put, word} = await setup(t);
  const {fileCopies} = await load('file-copies');
  const original = word('改写前'), edit = word('恢复之后的新内容'), id = '修改.docx', store = path.join(base, 'during');
  const copies = fileCopies(root, store);
  await put(id, original); await copies.take(); await put(id, 'broken');
  const native = require('node:fs'), {syncBuiltinESMExports} = require('node:module');
  const link = native.promises.link;
  const restore = () => { native.promises.link = link; syncBuiltinESMExports(); };
  t.after(restore);
  native.promises.link = async (src, dst) => {
    await link(src, dst);
    if (dst === file(id)) throw Object.assign(Error('interrupted'), {code:'EIO'});
  };
  syncBuiltinESMExports();
  assert.ok((await copies.settle())[0].failed);
  restore();
  assert.deepEqual(await get(id), original);
  await put(id, edit);
  const reopened = fileCopies(root, store);
  assert.ok(await reopened.resume());
  const [result] = await reopened.settle({certain:false});
  assert.ok(result.concurrent && !result.failed && !result.restored);
  assert.deepEqual(await get(id), edit);
  assert.deepEqual(await get(result.copy), original);
  await reopened.rest();
  assert.equal(await fileCopies(root, store).resume(), false);
});

test('the mounted guard finds a displaced editor save without a restart or a duplicate notice', async t => {
  const {get, put, word, file, names, run, answer, start} = await setup(t);
  const id = '旧窗口.docx', before = word('起始内容'), late = word('用户后续保存的版本');
  await put(id, before);
  let held;
  try {
    await run('bash', {}, async () => { await put(id, 'bad'); held = await fs.open(file(id), 'r+'); });
    if (!(await get(id)).equals(before)) {
      assert.equal(process.platform, 'win32');
      return;
    }
    assert.match(await answer(), /已恢复/);
    await held.truncate(0);
    await held.write(late, 0, late.length, 0);
    await held.sync();
  } finally { await held?.close(); }
  await run('bash', {}, async () => {});
  const notice = await answer();
  assert.match(notice, /另次保存/);
  const copies = (await names()).filter(name => name.includes('另次保存'));
  assert.equal(copies.length, 1);
  assert.ok(notice.includes(copies[0]));
  assert.deepEqual(await get(copies[0]), late);
  assert.deepEqual(await get(id), before);
  assert.doesNotMatch(await answer(), /另次保存/);
  const next = await start();
  assert.doesNotMatch(await next.answer(), /另次保存/);
});

test('an editor save awaiting delivery is recovered after restart, even if the first copy changed', async t => {
  const {root, base, file, names, put, word, get, start} = await setup(t);
  const {fileCopies}=await load('file-copies');
  const store=path.join(base,'file-copies'), id='重开.docx';
  const original=word('根文件'), latest=word('后来另存'), edited=word('另一次手动修改');
  const holder=fileCopies(root,store);
  await put(id,original); await holder.take(); await put(id,'bad');
  const handle=await fs.open(file(id),'r+');
  try {
    const [one]=await holder.settle();
    if (one.failed) { assert.equal(process.platform,'win32'); return; }
    assert.ok(one.restored);
    await holder.rest();
    await handle.truncate(0); await handle.write(latest,0,latest.length,0); await handle.sync();
  } finally {await handle.close();}
  // Stop after saving a recovery receipt and before emitting a final message.
  assert.ok(await fileCopies(root,store).resume());
  const prior=(await names()).filter(n=>n.includes('另次保存'));
  assert.equal(prior.length,1);
  await put(prior[0],edited);
  const next=await start();
  const text=await next.answer();
  const all=(await names()).filter(n=>n.includes('另次保存'));
  assert.equal(all.length,2);
  const other=all.find(n=>n!==prior[0]);
  assert.ok(text.includes(other));
  assert.deepEqual(await get(prior[0]),edited);
  assert.deepEqual(await get(other),latest);
  assert.deepEqual(await get(id),original);
  assert.doesNotMatch(await (await start()).answer(),/另次保存/);
});

test('cancelled notice is redelivered once and a second save has separate evidence', async t => {
  const {get, put, word, file, names, run, answer, start, interruptAnswer} = await setup(t);
  const id = '同一窗口.docx', before = word('起始内容');
  let held;
  try {
    await put(id, before);
    await run('bash', {}, async () => { await put(id, 'bad'); held = await fs.open(file(id), 'r+'); });
    if (!(await get(id)).equals(before)) {
      assert.equal(process.platform, 'win32');
      return;
    }
    await answer();
    for (const [index, text] of ['保存一', '保存二'].entries()) {
      const value = word(text);
      await held.truncate(0);
      await held.write(value, 0, value.length, 0);
      await held.sync();
      const part = await interruptAnswer();
      assert.match(part, /另次保存/);
      assert.equal(await answer(), part);
      assert.doesNotMatch(await answer(), /另次保存/);
      const all = (await names()).filter(name => name.includes('另次保存'));
      assert.equal(all.length, index + 1);
      const [mentioned] = all.filter(name => part.includes(name));
      assert.deepEqual(await get(mentioned), value);
      assert.deepEqual(await get(id), before);
    }
  } finally { await held?.close(); }
  assert.doesNotMatch(await (await start()).answer(), /另次保存/);
});

// Recovery must not depend on a displaced editor handle staying at a particular
// version. A visible sibling belongs to the user as soon as it appears.
for (const situation of ['edited', 'deleted', 'legacy']) {
  test('two late versions and an independent notice survive a sibling that is ' + situation, async t => {
    const {get, put, word, file, names, run, answer, start, interruptAnswer, base} = await setup(t);
    const ids = ['写入一.docx', '写入二.docx'], before = word('原稿');
    const u = word('写入一：甲'), v = word('写入一：乙'), w = word('写入二：丙'), edited = word('用户修订');
    const held = [];
    async function save(handle, value) {
      await handle.truncate(0);
      await handle.write(value, 0, value.length, 0);
      await handle.sync();
    }
    try {
      for (const id of ids) await put(id, before);
      await run('bash', {}, async () => {
        for (const id of ids) {
          await put(id, 'bad');
          held.push(await fs.open(file(id), 'r+'));
        }
      });
      for (const id of ids) if (!(await get(id)).equals(before)) {
        assert.equal(process.platform, 'win32');
        t.skip('Windows did not permit displacement of an open handle');
        return;
      }
      await answer();
      await save(held[0], u);
      const interrupted = await interruptAnswer();
      const [old] = (await names()).filter(n => n.includes('另次保存'));
      assert.ok(old && interrupted.includes(old));
      if (situation === 'deleted') await fs.unlink(file(old));
      else await put(old, edited);
      if (situation === 'legacy') {
        // Prior clients stored only the receipt and the mutable displaced handle.
        const store = path.join(base, 'file-copies');
        for (const dir of (await fs.readdir(store)).filter(n => n.startsWith('restore-'))) {
          for (const name of await fs.readdir(path.join(store, dir))) {
            if (/^pending-[a-f0-9]{64}$/.test(name)) await fs.unlink(path.join(store, dir, name));
          }
        }
      }
      await save(held[0], v);
      await save(held[1], w);
      const fresh = await start();
      const notice = await fresh.answer();
      const mentioned = (await names()).filter(n => n.includes('另次保存') && notice.includes(n));
      const values = await Promise.all(mentioned.map(get));
      for (const expected of (situation === 'legacy' ? [v, w] : [u, v, w]))
        assert.equal(values.filter(b => b.equals(expected)).length, 1, notice);
      assert.equal(values.length, situation === 'legacy' ? 2 : 3);
      if (situation !== 'deleted') {
        assert.deepEqual(await get(old), edited);
        assert.ok(!notice.includes(old));
      }
      if (situation === 'legacy') assert.match(notice, /未能核对/);
      else assert.doesNotMatch(notice, /未能核对/);
      for (const id of ids) assert.deepEqual(await get(id), before);
      assert.doesNotMatch(await fresh.answer(), /另次保存/);
      assert.doesNotMatch(await (await start()).answer(), /另次保存/);
    } finally {
      for (const handle of held) await handle.close();
    }
  });
}

for (const phase of ['retention', 'publication', 'acknowledgment']) {
  test('a full disk during late-save ' + phase + ' can be retried without replacing an edit', async t => {
    const {answer, base, file, get, names, put, run, start, word} = await setup(t);
    const native = require('node:fs'), {syncBuiltinESMExports} = require('node:module');
    const {rename, copyFile} = native.promises;
    const restore = () => { Object.assign(native.promises, {rename, copyFile}); syncBuiltinESMExports(); };
    const id = '出错恢复.docx', original = word('原始'), u = word('版本一'), v = word('版本二');
    let held;
    try {
      await put(id, original);
      await run('bash', {}, async () => { await put(id, 'bad'); held = await fs.open(file(id), 'r+'); });
      if (!(await get(id)).equals(original)) {
        assert.equal(process.platform, 'win32');
        t.skip('Windows refused to move a document still open');
        return;
      }
      await answer();
      const save = async bytes => {
        await held.truncate(0);
        await held.write(bytes, 0, bytes.length, 0);
        await held.sync();
      };
      await save(u);
      let failed = false;
      const fail = () => { failed = true; throw Object.assign(Error('test volume full'), {code:'ENOSPC'}); };
      native.promises.copyFile = (from, ...args) => {
        if (phase === 'retention' && path.basename(from) === 'displaced') fail();
        return copyFile(from, ...args);
      };
      native.promises.rename = async (from, to) => {
        if (path.basename(to).startsWith('saved-')) {
          const delivered = JSON.parse(await fs.readFile(from, 'utf8')).delivered === true;
          if ((phase === 'publication' && !delivered) || (phase === 'acknowledgment' && delivered)) fail();
        }
        await rename(from, to);
      };
      syncBuiltinESMExports();
      const first = await answer();
      restore();
      assert.ok(failed);
      assert.match(first, phase === 'acknowledgment' ? /另次保存/ : /未能核对/);
      const [sibling] = (await names()).filter(file => file.includes('另次保存'));
      if (phase === 'retention') {
        assert.equal(sibling, undefined);
      } else {
        assert.deepEqual(await get(sibling), u);
        await put(sibling, 'user edit');
        await save(v);
      }
      const next = await start();
      const notice = await next.answer();
      const delivered = (await names()).filter(name => name.includes('另次保存') && notice.includes(name));
      const copies = await Promise.all(delivered.map(get));
      for (const expected of phase === 'retention' ? [u] : [u, v])
        assert.equal(copies.filter(copy => copy.equals(expected)).length, 1);
      if (sibling) assert.equal(String(await get(sibling)), 'user edit');
      assert.deepEqual(await get(id), original);
      assert.doesNotMatch(await (await start()).answer(), /另次保存/);
      const store = path.join(base,'file-copies');
      for (const dir of (await fs.readdir(store)).filter(name => name.startsWith('restore-'))) {
        assert.equal((await fs.readdir(path.join(store,dir))).filter(name => name.startsWith('pending-')).length, 0);
        assert.deepEqual(await fs.readFile(path.join(store,dir,'displaced')), phase === 'retention' ? u : v);
      }
    } finally {
      restore();
      await held?.close();
    }
  });
}

test('a read-only answer does not report a late save in a new case', async t => {
  const {answer, base, root} = await setup(t);
  const store = path.join(base, 'file-copies');
  assert.equal(await answer(), '');
  await assert.rejects(fs.stat(store), {code:'ENOENT'});
  assert.deepEqual(await fs.readdir(root), []);
  assert.equal(await answer(), '');
});

test('a missing store can appear later and must still report an unreadable recovery', async t => {
  const {base, root} = await setup(t), {fileCopies} = await load('file-copies');
  const store = path.join(base, 'later');
  const copies = fileCopies(root, store);
  assert.equal(await copies.reportLate(), null);
  const dir = path.join(store, 'restore-00000000-0000-0000-0000-000000000001');
  await fs.mkdir(dir, {recursive:true});
  await fs.writeFile(path.join(dir, 'plan.json'), 'corrupt');
  await fs.writeFile(path.join(dir, 'result.json'), '{}');
  const noticed = await copies.reportLate();
  assert.equal(noticed.unresolved, true);
  assert.deepEqual(noticed.files, []);
  await noticed.settle(true);
  await fs.rename(store, path.join(base, 'displaced'));
  await assert.rejects(copies.reportLate(), {code:'ENOENT'});
});
