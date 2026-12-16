'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { startupFrames, startupTarget, assertLayout, assertWaitingObservation, assertHandoffObservation,
  assertNativeWindowBounds, expectedStartupBounds, assertNativeClientGeometry, frameSummary, VIEWPORTS, DEVICE_SCALES } = require('./installed-startup-journey.cjs');

function layout(width = 1440, height = 880, dpr = 1) {
  const unscaledHeight = 351, scale = Math.min(1.12, (width - 48) / 380, (height - 48) / unscaledHeight);
  const lift = Math.max(0, height / 2 + (unscaledHeight - 66) * scale - (height - 24));
  const group = { x:(width - 380 * scale) / 2, y:height / 2 - lift - 66 * scale,
    width:380 * scale, height:unscaledHeight * scale };
  const box = (w, h, y) => ({ x:width / 2 - w * scale / 2, y:group.y + y * scale,
    width:w * scale, height:h * scale });
  return { phase:'waiting', motion:'full', viewport:{ width, height, dpr }, overflow:{ width, height },
    surface:{ x:0, y:0, width, height }, brand:group, intrinsic:{ width:380, height:unscaledHeight }, scale,
    fonts:{ cn:44, en:17.5 }, loadingSlot:54,
    resources:{ iconLoaded:true, stylesheetLoaded:true, rendererInitialized:true },
    boxes:{ mark:box(132, 132, 0), caption:box(240, 111, 156), 'cn-name':box(106, 49, 156),
      wordmark:box(128, 24, 213), subtitle:box(240, 18, 249), wait:box(320, 54, 297),
      'wait-track':box(320, 32, 297), 'wait-telemetry':box(180, 18, 333) } };
}

function sample(time, phase, exitOpacity, backdropOpacity = 1, overrides = {}) {
  const { brand, boxes } = layout();
  return { time, phase, exitOpacity, backdropOpacity, progress:.5, contentOpacity:1, veilMasked:false,
    motion:'full', brandOpacity:1, captionOpacity:1, waitOpacity:1, brandPresent:true, brandVisible:true,
    width:1440, height:880, brand, mark:boxes.mark, caption:boxes.caption, wait:boxes.wait, ...overrides };
}
function observation(samples, installedAt = 500) {
  return { installedAt, samples, resourceErrors:0, scriptErrors:0, cspViolations:0 };
}
function waiting() {
  return observation([
    sample(500, 'waiting', 1, 1, { progress:.18 }),
    sample(1200, 'waiting', 1, 1, { progress:.42 }),
    sample(1800, 'waiting', 1, 1, { progress:.55 }),
    sample(2200, 'waiting', 1, 1, { progress:.62 }),
  ]);
}
function handoff({ reduced = false } = {}) {
  const quintic = value => { const x = Math.max(0, Math.min(1, value)); return x*x*x*(x*(x*6-15)+10); };
  if (reduced) {
    return observation([[0, 1], [14, .9975], [35, .917], [70, .5], [105, .083], [126, .0025], [140, 0]]
      .map(([time, opacity], index) => sample(3000 + time, index === 6 ? 'complete' : 'handoff', opacity, 1,
        { motion:'reduce', progress:1, contentOpacity:1, brandOpacity:1, veilMasked:false })));
  }
  const times = [0, 180, 480, 820, 1120, 1420, 1580, 1650];
  return observation(times.map((elapsed, index) => {
    const p = Math.max(0, Math.min(1, (elapsed - 180) / (1650 - 180)));
    const contentOpacity = 1 - quintic((p - .26) / .6);
    const exitOpacity = 1 - quintic((p - .72) / .28);
    return sample(3000 + elapsed, index === times.length - 1 ? 'complete' : 'handoff', exitOpacity, 1,
      { motion:'full', progress:1, contentOpacity, brandOpacity:contentOpacity, veilMasked:p > 0 });
  }));
}

