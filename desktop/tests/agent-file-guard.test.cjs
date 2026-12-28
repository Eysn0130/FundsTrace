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
  const rejected = (await names()).filter(name => name.includes('未采用'));
  assert.equal(rejected.filter(name => name.endsWith('.docx')).length, 3);
  assert.equal(rejected.filter(name => name.endsWith('.ft-recovery')).length, broken.length);
  assert.equal(rejected.length, 3 + broken.length);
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

// Force an interleaving at the actual filesystem operation, after the last content and stat checks.
function intercept(t, name, run) {
  const { syncBuiltinESMExports } = require('node:module'), original = fs[name];
  fs[name] = (...args) => run(original, ...args);
  syncBuiltinESMExports();
  const restore = () => { fs[name] = original; syncBuiltinESMExports(); };
  t.after(restore);
  return restore;
}

for (const moment of ['just before the move', 'while the name is vacant', 'both']) {
  test(`the person's save wins ${moment}, even if their new document drops a header`, async t => {
    const { run, put, get, names, file, word } = await setup(t);
    const id = '说明.docx', first = word('原'), saved = word('手改', { 'word/header1.xml': null }), later = word('又改');
    await put(id, first);
    let met = false;
    intercept(t, 'rename', async (move, from, to) => {
      if (met || (from !== file(id) && to !== file(id))) return move(from, to);
      met = true;
      if (moment !== 'while the name is vacant') await put(id, saved);
      await move(from, to);
      if (moment !== 'just before the move') await fs.writeFile(file(id), later, { flag: 'wx' });
    });
    const said = await run('bash', {}, () => put(id, 'text'));
    assert.ok(met);
    assert.deepEqual(await get(id), moment === 'just before the move' ? saved : later);
    assert.doesNotMatch(said, /已恢复/);
    const present = await Promise.all((await names()).map(get));
    assert.ok(present.some(bytes => bytes.equals(first)));
    if (moment === 'both') assert.ok(present.some(bytes => bytes.equals(saved)));
  });
}

