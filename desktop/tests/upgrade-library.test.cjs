'use strict';
const assert = require('node:assert/strict');
const { createHash } = require('node:crypto');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');
const { preferenceStore } = require('../preferences.cjs');
const { expectedDefaultCaseSha256 } = require('./installed-presentation-baseline.cjs');
const { fixtureRuns, priorLibrary } = require('./upgrade-data-smoke.cjs');

const hash = value => createHash('sha256').update(value).digest('hex');
const sentinel = 'FundsTrace synthetic installer lifecycle v1\n';

async function synthetic(t) {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), 'fundstrace-upgrade-'));
  t.after(() => fs.rm(root, { recursive:true, force:true }));
  const user = path.join(root, 'FundsTrace'), fixture = path.join(root, 'fixture');
  const prior = path.join(user, 'data'), current = path.join(user, 'data-v2');
  await fs.mkdir(user); await fs.mkdir(fixture);
  await fs.writeFile(path.join(user, 'installer-lifecycle-sentinel.txt'), sentinel);
  await fs.mkdir(prior); await fs.mkdir(path.join(prior, 'uploads'));
  await fs.writeFile(path.join(prior, 'fund.duckdb'), 'closed prior database');
  const sources = [];
  for (const char of ['a', 'b']) {
    const sourceId = char.repeat(32), relative = 'uploads/' + sourceId + '.csv';
    sources.push({ sourceId, relative, sha256:hash(char) });
    await fs.writeFile(path.join(prior, relative), char);
  }
  const bundle = path.join(fixture, 'legacy.fundcase');
  await fs.writeFile(bundle, 'prior package');
  await fs.writeFile(path.join(fixture, 'snapshot.json'), JSON.stringify({ sources, packageSha256:hash('prior package') }));
  return { user, prior, current, fixture, bundle, sources };
}

test('the upgrade seeds each real default with its own backend and verifies the prior reader copy separately', async t => {
  const { user, prior, current, fixture } = await synthetic(t);
  assert.deepEqual(fixtureRuns(user, fixture, 'seed'), [{ mode:'seed', fixture, dataDir:prior, prior:true }]);
  assert.deepEqual(fixtureRuns(user, fixture, 'seed-current'), [{ mode:'seed', fixture, dataDir:current }]);
  assert.deepEqual(fixtureRuns(user, fixture, 'verify'), [{ mode:'verify', fixture, dataDir:current }]);
  assert.deepEqual(fixtureRuns(user, fixture, 'verify-upgrade'), [
    { mode:'verify', fixture, dataDir:path.join(fixture, 'prior-copy') },
    { mode:'verify', fixture:path.join(fixture, 'current'), dataDir:current, packageFixture:fixture },
  ]);
  assert.throws(() => fixtureRuns(user, fixture, 'guess'));
});

test('only the closed prior database and its registered originals enter the compatibility copy', async t => {
  const { user, prior, current, fixture, bundle, sources } = await synthetic(t);
  await fs.writeFile(path.join(prior, 'uploads', 'unregistered.csv'), 'excluded');
  await priorLibrary(user, fixture, true);
  await assert.rejects(fs.lstat(current), { code:'ENOENT' });
  const copy = path.join(fixture, 'prior-copy');
  assert.deepEqual((await fs.readdir(copy)).sort(), ['fund.duckdb', 'uploads']);
  assert.deepEqual((await fs.readdir(path.join(copy, 'uploads'))).sort(), sources.map(item => path.basename(item.relative)));
  for (const file of ['fund.duckdb', ...sources.map(item => item.relative)]) {
    assert.deepEqual(await fs.readFile(path.join(copy, file)), await fs.readFile(path.join(prior, file)));
  }
  await fs.writeFile(path.join(copy, 'fund.duckdb'), 'new reader checkpoint');
  await fs.mkdir(current);
  await priorLibrary(user, fixture, false);
  for (const file of [path.join(prior, 'fund.duckdb'), ...sources.map(item => path.join(prior, item.relative)), bundle]) {
    const bytes = await fs.readFile(file);
    await fs.writeFile(file, 'changed');
    await assert.rejects(priorLibrary(user, fixture, false));
    await fs.rm(file);
    await assert.rejects(priorLibrary(user, fixture, false));
    await fs.writeFile(file, bytes);
  }
  await priorLibrary(user, fixture, false);
});

