'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const startupDirectory = path.join(__dirname, '../startup');
const rendererSource = fs.readFileSync(path.join(startupDirectory, 'renderer.js'), 'utf8');

function canvasMock() {
  let draws = 0;
  const gradient = () => ({ addColorStop() {} });
  const ctx = {
    setTransform() {}, translate() {}, scale() {}, clearRect() {}, save() {}, restore() {},
    beginPath() {}, moveTo() {}, lineTo() {}, bezierCurveTo() {}, quadraticCurveTo() {},
    arc() {}, closePath() {},
    stroke() { draws++; }, fill() { draws++; }, fillRect() { draws++; },
    createLinearGradient: gradient, createRadialGradient: gradient,
  };
  return {
    width: 0, height: 0,
    get draws() { return draws; },
    resetDraws() { draws = 0; },
    getContext(kind) { assert.equal(kind, '2d'); return ctx; },
  };
}

function renderer({ reduced = false, earlyReady = false, appearance } = {}) {
  let now = 1000, nextFrame = 1, ready, stageCallback, scaleCallback, agentCallback, completed = 0, unsubscribed = 0, layoutReads = 0;
  const frames = new Map(), properties = new Map(), writes = [], animations = [], windowListeners = new Map();
  const timers = new Map();
  const surface = {
    clientWidth: 1200, clientHeight: 800, dataset: { phase: 'waiting' },
    style: { setProperty(name, value) { properties.set(name, value); writes.push(name); } },
  };
  const brand = {
    get offsetWidth() { layoutReads++; return 380; },
    get offsetHeight() { layoutReads++; return 351; },
  };
  const optical = canvasMock();
  const psf = canvasMock();
  const label = { textContent: '正在启动' };
  const pct = { textContent: '00%' };
  const animatedElement = { animate(keyframes, options) {
    const animation = { keyframes, options, currentTime: null, paused: false, canceled: false,
      pause() { this.paused = true; }, cancel() { this.canceled = true; } };
    animations.push(animation);
    return animation;
  } };
  const elements = new Map([
    ['#startup-surface', surface], ['.startup-brand', brand],
    ['#startup-optical', optical], ['#startup-psf', psf],
    ['.startup-wait-label', label], ['.startup-wait-pct', pct],
    ['.startup-original-sweep', animatedElement], ['.startup-amber-light', animatedElement],
  ]);
  const motionListeners = new Set();
  const media = { matches: reduced,
    addEventListener(type, callback) { assert.equal(type, 'change'); motionListeners.add(callback); },
    removeEventListener(type, callback) { assert.equal(type, 'change'); motionListeners.delete(callback); },
  };
  let observer;
  const document = { documentElement: { dataset: {}, style: { setProperty: (key, value) => properties.set(key, value) } }, querySelector: selector => {
    assert.ok(elements.has(selector), selector);
    return elements.get(selector);
  } };
  vm.runInNewContext(rendererSource, {
    document, performance: { now: () => now }, matchMedia: () => media,
    ResizeObserver: class {
      constructor(callback) { this.callback = callback; this.observed = []; this.disconnected = false; observer = this; }
      observe(element) { this.observed.push(element); }
      disconnect() { this.disconnected = true; }
    },
    requestAnimationFrame(callback) { const id = nextFrame++; frames.set(id, callback); return id; },
    cancelAnimationFrame(id) { frames.delete(id); },
    setTimeout(callback, delay) { timers.set(callback, now + delay); return callback; },
    clearTimeout(id) { timers.delete(id); },
    window: {
      devicePixelRatio: 2,
      FundsTraceStartup: {
        onAppearance: appearance ? callback => { callback(appearance); return () => {}; } : undefined,
        onStage(callback) { stageCallback = callback; return () => { unsubscribed++; }; },
        onScale(callback) { scaleCallback = callback; return () => {}; },
        onAgent(callback) { agentCallback = callback; return () => {}; },
        onReady(callback) { ready = callback; if (earlyReady) ready(); return () => { unsubscribed++; }; },
        complete() { completed++; },
      },
      addEventListener(type, callback) { windowListeners.set(type, callback); },
    },
  });
  return {
    surface, document, animations, writes, properties, observer, optical, psf, label, pct,
    get completed() { return completed; },
    get unsubscribed() { return unsubscribed; },
    get layoutReads() { return layoutReads; },
    get pendingFrames() { return frames.size; },
    get pendingTimers() { return timers.size; },
    withoutFrames(time) {
      now = time;
      for (const [callback, due] of [...timers]) {
        if (now >= due && timers.delete(callback)) callback();
      }
    },
    raw: name => properties.get(`--${name}`),
    value: name => Number.parseFloat(properties.get(`--${name}`)),
    frame(time) {
      now = time;
      const callbacks = Array.from(frames.values()); frames.clear();
      for (const callback of callbacks) callback(now);
    },
    ready(time = now) { now = time; ready(); },
    stage(name, time = now) { now = time; stageCallback(name); },
    scale(name, time = now) { now = time; scaleCallback(name); },
    agent(view, time = now) { now = time; agentCallback(view); },
    resize(width, height) { surface.clientWidth = width; surface.clientHeight = height; observer.callback(); },
    motion(value) { media.matches = value; for (const callback of motionListeners) callback(); },
    pagehide() { windowListeners.get('pagehide')(); },
  };
}

