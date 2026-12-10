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
    setTransform() {}, clearRect() {}, save() {}, restore() {},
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
  let now = 1000, nextFrame = 1, ready, completed = 0, unsubscribed = 0, layoutReads = 0;
  const frames = new Map(), properties = new Map(), writes = [], animations = [], windowListeners = new Map();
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
  const label = { textContent: '正在初始化本地分析引擎' };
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
    window: {
      devicePixelRatio: 2,
      FundsTraceStartup: {
        onAppearance: appearance ? callback => { callback(appearance); return () => {}; } : undefined,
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
    raw: name => properties.get(`--${name}`),
    value: name => Number.parseFloat(properties.get(`--${name}`)),
    frame(time) {
      now = time;
      const callbacks = Array.from(frames.values()); frames.clear();
      for (const callback of callbacks) callback(now);
    },
    ready(time = now) { now = time; ready(); },
    resize(width, height) { surface.clientWidth = width; surface.clientHeight = height; observer.callback(); },
    motion(value) { media.matches = value; for (const callback of motionListeners) callback(); },
    pagehide() { windowListeners.get('pagehide')(); },
  };
}

test('waiting holds a pure opaque curtain while advancing perceptual progress and stages without declaring readiness', () => {
  const view = renderer();
  assert.equal(view.value('backdrop-opacity'), 1);
  assert.equal(view.raw('veil-mask'), 'none');
  assert.equal(view.value('brand-scale'), 1);
  assert.equal(view.value('progress'), 0);
  assert.equal(view.label.textContent, '正在初始化本地分析引擎');
  assert.equal(view.pct.textContent, '00%');
  assert.equal(view.optical.width, 2400);
  assert.equal(view.optical.height, 1600);
  assert.equal(view.psf.width, 640);
  assert.equal(view.psf.height, 64);

  view.frame(2400);
  assert.equal(view.value('backdrop-opacity'), 1, 'curtain remains pure opaque during waiting');
  assert.equal(view.raw('veil-mask'), 'none');
  const p1400 = view.value('progress');
  assert.ok(p1400 > 0.35 && p1400 < 0.6, `progress at 1400ms: ${p1400}`);
  assert.equal(view.label.textContent, '正在校准资金账本索引');

  view.frame(5000);
  const p4000 = view.value('progress');
  assert.ok(p4000 > p1400 && p4000 < 0.92);
  assert.equal(view.label.textContent, '正在构建关系图谱工作区');

  view.frame(90000);
  assert.equal(view.value('backdrop-opacity'), 1);
  assert.ok(view.value('progress') <= 0.92001 && view.value('progress') >= 0.91);
  assert.equal(view.surface.dataset.phase, 'waiting');
  assert.equal(view.completed, 0);
  assert.ok(view.optical.draws > 0 && view.psf.draws > 0);
  assert.ok(view.animations.every(animation => animation.paused));
  assert.ok(view.animations.every(animation => animation.currentTime === 89000), 'shine and breathing share the real clock');
  assert.equal(view.layoutReads, 2, 'animation frames never measure layout');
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
  assert.equal(view.unsubscribed, 1);
  assert.equal(view.pendingFrames, 0);
  assert.equal(view.observer.disconnected, true);
  assert.ok(view.animations.every(animation => animation.canceled));
  view.ready(5000);
  view.frame(9000);
  assert.equal(view.completed, 1);
});

test('viewport changes only rescale the fixed brand and canvas buffers without restarting the handoff clock', () => {
  const view = renderer();
  view.frame(3500);
  view.ready(3500);
  view.frame(4300);
  const contentOpacity = view.value('content-opacity');
  view.writes.length = 0;
  view.resize(400, 300);
  assert.equal(view.value('brand-scale'), Number(((300 - 48) / 351).toFixed(5)));
  assert.equal(view.value('content-opacity'), contentOpacity);
  assert.deepEqual(view.writes, ['--brand-scale']);
  assert.equal(view.optical.width, 800);
  assert.equal(view.optical.height, 600);
  view.resize(1200, 800);
  assert.equal(view.value('brand-scale'), 1);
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
  assert.equal(view.unsubscribed, 1);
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
  assert.deepEqual(Object.keys(api), ['onAppearance', 'onReady', 'complete']);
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
