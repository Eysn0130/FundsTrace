'use strict';

// The installed Windows app hands the backend its local model runtime: llama.cpp in resources/llama and the three
// weights in the model folder. Either a well-formed description or nothing; the app always starts.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { launchConfig, modelRuntimeConfig, LLAMA_SERVER, REVIEW_NODE, REVIEW_ARCHIVE } = require('../host-policy.cjs');
const { bootstrapLine, BOOTSTRAP_LIMIT } = require('../backend.cjs');
const { loadManifest, MEMORY_FLOOR } = require('../models.cjs');

const GiB = 1024 ** 3;
const WINDOWS_RESOURCES = 'C:\\Users\\张 三\\AppData\\Local\\Programs\\FundsTrace\\resources';
const WINDOWS_MODELS = 'C:\\Users\\张 三\\AppData\\Local\\FundsTrace\\models';

function packagedResources(t) {
  const resources = fs.mkdtempSync(path.join(os.tmpdir(), 'funds-trace-resources '));
  t.after(() => fs.rmSync(resources, { recursive: true, force: true }));
  fs.mkdirSync(path.join(resources, 'backend'));
  fs.writeFileSync(path.join(resources, 'backend', 'build-manifest.json'), JSON.stringify({ protocol: 1, platform: 'win32', arch: 'x64' }));
  fs.writeFileSync(path.join(resources, 'backend', 'funds-trace-backend.exe'), 'not executed');
  return resources;
}

test('the installed Windows app describes the pinned server and the manifest weights in the model folder', () => {
  const value = modelRuntimeConfig({ resourcesPath: WINDOWS_RESOURCES, localModels: { directory: WINDOWS_MODELS, totalMemory: 16 * GiB } });
  const manifest = new Map(loadManifest().files.map(file => [file.id, file]));
  assert.deepEqual(value, {
    server: `${WINDOWS_RESOURCES}\\llama\\${LLAMA_SERVER}`,
    lowMemory: false,
    weights: Object.fromEntries(['d1-2b', 'd3-nano', 'qwen35-9b', 'qwen3-embedding-06b'].map(role => [role, {
      path: `${WINDOWS_MODELS}\\${manifest.get(role).name}`, bytes: manifest.get(role).bytes, sha256: manifest.get(role).sha256 }])),
    review: { archive: `${WINDOWS_RESOURCES}\\${REVIEW_ARCHIVE}`, unpackRoot: 'C:\\Users\\张 三\\AppData\\Local\\FundsTrace\\r',
      node: `${WINDOWS_RESOURCES}\\review-runtime\\${REVIEW_NODE}` },
  });
  // A manifest without the knowledge base's embedding model still describes the three review weights.
  const older = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'funds-trace-manifest-')), 'manifest.json');
  const shipped = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'model-manifest.json'), 'utf8'));
  fs.writeFileSync(older, JSON.stringify({ ...shipped, files: shipped.files.filter(file => file.id !== 'qwen3-embedding-06b') }));
  try {
    const three = modelRuntimeConfig({ resourcesPath: WINDOWS_RESOURCES, localModels: { directory: WINDOWS_MODELS, totalMemory: 16 * GiB, manifestFile: older } });
    assert.deepEqual(Object.keys(three.weights), ['d1-2b', 'd3-nano', 'qwen35-9b']);
  } finally { fs.rmSync(path.dirname(older), { recursive: true, force: true }); }
  // The same memory verdict as the download service.
  assert.equal(modelRuntimeConfig({ resourcesPath: WINDOWS_RESOURCES, localModels: { directory: WINDOWS_MODELS, totalMemory: MEMORY_FLOOR - 1 } }).lowMemory, true);
  assert.equal(modelRuntimeConfig({ resourcesPath: WINDOWS_RESOURCES, localModels: { directory: WINDOWS_MODELS, totalMemory: MEMORY_FLOOR } }).lowMemory, false);
  assert.equal(modelRuntimeConfig({ resourcesPath: WINDOWS_RESOURCES, localModels: { directory: WINDOWS_MODELS, totalMemory: undefined } }).lowMemory, true);
});

