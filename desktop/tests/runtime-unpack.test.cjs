'use strict';

// The Harness archive's background unpack: receipt, folder name, progress, full check on unpack, quick check on
// reuse, damaged or partial trees unpacked again, two failures then a stated reason, old versions cleaned, long paths. A synthetic
// archive and the host's tar stand in for the reviewed stage and Windows tar.exe (the installer lifecycle runs the
// real ones).
const test = require('node:test');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const { runtimeUnpack, unpackRoot, REASONS } = require('../runtime-unpack.cjs');

const TAR = ['/usr/bin/tar', '/bin/tar'].find(file => fs.existsSync(file));
const ID = '0123abcd';

function fixture(t, { files = 40, id = ID, deepest } = {}) {
  const base = fs.mkdtempSync(path.join(os.tmpdir(), 'ft-unpack-'));
  t.after(() => fs.rmSync(base, { recursive: true, force: true }));
  const tree = path.join(base, 'tree'), resources = path.join(base, 'resources'), root = path.join(base, 'local', 'r');
  fs.mkdirSync(path.join(tree, 'node_modules', 'pkg'), { recursive: true });
  for (let i = 0; i < files; i++) fs.writeFileSync(path.join(tree, 'node_modules', 'pkg', `f${i}.js`), `module.exports = ${i}\n`);
  fs.mkdirSync(resources);
  const archive = path.join(resources, 'harness-runtime.tar');
  execFileSync(TAR, ['-cf', archive, '-C', tree, '.']);
  const bytes = fs.readFileSync(archive);
  const receipt = { archive: 'harness-runtime.tar', id, sha256: crypto.createHash('sha256').update(bytes).digest('hex'),
    bytes: bytes.length, entries: files + 3, deepest: deepest ?? 'node_modules/pkg/f10.js'.length };
  fs.writeFileSync(path.join(resources, 'runtime-archives.json'), JSON.stringify({ harness: receipt }));
  return { base, tree, resources, root, archive, receipt };
}

const checked = (dir, _resources, mode = 'full') => {
  // Stand-in for verifyStage: 'quick' sees that the files are there, 'full' also reads each one.
  const names = fs.readdirSync(path.join(dir, 'node_modules', 'pkg'));
  if (mode === 'quick') return Promise.resolve();
  for (const name of names) {
    if (fs.readFileSync(path.join(dir, 'node_modules', 'pkg', name), 'utf8') !== `module.exports = ${name.slice(1, -3)}\n`) {
      throw Object.assign(Error('verify'), { code: 'verify_failed' });
    }
  }
  return Promise.resolve();
};

function service(f, options = {}) {
  const states = [];
  const unpack = runtimeUnpack({ resourcesPath: f.resources, root: f.root, tar: TAR, verify: checked,
    notify: state => states.push(state), freeBytes: async () => 1e12, ...options });
  return { unpack, states };
}

test('the root sits beside the models in Local AppData', () => {
  assert.equal(unpackRoot({ env: { LOCALAPPDATA: 'C:\\Users\\a\\AppData\\Local' }, userData: 'C:\\Users\\a\\AppData\\Roaming\\FundsTrace',
    appData: 'C:\\Users\\a\\AppData\\Roaming' }), 'C:\\Users\\a\\AppData\\Local\\FundsTrace\\r');
  assert.equal(unpackRoot({ env: {}, userData: 'C:\\Users\\a\\AppData\\Roaming\\FundsTrace', appData: 'C:\\Users\\a\\AppData\\Roaming' }),
    'C:\\Users\\a\\AppData\\Local\\FundsTrace\\r');
});

