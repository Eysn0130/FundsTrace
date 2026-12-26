const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');
const { emptyScratch } = require('../scratch.cjs');
const guardModule = import('../harness/workbench/data-guard.mjs');

const ALL = ['S-1-1-0', 'S-1-5-15', 'S-1-2-0', 'S-1-2-1', 'S-1-5-113', 'S-1-5-64-10'];
async function made({ groups = ALL, fail, held = () => '', dataDir = '/u/data', cases, stamped = () => '' } = {}) {
  const { dataGuard } = await guardModule;
  const root = await fs.mkdtemp(path.join(os.tmpdir(), 'guard-'));
  const plans = [], emptied = [];
  const guard = dataGuard({ exe: 'guard.exe', userData: '/u', dataDir, cases, empty: async folder => { emptied.push(folder); }, scratch: '/u/t', speech: path.join(root, 'speech'),
    async call(args, input) {
      if (args[0] === 'groups') return groups.join('\r\n') + '\r\n';
      if (args[0] === 'held') return held();
      if (fail?.(input)) throw Error('agent-guard: this disk keeps no access lists');
      const said = stamped(input);
      plans.push(input.trim().split('\n').map(line => line.split('\t')));
      return said;
    } });
  return { guard, plans, root, emptied };
}

test('no case Host may have all the groups another case folder asks for', async () => {
  const { caseSlots } = await guardModule;
  for (const [count, expected] of [[1, 1], [2, 2], [3, 3], [4, 6], [5, 10]]) {
    const spare = Array.from({ length: count }, (_, index) => 'g' + index), slots = caseSlots(spare);
    assert.equal(slots.length, expected);
    for (const a of slots) for (const b of slots) assert.equal(b.on.every(sid => !a.off.includes(sid)), a === b);
  }
  assert.deepEqual(caseSlots([]), []);
});

test('the data is stamped before any Host, and a case folder opens only while its Host runs', async () => {
  const { guard, plans, emptied } = await made();
  await guard.openScratch();
  await guard.protect();
  assert.deepEqual(emptied, ['/u/t'], 'the temporary folder is prepared once, before the data service starts');
  assert.deepEqual(plans[0], [['app=S-1-5-15,S-1-5-1000;links', '/u/t']]);
  assert.deepEqual(plans[1].slice(0, 2), [['app=S-1-5-15,S-1-5-1000;skip=data,t', '/u'], ['app=S-1-5-15,S-1-5-1000;links', '/u/data']]);
  const elsewhere = await made({ dataDir: '/moved/data' });
  await elsewhere.guard.protect();
  assert.deepEqual(elsewhere.plans[1].slice(0, 2), [['app=S-1-5-15,S-1-5-1000;skip=t', '/u'], ['app=S-1-5-15,S-1-5-1000;links', '/moved/data']]);
  const host = await guard.enter('/u/one');
  const [file, args] = host.wrap('node.exe', ['cli.js', '--host']);
  assert.equal(file, 'guard.exe');
  assert.deepEqual([args[0], ...args.slice(2)], ['run', '--', 'node.exe', 'cli.js', '--host']);
  const off = args[1].split(','), [[policy, home]] = plans.at(-1);
  assert.equal(off[0], 'S-1-5-15'); assert.equal(home, '/u/one');
  assert.ok(/host=([^;]+)/.exec(policy)[1].split(',').every(sid => !off.includes(sid)));
  await host.leave(); await host.leave();
  assert.match(plans.at(-1)[0].join(' '), /^app=S-1-5-15,S-1-5-1000;case=\S+ \/u\/one$/);
});

test('no folder is shared when every slot is taken, and a closed case gives its slot back', async () => {
  const { guard } = await made();
  const open = [];
  for (let index = 0; index < 6; index++) open.push(await guard.enter('/u/' + index));
  assert.equal(new Set(open.map(host => host.wrap('', [])[1][1])).size, 6);
  await assert.rejects(guard.enter('/u/6'), { code: 'too_many_cases' });
  await open[2].leave();
  await guard.enter('/u/6');
  // 终端 lacks every group a case folder could ask for.
  assert.equal((await guard.outside('/u/t-1')).wrap('', [])[1][1], 'S-1-5-15,S-1-2-0,S-1-2-1,S-1-5-113,S-1-5-64-10');
});