test('an active prior checkpoint, a precreated current library or a source outside uploads fails closed', async t => {
  const { user, prior, current, fixture, sources } = await synthetic(t);
  const wal = path.join(prior, 'fund.duckdb.wal');
  await fs.writeFile(wal, 'active');
  await assert.rejects(priorLibrary(user, fixture, true));
  await fs.rm(wal);
  await fs.mkdir(current);
  await assert.rejects(priorLibrary(user, fixture, true));
  await fs.rmdir(current);
  sources[0].relative = '../unregistered.csv';
  await fs.writeFile(path.join(fixture, 'snapshot.json'), JSON.stringify({ sources, packageSha256:hash('prior package') }));
  await assert.rejects(priorLibrary(user, fixture, true));
  await assert.rejects(fs.lstat(path.join(fixture, 'prior-copy')), { code:'ENOENT' });
});

test('old UI and upgrade first-start require data, never an existing data-v2 or a missing old library', async t => {
  const { user, prior, current } = await synthetic(t);
  const source = (await fs.readFile(path.join(__dirname, 'installed-app-smoke.cjs'), 'utf8')).replaceAll('\r\n', '\n');
  const args = source.slice(source.indexOf('function argumentsOf()'), source.indexOf('\nfunction within('));
  const check = source.slice(source.indexOf('async function assertStartupData('), source.indexOf('\nasync function readPresentationPreferences('));
  const parse = extra => vm.runInNewContext(args + '\nargumentsOf()', {
    assert, path, process:{ argv:['node', 'smoke', user, '--report', path.join(user, 'unused.json'), ...extra] },
  });
  const preflight = vm.runInNewContext(check + '\nassertStartupData', { assert, fs, path, SENTINEL:sentinel });
  const cfg = path.join(user, 'config.json');
  const modes = [['--presentation-baseline', cfg], ['--production-update', cfg], ['--upgrade-startup']];
  for (const extra of [...modes, ['--fresh-startup'], ['--startup-close'], ['--update-fixture', cfg]])
    assert.throws(() => parse(['--upgrade-startup', ...extra]));
  const inspect = extra => { const value = parse(extra); return preflight(user, value.freshStartup, value); };
  await fs.writeFile(path.join(user, 'preferences.json'), '{"fund_case":"3"}\n');
  for (const extra of modes) await inspect(extra);
  await assert.rejects(inspect([]));
  await fs.mkdir(current);
  for (const extra of modes) await assert.rejects(inspect(extra));
  await fs.writeFile(path.join(current, 'fund.duckdb'), 'current');
  await inspect([]);
  for (const extra of modes) await assert.rejects(inspect(extra));
  await fs.rm(current, { recursive:true }); await fs.rm(path.join(prior, 'fund.duckdb'));
  for (const extra of modes) await assert.rejects(inspect(extra));
});

test('first current selection changes only fund_case, including the exact original Main window bytes', async t => {
  const { user } = await synthetic(t);
  const file = path.join(user, 'preferences.json');
  const values = { fund_case:'3', fund_edge_type:'polyline', fund_show_ids:'1', fund_show_photos:'0',
    fund_edge_labels:'["money","time","summary","currency"]',
    fund_window_state:JSON.stringify({ bounds:{ x:20, y:10, width:1360, height:725 }, maximized:false }) };
  await fs.writeFile(file, JSON.stringify(values) + '\n');
  const original = await fs.readFile(file), expected = expectedDefaultCaseSha256(original);
  assert.notEqual(expected, hash(original));
  const store = preferenceStore(user);
  assert.equal(store.setItem('fund_case', '1'), true);
  const updated = await fs.readFile(file);
  assert.equal(hash(updated), expected);
  assert.throws(() => expectedDefaultCaseSha256(updated));
  assert.notEqual(hash(updated.toString().trimEnd()), expected);
  for (const key of Object.keys(values))
    assert.notEqual(hash(JSON.stringify({ ...values, fund_case:'1', [key]:'changed' }) + '\n'), expected);
});

