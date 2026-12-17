'use strict';
// The knowledge engine staged into the installer (desktop/knowledge-engine.cjs, build time only).
const test = require('node:test');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { verifyEngine, engineConfig, checkLocked, stage } = require('../knowledge-engine.cjs');

const sha = data => crypto.createHash('sha256').update(data).digest('hex');
function engineFolder(root) {
  const folder = path.join(root, 'engine');
  fs.mkdirSync(path.join(folder, 'licenses'), { recursive: true });
  const files = { 'fundstrace-kb.exe': 'synthetic engine', 'licenses/WeKnora-LICENSE.txt': 'synthetic licence' };
  for (const [name, text] of Object.entries(files)) fs.writeFileSync(path.join(folder, name), text);
  const receipt = { engine: { name: 'fundstrace-kb.exe', sha256: sha(files['fundstrace-kb.exe']) },
    files: Object.fromEntries(Object.entries(files).map(([name, text]) => [name, { bytes: Buffer.byteLength(text), sha256: sha(text) }])) };
  fs.writeFileSync(path.join(folder, 'receipt.json'), JSON.stringify(receipt));
  return { folder, digest: receipt.engine.sha256 };
}

test('the staged engine must match its receipt and the engine build digest', t => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'funds-trace-kb-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const { folder, digest } = engineFolder(root);
  verifyEngine(folder, digest);
  assert.throws(() => verifyEngine(folder, '0'.repeat(64)), /another engine/);
  assert.throws(() => verifyEngine(folder, undefined), /digest/);
  fs.writeFileSync(path.join(folder, 'extra.dll'), 'unreviewed');
  assert.throws(() => verifyEngine(folder, digest), /other files/);
  fs.rmSync(path.join(folder, 'extra.dll'));
  fs.writeFileSync(path.join(folder, 'licenses/WeKnora-LICENSE.txt'), 'changed licence');
  assert.throws(() => verifyEngine(folder, digest), /differs/);
});

test('the packed engine is found beside app.asar with its receipt digest', t => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'funds-trace-kb-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  assert.equal(engineConfig(root), undefined);
  const { folder, digest } = engineFolder(root);
  fs.renameSync(folder, path.join(root, 'knowledge-engine'));
  assert.deepEqual(engineConfig(root), { path: path.join(root, 'knowledge-engine'), sha256: digest });
});

test('packaging takes only the engine digest locked in upstream.json', t => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'funds-trace-kb-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const lock = path.join(root, 'upstream.json');
  fs.writeFileSync(lock, JSON.stringify({ engine: { name: 'fundstrace-kb.exe', sha256: null } }));
  assert.throws(() => checkLocked('a'.repeat(64), lock), /locks no engine/);
  fs.writeFileSync(lock, JSON.stringify({ engine: { name: 'fundstrace-kb.exe', sha256: 'a'.repeat(64) } }));
  checkLocked('a'.repeat(64), lock);
  assert.throws(() => checkLocked('b'.repeat(64), lock), /not the locked/);
  // The repository's own lock names a digest.
  const locked = JSON.parse(fs.readFileSync(path.join(__dirname, '../../scripts/knowledge/upstream.json'), 'utf8')).engine.sha256;
  checkLocked(locked);
});

test('the engine is staged into a checkout whose path is not ASCII, as on the Windows build machine', t => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'funds-trace-kb-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const { folder, digest } = engineFolder(root);
  const lock = path.join(root, 'upstream.json');
  fs.writeFileSync(lock, JSON.stringify({ engine: { sha256: digest } }));
  const to = path.join(root, '源码 FundsTrace', 'build', 'desktop', 'knowledge-engine');
  fs.mkdirSync(to, { recursive: true });
  fs.writeFileSync(path.join(to, 'stale.dll'), 'left by an earlier build');
  assert.equal(stage(folder, digest, to, lock).engine.sha256, digest);
  assert.deepEqual(fs.readdirSync(path.join(root, '源码 FundsTrace', 'build', 'desktop')), ['knowledge-engine']);
  assert.throws(() => stage(folder, '0'.repeat(64), to, lock), /not the locked/);
});
