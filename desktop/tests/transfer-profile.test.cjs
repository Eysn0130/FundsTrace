'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const { EventEmitter } = require('node:events');
const { createTransferProfile } = require('../transfer-profile.cjs');
const { createTransferHost } = require('../file-transfer.cjs');

const system = {
  cpus: () => Array(8).fill({ model: 'Apple M4' }),
  totalmem: () => 16 * 1024 ** 3,
  release: () => '6.10.15-local',
};
const options = { platform: 'linux', arch: 'x64', system, systemVersion: () => null };
async function temporaryDirectory(t) {
  const dir = await fs.mkdtemp(path.join(__dirname, 'profile-test-'));
  t.after(() => fs.rm(dir, { recursive: true, force: true }));
  return dir;
}

test('userData holds a single random installation ID across calls and launches, never hardware data', async t => {
  const directory = await temporaryDirectory(t);
  const profile = createTransferProfile({ ...options, directory });
  assert.deepEqual(await fs.readdir(directory), []);
  const [first, again] = await Promise.all([profile(), profile()]);
  assert.equal(first.ok, true);
  assert.match(first.id, /^[0-9a-f]{24}$/);
  assert.deepEqual(again, first);
  assert.deepEqual(await fs.readdir(directory), ['transfer-profile-id.v1']);
  const file = path.join(directory, 'transfer-profile-id.v1');
  assert.equal(await fs.readFile(file, 'utf8'), first.id);
  if (process.platform !== 'win32') assert.equal((await fs.stat(file)).mode & 0o077, 0);
  const restarted = await createTransferProfile({ ...options, directory })();
  assert.deepEqual(restarted, first);
  const memory = createTransferProfile({ ...options, directory: null });
  assert.equal((await memory()).id, (await memory()).id);
  assert.notEqual((await memory()).id, first.id);
  assert.notEqual((await memory()).id, (await createTransferProfile(options)()).id);
});

test('unrecognized installation files and symbolic links do not get read as IDs, replaced or disclosed', async t => {
  const directory = await temporaryDirectory(t);
  const file = path.join(directory, 'transfer-profile-id.v1');
  await fs.writeFile(file, 'X'.repeat(24));
  const profile = createTransferProfile({ ...options, directory });
  const failure = await profile();
  assert.equal(failure.code, 'UNAVAILABLE');
  assert.ok(!JSON.stringify(failure).includes(directory));
  assert.equal(await fs.readFile(file, 'utf8'), 'X'.repeat(24));
  await fs.unlink(file);
  if (process.platform !== 'win32') {
    const target = path.join(directory, 'internal-test');
    await fs.writeFile(target, 'a'.repeat(24));
    await fs.symlink(target, file);
    assert.deepEqual(await profile(), failure);
    assert.equal(await fs.readFile(target, 'utf8'), 'a'.repeat(24));
    await fs.unlink(file);
  }
  assert.equal((await profile()).ok, true);
});

test('only the requested numeric fields and compact CPU family leave Main; unknown Mac chassis stays unknown', async () => {
  for (const [stdout, kind] of [['MacBookPro18,3\n', 2], ['Macmini9,1', 1], ['Mac16,99', 0], ['unexpected /private', 0]]) {
    const calls = [];
    const profile = createTransferProfile({
      ...options, platform: 'darwin', arch: 'arm64', systemVersion: () => '15.4.1',
      run: async (...args) => { calls.push(args); return { stdout }; },
    });
    const data = await profile();
    assert.deepEqual(data, { ok: true, id: data.id, os: 1, major: 15, minor: 4, build: 1, arch: 2,
      threads: 8, ramUnits: 256, kind, cpu: 'Apple M4' });
    await profile();
    assert.equal(calls.length, stdout==='Mac16,99' ? 2 : 1);
    const [program, args, config] = calls[0];
    assert.equal(program, '/usr/sbin/sysctl');
    assert.deepEqual(args, ['-n', 'hw.model']);
    assert.deepEqual(config.env, {});
    assert.equal(config.shell, false);
    assert.ok(config.timeout > 0 && config.timeout <= 3000);
  }
});

