'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');

// The installed app's own data folder (desktop/main.cjs) is the one every installer lifecycle
// segment looks in, the fresh standard-user segment included.
test('the installer lifecycle looks for the database in the data folder the app opens', () => {
  const main = fs.readFileSync(path.join(__dirname, '..', 'main.cjs'), 'utf8');
  const folder = /const DATA_FOLDER = '([^']+)'/.exec(main)?.[1];
  assert.ok(folder);
  const script = fs.readFileSync(path.join(__dirname, '..', '..', 'scripts', 'test-windows-installer.ps1'), 'utf8');
  const lookups = [...script.matchAll(/Join-Path \$UserRoot '([^'\/\\]+)[\/\\]fund\.duckdb'/g)].map(match => match[1]);
  assert.ok(lookups.length > 0);
  assert.deepEqual([...new Set(lookups)], [folder]);
});