test('hidden Windows frame geometry preserves raw resize borders and validates Electron logical bounds',()=>{
  const examples=[
    {window:{x:24,y:32,width:976,height:672},electronWindow:{x:32,y:32,width:960,height:664},
      frameInsets:{left:8,top:0,right:8,bottom:8},minTrack:{width:976,height:648},electronMinTrack:{width:960,height:640},
      scaleFactor:1,workArea:{x:0,y:0,width:1024,height:728}},
    {window:{x:-1612,y:-68,width:1464,height:1008},electronWindow:{x:-1600,y:-68,width:1440,height:996},
      frameInsets:{left:12,top:0,right:12,bottom:12},minTrack:{width:1464,height:972},electronMinTrack:{width:1440,height:960},
      scaleFactor:1.5,workArea:{x:-1920,y:-100,width:1920,height:1200}},
    {window:{x:48,y:64,width:1952,height:1344},electronWindow:{x:64,y:64,width:1920,height:1328},
      frameInsets:{left:16,top:0,right:16,bottom:16},minTrack:{width:1952,height:1296},electronMinTrack:{width:1920,height:1280},
      scaleFactor:2,workArea:{x:0,y:0,width:2048,height:1456}},
  ];
  const expected={width:960,height:664,minWidth:960,minHeight:640};
  for(const value of examples) assertNativeWindowBounds(value,expected);
  for(const [mutate,code] of [
    [v=>{v.electronWindow={...v.window};},/STARTUP_NATIVE_LOGICAL_CONVERSION/],
    [v=>{v.electronMinTrack={...v.minTrack};},/STARTUP_NATIVE_MIN_TRACK_CONVERSION/],
    [v=>{v.window.width+=20;v.electronWindow.width+=20;},/STARTUP_NATIVE_DEFAULT_OR_RESIZED_BOUNDS/],
    [v=>{v.window.x+=100;v.electronWindow.x+=100;},/STARTUP_NATIVE_WORK_AREA/],
  ]) {
    const value=structuredClone(examples[0]);mutate(value);
    assert.throws(()=>assertNativeWindowBounds(value,expected),code);
  }
});

const savedWindow = (bounds, maximized = false) => JSON.stringify({ bounds: { x: 0, y: 0, ...bounds }, maximized });
function restoredNative(height) {
  return { window: { x: -8, y: 0, width: 1040, height: height + 8 },
    electronWindow: { x: 0, y: 0, width: 1024, height }, frameInsets: { left: 8, top: 0, right: 8, bottom: 8 },
    minTrack: { width: 1040, height: 728 }, electronMinTrack: { width: 1024, height: 720 },
    scaleFactor: 1, workArea: { x: 0, y: 0, width: 1024, height: 728 } };
}

test('startup expectation restores the independently saved 1024 by 725 DIP and rejects a 720 DIP window', () => {
  const raw = savedWindow({ width: 1024, height: 725 }), expected = expectedStartupBounds(restoredNative(725), raw);
  assert.deepEqual(expected, { source: 'saved', width: 1024, height: 725, minWidth: 1024, minHeight: 720 });
  assertNativeWindowBounds(restoredNative(725), expected);
  assert.throws(() => assertNativeWindowBounds(restoredNative(720), expected), /STARTUP_NATIVE_DEFAULT_OR_RESIZED_BOUNDS/);
});

test('fresh startup still requires the original 1024 by 720 DIP default on the small work area', () => {
  const expected = expectedStartupBounds(restoredNative(720));
  assert.deepEqual(expected, { source: 'default', width: 1024, height: 720, minWidth: 1024, minHeight: 720 });
  assertNativeWindowBounds(restoredNative(720), expected);
  assert.throws(() => assertNativeWindowBounds(restoredNative(725), expected), /STARTUP_NATIVE_DEFAULT_OR_RESIZED_BOUNDS/);
});

test('saved dimensions clamp to the independent work area and design minimum without changing the saved state', () => {
  const large = savedWindow({ width: 4000, height: 3000 });
  assert.deepEqual(expectedStartupBounds({ scaleFactor: 1, workArea: { width: 1280, height: 800 } }, large),
    { source: 'saved', width: 1280, height: 800, minWidth: 1280, minHeight: 720 });
  assert.equal(large, savedWindow({ width: 4000, height: 3000 }));
  assert.deepEqual(expectedStartupBounds({ scaleFactor: 1, workArea: { width: 1920, height: 1080 } }, savedWindow({ width: 800, height: 600 })),
    { source: 'saved', width: 1280, height: 720, minWidth: 1280, minHeight: 720 });
});

test('physical work areas are converted once while saved window dimensions remain DIP', () => {
  assert.deepEqual(expectedStartupBounds({ scaleFactor: 1.25, workArea: { x: -1600, y: -950, width: 1600, height: 950 } },
    savedWindow({ width: 1280, height: 724 })),
  { source: 'saved', width: 1280, height: 724, minWidth: 1280, minHeight: 720 });
  const native = { scaleFactor: 1.5, workArea: { width: 2400, height: 1500 } };
  assert.deepEqual(expectedStartupBounds(native, savedWindow({ width: 1500, height: 900 })),
    { source: 'saved', width: 1500, height: 900, minWidth: 1280, minHeight: 720 });
  assert.deepEqual(expectedStartupBounds(native),
    { source: 'default', width: 1440, height: 810, minWidth: 1280, minHeight: 720 });
  assert.deepEqual(expectedStartupBounds({ scaleFactor: 2, workArea: { width: 1366, height: 768 } }, savedWindow({ width: 1024, height: 725 })),
    { source: 'saved', width: 683, height: 384, minWidth: 683, minHeight: 384 });
});