test('a program left over from a closed case, and a folder that did not close, keep their slot', async () => {
  let left = '', stuck = false;
  const { guard } = await made({ held: () => left, fail: input => stuck && /S-1-5-1000;case=\S+\t\/u\/one/.test(input) });
  const first = await guard.enter('/u/one'), off = first.wrap('', [])[1][1].split(',');
  left = ALL.filter(sid => !off.includes(sid)).join(',') + '\r\n';
  await first.leave();
  for (let index = 0; index < 5; index++) assert.notEqual((await guard.enter('/u/' + index)).wrap('', [])[1][1], off.join(','));
  await assert.rejects(guard.enter('/u/6'), { code: 'too_many_cases' });
  left = '';
  const again = await guard.enter('/u/one');
  assert.equal(again.wrap('', [])[1][1], off.join(','), 'free once the program has ended');
  stuck = true;
  await assert.rejects(again.leave());
  stuck = false;
  await assert.rejects(guard.enter('/u/7'), { code: 'too_many_cases' });
});

test('every tool of a case asks the share guard first', async () => {
  const { apply } = await import('../harness/workbench/share-guard.mjs');
  let hook;
  apply({ on: (name, handler, options) => { assert.equal(name, 'tools/pre-execute'); assert.equal(options.prepend, true); hook = handler; } });
  assert.equal(hook({ name: 'read', arguments: { file_path: '\\\\localhost\\C$\\a' } }, () => 'ran').kind, 'deny');
  assert.equal(hook({ name: 'read', arguments: { file_path: 'a.md' } }, () => 'ran'), 'ran');
});

test('without the protection no Host starts; a later try may succeed', async () => {
  let broken = true;
  const { guard } = await made({ fail: () => broken });
  await assert.rejects(guard.protect(), { code: 'data_unprotected' });
  await assert.rejects(guard.enter('/u/one'), { code: 'data_unprotected' });
  broken = false;
  await guard.enter('/u/one');
  await assert.rejects((await made({ groups: ['S-1-1-0'] })).guard.protect(), { code: 'data_unprotected' });
});

test('a case that holds what cannot be protected stays off alone, and names where it was set apart', async () => {
  let there = true;
  const place = 'C:\\U\\cases-v2\\one\\K3J9X2QM.!7T\\0\\只读 文件夹', { guard, plans } = await made({ cases: '/u/work/cases-v2', stamped: input =>
    there && /cases=|cases-v2\/one\n/.test(input) ? `9\t0\r\napart\tC:\\U\\cases-v2\\one\t${place}\r\n3\t0\r\n` : '9\t0\r\n' });
  await guard.protect();
  assert.match(plans[1][0][0], /^app=S-1-5-15,S-1-5-1000;skip=data,t;cases=[0-9A-Z]{8}\.![0-9A-Z]{2}:work\\cases-v2$/);
  // However often it is tried, it takes no other case's place.
  for (let turn = 0; turn < 9; turn++) await assert.rejects(guard.enter('/u/work/cases-v2/one'), error => {
    assert.equal(error.code, 'data_unprotected'); assert.ok(error.advice.startsWith(`“${place}”不能设置访问保护，请把它移到`)); return !/K3J9|只读/.test(error.message); });
  const [closed] = plans.at(-1)[0]; assert.match(closed, /;case=/); assert.doesNotMatch(closed, /host=/);
  for (let index = 0; index < 6; index++) await guard.enter('/u/work/cases-v2/' + index);
  there = false;
  await assert.rejects(guard.enter('/u/work/cases-v2/one'), { code: 'too_many_cases' });
  const names = plans.flat().map(([policy]) => /case=(.*)$/.exec(policy)?.[1]).filter(Boolean);
  assert.equal(new Set(names).size, names.length, 'a new secret each time');
});

