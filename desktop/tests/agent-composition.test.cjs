'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

const load = () => import(pathToFileURL(path.join(__dirname, '..', 'harness', 'workbench', 'host.mjs')).href);
const MARK = '"baseURL":"FT_LOCAL_MODEL_ADDRESS"';
const entry = port => `    - id: fundstrace-local-model\n      config: {"provider":"x","baseURL":"http://127.0.0.1:${port}/v1","apiKeyEnv":"FT_LOCAL_MODEL_KEY"}\n`;
const patch = port => '- id: policy\n  enabled: false\n- insert:\n' + entry(port);

test('the local Agent identity follows the selected provider and model at each step', async () => {
  const {apply} = await import('../harness/workbench/local-identity.mjs');
  let section, created;
  const ctx = {systemPrompt: {section: value => { section = value; }, getSectionOrder: () => 10200},
    on(event, fn) { assert.equal(event, 'agent/created'); created = fn; }};
  apply(ctx, {model: 'qwen35-9b'});
  const previous = Object.freeze({provider: 'fundstrace-local', model: 'qwen35-4b'});
  const choices = [];
  for (const saved of [previous, {...previous, provider: 'other-provider'}, {...previous, model: 'other-model'},
    {...previous, model: 'qwen35-9b'}, undefined]) {
    created({agent: {model: {current: () => saved, select: next => choices.push(next)}}});
  }
  assert.deepEqual(choices, [{provider: 'fundstrace-local', model: 'qwen35-9b'}]);
  const read = (provider, model) => section.text({modelSelection: {provider, model}});
  const local = read('fundstrace-local', 'qwen35-9b');
  assert.match(local, /我是循迹模型.*当前版本/);
  assert.match(local, /Qwen3\.5-9B/);
  assert.equal(read('other-provider', 'qwen35-9b'), '');
  assert.equal(read('fundstrace-local', 'other-model'), '');
  assert.equal(section.text({}), '');
  apply(ctx, {model: 'other-model'});
  assert.ok(read('fundstrace-local', 'other-model').includes('other-model'));
  assert.ok(!read('fundstrace-local', 'other-model').includes('Qwen'));
  apply(ctx, {model: ''});
  assert.equal(read('fundstrace-local', 'qwen35-9b'), '');
});

test('an unavailable local upgrade leaves the prior choice intact and surfaces a failed save', async () => {
  const {upgradeLocalDefault} = await import('../harness/workbench/local-identity.mjs');
  const selected = Object.freeze({provider: 'fundstrace-local', model: 'qwen35-4b'});
  const writes = [];
  const defaults = {currentSelection: () => selected, saveSelection: async next => { writes.push(next); }};
  const ctx = {get: name => name === 'agentDefaultModel' && defaults};
  await upgradeLocalDefault(ctx, undefined);
  await upgradeLocalDefault(ctx, 'd1-2b');
  assert.equal(writes.length, 0);
  await assert.rejects(upgradeLocalDefault(ctx, 'qwen35-9b'), /Could not update/);
  assert.deepEqual(writes, [{provider: 'fundstrace-local', model: 'qwen35-9b'}]);
  defaults.saveSelection = async () => { throw Error('synthetic write failure'); };
  await assert.rejects(upgradeLocalDefault(ctx, 'qwen35-9b'), /Could not update/);
  assert.equal(defaults.currentSelection(), selected);
});

test('a checked patch is kept with the local model address marked, and filled with the address of the next start', async () => {
  const { patchTemplate, patchFromTemplate } = await load();
  const kept = patchTemplate(patch(40123), 'http://127.0.0.1:40123/v1');
  assert.equal(kept.split(MARK).length - 1, 1);
  assert.ok(!kept.includes('40123'), 'no port in what is kept');
  assert.equal(patchFromTemplate(kept, 'http://127.0.0.1:51234/v1'), patch(51234));
  assert.equal(patchFromTemplate(kept, 'http://127.0.0.1:40123/v1'), patch(40123));
});

test('without a local model the patch is kept as it is, and never holds the mark', async () => {
  const { patchTemplate, patchFromTemplate } = await load();
  const plain = '- id: policy\n  enabled: false\n';
  assert.equal(patchTemplate(plain, null), plain);
  assert.equal(patchFromTemplate(plain, null), plain);
  assert.equal(patchTemplate(plain + MARK, null), null);
  assert.equal(patchFromTemplate(plain + MARK, null), null, 'a kept form with the mark does not serve a start without the model');
});

test('the address must appear exactly once to be kept, the mark exactly once to be filled', async () => {
  const { patchTemplate, patchFromTemplate } = await load();
  const address = 'http://127.0.0.1:40123/v1';
  assert.equal(patchTemplate('- id: policy\n', address), null, 'zero times');
  assert.equal(patchTemplate(patch(40123) + entry(40123), address), null, 'twice');
  assert.equal(patchTemplate(patch(40123) + MARK, address), null, 'already holding the mark');
  assert.equal(patchFromTemplate('- id: policy\n', address), null, 'no mark: checked again');
  const kept = patchTemplate(patch(40123), address);
  assert.equal(patchFromTemplate(kept + MARK, address), null, 'two marks: checked again');
});

test('only a loopback model address on a real port is put in or taken out', async () => {
  const { patchTemplate, patchFromTemplate } = await load();
  const kept = patchTemplate(patch(40123), 'http://127.0.0.1:40123/v1');
  for (const bad of ['http://127.0.0.1:0/v1', 'http://localhost:40123/v1', 'https://127.0.0.1:40123/v1', 'http://127.0.0.1:40123/v2',
    'http://127.0.0.1:40123/v1/', 'http://127.0.0.1/v1', '"x":"y"', '', 7]) {
    assert.throws(() => patchTemplate(patch(40123), bad), /Invalid local model address/, String(bad));
    assert.throws(() => patchFromTemplate(kept, bad), /Invalid local model address/, String(bad));
  }
});
