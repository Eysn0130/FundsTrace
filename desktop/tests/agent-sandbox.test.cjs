'use strict';
// The case Host's macOS sandbox under 完全权限: upstream's file access, minus FundsTrace's data, keys, other cases,
// its own code and the auto-run places. Synthetic stand-in folders only; nothing outside the temporary root is touched.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const { pathToFileURL } = require('node:url');

const load = () => import(pathToFileURL(path.join(__dirname, '..', 'harness', 'workbench', 'host.mjs')).href);
const mac = process.platform === 'darwin' && fs.existsSync('/usr/bin/sandbox-exec');

function layout() {
  const root = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'ft-sandbox-')));
  const dir = (...parts) => { const p = path.join(root, ...parts); fs.mkdirSync(p, { recursive: true }); return p; };
  const userHome = dir('user');
  const paths = {
    root, userHome,
    documents: dir('user', 'Documents'),
    outside: dir('elsewhere'),
    cases: dir('cases'),
    home: dir('cases', 'agent-case-own'),
    other: dir('cases', 'agent-case-other'),
    userData: dir('user', 'Library', 'Application Support', 'FundsTrace'),
    dataDir: dir('fundstrace-data'),
    privateKeys: dir('user', 'keys-private'),
    code: dir('app'),
  };
  for (const name of ['workspace', 'tmp', 'dsh', 'agents']) dir('cases', 'agent-case-own', name);
  dir('user', 'Library', 'LaunchAgents');
  fs.writeFileSync(path.join(paths.other, 'secret.txt'), 'other case');
  fs.writeFileSync(path.join(paths.dataDir, 'cases.db'), 'database');
  fs.writeFileSync(path.join(paths.documents, 'report.txt'), 'user file');
  return paths;
}

async function profileFor(p, wide) {
  const { sandboxProfile } = await load();
  return sandboxProfile({
    home: p.home, wide, userHome: p.userHome, read: [path.dirname(path.dirname(process.execPath))], testWrite: [], modelPort: 0,
    write: ['workspace', 'tmp', 'dsh', 'agents'].map(n => path.join(p.home, n)),
    denied: [p.cases, p.userData, p.dataDir, p.privateKeys], frozen: [p.code],
  });
}

// Runs one file operation inside the sandbox; returns 'ok' or the error code.
function attempt(profile, op, target, extra = '') {
  const script = `const fs=require('node:fs');try{${op}(${JSON.stringify(target)}${extra});console.log('ok')}catch(e){console.log(e.code||String(e))}`;
  const r = spawnSync('/usr/bin/sandbox-exec', ['-p', profile, process.execPath, '-e', script], { encoding: 'utf8' });
  return r.stdout.trim() || r.stderr.trim();
}
const write = (profile, file) => attempt(profile, 'fs.writeFileSync', file, ",'x'");
const read = (profile, file) => attempt(profile, 'fs.readFileSync', file);

test('profile strings: wide mode adds upstream file access with the guards; narrow mode has neither', { skip: false }, async () => {
  const { sandboxProfile, AUTORUN } = await load();
  const base = { home: '/c/h', userHome: '/u', read: [], write: ['/c/h/workspace'], testWrite: [], modelPort: 0, denied: ['/d'], frozen: ['/f'] };
  const narrow = sandboxProfile(base), wide = sandboxProfile({ ...base, wide: true });
  assert.ok(!narrow.includes('(subpath "/")'));
  assert.ok(wide.includes('(allow file-read* file-write* (subpath "/"))'));
  assert.ok(wide.indexOf('(subpath "/")') < wide.indexOf('(deny file-read* file-write* (subpath "/d"))'), 'guards come after the wide grant');
  for (const name of ['.zshrc', 'Library/LaunchAgents']) assert.ok(AUTORUN.includes(name) && wide.includes(JSON.stringify(path.join('/u', name))));
  for (const profile of [narrow, wide]) {
    assert.ok(profile.includes('(deny network*)') && profile.includes('(deny lsopen)(deny job-creation)(deny appleevent-send)'));
  }
  assert.ok(wide.includes('(deny user-preference-write)'));
});

