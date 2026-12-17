'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, 'installed-app-smoke.cjs'), 'utf8').replace(/\r\n/g, '\n');

function section(from, to) {
  const start = source.indexOf(from), end = source.indexOf(to, start);
  assert.ok(start >= 0 && end > start);
  return source.slice(start, end);
}

// Run the installed close branches with independent process and port observations.
function closeFlow(counts, ports, mode = 'startup', inspections = []) {
  const helpers = source.slice(source.indexOf('async function portClosed('), source.indexOf('async function assertStartupData('));
  const branch = mode === 'startup' ? section('    if (config.startupClose) {', "    if (!priorClientOnly) await check('installedStartupAnimationAndBounds'")
    : mode === 'fresh' ? section("    await check('noPageExceptions'", "    await check('clientCreatedDefaultData'")
    : mode === 'relaunch' ? section('      const waitForRestartedBackendRelease', '\n    });')
    : section("\n  await check('noPageExceptions'", '\n  if (rememberedPresentation) {');
  const primary = { child:{pid:1234}, done:mode === 'relaunch' }, restarted = { child:{pid:5678}, done:false };
  const owner = mode === 'relaunch' ? restarted : primary;
  const item = { targetId:'body', sessionId:'paused', paused:true, beforeScriptExecution:true, ready:true };
  const calls = [], report = {titlebar:{}};
  const run = () => vm.runInNewContext(`${helpers}
    portClosed = observePort;
    primary.exited = restarted.exited = Promise.resolve({code:0, signal:null});
    (async () => { ${branch} })()`, {
    assert, path, URL, AbortSignal, primary, restarted, process:{env:{}}, report, delay:async () => {}, startupInspectionHeld:true,
    config:{startupClose:mode === 'startup', installRoot:"C:\\SYN's 应用"}, page:{origin:'http://127.0.0.1:41234'},
    updateFixture:mode === 'update', rememberedPresentation:null, clickElement(){}, titlebarPage:{},
    runInstalledUpdateJourney:async () => { calls.push('update'); primary.done = true; },
    evaluate:async expression => { assert.equal(expression, 'window.close()'); calls.push('close'); restarted.done = true; },
    instrumentationFailed:false, errorCount:0,
    heldBusinessSessions:new Set(['paused']), sessions:new Map([['body', item]]),
    cdp:{send:async () => ({targetInfo:{type:'page', targetId:'body', url:'http://127.0.0.1:41234/'}})},
    businessOrigin:url => new URL(url).origin, check:(_, action) => action(), bounded:value => value,
    until:async (check, ms) => {
      if (owner.done) assert.equal(ms, 15000);
      for (let i = 0; i < 3; ++i) { const value = await check(); if (value) return value; }
      throw new Error('TIMEOUT');
    },
    nativeStartupWindow:async (_root, _pid, { action = 'Inspect' } = {}) => {
      // The close check first reads that the process shows exactly one window.
      if (action === 'Inspect') {
        const windows = inspections.shift();
        if (!windows) return {status:'passed'};
        report.startupNativeFailure = {ownedWindows:{count:windows.length, windows:windows.map(kind => ({kind}))}};
        throw new Error('ERR_ASSERTION');
      }
      calls.push('close'); primary.done = true;
      return {status:'passed', interaction:{CloseButtonClicked:true, WindowClosedObserved:true}};
    },
    observePort:async port => { assert.equal(port, 41234); calls.push('port'); return ports.shift(); },
    execFile(){}, promisify:() => async (file, args, options) => {
      calls.push('query');
      assert.equal(file, 'pwsh.exe');
      assert.match(args.at(-1), /Get-CimInstance Win32_Process .*?-Property ProcessId -ErrorAction Stop/);
      assert.doesNotMatch(args.at(-1), /CommandLine|SYN/);
      assert.equal(options.env.FUNDS_TRACE_CI_BACKEND_FILTER,
        String.raw`ParentProcessId=${owner.child.pid} AND ExecutablePath='C:\\SYN\'s 应用\\resources\\backend\\funds-trace-backend.exe'`);
      const count = counts.shift();
      if (count instanceof Error) throw count;
      return {stdout:`${count}\r\n`};
    },
  });
  return { run, calls, report };
}

test('a closed gateway cannot hide a live sidecar, and sidecar exit cannot hide an open port', async () => {
  await assert.rejects(closeFlow([1,1,1,1], [true,true,true]).run(), /TIMEOUT/);
  await assert.rejects(closeFlow([1,0,0,0], [false,false,false]).run(), /TIMEOUT/);
  const flow = closeFlow([1,1,0,0], [true,false,true]);
  await flow.run();
  assert.deepEqual(flow.calls, ['query','close','query','port','query','port','query','port']);
});

test('ownership must be unique before close and a failed or empty CIM query never proves exit', async () => {
  for (const count of [0, 2, '', new Error('CIM unavailable')]) {
    const flow = closeFlow([count], [true]);
    await assert.rejects(flow.run());
    assert.deepEqual(flow.calls, ['query']);
  }
  for (const count of ['', '0\nunexpected', new Error('CIM unavailable')])
    await assert.rejects(closeFlow([1,count], [true]).run());
});

for (const mode of ['fresh', 'normal', 'update', 'relaunch'])
  test(`${mode} binds its own backend before exit and checks both observations after exit`, async () => {
    const flow = closeFlow([1,0], [true], mode);
    await flow.run();
    assert.deepEqual(flow.calls, ['query', mode === 'update' ? 'update' : 'close', 'query', 'port']);
  });

test('the close waits for one window and marks an extra window that is not a tooltip, even a passing one', async () => {
  const flow = closeFlow([1,0], [true], 'normal', [['chromium-window','tooltip'], ['chromium-window','dialog']]);
  await flow.run();
  assert.deepEqual(flow.calls, ['query','close','query','port']);
  assert.deepEqual(JSON.parse(JSON.stringify(flow.report.normalCloseWindowWaits)), {notTooltipSeen:true, waits:[
    {count:2, kinds:['chromium-window','tooltip'], notTooltip:false},
    {count:2, kinds:['chromium-window','dialog'], notTooltip:true}]});
  assert.equal(flow.report.startupNativeFailure, undefined);
  const tooltip = closeFlow([1,0], [true], 'normal', [['chromium-window','tooltip']]);
  await tooltip.run();
  assert.equal(tooltip.report.normalCloseWindowWaits.notTooltipSeen, false);
});
