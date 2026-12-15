'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { startupTarget } = require('./installed-startup-journey.cjs');
const { titlebarTarget } = require('./installed-titlebar-journey.cjs');

// Exercise the real attachment handler with the lifecycle that exposed the race:
// both renderers start blank, then one becomes the local file and one the app.
function targetHarness() {
  const source = fs.readFileSync(path.join(__dirname, 'installed-app-smoke.cjs'), 'utf8');
  const start = source.indexOf('    let startupFrames;');
  const end = source.indexOf("    await cdp.send('Target.setAutoAttach'", start);
  assert.ok(start >= 0 && end > start);
  const calls = [], urls = new Map();
  let callback, infoGate;
  const sessions = new Map(), heldBusinessSessions = new Set(), debuggerSessions = new Set();
  const context = vm.createContext({ startupTarget, titlebarTarget, sessions, heldBusinessSessions, debuggerSessions,
    startupInspectionHeld:true, instrumentationFailed:false, errorCount:0, report:{},
    businessOrigin(value) {
      try { const u = new URL(value); return u.protocol === 'http:' && u.hostname === '127.0.0.1'
        && u.port && u.pathname === '/' && !u.username && !u.password ? u.origin : null; } catch { return null; }
    },
    cdp:{onEvent(fn) { callback = fn; },send(method, params, sessionId) {
      calls.push({method,sessionId});
      if (method === 'Target.getTargetInfo') return infoGate || Promise.resolve({targetInfo:{url:urls.get(params.targetId)}});
      return Promise.resolve({});
    }},
  });
  vm.runInContext(source.slice(start, end), context);
  return { calls, sessions, heldBusinessSessions, urls,
    watchFrames(receive) { context.receive = receive; vm.runInContext('startupFrames = receive', context); },
    emit(message) { callback(message); },
    attach(id, url) { callback({method:'Target.attachedToTarget',params:{sessionId:id,targetInfo:{targetId:id,type:'page',url}}}); },
    pause(id) { callback({method:'Debugger.paused',sessionId:id,params:{}}); },
    blockInfo() { let resolve; infoGate = new Promise(yes => { resolve = yes; }); return resolve; },
    releaseFlag() { vm.runInContext('startupInspectionHeld = false', context); },
    flush:() => new Promise(resolve => setImmediate(resolve)),
    healthy:() => vm.runInContext('!instrumentationFailed', context),
  };
}

test('a blank startup target later classified as the local ASAR file is resumed, never held as business', async () => {
  const h = targetHarness(); h.attach('startup','about:blank'); await h.flush();
  h.urls.set('startup','file:///C:/SYN/FundsTrace/resources/app.asar/startup/index.html');
  h.pause('startup'); await h.flush();
  assert.equal(h.heldBusinessSessions.size,0);
  assert.ok(h.calls.some(call => call.method === 'Debugger.resume'));
  assert.ok(h.calls.some(call => call.method === 'Debugger.disable'));
  assert.equal(h.healthy(),true);
});

test('a persistent local caption is never held by business startup instrumentation',async()=>{
  const h=targetHarness();h.attach('caption','about:blank');await h.flush();
  h.urls.set('caption','file:///C:/SYN/FundsTrace/resources/app.asar/titlebar/index.html');
  h.pause('caption');await h.flush();
  assert.equal(h.heldBusinessSessions.size,0);
  assert.ok(h.calls.some(call=>call.method==='Debugger.resume'));
  assert.ok(h.calls.some(call=>call.method==='Debugger.disable'));
  assert.equal(h.healthy(),true);
});

test('a blank target is not kept paused until its URL is proven to be the actual business root', async () => {
  const h = targetHarness(); h.attach('app',''); await h.flush();
  h.urls.set('app','about:blank'); h.pause('app'); await h.flush();
  assert.equal(h.heldBusinessSessions.size,0);
  h.urls.set('app','http://127.0.0.1:54321/'); h.pause('app'); await h.flush();
  assert.equal(h.heldBusinessSessions.has('app'),true);
  assert.equal(h.sessions.get('app').paused,true);
  assert.equal(h.healthy(),true);
});

test('release during an asynchronous classification resumes the renderer instead of adding a late hold', async () => {
  const h = targetHarness(); h.attach('app','about:blank'); await h.flush();
  const resolve = h.blockInfo(); h.pause('app'); h.releaseFlag();
  resolve({targetInfo:{url:'http://127.0.0.1:54321/'}}); await h.flush();
  assert.equal(h.heldBusinessSessions.size,0);
  assert.ok(h.calls.some(call => call.method === 'Debugger.resume'));
  assert.ok(h.calls.some(call => call.method === 'Debugger.disable'));
  assert.equal(h.healthy(),true);
});

