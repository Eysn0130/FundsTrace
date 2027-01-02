'use strict';
// Synthetic case, real guard hooks and on-disk recovery records. No Host or model.
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {createHash, randomUUID} = require('node:crypto');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');

const hash = bytes => createHash('sha256').update(bytes).digest('hex');
const pending = async dir => (await fs.readdir(dir)).filter(name => name.startsWith('pending-')).sort();

async function setup(t) {
  const {mountFileGuard} = await import('../harness/workbench/file-guard.mjs');
  const {buildDocx} = await import('../harness/workbench/office-build.mjs');
  const word = text => buildDocx([{kind:'text', text}]), original = word('原有内容');
  const base = await fs.realpath(await fs.mkdtemp(path.join(os.tmpdir(), 'ft-editor-')));
  t.after(() => fs.rm(base, {recursive:true, force:true}));
  const root = path.join(base, 'workspace'), store = path.join(base, 'file-copies');
  await fs.mkdir(root);
  const file = id => path.join(root, id), jobs = [];
  const agents = ['main', 'other', 'child'].map(id => ({
    session:{id, header:{cwd:root, origin:id === 'child' ? 'subagent' : 'user'}, deriveMessages:() => []}
  }));

  async function mount() {
    const hooks = {};
    await mountFileGuard({on:(name, fn) => { hooks[name] = fn; }, get:name => name === 'jobs' ? {list:() => jobs} : null, agents:{list:() => agents}},
      {root, store, isAgentLoopRequest:() => true});
    async function change(ids, bytes, agent = agents[0]) {
      for (const id of ids) await fs.writeFile(file(id), original);
      const exec = {name:'synthetic', arguments:{}, agent};
      assert.equal((await hooks['tools/pre-execute'](exec, async () => ({kind:'allow'}))).kind, 'allow');
      for (const id of ids) await fs.writeFile(file(id), bytes);
      const post = await hooks['tools/post-execute'](exec, {content:[]}, async () => ({kind:'accept'}));
      return post.content[0].text;
    }
    async function repair(ids, agent) {
      assert.match(await change(ids, 'not a document', agent), /已恢复/);
      for (const id of ids) assert.deepEqual(await fs.readFile(file(id)), original);
      const dirs = new Map();
      for (const name of await fs.readdir(store)) if (name.startsWith('restore-')) {
        const dir = path.join(store, name);
        const {id} = JSON.parse(await fs.readFile(path.join(dir, 'plan.json'), 'utf8'));
        dirs.set(id, dir);
      }
      return ids.map(id => dirs.get(id));
    }
    const stream = (sessionId = 'main') => hooks['llm/stream']({sessionId}, async function* () {
      yield {type:'finish', reason:{kind:'stop'}};
    });
    async function answer(cancelAt, sessionId) {
      let text = '';
      for await (const chunk of stream(sessionId)) {
        if (chunk.type === 'text-delta') text += chunk.text;
        if (chunk.type === cancelAt) return text;
      }
      assert.equal(cancelAt, undefined, 'expected the program to emit ' + cancelAt);
      return text;
    }
    return {repair, change, answer, stream};
  }
  return {mount, file, store, root, word, original, agents, jobs};
}