test('waiting holds a pure opaque curtain and moves only with the real startup stages Main reports', () => {
  const view = renderer();
  assert.equal(view.value('backdrop-opacity'), 1);
  assert.equal(view.raw('veil-mask'), 'none');
  assert.equal(view.value('brand-scale'), 1.12, 'the brand is drawn 12% larger when there is room');
  assert.equal(view.label.textContent, '正在启动');
  assert.equal(view.optical.width, 1200, 'the soft light field keeps a 1x buffer');
  assert.equal(view.optical.height, 800);
  assert.equal(view.psf.width, 640, 'the progress rail keeps its 2x buffer');
  assert.equal(view.psf.height, 64);

  view.frame(30000);
  assert.ok(view.value('progress') <= 0.06001, 'time alone never advances the bar');
  assert.equal(view.label.textContent, '正在启动');

  view.stage('backend', 30000);
  view.frame(30300);
  const easing = view.value('progress');
  assert.ok(easing > 0.06 && easing < 0.2);
  view.frame(30700);
  assert.equal(view.value('progress'), 0.2);
  assert.equal(view.label.textContent, '正在启动数据服务');

  view.stage('database', 31000);
  view.frame(90000);
  assert.equal(view.value('progress'), 0.4, 'a long database preparation holds its mark');
  assert.match(view.label.textContent, /^正在准备案件库/);
  view.stage('backend', 90000);
  view.frame(91000);
  assert.equal(view.value('progress'), 0.4, 'stages never move backward');

  view.stage('workbench', 91000); view.frame(92000);
  assert.equal(view.value('progress'), 0.65);
  view.stage('data', 92000); view.frame(93000);
  assert.equal(view.value('progress'), 0.85);
  assert.equal(view.label.textContent, '正在加载案件数据');
  assert.equal(view.value('backdrop-opacity'), 1);
  assert.equal(view.surface.dataset.phase, 'waiting');
  assert.equal(view.completed, 0);
  assert.ok(view.optical.draws > 0 && view.psf.draws > 0);
  assert.ok(view.animations.every(animation => animation.paused));
  assert.ok(view.animations.every(animation => animation.currentTime === 92000), 'shine and breathing share the real clock');
  assert.equal(view.layoutReads, 2, 'animation frames never measure layout');
});