test('unpacks once to the versioned folder with progress, then only checks', { skip: !TAR }, async t => {
  const f = fixture(t);
  const first = service(f);
  const { runtimeDir, verified } = await first.unpack.ready();
  assert.equal(runtimeDir, path.join(f.root, `h-${ID}`));
  assert.equal(verified, 'full', 'a fresh tree is read in full before use');
  assert.equal(fs.readFileSync(path.join(f.root, `h-${ID}.ok`), 'utf8'), ID);
  assert.ok(first.states.some(s => s.state === 'preparing' && s.done > 0 && s.done <= s.total));
  assert.deepEqual(first.unpack.state().harness, { state: 'ready', done: f.receipt.entries, total: f.receipt.entries });
  for (const s of first.states) assert.deepEqual(Object.keys(s).sort(), ['done', 'state', 'total']);

  // The count is full before every file is read back, whatever tar's listing reached (here a tar that lists nothing).
  const g = fixture(t), seen = [];
  const silent = path.join(g.base, 'silent-tar');
  fs.writeFileSync(silent, `#!/bin/sh\nexec ${TAR} "$@" >/dev/null 2>&1\n`, { mode: 0o755 });
  const watched = service(g, { tar: silent, verify: (dir, resources, mode) => {
    if (mode === 'full') seen.push({ ...watched.unpack.state().harness });
    return checked(dir, resources, mode);
  } });
  await watched.unpack.ready();
  assert.deepEqual(seen, [{ state: 'preparing', done: g.receipt.entries, total: g.receipt.entries }]);

  let unpacked = false;
  const modes = [];
  const counted = runtimeUnpack({ resourcesPath: f.resources, root: f.root, tar: TAR, freeBytes: async () => 1e12,
    verify: (dir, resources, mode) => { modes.push(mode); return checked(dir, resources, mode); },
    spawn: () => { unpacked = true; throw Error('no'); } });
  assert.deepEqual(await counted.ready(), { runtimeDir, verified: 'quick' });
  assert.equal(modes[0], 'quick', 'a quick check before use');
  await counted.checked();
  assert.deepEqual(modes, ['quick', 'full'], 'every file read once the panel is ready');
  assert.equal(counted.state().harness.state, 'ready');
  assert.equal(unpacked, false);
});

test('a damaged tree or a folder without its marker is deleted and unpacked again', { skip: !TAR }, async t => {
  const f = fixture(t);
  const dir = (await service(f).unpack.ready()).runtimeDir;
  fs.writeFileSync(path.join(dir, 'node_modules', 'pkg', 'f3.js'), 'tampered');
  // The quick check passes; the background full check finds the change, drops the marker and reports it.
  const damaged = service(f, { retryMs: 1 });
  assert.equal((await damaged.unpack.ready()).runtimeDir, dir);
  await damaged.unpack.checked();
  assert.deepEqual(damaged.unpack.state().harness, { state: 'failed', done: 0, total: 0, reason: 'verify_failed' });
  assert.equal(fs.existsSync(path.join(f.root, `h-${ID}.ok`)), false);
  // The next start unpacks it afresh.
  assert.equal((await service(f).unpack.ready()).runtimeDir, dir);
  assert.equal(fs.readFileSync(path.join(dir, 'node_modules', 'pkg', 'f3.js'), 'utf8'), 'module.exports = 3\n');
  assert.equal(fs.existsSync(path.join(f.root, `h-${ID}.ok`)), true);

  // A missing file fails the quick check itself: deleted and unpacked again before use.
  const quick = (d, _r, mode) => (mode === 'quick' && !fs.existsSync(path.join(d, 'node_modules', 'pkg', 'f2.js'))
    ? Promise.reject(Object.assign(Error('missing'), { code: 'verify_failed' })) : checked(d, _r, mode));
  fs.rmSync(path.join(dir, 'node_modules', 'pkg', 'f2.js'));
  assert.deepEqual(await service(f, { verify: quick }).unpack.ready(), { runtimeDir: dir, verified: 'full' },
    'a tree failing the quick check is unpacked again, never returned as quick');
  assert.equal(fs.existsSync(path.join(dir, 'node_modules', 'pkg', 'f2.js')), true);

  fs.rmSync(path.join(f.root, `h-${ID}.ok`));
  fs.writeFileSync(path.join(dir, 'leftover'), 'partial');
  await service(f).unpack.ready();
  assert.equal(fs.existsSync(path.join(dir, 'leftover')), false, 'an unfinished folder starts over');
});

