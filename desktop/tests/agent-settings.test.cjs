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


test('the Agent panel composition keeps the stock sidebar, trajectory and reporting rows off', async () => {
  const { disabledRows } = await import(pathToFileURL(path.join(__dirname, '..', 'harness', 'policy', 'policy.mjs')).href);
  assert.deepEqual([...disabledRows].sort(), ['desktop-product-telemetry', 'plugin-package-inventory-deepseek', 'product-analytics', 'ui-sidebar', 'ui-trajectory']);
});

test('settings from installed versions before 0.2.1 are carried over once, never over newer ones; old choices stay', async t => {
  const { migrateLegacySettings, MIGRATION_MARKER } = await import(require('node:url').pathToFileURL(require('node:path').join(__dirname, '..', 'harness', 'workbench', 'settings.mjs')).href);
  const fs = require('node:fs'), os = require('node:os'), path = require('node:path');
  const root = fs.realpathSync.native(fs.mkdtempSync(path.join(os.tmpdir(), 'ft-migrate-')));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const legacy = path.join(root, 'agent-harness'), home = path.join(root, 'settings', 'agent-case-x');
  fs.mkdirSync(path.join(legacy, 'dsh', 'profiles', 'web'), { recursive: true });
  fs.mkdirSync(path.join(legacy, 'agents'), { recursive: true });
  fs.writeFileSync(path.join(legacy, 'dsh', 'profiles', 'web', 'cordis.patch.yml'),
    '- id: permission\n  name: "@deepseek-ai/dsh-permission-presets"\n  config:\n    defaultPreset: read-only\n');
  fs.writeFileSync(path.join(legacy, 'dsh', '.credentials.yaml'), 'refs:\n  SYNTHETIC_KEY: synthetic-not-a-key\n');
  fs.writeFileSync(path.join(legacy, 'agents', 'reviewer.md'), '# synthetic\n');
  assert.equal(await migrateLegacySettings({ legacyHome: legacy, settingsHome: home }), 'carried over');
  assert.match(fs.readFileSync(path.join(home, 'dsh', 'profiles', 'web', 'cordis.patch.yml'), 'utf8'), /defaultPreset: read-only/);
  assert.ok(fs.existsSync(path.join(home, 'dsh', '.credentials.yaml')));
  assert.ok(fs.existsSync(path.join(home, 'agents', 'reviewer.md')));
  assert.ok(fs.existsSync(path.join(home, 'fundstrace-defaults-v2')), 'earlier users keep their permission (完全权限 is the default of new installs)');
  assert.equal(fs.existsSync(path.join(home, 'fundstrace-defaults-v3')), false, 'a session log never set still gets FundsTrace\'s default (off)');
  assert.ok(fs.existsSync(path.join(home, 'fundstrace-migrated-rc5-unverified')), 'on trial until a settings Host starts on it');
  // The session log is left alone only when the old layer sets it explicitly.
  const explicit = path.join(root, 'settings', 'agent-case-z'), legacy2 = path.join(root, 'agent-harness-2');
  fs.mkdirSync(path.join(legacy2, 'dsh', 'profiles', 'web'), { recursive: true });
  fs.writeFileSync(path.join(legacy2, 'dsh', 'profiles', 'web', 'cordis.patch.yml'),
    '- id: "session-log-deepseek"\n  name: x\n  config:\n    enabled: true\n- id: other\n  config:\n    enabled: false\n');
  await migrateLegacySettings({ legacyHome: legacy2, settingsHome: explicit });
  assert.ok(fs.existsSync(path.join(explicit, 'fundstrace-defaults-v3')));
  const bare = path.join(root, 'settings', 'agent-case-w'), legacy3 = path.join(root, 'agent-harness-3');
  fs.mkdirSync(path.join(legacy3, 'dsh', 'profiles', 'web'), { recursive: true });
  fs.writeFileSync(path.join(legacy3, 'dsh', 'profiles', 'web', 'cordis.patch.yml'), '- id: session-log-deepseek\n  name: x\n- id: other\n  config:\n    enabled: true\n');
  await migrateLegacySettings({ legacyHome: legacy3, settingsHome: bare });
  assert.equal(fs.existsSync(path.join(bare, 'fundstrace-defaults-v3')), false, 'another entry\'s enabled does not count');
  assert.ok(fs.existsSync(path.join(legacy, 'dsh', 'profiles', 'web', 'cordis.patch.yml')), 'the old folder is left as it was');
  // Once only, and never over settings already there.
  fs.writeFileSync(path.join(home, 'dsh', 'profiles', 'web', 'cordis.patch.yml'), '# changed since\n');
  assert.equal(await migrateLegacySettings({ legacyHome: legacy, settingsHome: home }), 'done before');
  assert.equal(fs.readFileSync(path.join(home, 'dsh', 'profiles', 'web', 'cordis.patch.yml'), 'utf8'), '# changed since\n');
  const other = path.join(root, 'settings', 'agent-case-y');
  fs.mkdirSync(path.join(other, 'dsh', 'profiles', 'web'), { recursive: true });
  assert.equal(await migrateLegacySettings({ legacyHome: legacy, settingsHome: other }), 'settings already present');
  assert.ok(fs.existsSync(path.join(other, MIGRATION_MARKER)));
  assert.equal(await migrateLegacySettings({ legacyHome: path.join(root, 'none'), settingsHome: path.join(root, 'fresh') }), 'nothing to carry over');
});

