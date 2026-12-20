'use strict';
// Proves installed-entry journeys cannot start a real model download: long
// current-client runs are seeded with the Main-owned switch turned off, and the
// real preference store plus model service then never issue a request.
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const vm = require('node:vm');
const test = require('node:test');
const { KEY, seedsModelPreference, disableModelDownload } = require('./installed-model-preference.cjs');
const { preferenceStore } = require('../preferences.cjs');
const models = require('../models.cjs');

const smoke = path.join(__dirname, 'installed-app-smoke.cjs');
async function argumentsFor(extra) {
  const source = (await fs.readFile(smoke, 'utf8')).replace(/\r\n/g, '\n');
  const start = source.indexOf('function argumentsOf('), finish = source.indexOf('\nfunction within', start);
  assert.ok(start >= 0 && finish > start);
  const argv = [process.execPath, smoke, path.resolve('synthetic-install'), '--report', path.resolve('synthetic-report.json'), ...extra];
  return vm.runInNewContext(`${source.slice(start, finish)}; argumentsOf`, { assert, path, process: { argv } })();
}

test('every current-client installed journey is seeded; fresh and prior-client journeys are not', async () => {
  const cases = [
    [[], true], [['--startup-close'], true], [['--update-fixture', path.resolve('update.json')], true],
    [['--fresh-startup'], false], [['--upgrade-startup'], false], [['--production-update', path.resolve('production.json')], false],
    [['--presentation-baseline', path.resolve('baseline.json')], false],
  ];
  for (const [extra, seeded] of cases) assert.equal(seedsModelPreference(await argumentsFor(extra)), seeded, extra.join(' ') || 'normal');
  const source = (await fs.readFile(smoke, 'utf8')).replace(/\r\n/g, '\n');
  const seed = source.indexOf('if (seedsModelPreference(value)) await disableModelDownload(userRoot);');
  assert.ok(seed > 0 && seed < source.indexOf('const instance = boot(executable'), 'the preference is written before the installed client starts');
  const preflight = source.indexOf('await assertStartupData(userRoot, value.freshStartup, value);');
  assert.ok(preflight >= 0 && seed > preflight, 'only after the synthetic user is verified');
});

test('seeding keeps other preferences, is idempotent, and the real store and model service never download', async t => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), 'fundstrace-ci-model-'));
  t.after(() => fs.rm(root, { recursive: true, force: true }));
  const file = path.join(root, 'preferences.json');
  const existing = { fund_case: '1', fund_window_state: JSON.stringify({ bounds: { x: 1, y: 2, width: 1440, height: 810 }, maximized: false }) };
  await fs.writeFile(file, `${JSON.stringify(existing)}\n`);
  assert.equal(await disableModelDownload(root), true);
  const bytes = await fs.readFile(file, 'utf8');
  assert.deepEqual(JSON.parse(bytes), { ...existing, [KEY]: '0' });
  assert.equal(await disableModelDownload(root), false);
  assert.equal(await fs.readFile(file, 'utf8'), bytes, 'a second journey leaves the file unchanged');
  assert.deepEqual((await fs.readdir(root)).sort(), ['preferences.json'], 'no temporary file remains');

  const store = preferenceStore(root);
  assert.equal(store.getItem(KEY), '0');
  assert.equal(store.getItem('fund_case'), '1');
  const requests = [];
  const directory = path.join(root, 'Local', 'FundsTrace', 'models');
  // A runner with enough memory and no start delay would otherwise begin at once.
  const service = models.modelService({ enabled: true, directory, totalMemory: 16 * 1024 ** 3, preferences: store,
    fetch: async url => { requests.push(url); throw new Error('no request expected'); }, options: { autoStartDelayMs: 0 } });
  await service.init();
  await new Promise(resolve => setTimeout(resolve, 50));
  assert.deepEqual(requests, []);
  assert.deepEqual([service.snapshot().phase, service.snapshot().auto], ['idle', false]);
  await assert.rejects(fs.stat(directory), { code: 'ENOENT' });
  await service.dispose();

  const fresh = path.join(root, 'fresh');
  await fs.mkdir(fresh);
  assert.equal(await disableModelDownload(fresh), true);
  assert.deepEqual(JSON.parse(await fs.readFile(path.join(fresh, 'preferences.json'), 'utf8')), { [KEY]: '0' });
});