test('invalid presentation state retains the product default instead of trusting malformed saved geometry', () => {
  const defaults = { source: 'default', width: 1024, height: 720, minWidth: 1024, minHeight: 720 };
  const native = restoredNative(720);
  for (const raw of [undefined, null, '', 'not-json', 'null', '[]', 1,
    { bounds: { x: 0, y: 0, width: 1024, height: 725 }, maximized: false },
    savedWindow({ width: 0, height: 725 }), savedWindow({ width: 32769, height: 725 }),
    savedWindow({ width: '1024', height: 725 }), savedWindow({ width: 1024.5, height: 725 }),
    savedWindow({ x: 100001, width: 1024, height: 725 }), savedWindow({ width: 1024, height: 725 }, 'false'),
    JSON.stringify({ bounds: { x: 0, y: 0, width: 1024, height: 725 }, maximized: false, extra: true }),
    savedWindow({ width: 1024, height: 725 }) + ' '.repeat(256)]) {
    assert.deepEqual(expectedStartupBounds(native, raw), defaults);
  }
});

test('maximized startup retains the independent normal-bounds oracle without reading actual window sizes', () => {
  const native = { scaleFactor: 1, workArea: { x: 0, y: 0, width: 1024, height: 728 },
    get window() { assert.fail('actual raw bounds read'); }, get electronWindow() { assert.fail('actual logical bounds read'); } };
  assert.deepEqual(expectedStartupBounds(native, savedWindow({ width: 1024, height: 725 })),
    { source: 'saved', width: 1024, height: 725, minWidth: 1024, minHeight: 720 });
  assert.deepEqual(expectedStartupBounds(native, savedWindow({ width: 1024, height: 725 }, true)),
    { source: 'saved', width: 1024, height: 725, minWidth: 1024, minHeight: 720, maximized: true, x: 0, y: 0 });
  for (const context of [{ scaleFactor: 0, workArea: { width: 1024, height: 728 } },
    { scaleFactor: Infinity, workArea: { width: 1024, height: 728 } }, { scaleFactor: 1, workArea: { width: 0, height: 728 } }]) {
    assert.throws(() => expectedStartupBounds(context), /STARTUP_NATIVE_EXPECTATION_CONTEXT/);
  }
});

test('installed startup classification accepts only exact local Windows ASAR paths', () => {
  assert.equal(startupTarget('file:///C:/Users/CI/AppData/Local/Programs/FundsTrace/resources/app.asar/startup/index.html'), true);
  assert.equal(startupTarget('file:///D:/Program%20Files/FundsTrace/resources/app.asar/startup/index.html'), true);
  for (const value of [null, '', 'file:///Users/ci/resources/app.asar/startup/index.html',
    'file://server/C:/resources/app.asar/startup/index.html', 'https://example.test/resources/app.asar/startup/index.html',
    'file:///C:/resources/app.asar/startup/index.html?q=1', 'file:///C:/resources/app.asar/startup/index.html#x',
    'file:///C:/resources/app.asar/startup/index.html/', 'file:///C:/resources/app.asar.unpacked/startup/index.html',
    'file:///C:/resources/other/../app.asar/startup/index.html', 'file:///C:/resources/other/%2e%2e/app.asar/startup/index.html',
    'file:///C:/resources/app.asar/startup/%69ndex.html?x', 'file:///C:\\resources/app.asar/startup/index.html',
    'file:///C:/bad%00/resources/app.asar/startup/index.html', 'file:///C:/bad%zz/resources/app.asar/startup/index.html']) {
    assert.equal(startupTarget(value), false, String(value));
  }
});

test('all twenty logical viewport/DPR combinations retain proportional centered geometry', () => {
  const reference = assertLayout(layout(), { width:1440, height:880, dpr:1 });
  let count = 0;
  for (const [width, height] of VIEWPORTS) for (const dpr of DEVICE_SCALES) {
    assertLayout(layout(width, height, dpr), { width, height, dpr, reference });
    count++;
  }
  assert.equal(count, 20);
  assert.equal(layout(1440, 880).scale, 1.12, 'default window shows the slightly enlarged Logo');
  assert.equal(layout(960, 580).scale, 1.12, 'normal minimum keeps the enlarged Logo and only rises');
  assert.ok(layout(683, 284).scale < 1, 'a short content area scales the entire group');
});

