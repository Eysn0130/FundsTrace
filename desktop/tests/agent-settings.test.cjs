'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

const load = () => import(pathToFileURL(path.join(__dirname, '..', 'harness', 'workbench', 'settings.mjs')).href);

test('a new workbench settings profile turns the code work view off once, and later choices stand', async t => {
  const { seedDefaults } = await load();
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'ft-settings-'));
  t.after(() => fs.rmSync(home, { recursive: true, force: true }));
  let value = true;
  const changes = [];
  const service = {
    read: async () => ({ fields: { developerTools: { value, revision: 'r' + changes.length } } }),
    change: async action => { changes.push(action); value = action.value; },
  };
  assert.equal(await seedDefaults(home, service), true);
  assert.deepEqual(changes, [{ type: 'set', id: 'developerTools', value: false, revision: 'r0' }]);
  value = true; // the user turns it back on later
  assert.equal(await seedDefaults(home, service), false);
  assert.equal(changes.length, 1);
});

test('a failed first seeding is retried on the next start', async t => {
  const { seedDefaults } = await load();
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'ft-settings-'));
  t.after(() => fs.rmSync(home, { recursive: true, force: true }));
  const failing = { read: async () => { throw Error('not ready'); }, change: async () => {} };
  await assert.rejects(seedDefaults(home, failing), /not ready/);
  assert.equal(fs.existsSync(path.join(home, 'fundstrace-defaults-v1')), false);
});