test('完全权限 reaches the user\'s files but never FundsTrace data, other cases, code or auto-run places', { skip: !mac }, async t => {
  const p = layout();
  t.after(() => fs.rmSync(p.root, { recursive: true, force: true }));
  const wide = await profileFor(p, true);
  // Upstream's full access: the user's own files, in and out of the home folder.
  assert.equal(read(wide, path.join(p.documents, 'report.txt')), 'ok');
  assert.equal(write(wide, path.join(p.documents, 'agent-note.md')), 'ok');
  assert.equal(write(wide, path.join(p.outside, 'agent-note.md')), 'ok');
  // The case's own folders, as before.
  assert.equal(write(wide, path.join(p.home, 'workspace', 'a.md')), 'ok');
  assert.equal(write(wide, path.join(p.home, '.zshenv')), 'EPERM', 'case home root stays read-only');
  // FundsTrace's data, keys and other cases: neither read nor written.
  assert.equal(read(wide, path.join(p.other, 'secret.txt')), 'EPERM');
  assert.equal(write(wide, path.join(p.other, 'planted.txt')), 'EPERM');
  assert.equal(read(wide, path.join(p.dataDir, 'cases.db')), 'EPERM');
  assert.equal(write(wide, path.join(p.dataDir, 'cases.db')), 'EPERM');
  assert.equal(write(wide, path.join(p.userData, 'Preferences')), 'EPERM');
  assert.equal(write(wide, path.join(p.privateKeys, 'k.pem')), 'EPERM');
  // FundsTrace's own code: readable, not writable.
  assert.equal(write(wide, path.join(p.code, 'host.mjs')), 'EPERM');
  // Auto-run places in the user's home.
  for (const name of ['.zshrc', '.bash_profile', '.profile', path.join('Library', 'LaunchAgents', 'x.plist')]) {
    assert.equal(write(wide, path.join(p.userHome, name)), 'EPERM', name);
  }
  // Guarded folders cannot be moved away from their rules.
  assert.equal(attempt(wide, 'fs.renameSync', p.cases, `,${JSON.stringify(path.join(p.root, 'moved'))}`), 'EPERM');
  assert.equal(attempt(wide, 'fs.renameSync', path.join(p.userHome, 'Library'), `,${JSON.stringify(path.join(p.userHome, 'L2'))}`), 'EPERM');
  // Nothing was planted.
  for (const file of [path.join(p.other, 'planted.txt'), path.join(p.userHome, '.zshrc'), path.join(p.userHome, 'Library', 'LaunchAgents', 'x.plist')]) {
    assert.equal(fs.existsSync(file), false, file);
  }
});

test('完全权限 keeps the network closed', { skip: !mac }, async t => {
  const p = layout();
  t.after(() => fs.rmSync(p.root, { recursive: true, force: true }));
  const wide = await profileFor(p, true);
  const script = "const s=require('node:net').connect(9,'127.0.0.1');s.on('error',e=>{console.log(e.code);process.exit(0)});s.on('connect',()=>{console.log('connected');process.exit(0)})";
  const r = spawnSync('/usr/bin/sandbox-exec', ['-p', wide, process.execPath, '-e', script], { encoding: 'utf8' });
  assert.equal(r.stdout.trim(), 'EPERM');
});

test('the settings Host (narrow) reaches only its own folders', { skip: !mac }, async t => {
  const p = layout();
  t.after(() => fs.rmSync(p.root, { recursive: true, force: true }));
  const narrow = await profileFor(p, false);
  assert.equal(write(narrow, path.join(p.home, 'workspace', 'a.md')), 'ok');
  assert.equal(read(narrow, path.join(p.documents, 'report.txt')), 'EPERM');
  assert.equal(write(narrow, path.join(p.outside, 'a.md')), 'EPERM');
});