// Save to the displaced inode after the move, including on systems that lock
// a document while it is open. The visible sibling is now the person's file.
for (const index of ['plan.json', 'result.json']) for (const fault of ['missing', 'corrupt']) {
  test('two editor saves wait for a ' + fault + ' ' + index + ' without blocking another document', async t => {
    const {mount, file, root, word, original} = await setup(t);
    const initial = await mount(), ids = ['甲.docx', '乙.docx'];
    const [dir, other] = await initial.repair(ids);
    assert.match(await initial.answer(), /已恢复/);
    const first = word('后续甲一'), second = word('后续甲二'), edit = word('用户另改'), independent = word('后续乙');
    await fs.writeFile(path.join(dir, 'displaced'), first);
    const interrupted = await initial.answer('text-delta');
    const [old] = (await fs.readdir(root)).filter(name => name.includes('另次保存'));
    assert.ok(old && interrupted.includes(old));
    assert.deepEqual(await fs.readFile(file(old)), first);
    await fs.writeFile(file(old), edit);
    await fs.writeFile(path.join(dir, 'displaced'), second);
    await fs.writeFile(path.join(other, 'displaced'), independent);
    const record = path.join(dir, index), intact = await fs.readFile(record);
    if (fault === 'missing') await fs.unlink(record);
    else await fs.writeFile(record, '{"id":"不应显示.docx",');

    const retry = await mount();
    const warning = await retry.answer();
    assert.match(warning, /未能核对.*保留恢复记录/);
    assert.doesNotMatch(warning, /甲|不应显示|file-copies|restore-|pending-|displaced|后续/);
    const visible = await fs.readdir(root);
    assert.equal(visible.length, 4);
    const healthy = visible.find(name => name.startsWith('乙（另次保存'));
    assert.ok(healthy && warning.includes(healthy));
    assert.deepEqual(await fs.readFile(file(healthy)), independent);
    assert.deepEqual(await fs.readFile(file(old)), edit);
    assert.deepEqual(await fs.readFile(path.join(dir, 'pending-' + hash(first))), first);
    assert.deepEqual(await fs.readFile(path.join(dir, 'displaced')), second);
    assert.deepEqual(await pending(other), []);
    const still = await retry.answer();
    assert.match(still, /未能核对/);
    assert.doesNotMatch(still, /另次保存|甲|乙/);

    // Repair the index while this guard is still mounted. Cancel once more,
    // then let the next host actually finish the answer.
    await fs.writeFile(record, intact);
    const partial = await retry.answer('text-delta');
    assert.deepEqual(await pending(dir), [first, second].map(bytes => 'pending-' + hash(bytes)).sort());
    const reopened = await mount(), delivered = await reopened.answer();
    const names = await fs.readdir(root);
    assert.equal(names.length, 6);
    for (const text of [partial, delivered]) {
      assert.doesNotMatch(text, /未能核对|乙|file-copies|pending-|displaced/);
      assert.ok(!text.includes(old));
      const mentioned = names.filter(n => n.includes('另次保存') && text.includes(n));
      assert.equal(mentioned.length, 2);
      const copies = await Promise.all(mentioned.map(n => fs.readFile(file(n))));
      for (const expected of [first, second]) assert.equal(copies.filter(b => b.equals(expected)).length, 1);
    }
    for (const id of ids) assert.deepEqual(await fs.readFile(file(id)), original);
    assert.deepEqual(await fs.readFile(file(old)), edit);
    assert.deepEqual(await fs.readFile(file(healthy)), independent);
    assert.deepEqual(await pending(dir), []);
    assert.equal(await reopened.answer(), '');
    assert.equal(await (await mount()).answer(), '');
    assert.deepEqual((await fs.readdir(root)).sort(), names.sort());
  });
}

test('empty and abandoned preparations do not announce an editor save', async t => {
  const {mount, root, store} = await setup(t);
  for (const files of [[], ['ready'], ['plan.json', 'ready', 'staging.partial']]) {
    const dir = path.join(store, 'restore-' + randomUUID());
    await fs.mkdir(dir, {recursive:true});
    for (const name of files) await fs.writeFile(path.join(dir, name), 'incomplete');
  }
  const guard = await mount();
  assert.equal(await guard.answer(), '');
  assert.equal(await (await mount()).answer(), '');
  assert.deepEqual(await fs.readdir(root), []);
});

