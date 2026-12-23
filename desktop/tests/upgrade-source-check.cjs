'use strict';
// The installed upgrade's data check (upgrade-data-smoke.cjs) without an installer: the prior release's own source
// seeds a library, this checkout opens a copy of it, and every fact is compared. Minutes instead of an hour, so a
// changed interface field or table shows on the pull request. The installed run on Windows still decides a release.
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const { exercise, priorLibrary, currentStage } = require('./upgrade-data-smoke.cjs');
const { prior } = require('../upgrade-baseline.json');

const REPO = path.resolve(__dirname, '../..');

// The helper starts an installed backend; give each source tree that layout.
async function installed(root, python, source) {
  const backend = path.join(root, 'resources', 'backend');
  await fs.mkdir(backend, { recursive: true });
  await fs.writeFile(path.join(backend, 'build-manifest.json'),
    JSON.stringify({ platform: process.platform, arch: process.arch, protocol: 1 }));
  await fs.writeFile(path.join(backend, 'funds-trace-backend'),
    `#!/bin/sh\nexec '${python}' '${path.join(source, 'desktop_backend.py')}'\n`, { mode: 0o755 });
  return root;
}

async function main([priorSource, priorPython, ...rest]) {
  assert.ok(priorSource && priorPython && !rest.length, 'usage: upgrade-source-check.cjs PRIOR_SOURCE PRIOR_PYTHON');
  assert.notEqual(process.platform, 'win32', 'the installed run covers Windows');
  const source = path.resolve(priorSource);
  const { version } = JSON.parse(await fs.readFile(path.join(source, 'desktop', 'package.json'), 'utf8'));
  assert.equal(version, prior.version, 'the prior source is not the release named in upgrade-baseline.json');
  const root = await fs.mkdtemp(path.join(os.tmpdir(), 'funds-trace-upgrade-'));
  try {
    const user = path.join(root, 'user'), dataDir = path.join(user, 'data'), fixture = path.join(root, 'fixture');
    await fs.mkdir(dataDir, { recursive: true });
    const before = await installed(path.join(root, 'prior'), path.resolve(priorPython), source);
    const after = await installed(path.join(root, 'current'), path.join(REPO, '.venv', 'bin', 'python'), REPO);
    const seeded = await exercise({ mode: 'seed', fixture, dataDir, prior: true, installRoot: before });
    await priorLibrary(user, fixture, true);
    const verified = await exercise({ mode: 'verify', fixture, dataDir: path.join(fixture, 'prior-copy'), installRoot: after });
    process.stdout.write(`${JSON.stringify({ ...seeded, ...verified })}\n`);
  } finally { await fs.rm(root, { recursive: true, force: true }); }
}

main(process.argv.slice(2)).catch(error => {
  // The library is synthetic, so the whole comparison may be shown.
  process.stderr.write(`Upgrade check failed at ${currentStage()}.\n${error.stack}\n`); process.exitCode = 1;
});