test('a removed live session stays hidden across Host starts only for its authorized case incarnation', async t => {
  const {createSessionHistory} = await import('../harness/session-history.mjs');
  const fs = require('node:fs/promises'), os = require('node:os'), path = require('node:path');
  const root = await fs.mkdtemp(path.join(os.tmpdir(), 'ft-live-removal-'));
  t.after(() => fs.rm(root, {recursive:true, force:true}));
  const scopes = [{id:'1', created:'first'}, {id:'2', created:'other'}];
  const sessionId = 'session-' + require('node:crypto').randomUUID();
  const call = (op, caseId, created, extra = {}, allowed = scopes) => createSessionHistory({}, root)({
    action:{op, caseId, created, ...extra}, scopes:allowed,
  });
  await call('removeLive','1','first',{sessionId});
  await call('removeLive','1','first',{sessionId});
  assert.deepEqual(await call('removedLive','1','first'), {ids:[sessionId]});
  assert.deepEqual(await call('removedLive','2','other'), {ids:[]});
  assert.deepEqual(await call('removedLive','1','new',{},[{id:'1',created:'new'}]), {ids:[]});
  await assert.rejects(call('removeLive','1','stale',{sessionId}), {code:'DSH_CONFLICT'});
  await assert.rejects(call('removedLive','3','unauthorized'), {code:'DSH_CONFLICT'});
  await assert.rejects(call('removeLive','1','first',{sessionId:'invalid/session'}), {code:'DSH_INVALID'});
});

test('a transient failure cannot replace the migrated profile or reset its permission marker', async t => {
  const {workbenchSettings, migrateLegacySettings} = await load();
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'ft-settings-retry-'));
  t.after(() => fs.rmSync(root,{recursive:true,force:true}));
  const legacyHome = path.join(root,'legacy'), settingsHome = path.join(root,'settings');
  const profile = path.join('dsh','profiles','web');
  const patch = path.join(profile,'cordis.patch.yml');
  const original = 'permission: workspace-write\n';
  fs.mkdirSync(path.join(legacyHome,profile),{recursive:true});
  fs.writeFileSync(path.join(legacyHome,patch),original);
  await migrateLegacySettings({legacyHome,settingsHome});
  let attempts=0;
  const settings=workbenchSettings({settingsHome,startHost:async()=>{attempts++;throw Error('SYN startup interrupted');}});
  try {
    for (let i=1;i<=2;i++) {
      await assert.rejects(settings.request('read',null,()=>true), /SYN startup interrupted/);
      assert.equal(attempts,i);
      assert.equal(fs.readFileSync(path.join(settingsHome,patch),'utf8'),original);
      assert.equal(fs.readFileSync(path.join(legacyHome,patch),'utf8'),original);
      assert.ok(fs.existsSync(path.join(settingsHome,'fundstrace-defaults-v2')));
    }
  } finally { await settings.dispose(); }
});

