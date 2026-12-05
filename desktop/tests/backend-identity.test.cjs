'use strict';
const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');
const { verifyBackendIdentity } = require('./backend-identity.cjs');

const identity = { sources: 'a'.repeat(64), version: '0.1.99' };
const roots = [];
test.after(() => { for (const root of roots) fs.rmSync(root, { recursive: true, force: true }); });
function backend({ manifest = identity, bundled = identity } = {}) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'fundstrace-backend-identity-'));
  roots.push(root);
  fs.mkdirSync(path.join(root, '_internal'));
  fs.writeFileSync(path.join(root, 'build-manifest.json'), JSON.stringify({ protocol: 1, codeIdentity: manifest }));
  if (bundled !== null) fs.writeFileSync(path.join(root, '_internal', 'code-identity.json'), JSON.stringify(bundled));
  return root;
}

test('a packaged backend carries the code identity its build manifest records', () => {
  assert.deepEqual(verifyBackendIdentity(backend()), identity);
  assert.throws(() => verifyBackendIdentity(backend({ bundled: null })), /code-identity\.json/);
  assert.throws(() => verifyBackendIdentity(backend({ bundled: { ...identity, version: '0.1.98' } })), /differs/);
  assert.throws(() => verifyBackendIdentity(backend({ manifest: null })), /codeIdentity/);
  assert.throws(() => verifyBackendIdentity(backend({ manifest: { ...identity, version: '' }, bundled: { ...identity, version: '' } })), /invalid/);
});

test('the Windows build checks the identity of the packaged candidate', () => {
  const script = fs.readFileSync(path.resolve(__dirname, '../../scripts/build-windows.ps1'), 'utf8');
  assert.match(script, /node desktop\/tests\/backend-identity\.cjs \$PackagedBackend/);
  const root = backend();
  assert.equal(execFileSync(process.execPath, [path.join(__dirname, 'backend-identity.cjs'), root], { encoding: 'utf8' }).trim(),
    'Packaged backend code identity: 0.1.99');
});