test('the light field is throttled to 30 fps and slows further once a start is slow', () => {
  const view = renderer();
  view.optical.resetDraws();
  view.frame(1016);
  assert.equal(view.optical.draws, 0, 'no light-field draw within 33 ms');
  view.frame(1034);
  assert.ok(view.optical.draws > 0, 'draws again after 33 ms');
  view.frame(12000);
  view.optical.resetDraws();
  view.frame(12040);
  assert.equal(view.optical.draws, 0, 'after 10 s the field waits 80 ms between draws');
  view.frame(12081);
  assert.ok(view.optical.draws > 0);
});

test('startup appearance changes only presentation while keeping its readiness clock intact', () => {
  const view = renderer({ appearance: { version: 1, theme: 'light', accent: 'teal', translucency: true } });
  assert.equal(view.document.documentElement.dataset.theme, 'light');
  assert.equal(view.properties.get('--startup-accent'), '#14b8a6');
  view.frame(3000);
  assert.equal(view.completed, 0);
  assert.equal(view.value('backdrop-opacity'), 1);
  view.ready(3000);
  view.frame(3900);
  assert.ok(view.raw('veil-mask').startsWith('radial-gradient(ellipse farthest-corner at 50% 50%, '));
  view.frame(4650);
  assert.equal(view.completed, 1);
});

test('readiness handoff locks to 100%, applies stationary farthest-corner edge-first dissolve for 1650ms and completes once', () => {
  const view = renderer();
  view.stage('data', 1000);
  view.frame(1500);
  view.ready(1500);
  assert.equal(view.surface.dataset.phase, 'handoff');
  assert.equal(view.value('backdrop-opacity'), 1);
  assert.equal(view.properties.has('--exit-opacity'), false, 'the initial CSS opacity is still one');

  // Within initial 180ms lock-in: curtain holds pure opaque while progress rushes toward 100%.
  view.frame(1650);
  assert.equal(view.raw('veil-mask'), 'none');
  assert.equal(view.value('content-opacity'), 1);
  assert.ok(view.value('progress') > 0.7 && view.value('progress') < 1);

  // Mid-handoff: progress is 100% ready, veil mask has fixed 0..100% stops with outer edge clearer than center.
  view.frame(2150);
  assert.equal(view.value('progress'), 1);
  assert.equal(view.label.textContent, '工作区准备就绪');
  assert.equal(view.pct.textContent, '100%');
  const midMask = view.raw('veil-mask');
  assert.match(midMask, /^radial-gradient\(ellipse farthest-corner at 50% 50%, rgba\(0,0,0,([0-9.]+)\) 0%, .* 18%, .* 35%, .* 52%, .* 68%, .* 84%, rgba\(0,0,0,([0-9.]+)\) 100%\)$/);
  const [, centerAlpha, edgeAlpha] = midMask.match(/rgba\(0,0,0,([0-9.]+)\) 0%, .* rgba\(0,0,0,([0-9.]+)\) 100%\)/);
  assert.ok(Number(edgeAlpha) < Number(centerAlpha), 'outer edges open ahead of center');
  assert.ok(view.animations.every(animation => animation.currentTime === 1150));

  // Late handoff: foreground fades smoothly while stops stay stationary.
  view.frame(2650);
  assert.ok(view.value('content-opacity') > 0 && view.value('content-opacity') < 0.7);
  assert.match(view.raw('veil-mask'), / 0%, .* 18%, .* 35%, .* 52%, .* 68%, .* 84%, .* 100%\)$/);

  view.ready(2700);
  view.frame(3149);
  assert.equal(view.completed, 0, 'duplicate ready cannot reset or shorten the handoff');
  view.frame(3150);
  assert.equal(view.completed, 1);
  assert.equal(view.value('exit-opacity'), 0);
  assert.equal(view.surface.dataset.phase, 'complete');
  assert.equal(view.unsubscribed, 2, 'stage and readiness subscriptions are both released');
  assert.equal(view.pendingFrames, 0);
  assert.equal(view.pendingTimers, 0);
  assert.equal(view.observer.disconnected, true);
  assert.ok(view.animations.every(animation => animation.canceled));
  view.ready(5000);
  view.frame(9000);
  assert.equal(view.completed, 1);
});