test('layout evidence rejects drift, clipped children, replaced Logo sizing and variable loading slots', () => {
  const cases = [
    [value => { value.brand.x += 10; }, /STARTUP_LOGO_CENTER/],
    [value => { for (const box of [value.brand, ...Object.values(value.boxes)]) box.y -= 40; }, /STARTUP_LOGO_CENTER/],
    [value => { value.boxes.mark.width = 144; }, /STARTUP_ORIGINAL_LOGO_SIZE/],
    [value => { value.boxes.wordmark.x += 8; }, /STARTUP_CHILD_ALIGNMENT/],
    [value => { value.loadingSlot = 0; }, /STARTUP_FIXED_LOADING_SLOT/],
    [value => { value.resources.iconLoaded = false; }, /STARTUP_RESOURCE_LOAD/],
    [value => { value.overflow.width += 5; }, /STARTUP_DOCUMENT_OVERFLOW/],
    [value => { value.fonts.cn = 38; }, /STARTUP_CN_FONT/],
  ];
  for (const [mutate, expected] of cases) {
    const value = layout(); mutate(value);
    assert.throws(() => assertLayout(value, { width:1440, height:880, dpr:1 }), expected);
  }
  const short = layout(683, 284); short.scale = 1.12;
  assert.throws(() => assertLayout(short, { width:683, height:284, dpr:1 }), /STARTUP_GROUP_SCALE/);
});

test('relative geometry check catches title/loading reflow even while all boxes remain centered', () => {
  const reference = assertLayout(layout(), { width:1440, height:880, dpr:1 });
  const value = layout(960, 440);
  value.boxes.wordmark.y += 4 * value.scale;
  assert.throws(() => assertLayout(value, { width:960, height:440, dpr:1, reference }), /STARTUP_RELATIVE_GEOMETRY_CHANGED/);
});

test('waiting records pure opaque curtain, monotonic progress, and no automatic completion', () => {
  const result = assertWaitingObservation(waiting());
  assert.equal(result.initialOpaqueObserved, true);
  assert.equal(result.finalBackdropOpacity, 1);
  assert.equal(result.finalProgress, .62);
  assert.equal(result.frameIntervals.strictFrameRateGate, false);
  const late = waiting(); late.installedAt = 2000;
  const partial = assertWaitingObservation(late);
  assert.equal(partial.initialOpaqueCoverage, 'late-attach');
});

test('waiting rejects premature readiness, backdrop leaks, reversed progress and rendering errors', () => {
  for (const [mutate, expected] of [
    [value => { value.samples[2].phase = 'handoff'; }, /STARTUP_LEFT_WAITING_BEFORE_RELEASE/],
    [value => { value.samples[2].backdropOpacity = .8; }, /STARTUP_WAITING_BACKDROP_ENDPOINT/],
    [value => { value.samples[2].progress = .2; }, /STARTUP_WAITING_PROGRESS_REVERSED/],
    [value => { value.samples.at(-1).progress = 1; }, /STARTUP_WAITING_PROGRESS_RANGE/],
    [value => { for (const sample of value.samples) sample.progress = .06; }, /STARTUP_WAITING_PROGRESS_STALLED/],
    [value => { value.scriptErrors = 1; }, /STARTUP_SCRIPT_ERROR/],
    [value => { value.cspViolations = 1; }, /STARTUP_CSP_VIOLATION/],
  ]) {
    const value = waiting(); mutate(value);
    assert.throws(() => assertWaitingObservation(value), expected);
  }
});

test('real handoff observations validate normal 1650ms veil dissolve and reduced 140ms parent fade', () => {
  for (const reduced of [false, true]) {
    const result = assertHandoffObservation(handoff({ reduced }), { targetGone:true });
    assert.equal(result.expectedDurationMs, reduced ? 140 : 1650);
    assert.equal(result.targetDisposed, true);
    assert.equal(result.lastObservedOpacity, 0);
  }
  const incompleteLastSample = handoff(); incompleteLastSample.samples.pop();
  assert.equal(assertHandoffObservation(incompleteLastSample, { targetGone:true }).completePhaseObserved, false,
    'the last read before target disposal need not observe an exact zero');
});

