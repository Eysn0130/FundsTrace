'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const models = require('../models.cjs');

// Run the installed journey's decision and probes without starting an application.
const source = fs.readFileSync(path.join(__dirname, '../harness/tests/installed-model-journey.mjs'), 'utf8');
const begin = source.indexOf("console.log('FTQA memory MiB'");
const end = source.indexOf("phase('passed');", begin);
assert.ok(begin > 0 && end > begin);
const journey = vm.compileFunction(`return (async () => { ${source.slice(begin, end)} })()`,
  ['process', 'os', 'assert', 'console', 'phase', 'start', 'stop', 'panel', 'state', 'snapshot',
    'evaluate', 'fs', 'path', 'root']);

function fixture({ memory = 8 * 2 ** 30, accept, visibleSwitch = false, created = false, saved = false } = {}) {
  const calls = [], phases = [];
  const service = models.modelService({ totalMemory: 8 * 2 ** 30, enabled: true });
  const electron = {
    contextBridge: { exposeInMainWorld(name, bridge) { window[name] = bridge; } },
    ipcRenderer: { on() {}, invoke(channel, action) {
      assert.equal(channel, 'funds-trace:models');
      calls.push(action);
      return action === accept ? { phase: 'idle' } : service.action(action);
    } },
  };
  const window = { addEventListener() {} };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../preload.cjs'), 'utf8'), {
    window, require(name) { assert.equal(name, 'electron'); return electron; },
  });
  const document = {
    querySelector: () => ({ innerText: '本机内存不足 16 GB，智能判断（2+1）不启用。' }),
    querySelectorAll: selector => [{ getClientRects: () => visibleSwitch && /input|switch/.test(selector) ? [1] : [] }],
  };
  const disk = {
    async lstat() { if (!created) throw Object.assign(new Error(), { code: 'ENOENT' }); return {}; },
    async readFile() { return JSON.stringify(saved ? { fund_model_auto: '0' } : {}); },
  };
  const run = (...args) => journey({ argv: ['node', 'journey', ...args], env: { APPDATA: 'synthetic' } },
    { totalmem: () => memory }, assert, { log() {} }, value => phases.push(value), () => phases.push('start'),
    () => phases.push('stop'), () => {}, service.snapshot(), () => service.snapshot(),
    expression => vm.runInNewContext(expression, { window, document }), disk, path, 'synthetic-models');
  return { run, calls, phases };
}

test('the low-memory installed check probes all five Main actions via preload and never qualifies the full job', async () => {
  const low = fixture();
  await low.run('--low-memory-only');
  assert.deepEqual(low.calls, ['start', 'pause', 'import', 'auto-on', 'auto-off']);
  assert.equal(low.phases.at(-1), 'low-memory-only passed');
  const full = fixture();
  await assert.rejects(full.run(), /low-memory/);
  assert.deepEqual(full.calls, low.calls);
  const supported = fixture({ memory: 14 * 2 ** 30 });
  await assert.rejects(supported.run('--low-memory-only'), /low-memory/);
  assert.ok(!supported.phases.includes('start'));
});

test('a visible switch, accepted action, model directory or saved switch fails low-memory acceptance', async () => {
  for (const accept of ['start', 'pause', 'import', 'auto-on', 'auto-off']) {
    const profile = fixture({ accept });
    await assert.rejects(profile.run('--low-memory-only'), { code: 'ERR_ASSERTION' });
    assert.equal(profile.calls.at(-1), accept);
  }
  for (const failure of [{ visibleSwitch: true }, { created: true }, { saved: true }])
    await assert.rejects(fixture(failure).run('--low-memory-only'), { code: 'ERR_ASSERTION' });
});