test('installed startup accepts only complete numeric Main milestones, once each', () => {
  const { EventEmitter } = require('node:events');
  const source = fs.readFileSync(path.join(__dirname, 'installed-app-smoke.cjs'), 'utf8');
  const start = source.indexOf('function observeStartupEvents(');
  const end = source.indexOf('function boot(', start);
  assert.ok(start > 0 && end > start);
  const stream = Object.assign(new EventEmitter(), { setEncoding: encoding => assert.equal(encoding, 'utf8') });
  const times = vm.runInNewContext(source.slice(start, end) + 'observeStartupEvents(stream)', { stream });
  stream.emit('data', 'untrusted [startup] {"phase":"entered","sinceLaunchMs":1}\r\n' +
    '[startup] {"phase":"input-ready","sinceLaunchMs":3,"private":"SYN"}\n' +
    '[startup] {"phase":"session-bound","sinceLaunchMs":22050}\r\n[startup] {"phase":"input-');
  assert.deepEqual({ ...times }, { 'session-bound': 22050 });
  stream.emit('data', 'ready","sinceLaunchMs":23000}\n[startup] {"phase":"input-ready","sinceLaunchMs":10}\n');
  assert.deepEqual({ ...times }, { 'session-bound': 22050, 'input-ready': 23000 });
});


test('starting frame observation preserves the target listener and its error checks', async () => {
  const h = targetHarness(), events = [];
  h.watchFrames(message => events.push(message.method));
  h.attach('startup', 'file:///C:/SYN/FundsTrace/resources/app.asar/startup/index.html');
  await h.flush();
  h.emit({method:'Runtime.bindingCalled', sessionId:'startup', params:{name:'__fundsTraceStartupFrame'}});
  assert.deepEqual(events, ['Target.attachedToTarget', 'Runtime.bindingCalled']);
  assert.ok(h.sessions.has('startup'));
  assert.ok(h.healthy());
});

test('installed renderer fault diagnostics expose only the fixed event, script and line', () => {
  const source = fs.readFileSync(path.join(__dirname, 'installed-app-smoke.cjs'), 'utf8');
  const start = source.indexOf('  function reportPageFault(');
  const end = source.indexOf('  let errorCount = 0', start);
  assert.ok(start >= 0 && end > start);
  const report = {};
  const record = vm.runInNewContext(source.slice(start,end) + '\nreportPageFault', {report});
  record({method:'Runtime.exceptionThrown',params:{exceptionDetails:{
    text:'SYN private text',url:'file:///SYN/local/live.js?secret=SYN',lineNumber:211}}});
  record({method:'Runtime.consoleAPICalled',params:{type:'error',args:['SYN contents'],
    stackTrace:{callFrames:[{url:'file:///SYN/unregistered.js',lineNumber:-1}]}}});
  for (let i = 0; i < 7; i++) record({method:'Inspector.targetCrashed'});
  const saved = JSON.stringify(report);
  assert.ok(!saved.includes('SYN'));
  assert.deepEqual(JSON.parse(saved).rendererFaults, [
    {kind:'Runtime.exceptionThrown',script:'live',line:212},
    {kind:'Runtime.consoleAPICalled',script:'other',line:0},
    ...Array(3).fill({kind:'Inspector.targetCrashed',script:'other',line:0}),
  ]);
});

test('unclassified renderer faults retain a bounded source category and lifecycle step without private content', () => {
  const source = fs.readFileSync(path.join(__dirname, 'installed-app-smoke.cjs'), 'utf8');
  const start = source.indexOf('  function reportPageFault(');
  const end = source.indexOf('  let errorCount = 0', start);
  const report = {};
  const record = vm.runInNewContext(source.slice(start,end) + '\nreportPageFault',
    {report,stage:'workspaceGraphLinkOpened'});
  record({method:'Runtime.consoleAPICalled',params:{type:'error',args:['SYN-raw'],
    stackTrace:{callFrames:[
      {url:'http://127.0.0.1/__agent/SYN-id/SYN-path.js?SYN',lineNumber:3617,columnNumber:8,functionName:'SYN'},
      {url:'http://127.0.0.1/__agent/ui/SYN.js',lineNumber:3,columnNumber:2},
      {url:'node:electron/js2c/SYN',lineNumber:0,columnNumber:4},
      {url:'file:///SYN',lineNumber:3,columnNumber:6}
    ]}}});
  const encoded = JSON.stringify(report);
  assert.ok(!/SYN|127\.0\.0\.1|http:|file:/.test(encoded));
  const [event] = JSON.parse(encoded).rendererFaults;
  assert.equal(event.line,3618);
  assert.equal(event.step,'workspaceGraphLinkOpened');
  assert.deepEqual(event.locations, [['agent',3618,9],['agent-ui',4,3],['electron',1,5]]);
  record({method:'Runtime.consoleAPICalled',params:{type:'error',
    args:[{value:'Sidebar Session opening failed:'},{value:'SYN details'}],
    stackTrace:{callFrames:[{url:'http://127.0.0.1/__agent/SYN/data.js',lineNumber:3617}]}}});
  assert.equal(report.rendererFaults[1].site,'sidebar-open');
  assert.ok(!/SYN|Sidebar Session/.test(JSON.stringify(report)));
});
