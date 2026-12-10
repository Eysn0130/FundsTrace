'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

const load = () => import(pathToFileURL(path.join(__dirname, '..', 'harness', 'workbench', 'registry.mjs')).href);
const cases = [{ id: 1, created_at: '2026-12-01 08:00:00' }, { id: 2, created_at: '2026-12-02 09:00:00' }];

test('case homes have short names per case incarnation', async () => {
  const { caseHomeName } = await load();
  assert.match(caseHomeName('1-2026-12-01 08:00:00'), /^c-[0-9a-f]{20}$/);
  assert.equal(caseHomeName('1-a'), caseHomeName('1-a'));
  assert.notEqual(caseHomeName('1-a'), caseHomeName('1-b'));
});

test('a damaged registry is kept aside and read as empty; a missing one is empty', async t => {
  const { loadRegistry, saveRegistry } = await load();
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ft-registry-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  const file = path.join(dir, 'registry.json');
  assert.deepEqual(await loadRegistry(file), { registry: { version: 1, dataDir: null, homes: {} }, damaged: false });
  fs.writeFileSync(file, '{not json');
  const read = await loadRegistry(file);
  assert.equal(read.damaged, true);
  assert.deepEqual(read.registry.homes, {});
  assert.ok(fs.readdirSync(dir).some(name => name.startsWith('registry.json.damaged-')), 'the damaged file is kept');
  const registry = { version: 1, dataDir: '/data', homes: { 'c-0123456789abcdef0123': { role: 'case', caseKey: '1-x', caseId: '1' } } };
  await saveRegistry(file, registry);
  assert.deepEqual((await loadRegistry(file)).registry, registry);
  assert.deepEqual(fs.readdirSync(dir).filter(name => name.endsWith('.tmp')), []);
});

test('only registered homes of deleted cases, with nothing running, may go', async () => {
  const { purgePlan, caseHomeName } = await load();
  const home = key => [caseHomeName(key), { role: 'case', caseKey: key, caseId: key.split('-')[0] }];
  const registry = { version: 1, dataDir: '/data', homes: Object.fromEntries([
    home('1-2026-12-01 08:00:00'), home('3-2026-11-30 10:00:00'), home('4-2026-11-29 10:00:00'),
    ['t-0', { role: 'tools', caseKey: 'tools-0' }]]) };
  const gone = [caseHomeName('3-2026-11-30 10:00:00'), caseHomeName('4-2026-11-29 10:00:00')];
  assert.deepEqual(purgePlan({ registry, cases, dataDir: '/data' }), { remove: gone, skipped: null });
  // A Host starting, running or stopping in a home keeps it.
  assert.deepEqual(purgePlan({ registry, cases, dataDir: '/data', busy: new Set([gone[0]]) }).remove, [gone[1]]);
  assert.equal(purgePlan({ registry, cases: null, dataDir: '/data' }).skipped, 'case list unavailable');
  assert.equal(purgePlan({ registry, cases: [{ ...cases[0], scoped_canvas_id: 7 }], dataDir: '/data' }).skipped, 'case list is scoped');
  assert.equal(purgePlan({ registry, cases, dataDir: '/other' }).skipped, 'registry belongs to another data folder');
  assert.equal(purgePlan({ registry: { ...registry, dataDir: null }, cases, dataDir: '/data' }).skipped, 'registry belongs to another data folder');
  // One case recreated under its id: its old home goes. Several at once looks like a changed created_at: nothing goes.
  const one = [{ id: 1, created_at: '2026-12-01 08:00:00' }, { id: 3, created_at: '2026-12-05 10:00:00' }];
  assert.deepEqual(purgePlan({ registry, cases: one, dataDir: '/data' }).remove, gone);
  const reformatted = [{ id: 1, created_at: '2026-12-01T08:00:00Z' }, { id: 3, created_at: '2026-11-30T10:00:00Z' }, { id: 4, created_at: '2026-11-29T10:00:00Z' }];
  assert.deepEqual(purgePlan({ registry, cases: reformatted, dataDir: '/data' }), { remove: [], skipped: 'several live cases changed their created_at' });
});