for (const [reduced, duration] of [[false, 1650], [true, 140]]) {
  test(`a ready curtain with no more frames completes once after ${duration}ms`, () => {
    const view = renderer({ reduced });
    view.stage('data');
    view.frame(2000);
    view.withoutFrames(30000);
    assert.equal(view.completed, 0);
    assert.equal(view.surface.dataset.phase, 'waiting');
    assert.equal(view.value('progress'), 0.85);
    assert.equal(view.pendingTimers, 0);

    view.ready();
    view.motion(!reduced);
    view.withoutFrames(30000 + duration - 1);
    assert.equal(view.completed, 0);
    view.ready();
    view.withoutFrames(30000 + duration);
    assert.equal(view.completed, 1);
    assert.equal(view.surface.dataset.phase, 'complete');
    assert.equal(view.value('exit-opacity'), 0);
    assert.equal(view.pct.textContent, '100%');
    assert.equal(view.pendingFrames, 0);
    assert.equal(view.pendingTimers, 0);
    assert.equal(view.unsubscribed, 2);
    view.frame(40000);
    view.withoutFrames(50000);
    assert.equal(view.completed, 1);
  });
}

test('closing mid-fade cancels both the frame and the ready deadline', () => {
  const view = renderer({ earlyReady: true });
  view.frame(1600);
  view.pagehide();
  assert.equal(view.pendingFrames, 0);
  assert.equal(view.pendingTimers, 0);
  view.withoutFrames(12000);
  view.ready();
  assert.equal(view.completed, 0);
});

test('a failed animation frame cannot turn into a successful handoff', () => {
  const view = renderer({ earlyReady: true });
  Object.defineProperty(view.animations[0], 'currentTime', { set() { throw new Error('draw failed'); } });
  assert.throws(() => view.frame(1200), /draw failed/);
  view.withoutFrames(12000);
  assert.equal(view.completed, 0);
});

test('viewport changes only rescale the fixed brand and canvas buffers without restarting the handoff clock', () => {
  const view = renderer();
  view.frame(3500);
  view.ready(3500);
  view.frame(4300);
  const contentOpacity = view.value('content-opacity');
  view.writes.length = 0;
  view.resize(400, 300);
  const shortScale = (300 - 48) / 351;
  assert.equal(view.value('brand-scale'), Number(shortScale.toFixed(5)), 'the whole group fits a short window');
  assert.equal(view.value('brand-lift'), Number((150 + 285 * shortScale - 276).toFixed(5)), 'the group rises only as far as the bottom margin needs');
  assert.equal(view.value('content-opacity'), contentOpacity);
  assert.deepEqual(view.writes, ['--brand-scale', '--brand-lift']);
  assert.equal(view.optical.width, 400);
  assert.equal(view.optical.height, 300);
  view.resize(1200, 800);
  assert.equal(view.value('brand-scale'), 1.12, 'the brand is drawn 12% larger when there is room');
  assert.equal(view.value('brand-lift'), 0, 'with room the Logo centre sits at the window centre');
  assert.equal(view.value('content-opacity'), contentOpacity);
  view.frame(5150);
  assert.equal(view.completed, 1, 'resize never restarts the ready clock');
});

test('reduced motion keeps loading static, skips optical canvas streamlines and allows immediate 140ms readiness', () => {
  const view = renderer({ reduced: true, earlyReady: true });
  assert.equal(view.document.documentElement.dataset.motion, 'reduce');
  assert.equal(view.surface.dataset.phase, 'handoff');
  assert.equal(view.value('backdrop-opacity'), 1);
  assert.equal(view.optical.draws, 0);
  view.frame(1070);
  assert.equal(view.value('exit-opacity'), 0.5);
  assert.equal(view.raw('veil-mask'), 'none');
  assert.ok(view.animations.every(animation => animation.currentTime === 0));
  view.frame(1139);
  assert.equal(view.completed, 0);
  view.frame(1140);
  assert.equal(view.completed, 1);
});