test('no failure carries a path in its message, which goes to the log', async () => {
  let broken = false;
  const { guard } = await made({ stamped: () => { if (broken) throw Error('at\tC:\\U\\cases-v2\\t-1\\K3J9X2QM.!7T\nagent-guard: Opening a protected file failed (0xC0000043)'); return ''; } });
  const host = await guard.enter('/u/one'); broken = true;
  for (const start of [() => guard.outside('/u/t-1'), () => host.leave(), () => guard.enter('/u/two'), () => guard.shared()]) await assert.rejects(start(), error => error.code === 'data_unprotected' && !/K3J9|cases-v2/.test(error.message));
});

test('one thing in a case that cannot be protected is named, for the user and not for the log', async () => {
  const { unprotected } = await guardModule, place = 'C:\\U\\agent-workbench\\cases-v2\\c-1\\workspace\\只读 文件夹';
  const error = unprotected(`at\t${place}\r\nagent-guard: Opening a protected file failed (0xC0000022)`);
  assert.equal(error.code, 'data_unprotected'); assert.match(error.advice, /只读 文件夹”不能设置访问保护，请把它移到/); assert.doesNotMatch(error.message, /只读|workspace/); assert.match(error.message, /0xC0000022/);
  assert.match(unprotected(`at\t${place}\nagent-guard: failed (0xC0000043)`).advice, /正在被其他程序使用/);
  assert.match(unprotected(`at\t${place}\nagent-guard: Replacing a file of another account failed (0xC0000022)`).advice, /正在被其他程序使用/);
  // The app's own files are nothing the user should move.
  const own = unprotected('at\tC:\\U\\Local State\nagent-guard: failed (0xC0000022)');
  assert.equal(own.advice, undefined); assert.doesNotMatch(own.message, /Local State/);
});

test('file tools may not come back to this computer over the network', async () => {
  const { outsideObjection } = await guardModule;
  const names = new Set(['localhost', '.', 'this-pc', '192.168.1.5', 'fe80::1', 'fe80--1.ipv6-literal.net']);
  const said = value => outsideObjection({ arguments: { file_path: value } }, { names });
  for (const back of ['\\\\localhost\\C$\\a.csv', '//LOCALHOST/c$/a', '\\\\127.0.0.1\\C$\\a', '\\\\127.1\\C$\\a', '\\\\?\\UNC\\localhost\\C$\\a', '\\\\.\\UNC\\this-pc\\C$\\a',
    '\\\\This-PC\\Users\\a', '\\\\192.168.1.5\\C$\\a', '\\\\localhost.\\C$\\a', '\\\\localhost@80\\C$\\a', '\\\\0--1.ipv6-literal.net\\C$\\a', '\\\\--1.ipv6-literal.net\\C$\\a', 'file://localhost/C$/a',
    '*** Update File: \\\\localhost\\C$\\a']) assert.ok(said(back), back);
  for (const fine of ['notes.md', 'C:\\Users\\a\\b.csv', '\\\\nas\\cases\\a.csv', '\\\\?\\C:\\a', 'https://example.com/a', 'http://localhost:3000/a', 'http://localhost/a', '// a comment', 'see //127 a/b', '//localhost']) assert.equal(said(fine), null, fine);
  assert.equal(outsideObjection({}, { names }), null);
});

test('the temporary folder is emptied, and a link in its place is refused', async () => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), 'scratch-')), folder = path.join(root, 't');
  await fs.mkdir(path.join(folder, 'left', 'over'), { recursive: true });
  await emptyScratch(folder);
  assert.deepEqual(await fs.readdir(folder), []);
  await fs.rm(folder, { recursive: true });
  await fs.mkdir(path.join(root, 'elsewhere')); await fs.writeFile(path.join(root, 'elsewhere', 'kept'), '');
  await fs.symlink(path.join(root, 'elsewhere'), folder, 'junction');
  await assert.rejects(emptyScratch(folder));
  assert.deepEqual(await fs.readdir(path.join(root, 'elsewhere')), ['kept']);
  await fs.rm(root, { recursive: true });
});
