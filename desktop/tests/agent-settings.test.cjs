'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

const load = () => import(pathToFileURL(path.join(__dirname, '..', 'harness', 'workbench', 'settings.mjs')).href);

test('a new workbench settings profile gets FundsTrace defaults once (完全权限, session logs off), and later choices stand', async t => {
  const { seedDefaults } = await load();
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'ft-settings-'));
  t.after(() => fs.rmSync(home, { recursive: true, force: true }));
  const values = { permission: 'workspace-write', sessionLog: true };
  const changes = [];
  const service = {
    read: async () => ({ fields: { permission: { value: values.permission, revision: 'r' + changes.length },
      sessionLog: { value: values.sessionLog, revision: 'r' + changes.length } } }),
    change: async action => { changes.push(action); values[action.id] = action.value; },
  };
  assert.equal(await seedDefaults(home, service), true);
  assert.deepEqual(changes, [{ type: 'set', id: 'permission', value: 'danger-full-access', revision: 'r0', confirmed: true },
    { type: 'set', id: 'sessionLog', value: false, revision: 'r1' }]);
  values.permission = 'workspace-write'; values.sessionLog = true; // the user changes both later
  assert.equal(await seedDefaults(home, service), false);
  assert.equal(changes.length, 2);
});

test('a failed first seeding is retried on the next start', async t => {
  const { seedDefaults } = await load();
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'ft-settings-'));
  t.after(() => fs.rmSync(home, { recursive: true, force: true }));
  const failing = { read: async () => { throw Error('not ready'); }, change: async () => {} };
  await assert.rejects(seedDefaults(home, failing), /not ready/);
  assert.equal(fs.existsSync(path.join(home, 'fundstrace-defaults-v2')), false);
});


test('the Agent panel composition keeps only the embedding rows and the reporting services off', async () => {
  const { disabledRows } = await import(pathToFileURL(path.join(__dirname, '..', 'harness', 'policy', 'policy.mjs')).href);
  assert.deepEqual([...disabledRows].sort(), ['desktop-product-telemetry', 'plugin-package-inventory-deepseek', 'product-analytics', 'ui-sidebar']);
});