test('handoff rejects abrupt removal, independently hidden titles, missing veil mask, resetting opacity and wrong timing', () => {
  for (const [mutate, expected] of [
    [value => { value.samples[2].brandPresent = false; }, /STARTUP_HANDOFF_GROUP_REMOVED_EARLY/],
    [value => { value.samples[2].captionOpacity = 0; }, /STARTUP_HANDOFF_CHILD_FADE_DIVERGED/],
    [value => { value.samples[2].brand.x += 12; }, /STARTUP_HANDOFF_GROUP_JUMP/],
    [value => { value.samples[4].contentOpacity = .95; value.samples[4].brandOpacity = .95; }, /STARTUP_HANDOFF_OPACITY_REVERSED/],
    [value => { value.samples[3].backdropOpacity = .4; }, /STARTUP_HANDOFF_BACKDROP_CHANGED/],
    [value => { value.samples.forEach(item => { item.veilMasked = false; }); }, /STARTUP_HANDOFF_VEIL_MASK_MISSING/],
    [value => { value.samples.forEach((item, index) => { item.time = 3000 + index * 20; }); }, /STARTUP_HANDOFF_DURATION/],
    [value => { value.samples.forEach(item => { const v = item.phase === 'complete' ? 0 : 1; item.exitOpacity = v; item.contentOpacity = v; item.brandOpacity = v; }); }, /STARTUP_HANDOFF_SKIPPED_FADE/],
    [value => { value.samples.pop(); value.samples.at(-1).exitOpacity = .5; }, /STARTUP_HANDOFF_OPACITY_REVERSED|STARTUP_HANDOFF_DISAPPEARED_OPAQUE/],
  ]) {
    const value = handoff(); mutate(value);
    assert.throws(() => assertHandoffObservation(value, { targetGone:true }), expected);
  }
  assert.throws(() => assertHandoffObservation(handoff(), { targetGone:false }), /STARTUP_TARGET_NOT_DISPOSED/);
});

test('handoff uses the renderer frame clock when CI executes animation callbacks late', () => {
  const value = handoff();
  value.samples.forEach((sample, index) => {
    sample.source = index ? 'raf' : 'mutation';
    if (index) { sample.rafTime = sample.time; sample.time += 180; }
  });
  const result = assertHandoffObservation(value, { targetGone:true });
  assert.equal(result.expectedDurationMs, 1650);
  assert.equal(result.observedSpanMs, 1650);
});

test('frame summaries report shared-runner gaps without declaring a strict 60fps gate', () => {
  const result = frameSummary([0, 16.7, 33.4, 50.1, 170.1].map(time => ({ time })));
  assert.equal(result.intervalCount, 4);
  assert.ok(Math.abs(result.maxGapMs - 120) < .001);
  assert.equal(result.p95Ms, result.maxGapMs);
  assert.equal(result.strictFrameRateGate, false);
});

test('chromeless startup surface fills the full Win32 client with zero top chrome inset', () => {
  const native = {scaleFactor:1,client:{width:944,height:625}};
  assert.equal(assertNativeClientGeometry(native,{width:944,height:625,dpr:1}),0);
  assert.equal(assertNativeClientGeometry({scaleFactor:1.5,client:{width:1416,height:937.5}},
    {width:944,height:625,dpr:1.5},0),0);
  assert.throws(() => assertNativeClientGeometry(native,{width:960,height:625,dpr:1}),/STARTUP_NATIVE_CLIENT_WIDTH/);
  assert.throws(() => assertNativeClientGeometry(native,{width:944,height:581,dpr:1}),/STARTUP_NATIVE_CLIENT_CHROME/);
  assert.throws(() => assertNativeClientGeometry(native,{width:944,height:500,dpr:1}),/STARTUP_NATIVE_CLIENT_CHROME/);
  assert.throws(() => assertNativeClientGeometry(native,{width:944,height:625,dpr:1},26),/STARTUP_NATIVE_CLIENT_CHROME_CHANGED/);
});


test('the installed overlay streams its own measured frames through disposal without replaying the waiting history', () => {
  const stream = startupFrames('overlay');
  const value = handoff();
  const frames = value.samples.filter(item => item.phase !== 'waiting');
  value.samples = value.samples.filter(item => item.phase === 'waiting');
  const send = (sessionId, sequence, frame, errors = 0) => stream.receive({
    sessionId, method:'Runtime.bindingCalled', params:{ name:'__fundsTraceStartupFrame',
      payload:JSON.stringify({ sequence, frame, resourceErrors:0, scriptErrors:errors, cspViolations:0 }) },
  });
  send('business', 1, frames[0], 1);
  frames.forEach((frame, index) => send('overlay', index + 1, frame));
  stream.append(value);
  assert.equal(assertHandoffObservation(value, { targetGone:true }).lastObservedOpacity, frames.at(-1).exitOpacity);
  assert.throws(() => assertHandoffObservation(value, { targetGone:false }), /TARGET_NOT_DISPOSED/);
  send('overlay', frames.length + 2, frames.at(-1));
  assert.throws(() => stream.append(value), /FRAME_STREAM_INVALID/);
});