test('a retained save alone is evidence, never a destination', async t => {
  const {mount, root, store, word} = await setup(t);
  const dir = path.join(store, 'restore-' + randomUUID()), bytes = word('尚无回执');
  await fs.mkdir(dir, {recursive:true});
  const retained = path.join(dir, 'pending-' + hash(bytes));
  await fs.writeFile(retained, bytes);
  const guard = await mount();
  const text = await guard.answer();
  assert.match(text, /未能核对/);
  assert.doesNotMatch(text, /另次保存|file-copies|pending-|尚无回执|[a-f0-9]{12}/);
  assert.deepEqual(await fs.readdir(root), []);
  assert.deepEqual(await fs.readFile(retained), bytes);
});

test('a mounted guard rechecks the journal before republishing a changed sibling', async t => {
  const {mount, root, file, word} = await setup(t);
  const guard = await mount(), [dir] = await guard.repair(['报告.docx']);
  await guard.answer();
  const saved = word('后来保存'), edit = word('另行修改');
  await fs.writeFile(path.join(dir, 'displaced'), saved);
  await guard.answer('text-delta');
  const old = (await fs.readdir(root)).find(name => name.includes('另次保存'));
  await fs.writeFile(file(old), edit);
  for (const [name, change] of [['plan.json', {id:'不应显示.docx'}], ['result.json', {final:'0'.repeat(64)}]]) {
    const record = path.join(dir, name), intact = await fs.readFile(record);
    await fs.writeFile(record, JSON.stringify({...JSON.parse(intact), ...change}));
    const notice = await guard.answer();
    assert.match(notice, /未能核对/);
    assert.doesNotMatch(notice, /另次保存|报告|不应显示/);
    assert.equal((await fs.readdir(root)).length, 2);
    assert.deepEqual(await fs.readFile(path.join(dir, 'pending-' + hash(saved))), saved);
    await fs.writeFile(record, intact);
  }
  const notice = await guard.answer();
  const next = (await fs.readdir(root)).find(name => name.includes('另次保存') && name !== old);
  assert.ok(next && notice.includes(next));
  assert.deepEqual(await fs.readFile(file(next)), saved);
  assert.deepEqual(await fs.readFile(file(old)), edit);
  assert.equal(await (await mount()).answer(), '');
});

test('a displaced save needs matching records even before the first receipt', async t => {
  const {mount, root, file, word} = await setup(t);
  const first = await mount(), [dir] = await first.repair(['草稿.docx']);
  await first.answer();
  const saved = word('第一次迟到的保存');
  await fs.writeFile(path.join(dir, 'displaced'), saved);
  const plan = path.join(dir, 'plan.json'), result = path.join(dir, 'result.json');
  const intent = await fs.readFile(plan), completed = await fs.readFile(result);
  for (const [record, bytes] of [
    [result, null],
    [result, JSON.stringify({final:'0'.repeat(64)})],
    [plan, JSON.stringify({...JSON.parse(intent), id:'不应显示.docx'})]
  ]) {
    if (bytes === null) await fs.unlink(record);
    else await fs.writeFile(record, bytes);
    const notice = await (await mount()).answer();
    assert.match(notice, /未能核对/);
    assert.doesNotMatch(notice, /另次保存|草稿|不应显示/);
    assert.deepEqual(await fs.readdir(root), ['草稿.docx']);
    assert.deepEqual(await fs.readFile(path.join(dir, 'displaced')), saved);
    await fs.writeFile(record, record === plan ? intent : completed);
  }
  const text = await (await mount()).answer();
  const copy = (await fs.readdir(root)).find(name => name.startsWith('草稿（另次保存'));
  assert.ok(copy && text.includes(copy));
  assert.deepEqual(await fs.readFile(file(copy)), saved);
  assert.equal(await (await mount()).answer(), '');
});