test('a model description that cannot be formed leaves the models off instead of the app', t => {
  for (const localModels of [undefined, null, { directory: 'models', totalMemory: 16 * GiB }, { directory: '\\models', totalMemory: 16 * GiB },
    { directory: 'C:models', totalMemory: 16 * GiB },
    { directory: WINDOWS_MODELS, totalMemory: 16 * GiB, manifestFile: path.join(os.tmpdir(), 'missing-funds-trace-manifest.json') }])
    assert.equal(modelRuntimeConfig({ resourcesPath: WINDOWS_RESOURCES, localModels }), undefined);
  const broken = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'funds-trace-manifest-')), 'manifest.json');
  t.after(() => fs.rmSync(path.dirname(broken), { recursive: true, force: true }));
  const manifest = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'model-manifest.json'), 'utf8'));
  fs.writeFileSync(broken, JSON.stringify({ ...manifest, files: manifest.files.filter(file => file.id !== 'qwen35-9b') }));
  assert.equal(modelRuntimeConfig({ resourcesPath: WINDOWS_RESOURCES, localModels: { directory: WINDOWS_MODELS, totalMemory: 16 * GiB, manifestFile: broken } }), undefined);
});

test('only the installed Windows app, outside synthetic and trial runs, starts local models', t => {
  const resources = packagedResources(t);
  const dataDir = path.join(resources, 'data');
  const localModels = { directory: WINDOWS_MODELS, totalMemory: 16 * GiB };
  const packaged = launchConfig({ packaged: true, platform: 'win32', arch: 'x64', resourcesPath: resources, dataDir, localModels, env: {} });
  // Off Windows the temporary resources folder is a POSIX path, which is no drive or UNC root: no models then either.
  if (process.platform === 'win32') assert.equal(packaged.modelRuntime.server, path.win32.join(resources, 'llama', LLAMA_SERVER));
  else assert.equal(Object.hasOwn(packaged, 'modelRuntime'), false);
  assert.equal(Object.hasOwn(launchConfig({ packaged: true, platform: 'win32', arch: 'x64', resourcesPath: resources, dataDir, env: {} }), 'modelRuntime'), false);
  const python = path.join(resources, 'python'); fs.writeFileSync(python, 'not executed');
  for (const config of [
    launchConfig({ packaged: false, platform: 'win32', repoRoot: resources, python, dataDir, localModels, env: {} }),
    launchConfig({ packaged: false, platform: 'win32', repoRoot: resources, python, dataDir, synthetic: true, localModels, env: {} }),
  ]) assert.equal(Object.hasOwn(config, 'modelRuntime'), false);
  fs.writeFileSync(path.join(resources, 'backend', 'build-manifest.json'), JSON.stringify({ protocol: 1, platform: 'darwin', arch: 'arm64' }));
  fs.writeFileSync(path.join(resources, 'backend', 'funds-trace-backend'), 'not executed');
  assert.equal(Object.hasOwn(launchConfig({ packaged: true, platform: 'darwin', arch: 'arm64', resourcesPath: resources, dataDir, localModels, env: {} }), 'modelRuntime'), false);
});

test('a bootstrap line that would pass the backend limit drops the models, never the start', () => {
  const base = { protocol: 1, token: 'a'.repeat(64), dataDir: 'C:\\Users\\张 三\\AppData\\Roaming\\FundsTrace\\data', synthetic: false };
  const runtime = directory => modelRuntimeConfig({ resourcesPath: WINDOWS_RESOURCES, localModels: { directory, totalMemory: 16 * GiB } });
  assert.equal(bootstrapLine(base, undefined), JSON.stringify(base));
  assert.deepEqual(JSON.parse(bootstrapLine(base, runtime(WINDOWS_MODELS))).modelRuntime, runtime(WINDOWS_MODELS));
  // Characters, not UTF-8 bytes, as the backend reads them: find the longest folder of CJK characters that still fits.
  // The growing folder holds the model folder, so the review's unpack folder beside it grows with it.
  const folder = length => `C:\\${'模'.repeat(length)}\\models`;
  const fits = length => [...bootstrapLine(base, runtime(folder(length)))].length;
  let length = 1;
  while (JSON.parse(bootstrapLine(base, runtime(folder(length + 1)))).modelRuntime) length += 1;
  assert.equal(fits(length) + 1 <= BOOTSTRAP_LIMIT, true, 'the newline counts');
  assert.equal(fits(length) + 1 > BOOTSTRAP_LIMIT - 5, true, 'four weights and the review unpack folder grow by five characters per character of the folder');
  assert.ok(Buffer.byteLength(bootstrapLine(base, runtime(folder(length)))) > BOOTSTRAP_LIMIT, 'the limit is in characters');
  assert.equal(bootstrapLine(base, runtime(folder(length + 1))), JSON.stringify(base));
  // Five: the growth is real, so the bound above is tight.
  const full = length => [...JSON.stringify({ ...base, modelRuntime: runtime(folder(length)) })].length;
  assert.equal(full(length + 1) - full(length), 5);
});