test('a failed migration cannot mark an old profile as a new installation', async t => {
  const { migrateLegacySettings, MIGRATION_MARKER } = await load();
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'ft-migration-retry-'));
  t.after(() => fs.rmSync(root,{recursive:true,force:true}));
  const legacyHome=path.join(root,'prior'), settingsHome=path.join(root,'current');
  const patch = path.join('dsh','profiles','web','cordis.patch.yml');
  fs.mkdirSync(path.join(legacyHome,patch), {recursive:true});
  await assert.rejects(migrateLegacySettings({legacyHome,settingsHome}));
  assert.equal(fs.existsSync(path.join(settingsHome,MIGRATION_MARKER)),false);
  assert.equal(fs.existsSync(path.join(settingsHome,'dsh','profiles','web')),false);
  fs.rmdirSync(path.join(legacyHome,patch));
  fs.writeFileSync(path.join(legacyHome,patch),'permission: workspace-write\n');
  assert.equal(await migrateLegacySettings({legacyHome,settingsHome}),'carried over');
  assert.equal(fs.readFileSync(path.join(settingsHome,patch),'utf8'),'permission: workspace-write\n');
  assert.ok(fs.existsSync(path.join(settingsHome,'fundstrace-defaults-v2')));
});

test('a stored working folder is the case folder whatever separator or letter case Windows gave it', async () => {
  const { samePath } = await import('../harness/session-history.mjs');
  const win = path.win32, posix = path.posix, folder = 'D:\\Data\\fundstrace-workspaces\\' + 'a'.repeat(64);
  for (const stored of [folder, folder.replaceAll('\\', '/'), 'd' + folder.slice(1), folder.toLowerCase(), folder + '\\', folder + '\\x\\..'])
    assert.equal(samePath(stored, folder, win), true, stored);
  for (const stored of [folder + '\\sub', win.dirname(folder), 'E' + folder.slice(1), folder.replace('aaaa', 'aaab'), '\\\\server\\share' + folder.slice(2),
    '', undefined, null, 'fundstrace-workspaces\\' + 'a'.repeat(64)]) assert.equal(samePath(stored, folder, win), false, String(stored));
  assert.equal(samePath('/data/w/abc', '/data/w/abc', posix), true); assert.equal(samePath('/data/w/abc/', '/data/w/abc', posix), true);
  for (const stored of ['/data/w/ABC', '/data/w/abc/x', '/data/w', 'data/w/abc', '']) assert.equal(samePath(stored, '/data/w/abc', posix), false, stored);
});

test('a conversation whose stored folder is the case folder written another way is still that case\'s, and no other\'s', async t => {
  const {createSessionHistory} = await import('../harness/session-history.mjs');
  const fsp = require('node:fs/promises'), crypto = require('node:crypto');
  const root = await fsp.mkdtemp(path.join(os.tmpdir(), 'ft-session-folder-'));
  t.after(() => fsp.rm(root, {recursive:true, force:true}));
  const scopes = [{id:'1', created:'first'}, {id:'2', created:'other'}];
  const owner = scope => crypto.createHash('sha256').update(scope.id + '\n' + scope.created).digest('hex');
  const folder = path.join(root, 'fundstrace-workspaces', owner(scopes[0]));
  const id = 'ft-view-' + crypto.randomUUID(), archived = [];
  const history = cwd => createSessionHistory({ sessions: { get: () => undefined },
    workspaceRegistry: { list: () => [], archivedSessionIds: [], archiveSession: async session => { archived.push(session); } },
    sessionPersistence: { stat: async () => ({ header: { id, cwd } }) } }, root);
  const archive = (cwd, caseId) => history(cwd)({ action: { op: 'archive', caseId, sessionId: id, archived: true }, scopes });
  // The same folder with a trailing separator, as a stored path can differ from the one FundsTrace builds.
  for (const cwd of [folder, folder + path.sep, path.join(folder, 'x', '..')]) { archived.length = 0; await archive(cwd, '1'); assert.deepEqual(archived, [id], cwd); }
  archived.length = 0;
  for (const [cwd, caseId] of [[folder + path.sep, '2'], [path.join(folder, 'sub'), '1'], [path.dirname(folder), '1'],
    [path.join(root, 'fundstrace-workspaces', owner(scopes[1])), '1']]) await assert.rejects(archive(cwd, caseId), {code:'DSH_CONFLICT'}, cwd + ' as case ' + caseId);
  assert.deepEqual(archived, []);
});