test('closing the local document releases animation and subscriptions without reporting completion', () => {
  const view = renderer();
  view.pagehide();
  assert.equal(view.pendingFrames, 0);
  assert.equal(view.observer.disconnected, true);
  assert.equal(view.unsubscribed, 2, 'stage and readiness subscriptions are both released');
  view.ready(2000);
  view.frame(9000);
  assert.equal(view.completed, 0);
});

test('startup preload exposes only its narrow bridge, buffers readiness and never exposes an IPC event', () => {
  const listeners = new Map(), sends = [];
  let api;
  vm.runInNewContext(fs.readFileSync(path.join(startupDirectory, 'preload.cjs'), 'utf8'), {
    require(name) {
      assert.equal(name, 'electron');
      return {
        contextBridge: { exposeInMainWorld(name, value) { assert.equal(name, 'FundsTraceStartup'); api = value; } },
        ipcRenderer: { on(channel, listener) { listeners.set(channel, listener); }, send(...args) { sends.push(args); } },
      };
    },
  });
  assert.equal(Object.isFrozen(api), true);
  assert.deepEqual(Object.keys(api), ['onAppearance', 'onStage', 'onScale', 'onAgent', 'onReady', 'complete']);
  api.complete();
  assert.deepEqual(sends, [], 'completion is unavailable until Main confirms readiness');
  const notify = listeners.get('funds-trace:startup');
  let ignored = 0;
  const remove = api.onReady(() => { ignored++; });
  notify({ sensitive: 'not exposed' }, 'other');
  remove();
  notify({ sensitive: 'not exposed' }, 'ready');
  assert.equal(ignored, 0);
  let received = 0;
  api.onReady((...args) => { assert.equal(args.length, 0); received++; });
  notify({}, 'ready');
  assert.equal(received, 1);
  api.complete(); api.complete();
  assert.deepEqual(sends, [['funds-trace:startup', 'complete']]);
});

test('startup preload forwards only known stages, in order, and replays the latest to late subscribers', () => {
  const listeners = new Map();
  let api;
  vm.runInNewContext(fs.readFileSync(path.join(startupDirectory, 'preload.cjs'), 'utf8'), {
    require: () => ({
      contextBridge: { exposeInMainWorld(_name, value) { api = value; } },
      ipcRenderer: { on(channel, listener) { listeners.set(channel, listener); }, send() {} },
    }),
  });
  const notify = listeners.get('funds-trace:startup');
  const seen = [];
  api.onStage(name => seen.push(name));
  notify({}, 'database'); notify({}, 'backend'); notify({}, 'unknown'); notify({}, { stage: 'data' });
  assert.deepEqual(seen, ['database']);
  const late = [];
  api.onStage((...args) => late.push(args));
  assert.deepEqual(late, [['database']]);
  notify({}, 'ready'); notify({}, 'data');
  assert.deepEqual(seen, ['database'], 'no stage after readiness');
});

test('local surface has strict CSP, transparent document, untouched icon and zero CSS transitions or filters', () => {
  const html = fs.readFileSync(path.join(startupDirectory, 'index.html'), 'utf8');
  const css = fs.readFileSync(path.join(startupDirectory, 'style.css'), 'utf8');
  assert.match(html, /connect-src 'none'/);
  assert.match(html, /script-src 'self'; style-src 'self'; img-src 'self'/);
  assert.match(html, /src="\.\.\/assets\/icon\.png"/);
  assert.doesNotMatch(html, /https?:|workspace\.png|<button|<select|<input|\sstyle\s*=/i);
  assert.match(css, /html,body\{[^}]*background:transparent/);
  assert.match(css, /\.startup-surface\{[^}]*opacity:var\(--exit-opacity\)/);
  assert.match(css, /\.startup-mark\{[^}]*width:132px;height:132px/);
  assert.match(css, /@media \(forced-colors:active\)/);
  assert.doesNotMatch(css, /\btransition\s*:|\banimation\s*:|filter\s*:/);
});

