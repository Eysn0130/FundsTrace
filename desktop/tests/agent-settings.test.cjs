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

const policy = () => import(pathToFileURL(path.join(__dirname, '..', 'harness', 'policy', 'policy.mjs')).href);

test('user settings: the settings Host is checked by domain, case Hosts must carry exactly Main\'s values', async () => {
  const { withoutUserSettings, checkedUserSettings } = await policy();
  const rows = () => [
    { id: 'ui-chat', name: 'x', config: { transcriptView: 'compact' } },
    { id: 'permission', name: 'p', config: { presets: { a: 1 }, defaultPreset: 'read-only' } },
    { id: 'web-runtime', name: 'w', config: { openBrowser: false } },
  ];
  // Domain mode strips valid user keys and keeps the pinned rest.
  assert.deepEqual(withoutUserSettings(rows()), [
    { id: 'ui-chat', name: 'x' }, { id: 'permission', name: 'p', config: { presets: { a: 1 } } }, { id: 'web-runtime', name: 'w', config: { openBrowser: false } }]);
  assert.throws(() => withoutUserSettings([{ id: 'ui-chat', name: 'x', config: { transcriptView: 'everything' } }]), /Invalid user setting/);
  // Exact mode: values must match, and every expected one must be present.
  const expected = { 'ui-chat': { transcriptView: 'compact' }, permission: { defaultPreset: 'read-only' } };
  assert.doesNotThrow(() => withoutUserSettings(rows(), expected));
  assert.throws(() => withoutUserSettings(rows(), { 'ui-chat': { transcriptView: 'compact' } }), /Unexpected user setting permission.defaultPreset/);
  assert.throws(() => withoutUserSettings([{ id: 'web-runtime', name: 'w' }], expected), /Missing user setting/);
  // Non-user keys are never accepted as settings.
  assert.throws(() => checkedUserSettings({ 'web-runtime': { openBrowser: true } }), /Invalid user setting row/);
  assert.throws(() => checkedUserSettings({ 'ui-chat': { arbitrary: 1 } }), /Invalid user setting ui-chat.arbitrary/);
  assert.throws(() => checkedUserSettings({ 'agent-preset-registry': { selectedDefault: 'cordis' } }), /Invalid user setting/);
});

test('the settings page values map to case Host rows, leaving empty font families at their default', async () => {
  const { caseSettingsFrom } = await load();
  assert.deepEqual(caseSettingsFrom({ fields: {
    transcriptView: { value: 'verbose' }, textFontFamily: { value: '' }, developerTools: { value: false },
    permission: { value: 'workspace-write' }, language: { value: 'en' }, defaultPreset: { value: 'standard' } } }), {
    'ui-chat': { transcriptView: 'verbose' }, 'ui-settings': { enabled: false },
    permission: { defaultPreset: 'workspace-write' }, 'agent-preset-registry': { selectedDefault: 'standard' } });
});
