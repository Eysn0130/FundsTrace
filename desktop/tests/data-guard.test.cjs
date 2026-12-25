const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');
const { emptyScratch } = require('../scratch.cjs');
const guardModule = import('../harness/workbench/data-guard.mjs');

const ALL = ['S-1-1-0', 'S-1-5-15', 'S-1-2-0', 'S-1-2-1', 'S-1-5-113', 'S-1-5-64-10'];
async function made({ groups = ALL, fail } = {}) {
  const { dataGuard } = await guardModule;
  const root = await fs.mkdtemp(path.join(os.tmpdir(), 'guard-'));
  const plans = [];
  const guard = dataGuard({ exe: 'guard.exe', userData: '/u', dataDir: '/u/data', scratch: '/t', speech: path.join(root, 'speech'),
    async call(args, input) {
      if (args[0] === 'groups') return groups.join('\r\n') + '\r\n';
      if (fail?.()) throw Error('agent-guard: this disk keeps no access lists');
      plans.push(input.trim().split('\n').map(line => line.split('\t')));
      return '';
    } });
  return { guard, plans, root };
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
  const { guard, plans } = await made();
  await guard.protect();
  assert.deepEqual(plans[0].slice(0, 3), [['app=S-1-5-15,S-1-5-1000', '/u'], ['app=S-1-5-15,S-1-5-1000;links', '/u/data'], ['app=S-1-5-15,S-1-5-1000;links', '/t']]);
  const host = await guard.enter('/u/one');
  const [file, args] = host.wrap('node.exe', ['cli.js', '--host']);
  assert.equal(file, 'guard.exe');
  assert.deepEqual([args[0], ...args.slice(2)], ['run', '--', 'node.exe', 'cli.js', '--host']);
  const off = args[1].split(','), [[policy, home]] = plans.at(-1);
  assert.equal(off[0], 'S-1-5-15'); assert.equal(home, '/u/one');
  assert.ok(/host=([^;]+)/.exec(policy)[1].split(',').every(sid => !off.includes(sid)));
  await host.leave(); await host.leave();
  assert.deepEqual(plans.at(-1)[0], ['app=S-1-5-15,S-1-5-1000', '/u/one']);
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

test('without the protection no Host starts; a later try may succeed', async () => {
  let broken = true;
  const { guard } = await made({ fail: () => broken });
  await assert.rejects(guard.protect(), { code: 'data_unprotected' });
  await assert.rejects(guard.enter('/u/one'), { code: 'data_unprotected' });
  broken = false;
  await guard.enter('/u/one');
  await assert.rejects((await made({ groups: ['S-1-1-0'] })).guard.protect(), { code: 'data_unprotected' });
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