test('the Agent part shows its real step and position after the data line, and only moves on what Main reports', () => {
  const view = renderer();
  view.stage('data', 1000); view.frame(2000);
  assert.equal(view.value('progress'), 0.85);
  view.agent({ key: 'agent-host', at: 0.9 }, 3000);
  view.frame(3700);
  assert.equal(view.value('progress'), 0.9);
  assert.equal(view.label.textContent, '正在启动智能助手');
  view.frame(60000);
  assert.equal(view.value('progress'), 0.9, 'a slow Host start holds its position: time alone never advances the bar');
  view.agent({ key: 'agent-session', at: 0.95 }, 60000); view.frame(61000);
  assert.equal(view.label.textContent, '正在打开会话');
  view.agent({ key: 'agent-host', at: 0.91 }, 61000); view.frame(62000);
  assert.equal(view.value('progress'), 0.95, 'never back');
  assert.equal(view.label.textContent, '正在打开会话');
  view.agent({ key: 'agent-failed', at: 0.95, reason: 'timeout' }, 62000); view.frame(63000);
  assert.equal(view.label.textContent, 'Agent 暂不可用：准备时间过长。其余功能可以正常使用');
});

test('a first start compresses the data line and lets unpacking and checking carry the bar with their counts', () => {
  const view = renderer();
  view.scale('first', 1000);
  view.stage('backend', 1000); view.frame(2000);
  assert.equal(view.value('progress'), 0.06);
  view.stage('data', 2000); view.frame(3000);
  assert.equal(view.value('progress'), 0.3);
  view.agent({ key: 'agent-unpack', at: 0.5, n: 44 }, 3000); view.frame(4000);
  assert.equal(view.value('progress'), 0.5);
  assert.equal(view.label.textContent, '正在准备智能助手');
  assert.equal(view.pct.textContent, '50%');
  view.agent({ key: 'agent-unpack', at: 0.57, n: 60 }, 4200); view.frame(4200);
  assert.equal(view.pct.textContent, '57%');
  assert.equal(view.value('label-opacity'), 1);
  view.agent({ key: 'agent-check', at: 0.8, n: 38 }, 4300); view.frame(5000);
  assert.equal(view.label.textContent, '正在校验组件');
  assert.equal(view.pct.textContent, '80%');
  const normal = renderer();
  normal.agent({key:'agent-unpack',at:0.85}, 1000); normal.frame(1700);
  assert.equal(normal.label.textContent,'正在准备智能助手');
  normal.agent({key:'agent-host',at:0.9449999}, 1800); normal.frame(2500);
  assert.equal(normal.value('progress'),0.945);
  assert.equal(normal.pct.textContent,'95%');
  const late = renderer();
  late.stage('workbench', 1000); late.frame(2000);
  assert.equal(late.value('progress'), 0.65);
  late.scale('first', 2000); late.frame(3000);
  assert.equal(late.value('progress'), 0.65, 'a scale learned late never moves the bar back');
});

