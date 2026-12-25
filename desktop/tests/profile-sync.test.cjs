const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');
const syncModule = import('../harness/workbench/profile-sync.mjs');

async function made(t) {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), 'sync-')), home = path.join(root, 'case'), settings = path.join(root, 'settings');
  t.after(() => fs.rm(root, { recursive: true, force: true }));
  const profile = path.join(home, 'dsh', 'profiles', 'web');
  for (const folder of [profile, settings]) {
    await fs.mkdir(folder, { recursive: true });
    await fs.writeFile(path.join(folder, 'cordis.patch.yml'), '- id: a\n  config:\n    x: 合成内容\n');
    await fs.writeFile(path.join(folder, 'package.json'), '{"dsh":{"bundles":[]}}\n');
  }
  const carry = async () => (await syncModule).carryBack({ home, settings, shipped: () => true, keptOff: [], valid: async () => true });
  return { root, home, settings, profile, carry, record: () => fs.readFile(path.join(home, 'profile-synced.json'), 'utf8') };
}

test('a switch set in a case reaches the settings, and the record holds no text of the file', async t => {
  const { home, settings, profile, carry, record } = await made(t);
  await (await syncModule).markSynced(home);
  assert.equal(await carry(), false);
  await fs.appendFile(path.join(profile, 'cordis.patch.yml'), '- id: b\n  disabled: true\n');
  assert.equal(await carry(), true);
  assert.match(await fs.readFile(path.join(settings, 'cordis.patch.yml'), 'utf8'), /- id: b\n  disabled: true/);
  assert.ok(!(await record()).includes('合成内容'));
  assert.equal(await carry(), false, 'the same change is not offered twice');
});

test('a file the Agent turned into a link is not read', { skip: process.platform === 'win32' && 'needs the right to make links' }, async t => {
  const { root, home, profile, carry, record } = await made(t);
  await (await syncModule).markSynced(home);
  const before = await record(), other = path.join(root, 'other-case.csv');
  await fs.writeFile(other, '- id: 他案内容\n  disabled: true\n');
  await fs.rm(path.join(profile, 'cordis.patch.yml'));
  await fs.symlink(other, path.join(profile, 'cordis.patch.yml'));
  await assert.rejects(carry(), /Not a file of this case/);
  assert.equal(await record(), before);
  await fs.rename(profile, path.join(root, 'moved'));
  await fs.symlink(path.join(root, 'moved'), profile);
  await assert.rejects(carry(), /Not a file of this case/);
});

test('a folder left under the record\'s name does not keep the case from starting', async t => {
  const { home, carry, record } = await made(t);
  for (const name of ['profile-synced.json', 'profile-synced.json.incoming']) await fs.mkdir(path.join(home, name, 'inner'), { recursive: true });
  await (await syncModule).markSynced(home);
  assert.ok(await record());
  assert.equal(await carry(), false);
});