for (const phase of ['normal restore', 'interrupted compensation']) {
  test(`a save through a held descriptor at the final unlink survives ${phase}`, async t => {
    const { run, put, get, file, names, word, start, base } = await setup(t);
    const id = '有空格 的文档.docx', original = word('原'), saved = word('编辑器保存'), later = word('另存');
    const broken = phase === 'normal restore' ? word('工具修改', { 'word/header1.xml': null }) : Buffer.from('text');
    await put(id, original);
    const editor = await fs.open(file(id), 'r+');
    t.after(() => editor.close());
    const held = await editor.stat({ bigint: true });
    let wrote = false;
    intercept(t, 'unlink', async (remove, name) => {
      if (!wrote && name.endsWith('.displaced')) {
        await editor.truncate(0);
        await editor.write(saved, 0, saved.length, 0);
        await editor.close();
        wrote = true;
      }
      return remove(name);
    });
    if (phase === 'normal restore') {
      assert.match(await run('bash', {}, () => put(id, broken)), /已恢复/);
      assert.deepEqual(await get(id), original);
      const rejected = (await names()).find(name => name.endsWith('.docx') && name.includes('未采用'));
      assert.deepEqual(await get(rejected), broken);
    } else {
      const enable = intercept(t, 'link', (publish, from, to) => {
        if (to === file(id)) throw Object.assign(Error('held'), { code: 'EBUSY' });
        return publish(from, to);
      });
      assert.match(await run('bash', {}, () => put(id, broken)), /没能核对/);
      enable();
      await fs.writeFile(file(id), later, { flag: 'wx' });
      await start();
      assert.deepEqual(await get(id), later);
    }
    assert.ok(wrote);
    const entries = (await names()).filter(name => name.endsWith('.ft-recovery'));
    assert.equal(entries.length, 1);
    assert.match(entries[0], /未采用[^/]*恢复\//);
    const recovered = await fs.stat(file(entries[0]), { bigint: true });
    assert.equal(recovered.ino, held.ino);
    assert.equal(recovered.dev, held.dev);
    assert.deepEqual(await get(entries[0]), saved);
    const restarted = await start();
    // A later write through the open descriptor is now the only copy of the person's save.
    // Whatever the next command does, that version must remain recoverable.
    let backedUp;
    await restarted.run('bash', {}, async () => {
      const pending = JSON.parse(await fs.readFile(path.join(base, 'file-copies', 'pending.json'), 'utf8'));
      backedUp = pending.some(([name]) => name === entries[0]);
      if (phase === 'normal restore') await fs.unlink(file(entries[0]));
      else await put(entries[0], 'another edit');
    });
    await start();
    const surviving = await Promise.all((await names()).map(get));
    assert.ok(surviving.some(bytes => bytes.equals(saved)));
    assert.ok(backedUp);
    assert.ok(!(await fs.readdir(path.join(base, 'file-copies'))).some(name => name.endsWith('.displaced')));
  });
}

for (const next of ['answer', 'another command', 'restart']) {
  test(`a failed restore of an Agent-created file keeps its last good version through ${next}`, async t => {
    const { run, put, get, names, word, start, answer } = await setup(t);
    const id = 'a.docx', good = word('好文件');
    await run('bash', { command: 'make a.docx' }, () => put(id, good));
    intercept(t, 'link', () => { throw Object.assign(Error('unsupported'), { code: 'ENOTSUP' }); });
    assert.match(await run('bash', {}, () => put(id, 'text')), /没能核对/);
    if (next === 'answer') await answer();
    else if (next === 'another command') await run('bash', {});
    else await start();
    assert.equal((await get(id)).toString(), 'text');
    const copies = (await names()).filter(name => name.includes('保存前'));
    assert.equal(copies.length, 1);
    assert.deepEqual(await get(copies[0]), good);
    await start();
    assert.deepEqual(await get(copies[0]), good);
  });
}

test('recovery links and user files are both protected, and an interrupted release is idempotent', async t => {
  const { run, put, get, file, names, word, start, base } = await setup(t);
  const id = 'a.docx', folder = '未采用文件恢复', user = folder + '/自备（恢复副本-0123456789abcdef01234567）.ft-recovery';
  await fs.mkdir(file(folder));
  await put(user, 'mine');
  await put(id, word('原'));
  const enable = intercept(t, 'unlink', (remove, name) => {
    if (name.endsWith('.displaced')) throw Object.assign(Error('busy'), { code: 'EBUSY' });
    return remove(name);
  });
  assert.match(await run('bash', {}, () => put(id, 'broken')), /没能核对/);
  enable();
  const active = await start();
  const aliases = async () => (await names()).filter(name => name.endsWith('.ft-recovery') && name !== user);
  const [alias] = await aliases();
  assert.deepEqual(await aliases(), [alias]);
  assert.equal((await get(alias)).toString(), 'broken');
  const inventory = async () => JSON.parse(await fs.readFile(path.join(base, 'file-copies', 'pending.json'), 'utf8')).map(([name]) => name);
  let items;
  await active.run('bash', {}, async () => { items = await inventory(); });
  assert.ok(items.includes(user) && items.includes(alias));
  await put('my-file.txt', 'new');
  await fs.rename(file('my-file.txt'), file(alias));
  await active.run('bash', {}, async () => { items = await inventory(); await put(alias, 'changed'); });
  assert.ok(items.includes(alias));
  const others = (await names()).filter(name => name.includes('保存前'));
  assert.ok((await Promise.all(others.map(get))).some(bytes => bytes.toString() === 'new'));
  assert.equal((await get(user)).toString(), 'mine');
  const store = path.join(base, 'file-copies');
  for (const other of ['unrelated.txt', '00000000-0000-4000-8000-000000000000']) {
    await fs.writeFile(path.join(store, other), 'unregistered');
  }
  await start();
  for (const other of ['unrelated.txt', '00000000-0000-4000-8000-000000000000']) {
    assert.equal(await fs.readFile(path.join(store, other), 'utf8'), 'unregistered');
  }
});

test('repeated damage with identical bytes keeps separate open editors and no active document aliases', async t => {
  const { run, put, get, file, names, word, start } = await setup(t);
  const id = 'a.docx', good = word('原'), editors = [];
  await put(id, good);
  for (const label of ['第一次', '第二次']) {
    const editor = await fs.open(file(id), 'r+');
    t.after(() => editor.close());
    editors.push([editor, word(label)]);
    assert.match(await run('bash', {}, () => put(id, 'text')), /未采用文件恢复.*\.ft-recovery/);
  }
  const aliases = (await names()).filter(name => name.endsWith('.ft-recovery'));
  assert.equal(aliases.length, 2);
  for (const [editor, bytes] of editors) {
    await editor.truncate(0); await editor.write(bytes, 0, bytes.length, 0); await editor.close();
  }
  await start();
  const versions = await Promise.all(aliases.map(get));
  for (const [, bytes] of editors) assert.ok(versions.some(version => version.equals(bytes)));
  assert.deepEqual(await get(id), good);
  const active = await start();
  await active.run('bash', {}, () => put(id, word('新的正文')));
  for (const [i, alias] of aliases.entries()) {
    assert.deepEqual(await get(alias), versions[i]);
    if (process.platform !== 'win32') assert.equal((await fs.stat(file(alias))).mode & 0o111, 0);
  }
});

test('a volume without hard links leaves both versions available and never moves the file', async t => {
  const { run, put, get, names, word, file, start } = await setup(t);
  const id = '说明.docx', first = word('原');
  await put(id, first);
  let moved = false;
  intercept(t, 'rename', (move, from, to) => { moved ||= from === file(id); return move(from, to); });
  intercept(t, 'link', () => { throw Object.assign(Error('unsupported'), { code: 'ENOTSUP' }); });
  assert.match(await run('bash', {}, () => put(id, 'text')), /没能核对/);
  assert.equal(moved, false);
  await start();
  assert.equal((await get(id)).toString(), 'text');
  assert.deepEqual(await get((await names()).find(name => name.includes('保存前'))), first);
});

test('a failed publication and failed compensation keep recovery pending until the name is available', async t => {
  const { run, put, get, file, names, word, start } = await setup(t);
  const id = 'a.docx', first = word('原');
  await put(id, first);
  const restore = intercept(t, 'link', (publish, from, to) => {
    if (to === file(id)) throw Object.assign(Error('busy'), { code: 'EBUSY' });
    return publish(from, to);
  });
  assert.match(await run('bash', {}, () => put(id, 'text')), /没能核对/);
  await assert.rejects(get(id), { code: 'ENOENT' });
  assert.match((await (await start()).begin('bash')).refused, /没有执行/);
  restore();
  await start();
  assert.equal((await get(id)).toString(), 'text');
  assert.deepEqual(await get((await names()).find(name => name.includes('保存前'))), first);
});

test('restart after the move never discards either save, even across a second restart', async t => {
  const { root, base, put, get, word, names, start } = await setup(t);
  const id = 'a.docx', first = word('原'), saved = word('手改'), later = word('又改');
  await put(id, first);
  const store = path.join(base, 'file-copies'), { fileCopies } = await load('file-copies');
  const { spawnSync } = require('node:child_process');
  const child = spawnSync(process.execPath, ['--input-type=module', '-e', `
    import { fileCopies } from '${pathToFileURL(path.join(__dirname, '../harness/workbench/file-copies.mjs')).href}';
    import fs from 'node:fs/promises';
    import { syncBuiltinESMExports } from 'node:module';
    import path from 'node:path';
    const [root, store, id, save] = process.argv.slice(1), file = path.join(root, id);
    const copies = fileCopies(root, store), move = fs.rename;
    await copies.take();
    await fs.writeFile(file, 'text');
    fs.rename = async (from, to) => {
      if (from !== file) return move(from, to);
      await fs.writeFile(file, Buffer.from(save, 'base64'));
      await move(from, to);
      process.exit(41);
    };
    syncBuiltinESMExports();
    await copies.settle();
  `, root, store, id, saved.toString('base64')], { timeout: 15000, encoding: 'utf8' });
  assert.equal(child.status, 41, child.stderr);
  const originalFiles = (await fs.readdir(store)).sort();
  const unlock = intercept(t, 'readFile', async (read, name, ...args) => {
    if (name === path.join(store, 'pending.json')) throw Object.assign(Error('locked'), { code: 'EACCES' });
    return read(name, ...args);
  });
  await assert.rejects(fileCopies(root, store).resume(), { code: 'EACCES' });
  assert.deepEqual((await fs.readdir(store)).sort(), originalFiles);
  unlock();
  assert.equal(await fileCopies(root, store).resume(), true);
  await put(id, later);
  await start();
  assert.deepEqual(await get(id), later);
  const present = await Promise.all((await names()).map(get));
  for (const wanted of [first, saved]) assert.ok(present.some(bytes => bytes.equals(wanted)));
  assert.equal(await fileCopies(root, store).resume(), false);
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
  const { begin, put, file, run } = await setup(t);
  await put('a.md', 'a'); await fs.chmod(file('a.md'), 0);
  assert.match((await begin('bash')).refused, /没有执行/);
  // A former copy cannot stand in for the person's newer, now unreadable save.
  await fs.chmod(file('a.md'), 0o600);
  await run('bash', {});
  await put('a.md', 'later'); await fs.chmod(file('a.md'), 0);
  assert.match((await begin('bash')).refused, /没有执行/);
});

test('a second interruption after linking a replacement leaves no private alias to a live file', async t => {
  const { root, base, file, put, get, start, word } = await setup(t);
  const id = 'a.docx', store = path.join(base, 'file-copies');
  await put(id, word('原文'));
  const child = require('node:child_process').spawnSync(process.execPath, ['--input-type=module', '-e', `
    import { fileCopies } from '${pathToFileURL(path.join(__dirname, '../harness/workbench/file-copies.mjs')).href}';
    import fs from 'node:fs/promises';
    import { syncBuiltinESMExports } from 'node:module';
    import path from 'node:path';
    const [root, store, id] = process.argv.slice(1), file = path.join(root, id);
    const copies = fileCopies(root, store), link = fs.link;
    await copies.take();
    await fs.writeFile(file, 'text');
    let publication = true;
    fs.link = async (from, to) => {
      if (to !== file) return link(from, to);
      if (publication) { publication = false; throw Object.assign(Error('busy'), { code: 'EBUSY' }); }
      await link(from, to);
      process.exit(42);
    };
    syncBuiltinESMExports();
    await copies.settle();
  `, root, store, id], { timeout: 15000, encoding: 'utf8' });
  assert.equal(child.status, 42, child.stderr);
  assert.equal((await get(id)).toString(), 'text');
  const later = word('新保存');
  await put(id, later);
  await start();
  assert.deepEqual(await get(id), later);
  const live = await fs.stat(file(id), { bigint:true });
  for (const name of await fs.readdir(store)) {
    const item = await fs.lstat(path.join(store, name), { bigint:true });
    assert.ok(!live.ino || live.dev !== item.dev || live.ino !== item.ino, name);
  }
});

test('a pre-link interruption and a late editor save leave both versions and allow the next tool', async t => {
  const { root, base, put, get, names, start, word } = await setup(t);
  const id = 'a.docx', store = path.join(base, 'file-copies'), first = word('原文'), last = word('又保存');
  await put(id, first);
  const child = require('node:child_process').spawnSync(process.execPath, ['--input-type=module', '-e', `
    import { fileCopies } from '${pathToFileURL(path.join(__dirname, '../harness/workbench/file-copies.mjs')).href}';
    import fs from 'node:fs/promises';
    import { syncBuiltinESMExports } from 'node:module';
    import path from 'node:path';
    const [root, store, id, content] = process.argv.slice(1), file = path.join(root, id);
    const copies = fileCopies(root, store), link = fs.link;
    await copies.take();
    await fs.writeFile(file, 'text');
    const editor = await fs.open(file, 'r+');
    let publication = true;
    fs.link = async (from, to) => {
      if (to !== file) return link(from, to);
      if (publication) { publication = false; throw Object.assign(Error('busy'), { code: 'EBUSY' }); }
      await editor.truncate(0);
      await editor.write(Buffer.from(content, 'base64'));
      await editor.close();
      process.exit(43);
    };
    syncBuiltinESMExports();
    await copies.settle();
  `, root, store, id, last.toString('base64')], { timeout: 15000, encoding: 'utf8' });
  assert.equal(child.status, 43, child.stderr);
  await start();
  const host = await start();
  assert.deepEqual(await get(id), last);
  const versions = await Promise.all((await names()).map(get));
  assert.ok(versions.some(content => content.equals(first)));
  assert.ok(versions.some(content => content.toString() === 'text'));
  await host.run('bash', {});
});