test('a complete older journal still recovers a late save without replaying an old restore', async t => {
  const {mount, root, file, word} = await setup(t);
  const first = await mount(), [dir] = await first.repair(['旧稿.docx']);
  const plan = path.join(dir, 'plan.json'), result = path.join(dir, 'result.json');
  const {token, id, content, judged, copy, restore, why, refused} = JSON.parse(await fs.readFile(plan));
  const {live, final, restored, extra} = JSON.parse(await fs.readFile(result));
  await fs.writeFile(plan, JSON.stringify({token, id, content, judged, copy, restore, why, refused}));
  await fs.writeFile(result, JSON.stringify({live, final, restored, copy:refused, extra}));
  const saved = word('旧版后来保存');
  await fs.writeFile(path.join(dir, 'displaced'), saved);
  const text = await (await mount()).answer();
  assert.doesNotMatch(text, /未能核对|已恢复/);
  const name = (await fs.readdir(root)).find(n => n.includes('另次保存'));
  assert.ok(name && text.includes(name));
  assert.deepEqual(await fs.readFile(file(name)), saved);
  assert.equal(await (await mount()).answer(), '');
});

test('an interrupted restore notice is claimed once, in the right session, without losing new notices', async t => {
  const {mount, agents} = await setup(t);
  const {repair, answer, stream} = await mount();
  await repair(['原稿.docx']);
  const held = stream();
  assert.equal((await held.next()).value.type, 'block-start');
  assert.equal(await answer(), '', 'no duplicate while the other stream holds the notice');
  await repair(['新稿.docx']);
  await held.return();
  assert.equal(await answer(undefined, 'other'), '');
  await repair(['子任务.docx'], agents[2]);
  assert.equal(await answer(undefined, 'child'), '');
  const partial = await answer('text-delta');
  for (const id of ['原稿', '新稿', '子任务']) assert.match(partial, new RegExp(id + '\\.docx .*已恢复'));
  assert.equal(await answer('block-end'), partial);
  assert.equal(await answer(), partial);
  assert.equal(await answer(), '');
});

test('an ordinary restore interrupted before receipt can finish in the same session after remount', async t => {
  const {mount, file, original} = await setup(t);
  const first = await mount();
  await first.repair(['中断.docx']);
  const sent = await first.answer('text-delta');
  assert.match(sent, /中断\.docx .*已恢复/);
  const retry = await mount();
  assert.equal(await retry.answer(undefined, 'other'), '');
  assert.equal(await retry.answer('block-start'), '');
  const again = await mount();
  assert.equal(await again.answer(), sent);
  assert.deepEqual(await fs.readFile(file('中断.docx')), original);
  assert.equal(await again.answer(), '');
  assert.equal(await (await mount()).answer(), '');
});

test('a background job delays collecting editor writes but not a completed restore notice', async t => {
  const {mount, jobs, word, root} = await setup(t);
  const guard = await mount(), [dir] = await guard.repair(['文档.docx']);
  jobs.push({status:'running'});
  await fs.writeFile(path.join(dir, 'displaced'), word('编辑器保存'));
  const notice = await guard.answer();
  assert.match(notice, /已恢复/);
  assert.doesNotMatch(notice, /另次保存/);
  assert.deepEqual(await fs.readdir(root), ['文档.docx']);
  jobs.pop();
  const later = await guard.answer();
  assert.match(later, /另次保存/);
  assert.doesNotMatch(later, /已恢复/);
  assert.equal(await (await mount()).answer(), '');
});

test('canceling a note about a previous version keeps its place ahead of later changes', async t => {
  const {mount, word} = await setup(t);
  const {change, answer, stream} = await mount();
  assert.match(await change(['前.docx'], word('修订一')), /保存前/);
  const held = stream();
  assert.equal((await held.next()).value.type, 'block-start');
  assert.equal(await answer(), '');
  assert.match(await change(['后.docx'], word('修订二')), /保存前/);
  await held.return();
  const text = await answer('text-delta');
  assert.match(text, /前\.docx .*保存前.*\n后\.docx .*保存前/);
  assert.equal(await answer(), text);
  assert.equal(await answer(), '');
});
