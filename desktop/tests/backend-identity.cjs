'use strict';
// The packaged backend reads its program identity from _internal/code-identity.json
// (no sources ship with it). It must be the one the native build recorded.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

function verifyBackendIdentity(backendRoot) {
  const manifest = JSON.parse(fs.readFileSync(path.join(backendRoot, 'build-manifest.json'), 'utf8'));
  const recorded = manifest.codeIdentity;
  if (!recorded || typeof recorded !== 'object') throw new Error('The build manifest records no codeIdentity.');
  const file = path.join(backendRoot, '_internal', 'code-identity.json');
  if (!fs.statSync(file, { throwIfNoEntry: false })?.isFile()) throw new Error('The packaged backend lacks _internal/code-identity.json.');
  const bundled = JSON.parse(fs.readFileSync(file, 'utf8'));
  try { assert.deepStrictEqual(bundled, recorded); } catch { throw new Error('The packaged code identity differs from the build manifest.'); }
  if (typeof bundled.version !== 'string' || !bundled.version || !/^[0-9a-f]{64}$/.test(bundled.sources))
    throw new Error('The packaged code identity is invalid.');
  return bundled;
}

module.exports = { verifyBackendIdentity };

if (require.main === module) {
  const identity = verifyBackendIdentity(path.resolve(process.argv[2]));
  console.log(`Packaged backend code identity: ${identity.version}`);
}