test('both old UI journeys require the selected populated case, and only the new UI accepts its default', async () => {
  const source = (await fs.readFile(path.join(__dirname, 'installed-app-smoke.cjs'), 'utf8')).replaceAll('\r\n', '\n');
  const prior = 'SYN prior compatibility populated case';
  const run = async (name, id, selected, saved, cases) => {
    const start = source.indexOf("await check('" + name + "', async () => {");
    assert.ok(start >= 0);
    const code = source.slice(start).match(/^[\s\S]+?\n +\}\);/)[0];
    const context = { state:{ caseId:id, cases }, document:{querySelector:() => ({value:selected})},
      window:{FundsDesktopPreferences:{getItem:key => key === 'fund_case' ? saved : null}} };
    await vm.runInNewContext('(async () => {' + code + '})()', {
      assert, COMPATIBILITY_CASES:[prior], check:(_, action) => action(),
      evaluate:expression => vm.runInNewContext(expression, context),
    });
  };
  await run('priorCaseSelected', 3, '3', '3', [{ id:3, name:prior }]);
  await assert.rejects(run('priorCaseSelected', 1, '1', '1', [{ id:1, name:'默认案件' }]));
  await assert.rejects(run('priorCaseSelected', 3, '3', '1', [{ id:3, name:prior }]));
  await run('defaultCaseSelected', 1, '1', '1');
  for (const values of [[3,'3','3'], [1,'1','3'], [1,'3','1']]) await assert.rejects(run('defaultCaseSelected', ...values));
});

test('the installer freezes both exit paths before new startup and verifies both libraries through uninstall', async () => {
  const script = (await fs.readFile(path.resolve(__dirname, '../../scripts/test-windows-installer.ps1'), 'utf8')).replaceAll('\r\n', '\n');
  const ordered = (...steps) => {
    let offset = 0;
    for (const step of steps) {
      const index = script.indexOf(step, offset);
      assert.ok(index >= 0, step);
      offset = index + step.length;
    }
  };
  assert.doesNotMatch(script, /New-Item[^\n]*-Path \$DataDirectory\b/);
  ordered("$PriorDirectory = Join-Path $UserRoot 'data'", "if ($FreshInstallOnly) { 'seed-current' } else { 'seed' }",
    "'--presentation-baseline'", "'priorPresentationCleanExit'", "'--production-update'",
    "Invoke-Compatibility 'freeze-prior'", "$Stage = 'productionUpdateAutoRelaunch'",
    "Invoke-Compatibility 'freeze-prior'", "Invoke-Nsis 'upgrade'", "'--upgrade-startup'",
    "Invoke-Compatibility 'check-prior'", '$PreferenceSha256 = $PriorPresentationBaseline.expectedDefaultCaseSha256',
    'Assert-PresentationPreferences', "Invoke-Compatibility 'seed-current' $CurrentFixture",
    '$UpgradedData = Invoke-Compatibility $VerifyMode', "Invoke-Nsis 'reinstall'", "Invoke-Compatibility 'check-prior'",
    '$ReinstalledData = Invoke-Compatibility $VerifyMode', '$AfterUpdate = Invoke-Compatibility $VerifyMode',
    'Invoke-Uninstall', '-cne $UninstallDatabaseSha256', "Join-Path $CurrentFixture 'snapshot.json'",
    "Invoke-Compatibility 'check-prior'", '$PythonEnvironment.FUND_DATA_DIR = $PriorDirectory',
    "Join-Path $UpgradeFixture 'snapshot.json'", "$Report.checks.priorLibraryRetained = 'passed'");
});
