'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {copyFile, mkdir, mkdtemp, rm, writeFile} = require('node:fs/promises');
const {tmpdir} = require('node:os');
const {createHash} = require('node:crypto');
const path = require('node:path');
const {pathToFileURL} = require('node:url');

const file = path.resolve(__dirname, '../../docs/prototypes/agent-workbench/navigation/work-icons.js');
const icons = import(pathToFileURL(file));
const source = readFileSync(file, 'utf8');

test('a Harness upgrade requires reviewing the work-icon mapping against the staged client', () => {
  const lock = readFileSync(path.resolve(__dirname, '../harness/runtime/package-lock.json'));
  assert.equal(createHash('sha256').update(lock).digest('hex'),
    '16025332dd585e24165c6a26727d10f2a83e274206fa1510b6e9c9c0810de870',
    'Run desktop/harness/tests/icons.mjs with the new stage and check new work rows before updating this receipt');
});

test('work rows use the approved D artwork, including distinct meanings for shared upstream icons', async () => {
  const {workIcon, toolIcons} = await icons;
  const symbols = [...source.matchAll(/<symbol id="ft-work-([^"]+)" viewBox="0 0 (\d+) (\d+)"/g)];
  const names = new Set(symbols.map(match => match[1]));
  const extras = new Set(['wrap', 'nowrap', 'copy']);
  const original = symbols.filter(match => !extras.has(match[1]));
  assert.equal(original.length, 47);
  assert.equal(symbols.length, names.size, 'each work symbol has a unique id');
  const art = source.match(/<defs>([\s\S]+?)<symbol id="ft-work-copy"/)[1];
  assert.equal(createHash('sha256').update(art.replace(/\s+/g, ' ')).digest('hex'),
    '4282203de7ec973bc53439281402f1ce9bc911d3dbe60931f02e7f482d43187d', 'review changes to the 47 approved D symbols');
  for (const name of extras) assert.ok(names.has(name));
  for (const [name, tools] of Object.entries(toolIcons)) {
    assert.ok(names.has(name));
    for (const tool of tools) assert.equal(workIcon({tool}), name);
  }
  assert.equal(symbols.filter(match => match[2] === '20' && match[3] === '20').length, 40);
  assert.equal(source.match(/<use href="#ft-work-frame"/g).length, 40);
  for (const [activity, expected] of Object.entries({
    thinking: 'think', read: 'read', readImage: 'image', search: 'search', edit: 'edit',
    write: 'write', commands: 'command', code: 'code', webSearch: 'globe', webFetch: 'webfetch',
    subagents: 'agent', plan: 'plan', questions: 'question', tools: 'tool', context: 'context',
  })) {
    assert.equal(workIcon({activity}), expected);
    assert.ok(names.has(expected));
  }
  for (const [input, expected] of [
    [{tool:'read_image', glyph:'browse'}, 'image'], [{tool:'write', glyph:'edit'}, 'write'],
    [{tool:'web_fetch', glyph:'browse'}, 'webfetch'], [{tool:'cua', glyph:'sparkle'}, 'monitor'],
    [{program:true, glyph:'sparkle'}, 'message'], [{program:true, glyph:'hub'}, 'hub'],
    [{program:true, previous:'message'}, 'message'], [{previous:'command'}, 'command'],
    [{activity:'future-action', glyph:'browse'}, 'tool'], [{glyph:'future-glyph'}, 'tool'],
  ]) {
    assert.equal(workIcon(input), expected);
    assert.ok(names.has(expected));
  }
});

test('packaging detects missing or reverted work artwork and adapter code', async t => {
  const {verifyWorkIconFiles} = await import('../harness/runtime/verify-work-icons.mjs');
  const root = await mkdtemp(path.join(tmpdir(), 'ft-work-art-'));
  t.after(() => rm(root, {recursive:true, force:true}));
  const sources = {
    'ui/navigation/work-icons.js': file,
    'client/embed/client.js': path.resolve(__dirname, '../harness/client/embed/client.js'),
    'workbench/gateway.mjs': path.resolve(__dirname, '../harness/workbench/gateway.mjs'),
  };
  for (const [name, input] of Object.entries(sources)) {
    const output = path.join(root, name);
    await mkdir(path.dirname(output), {recursive:true});
    await copyFile(input, output);
  }
  await verifyWorkIconFiles(root);
  for (const [name, input] of Object.entries(sources)) {
    const output = path.join(root, name);
    await writeFile(output, '// stale module');
    await assert.rejects(verifyWorkIconFiles(root), /Unexpected packaged Agent/);
    await copyFile(input, output);
  }
  await rm(path.join(root, 'ui/navigation/work-icons.js'));
  await assert.rejects(verifyWorkIconFiles(root), {code:'ENOENT'});
});
