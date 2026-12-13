'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

test('packaging builds the first conversation menu into the delivered UI from the checked Harness tree', async () => {
  const desktop = path.resolve(__dirname, '..');
  const script = fs.readFileSync(path.join(desktop, '../scripts/build-windows.ps1'), 'utf8');
  const install = script.indexOf('npm.cmd --prefix scripts/agent_preview/native-ui ci --ignore-scripts');
  assert.ok(install >= 0 && install < script.indexOf('npm.cmd run pack:win'));
  const root = path.join(desktop, 'synthetic-resources');
  const stage = path.resolve(desktop, '../build/desktop/harness/stage');
  const calls = [];
  // Stop at the menu build. No external resources, native binary or installer are needed.
  const stop = new Error('synthetic menu build failed');
  const builder = vm.runInNewContext(fs.readFileSync(path.join(desktop, 'electron-builder.cjs'), 'utf8') +
    '\nmodule.exports', {
    module: {}, __dirname:desktop, process:{platform:'win32'},
    require(name) {
      if (name === './harness/runtime/verify.cjs') return {
        verifyNode:async () => {},
        verifyStage:async (tree, options) => { calls.push(['verify', tree, options.mode]); },
      };
      if (name === '../scripts/agent_preview/native-ui/build.cjs') return {
        buildCommandMenu:async (tree, target) => { calls.push(['build', tree, target]); throw stop; },
      };
      return require(name);
    },
  });
  await assert.rejects(builder.afterPack({electronPlatformName:'win32', packager:{getResourcesDir:()=>root}}), error => error === stop);
  assert.deepEqual(calls, [['verify', stage, 'full'], ['build', stage, path.join(root, 'harness-adapter/ui/dsh')]]);
});
