'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

const load = () => import(pathToFileURL(path.join(__dirname, '..', 'harness', 'workbench', 'settings.mjs')).href);

test('a new workbench settings profile gets FundsTrace defaults once (code view off, 完全权限), and later choices stand', async t => {
  const { seedDefaults } = await load();
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'ft-settings-'));
  t.after(() => fs.rmSync(home, { recursive: true, force: true }));
  const values = { developerTools: true, permission: 'workspace-write' };
  const changes = [];
  const service = {
    read: async () => ({ fields: { developerTools: { value: values.developerTools, revision: 'r' + changes.length },
      permission: { value: values.permission, revision: 'r' + changes.length } } }),
    change: async action => { changes.push(action); values[action.id] = action.value; },
  };
  assert.equal(await seedDefaults(home, service), true);
  assert.deepEqual(changes, [{ type: 'set', id: 'developerTools', value: false, revision: 'r0' },
    { type: 'set', id: 'permission', value: 'danger-full-access', revision: 'r1', confirmed: true }]);
  values.developerTools = true; values.permission = 'workspace-write'; // the user changes both later
  assert.equal(await seedDefaults(home, service), false);
  assert.equal(changes.length, 2);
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
  // Theme and language belong to the embedded conversation: checked by domain even in exact mode, never carried.
  assert.doesNotThrow(() => withoutUserSettings([...rows(), { id: 'locale', name: 'l', config: { preference: 'zh' } },
    { id: 'ui-theme', name: 't', config: { preference: 'light' } }], expected));
  assert.throws(() => withoutUserSettings([{ id: 'ui-theme', name: 't', config: { preference: 'neon' } }], {}), /Invalid user setting ui-theme/);
  assert.throws(() => checkedUserSettings({ 'ui-theme': { fontSize: 14 } }), /Invalid user setting row ui-theme/);
  assert.throws(() => checkedUserSettings({ constructor: { a: 1 } }), /Invalid user setting row/);
  // Non-user keys are never accepted as settings.
  assert.throws(() => checkedUserSettings({ 'web-runtime': { openBrowser: true } }), /Invalid user setting row/);
  assert.throws(() => checkedUserSettings({ 'ui-chat': { arbitrary: 1 } }), /Invalid user setting ui-chat.arbitrary/);
  assert.throws(() => checkedUserSettings({ 'agent-preset-registry': { selectedDefault: 'cordis' } }), /Invalid user setting/);
});

test('the settings page values map to case Host rows, leaving empty font families at their default', async () => {
  const { caseSettingsFrom } = await load();
  assert.deepEqual(caseSettingsFrom({ fields: {
    transcriptView: { value: 'verbose' }, textFontFamily: { value: '' }, developerTools: { value: false },
    permission: { value: 'workspace-write' }, language: { value: 'en' }, defaultPreset: { value: 'standard' }, fontSize: { value: 18 } } }), {
    'ui-chat': { transcriptView: 'verbose' }, 'ui-settings': { enabled: false },
    permission: { defaultPreset: 'workspace-write' }, 'agent-preset-registry': { selectedDefault: 'standard' } });
  // Every upstream permission is carried as chosen.
  for (const value of ['read-only', 'workspace-write', 'danger-full-access']) {
    assert.deepEqual(caseSettingsFrom({ fields: { permission: { value } } }), { permission: { defaultPreset: value } });
  }
});

test('user setting rows never overlap rows the offline policy pins', async () => {
  const { USER_SETTINGS } = await policy();
  const source = fs.readFileSync(path.join(__dirname, '..', 'harness', 'policy', 'policy.mjs'), 'utf8');
  const pinned = new Set([...source.slice(source.indexOf('const disabledRows'), source.indexOf('];', source.indexOf('const disabledRows'))).matchAll(/'([a-z0-9-]+)'/g)].map(m => m[1]));
  for (const id of ['preset-standard', 'preset-ptc', 'preset-minimal', 'web-runtime', 'subagent-model-selection-settings', 'agent-default-model']) pinned.add(id);
  for (const id of Object.keys(USER_SETTINGS)) assert.equal(pinned.has(id), false, id);
});

test('case Hosts start from a checked copy of the carried settings; anything else falls back to the settings Host', async t => {
  const { readSnapshot, writeSnapshot } = await load();
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ft-settings-copy-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  const file = path.join(dir, 'case-settings-v1.json');
  assert.equal(await readSnapshot(file), null, 'no copy yet');
  const settings = { 'ui-chat': { transcriptView: 'compact' }, permission: { defaultPreset: 'read-only' } };
  await writeSnapshot(file, settings);
  assert.deepEqual(await readSnapshot(file), settings);
  assert.equal(fs.statSync(file).mode & 0o777, 0o600);
  const bad = [
    'not json',
    JSON.stringify({ version: 2, settings }),
    JSON.stringify({ version: 1, settings: { 'ui-chat': { transcriptView: 'huge' } } }),
    JSON.stringify({ version: 1, settings: { 'ui-theme': { fontSize: 14 } } }), // runtime-owned, never carried
    JSON.stringify({ version: 1, settings: { 'agent-default-model': { provider: 'elsewhere' } } }),
  ];
  for (const text of bad) { fs.writeFileSync(file, text); assert.equal(await readSnapshot(file), null, text); }
  await assert.rejects(writeSnapshot(file, { 'ui-chat': { transcriptView: 'huge' } }));
});