test('two failures end in a stated reason, without paths, and nothing half done is left', { skip: !TAR }, async t => {
  const f = fixture(t);
  let calls = 0;
  const { unpack } = service(f, { verify: () => { calls++; return Promise.reject(Object.assign(Error('x'), { code: 'verify_failed' })); } });
  await assert.rejects(unpack.ready(), { code: 'verify_failed' });
  assert.equal(calls, 2);
  assert.deepEqual(unpack.state().harness, { state: 'failed', done: 0, total: 0, reason: 'verify_failed' });
  assert.equal(fs.existsSync(path.join(f.root, `h-${ID}`)), false);
  assert.equal(fs.existsSync(path.join(f.root, `h-${ID}.ok`)), false);

  fs.appendFileSync(f.archive, Buffer.alloc(512));
  const changed = service(f);
  await assert.rejects(changed.unpack.ready(), { code: 'verify_failed' }, 'archive bytes differ from the receipt');

  assert.ok(REASONS.includes('tar_missing'));
  await assert.rejects(service(fixture(t), { tar: path.join(f.base, 'missing-tar') }).unpack.ready(), { code: 'tar_missing' });
  await assert.rejects(service(fixture(t), { freeBytes: async () => 10 }).unpack.ready(), { code: 'disk_full' });
});

test('a tar that stops reporting is ended and counted as a failure', { skip: !TAR }, async t => {
  const f = fixture(t);
  const sleeper = path.join(f.base, 'sleeper.sh');
  fs.writeFileSync(sleeper, '#!/bin/sh\nexec sleep 30\n', { mode: 0o755 });
  const started = Date.now();
  await assert.rejects(service(f, { tar: sleeper, quietMs: 300 }).unpack.ready(), { code: 'unpack_failed' });
  assert.ok(Date.now() - started < 10_000);
});

test('only this version stays: other versions and stray markers go, other names and links stay', { skip: !TAR }, async t => {
  const f = fixture(t);
  fs.mkdirSync(path.join(f.root, 'h-deadbeef'), { recursive: true });
  fs.writeFileSync(path.join(f.root, 'h-deadbeef.ok'), 'deadbeef');
  fs.writeFileSync(path.join(f.root, 'h-feedface.ok'), 'feedface');
  fs.mkdirSync(path.join(f.root, 'v-12345678'));
  fs.mkdirSync(path.join(f.base, 'elsewhere'));
  fs.symlinkSync(path.join(f.base, 'elsewhere'), path.join(f.root, 'h-0badf00d'));
  await service(f).unpack.clean();
  assert.deepEqual(fs.readdirSync(f.root).sort(), ['h-0badf00d', 'v-12345678']);
  assert.ok(fs.existsSync(path.join(f.base, 'elsewhere')));
  await service(f).unpack.ready();
  assert.deepEqual(fs.readdirSync(f.root).sort(), [`h-${ID}`, `h-${ID}.ok`, 'h-0badf00d', 'v-12345678']);
});

test('a root too long for MAX_PATH falls back to its short form, then states path_too_long', { skip: !TAR }, async t => {
  const f = fixture(t, { deepest: 255 });
  const short = path.join(f.base, 's');
  await assert.rejects(service(f, { shorten: async () => f.root }).unpack.ready(), { code: 'path_too_long' });
  const f2 = fixture(t, { deepest: 259 - path.join(short, `h-${ID}`).length - 1 });
  fs.mkdirSync(short);
  const long = runtimeUnpack({ resourcesPath: f2.resources, root: path.join(f2.base, 'x'.repeat(40), 'r'), tar: TAR, verify: checked,
    freeBytes: async () => 1e12, shorten: async () => short });
  assert.equal((await long.ready()).runtimeDir, path.join(short, `h-${ID}`));
});