test('the Agent steps and reasons are the same in Main, the preload and the startup page', () => {
  const { AGENT_KEYS: KEYS, AGENT_REASONS: REASONS } = require('../startup.cjs');
  const preload = fs.readFileSync(path.join(startupDirectory, 'preload.cjs'), 'utf8');
  const list = name => JSON.parse(preload.match(new RegExp('const ' + name + ' = (\\[[^\\]]*\\])'))[1].replace(/'/g, '"'));
  assert.deepEqual(list('AGENT_KEYS'), [...KEYS]);
  assert.deepEqual(list('AGENT_REASONS'), [...REASONS]);
  const block = name => rendererSource.slice(rendererSource.indexOf('const ' + name + ' = Object.freeze({'), rendererSource.indexOf('});', rendererSource.indexOf('const ' + name + ' = Object.freeze({')));
  assert.deepEqual([...block('AGENT_TEXT').matchAll(/'(agent-[a-z]+)':/g)].map(m => m[1]), [...KEYS]);
  assert.deepEqual([...block('AGENT_REASONS').matchAll(/([a-z_]+): '/g)].map(m => m[1]), [...REASONS]);
  assert.doesNotMatch(rendererSource, /setInterval/, 'no timer drives the bar');
});

test('startup preload forwards the Agent part only as known steps and reasons, forward only, and replays it', () => {
  const listeners = new Map();
  let api;
  vm.runInNewContext(fs.readFileSync(path.join(startupDirectory, 'preload.cjs'), 'utf8'), {
    require: () => ({
      contextBridge: { exposeInMainWorld(_name, value) { api = value; } },
      ipcRenderer: { on(channel, listener) { listeners.set(channel, listener); }, send() {} },
    }),
  });
  const notify = listeners.get('funds-trace:startup');
  const seen = [], scales = [];
  api.onAgent(view => seen.push(view)); api.onScale(name => scales.push(name));
  notify({}, { scale: 'first' }); notify({}, { scale: 'other' }); notify({}, { scale: 'first' });
  notify({}, { agent: { key: 'agent-host', at: 0.9 } });
  notify({}, { agent: { key: 'agent-host', at: 0.8 } });
  notify({}, { agent: { key: 'agent-unknown', at: 0.95 } });
  notify({}, { agent: { key: 'agent-failed', at: 0.95, reason: '/Users/x' } });
  notify({}, { agent: { key: 'agent-unpack', at: 0.95, n: 100 } });
  notify({}, { agent: { key: 'agent-failed', at: 0.95, reason: 'timeout', extra: 'dropped' } });
  assert.deepEqual(scales, ['first']);
  assert.deepEqual(seen.map(v => ({ ...v })), [{ key: 'agent-host', at: 0.9 }, { key: 'agent-failed', at: 0.95, reason: 'timeout' }]);
  const late = [];
  api.onAgent(view => late.push(view.key));
  assert.deepEqual(late, ['agent-failed']);
  notify({}, 'ready');
  notify({}, { agent: { key: 'agent-session', at: 0.99 } });
  assert.equal(seen.length, 2, 'nothing after readiness');
});

test('startup preload reports the wheel only between readiness and completion, as plain numbers and flags', () => {
  const listeners = new Map(), sends = [];
  let api, onWheel;
  vm.runInNewContext(fs.readFileSync(path.join(startupDirectory, 'preload.cjs'), 'utf8'), {
    addEventListener(type, listener) { assert.equal(type, 'wheel'); onWheel = listener; },
    require: () => ({
      contextBridge: { exposeInMainWorld(_name, value) { api = value; } },
      ipcRenderer: { on(channel, listener) { listeners.set(channel, listener); }, send(...args) { sends.push(args); } },
    }),
  });
  const turn = { deltaMode: 0, clientX: 400, clientY: 300, deltaX: 0, deltaY: 120, shiftKey: false, ctrlKey: true, altKey: false, metaKey: false,
    target: 'never forwarded' };
  onWheel(turn);
  assert.deepEqual(sends, [], 'before readiness the layer is all there is to see');
  listeners.get('funds-trace:startup')({}, 'ready');
  onWheel(turn);
  onWheel({ ...turn, deltaMode: 1 });
  assert.deepEqual(JSON.parse(JSON.stringify(sends)), [['funds-trace:startup', 'wheel',
    { x: 400, y: 300, deltaX: 0, deltaY: 120, shift: false, control: true, alt: false, meta: false }]]);
  api.complete();
  onWheel(turn);
  assert.equal(sends.length, 2);
});