test('Windows asks only for chassis types; ambiguous, failed and unavailable probes stay unknown', async () => {
  for (const [stdout, kind] of [['9,10\r\n', 2], ['3', 1], ['3,10', 0], ['0', 0], [null, 0]]) {
    const calls = [];
    const profile = createTransferProfile({
      ...options, platform: 'win32', windowsRoot: 'C:\\Windows', systemVersion: () => '10.0.22631',
      system: { ...system, cpus: () => [{ model: '13th Gen Intel(R) Core(TM) i7-14700K' }] },
      run: async (...args) => { calls.push(args); if (!stdout) throw Error('private'); return { stdout }; },
    });
    const data = await profile();
    assert.deepEqual(data, { ok: true, id: data.id, os: 2, major: 10, minor: 0, build: 22631, arch: 1,
      threads: 1, ramUnits: 256, kind, cpu: 'i7-14700K' });
    const [program, args, config] = calls[0];
    assert.equal(program, 'C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe');
    assert.match(args.at(-1), /SELECT ChassisTypes FROM Win32_SystemEnclosure/);
    assert.doesNotMatch(args.at(-1), /Serial|UUID|Name|Manufacturer|Product/i);
    assert.equal(config.shell, false);
    assert.equal(config.windowsHide, true);
    assert.deepEqual(Object.keys(config.env).sort(), ['PSModulePath', 'SystemRoot', 'WINDIR']);
  }
});

test('CPU summaries are allow-listed and bounded; version, memory and thread fields cannot overflow', async () => {
  for (const [model, cpu] of [['AMD Ryzen 7 7840HS Processor', 'R7 7840HS'], ['Intel(R) Core(TM) Ultra 7 155H', 'Ultra7 155H'],
    ['Apple M4 Pro', 'M4 Pro'], ['Serial: secret-data /Users/example', ''], ['name1234', '']]) {
    const data = await createTransferProfile({
      ...options, arch: 'ia32', systemVersion: () => '600.700.90000',
      system: { ...system, totalmem: () => 8 * 1024 ** 4, cpus: () => Array(300).fill({ model }) },
    })();
    assert.match(data.cpu, /^[A-Za-z0-9 +-]{0,11}$/);
    assert.deepEqual(data, { ok: true, id: data.id, os: 3, major: 255, minor: 255, build: 65535,
      arch: 3, threads: 255, ramUnits: 65535, kind: 0, cpu });
  }
  const data = await createTransferProfile({
    ...options, arch: 'riscv', platform: 'other',
    system: { ...system, totalmem: () => 96 * 1024 ** 2, cpus: () => [] },
  })();
  assert.deepEqual(data, { ok: true, id: data.id, os: 0, major: 6, minor: 10, build: 15,
    arch: 0, threads: 0, ramUnits: 2, kind: 0, cpu: '' });
});

test('profile needs no upload key, takes no arguments and cannot return to a stale transfer page', async () => {
  const page = 'http://127.0.0.1:54321/?page=transfer';
  const contents = Object.assign(new EventEmitter(), { mainFrame: { url: page }, getURL() { return this.mainFrame.url; } });
  const event = { sender: contents, senderFrame: contents.mainFrame };
  const gate = Promise.withResolvers();
  let calls = 0;
  const host = createTransferHost({ uploadKey: '', allowed: () => true, profile: () => { calls++; return gate.promise; } });
  host.watch(contents);
  assert.equal((await host.handle(event, 'profile', { path: '/tmp/other' })).code, 'INVALID');
  assert.equal(calls, 0);
  const pending = host.handle(event, 'profile');
  contents.mainFrame.url = page + '&case_id=2';
  contents.emit('did-navigate-in-page', {}, contents.mainFrame.url, true);
  gate.resolve({ ok: true, id: 'a'.repeat(24) });
  assert.equal((await pending).code, 'DENIED');
  assert.deepEqual(await host.handle(event, 'profile'), await gate.promise);
  assert.deepEqual(await host.handle(event, 'status'), { ok: true, state: 'idle' });
  assert.equal((await host.handle(event, 'ready')).code, 'UNCONFIGURED');
  await host.dispose();
});

test('shared Apple model families use the internal battery signal with a bounded fallback', async () => {
  for(const [power,expected] of [["Now drawing from 'AC Power'\n",1],
    ["Now drawing from 'AC Power'\n -InternalBattery-0  95%",2],['',0]]) {
    const profile = createTransferProfile({...options, platform:'darwin',run:async (cmd,args) => {
      if (cmd==='/usr/sbin/sysctl') return {stdout:'Mac16,10'};
      assert.equal(cmd,'/usr/bin/pmset');
      assert.deepEqual(args,['-g','batt']);
      return {stdout:power};
    }});
    const data=await profile();
    assert.equal(data.kind,expected);
    assert.equal(JSON.stringify(data).includes('Battery'),false);
  }
});