test('the tree goes to LocalAppData\\FundsTrace\\r, and a package without archives uses the tree it carries', async () => {
  const base = fs.mkdtempSync(path.join(os.tmpdir(), 'ft-unpack-fallback-'));
  const unpack = runtimeUnpack({ resourcesPath: base, localAppData: path.join(base, 'Local'), platform: 'darwin' });
  assert.deepEqual(await unpack.ready('harness'), { runtimeDir: path.join(base, 'harness-runtime') });
  assert.equal(unpack.state().harness.state, 'ready');
  assert.equal(fs.existsSync(path.join(base, 'Local')), false, 'nothing is created when nothing is unpacked');
  // On Windows the package always carries its archives: no receipt is a damaged installation.
  const windows = runtimeUnpack({ resourcesPath: base, localAppData: path.join(base, 'Local'), platform: 'win32' });
  await assert.rejects(windows.ready('harness'), { code: 'unpack_failed' });
  assert.equal(windows.state().harness.reason, 'unpack_failed');
  fs.rmSync(base, { recursive: true, force: true });
});

test('the default check runs the shipped verifier (outside app.asar) in a worker', { skip: !TAR }, async t => {
  for (const pass of [true, false]) {
    const f = fixture(t);
    const runtime = path.join(f.resources, 'harness-adapter', 'runtime');
    fs.mkdirSync(runtime, { recursive: true });
    const log = path.join(f.base, 'modes.log');
    fs.writeFileSync(path.join(runtime, 'verify.cjs'),
      `exports.verifyStage = async (dir, { mode, onProgress }) => { require('node:fs').appendFileSync(${JSON.stringify(log)}, mode + '\\n');
        for (let i = 0; i <= 400; i++) onProgress(i, 400); if (!${pass}) throw Error('no'); };\n`);
    const states = [];
    const options = { resourcesPath: f.resources, root: f.root, tar: TAR, freeBytes: async () => 1e12 };
    const unpack = runtimeUnpack({ ...options, notify: s => states.push(s) });
    if (!pass) { await assert.rejects(unpack.ready('harness'), { code: 'verify_failed' }); continue; }
    assert.ok((await unpack.ready('harness')).runtimeDir.endsWith(`h-${f.receipt.id}`));
    // The fresh tree's full check reports the files read back, at most once per percent, with the unpack count full.
    const checking = states.filter(s => 'checked' in s);
    assert.ok(checking.length > 2 && checking.length <= 101, `${checking.length} check states`);
    for (const s of checking) assert.deepEqual([s.state, s.done, s.total, s.checkTotal], ['preparing', f.receipt.entries, f.receipt.entries, 400]);
    assert.deepEqual(checking.map(s => s.checked), [...checking.map(s => s.checked)].sort((a, b) => a - b));
    assert.equal(checking.at(-1).checked, 400);
    assert.equal(states.at(-1).state, 'ready');
    assert.ok(!('checked' in states.at(-1)), 'ready carries no check count');
    // A later start: the shipped verifier gets 'quick' before use, then 'full' in the background.
    const later = runtimeUnpack(options);
    await later.ready('harness');
    await later.checked();
    assert.deepEqual(fs.readFileSync(log, 'utf8').trim().split('\n'), ['full', 'quick', 'full']);
  }
});

test('a background read that fails once is tried again before the tree is given up', { skip: !TAR }, async t => {
  const f = fixture(t);
  await service(f).unpack.ready();
  let fulls = 0;
  const flaky = (d, r, mode) => (mode === 'full' && ++fulls === 1
    ? Promise.reject(Object.assign(Error('busy'), { code: 'verify_failed' })) : checked(d, r, mode));
  const { unpack } = service(f, { verify: flaky, retryMs: 1 });
  await unpack.ready();
  await unpack.checked();
  assert.equal(fulls, 2);
  assert.equal(unpack.state().harness.state, 'ready');
  assert.equal(fs.existsSync(path.join(f.root, `h-${ID}.ok`)), true);
});
