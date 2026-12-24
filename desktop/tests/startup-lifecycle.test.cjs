'use strict';

const { test } = require('node:test');
const assert = require('node:assert/strict');
const { EventEmitter } = require('node:events');
const { pathToFileURL } = require('node:url');
const { createStartup, CHANNEL } = require('../startup.cjs');

test('native closed releases the startup renderer and settles its handoff without a destroyed contentView getter', async () => {
  const win = new EventEmitter(), contentView = new EventEmitter(), ipcMain = new EventEmitter();
  const failures = [], views = [], timers = [];
  let destroyed = false, closedObserved = false;
  contentView.children = [];
  contentView.addChildView = view => contentView.children.push(view);
  contentView.removeChildView = view => { contentView.children = contentView.children.filter(child => child !== view); };
  Object.defineProperty(win, 'contentView', { get() {
    if (destroyed) throw new Error('Object has been destroyed');
    return contentView;
  } });
  win.webContents = { focus() {}, isDestroyed: () => false };
  win.isDestroyed = () => destroyed;
  win.getContentBounds = () => ({ width: 960, height: 640 });
  const local = new EventEmitter();
  local.setPermissionRequestHandler = local.setPermissionCheckHandler = () => {};
  local.webRequest = { onBeforeRequest() {}, onBeforeSendHeaders() {} };
  class View {
    constructor() {
      this.webContents = new EventEmitter(); const contents = this.webContents;
      contents.id = 17; contents.mainFrame = { url: '' };
      contents.isDestroyed = () => Boolean(this.destroyed);
      contents.close = () => { this.closeCount = (this.closeCount || 0) + 1; this.destroyed = true; contents.emit('render-process-gone'); };
      contents.setWindowOpenHandler = () => {};
      contents.loadFile = async file => { contents.mainFrame.url = pathToFileURL(file).href; };
      contents.getURL = () => contents.mainFrame.url;
      contents.send = () => {};
      views.push(this);
    }
    setBackgroundColor() {}
    setBounds(bounds) { this.bounds = bounds; }
  }
  const startup = createStartup(win, { onFailure: () => failures.push('failed'), contentInset: 32 }, {
    WebContentsView: View, session: { fromPartition: () => local }, ipcMain,
    setTimer(callback) { const timer = { callback, unref() {} }; timers.push(timer); return timer; },
    clearTimer(timer) { if (timer) timer.cleared = true; },
  });
  await startup.loaded;
  startup.finish();
  win.once('closed', () => { closedObserved = true; });
  assert.doesNotThrow(() => { destroyed = true; win.emit('closed'); });
  assert.equal(closedObserved, true, 'teardown must not interrupt later Main closed listeners');
  assert.equal(views[0].closeCount, 1);
  assert.equal(await startup.finished, false);
  assert.equal(contentView.listenerCount('bounds-changed'), 0);
  assert.equal(win.listenerCount('resize'), 0);
  assert.equal(ipcMain.listenerCount(CHANNEL), 0);
  assert.equal(timers[0].cleared, true);
  startup.dispose(); assert.equal(views[0].closeCount, 1);
  assert.deepEqual(failures, []);
});

test('startup stages reach the curtain only forward, survive a reload and stop once readiness is sent', async () => {
  const win = new EventEmitter(), contentView = new EventEmitter(), ipcMain = new EventEmitter();
  const sent = [];
  contentView.addChildView = contentView.removeChildView = () => {};
  win.contentView = contentView; win.webContents = { focus() {}, isDestroyed: () => false };
  win.isDestroyed = () => false; win.getContentBounds = () => ({ width: 960, height: 640 });
  const local = new EventEmitter();
  local.setPermissionRequestHandler = local.setPermissionCheckHandler = () => {};
  local.webRequest = { onBeforeRequest() {}, onBeforeSendHeaders() {} };
  let contents;
  class View {
    constructor() {
      contents = this.webContents = new EventEmitter();
      contents.id = 3; contents.mainFrame = { url: '' };
      contents.isDestroyed = () => false; contents.close = () => {};
      contents.setWindowOpenHandler = () => {};
      contents.loadFile = async file => { contents.mainFrame.url = pathToFileURL(file).href; };
      contents.getURL = () => contents.mainFrame.url;
      contents.send = (channel, value) => { if (channel === CHANNEL) sent.push(value); };
    }
    setBackgroundColor() {}
    setBounds() {}
  }
  const startup = createStartup(win, { onFailure() {} }, { WebContentsView: View, session: { fromPartition: () => local }, ipcMain,
    setTimer: () => ({ unref() {} }), clearTimer() {} });
  await startup.loaded;
  assert.equal(startup.stage('database'), true);
  assert.equal(startup.stage('backend'), false);
  assert.equal(startup.stage('database'), false);
  assert.equal(startup.stage('anything'), false);
  contents.emit('did-finish-load');
  assert.deepEqual(sent, ['database', 'database'], 'a reloaded curtain receives the current stage again');
  assert.equal(startup.scale('first'), true);
  assert.equal(startup.scale('first'), false);
  assert.equal(startup.agent({ key: 'agent-host', at: 0.9 }), true);
  assert.equal(startup.agent({ key: 'agent-host', at: 0.8 }), false, 'never back');
  assert.equal(startup.agent({ key: 'agent-failed', at: 0.95, reason: 'C:/Users/x' }), false, 'only known reasons');
  assert.equal(startup.agent({ key: 'agent-session', at: 1.2 }), false);
  sent.length = 0;
  contents.emit('did-finish-load');
  assert.deepEqual(sent, ['database', { scale: 'first' }, { agent: { key: 'agent-host', at: 0.9 } }], 'a reloaded curtain gets the Agent part again');
  sent.length = 0;
  startup.finish();
  assert.equal(startup.stage('data'), false);
  assert.equal(startup.agent({ key: 'agent-session', at: 0.95 }), false);
  assert.deepEqual(sent, ['ready']);
  startup.dispose();
});

test('while the startup layer fades, pointer, wheel and keyboard already belong to the page under it', async () => {
  const win = new EventEmitter(), contentView = new EventEmitter(), ipcMain = new EventEmitter();
  const views = [], sent = [];
  let focused = 0;
  contentView.children = [];
  contentView.addChildView = view => contentView.children.push(view);
  contentView.removeChildView = view => { contentView.children = contentView.children.filter(child => child !== view); };
  win.contentView = contentView;
  win.isDestroyed = () => false;
  win.getContentBounds = () => ({ width: 960, height: 640 });
  const page = Object.assign(new EventEmitter(), { focus() { focused += 1; }, isDestroyed: () => false, sendInputEvent(input) { sent.push(input); } });
  const local = new EventEmitter();
  local.setPermissionRequestHandler = local.setPermissionCheckHandler = () => {};
  local.webRequest = { onBeforeRequest() {}, onBeforeSendHeaders() {} };
  class View {
    constructor() {
      this.webContents = new EventEmitter(); const contents = this.webContents;
      contents.mainFrame = { url: '' };
      contents.isDestroyed = () => Boolean(this.destroyed);
      contents.close = () => { this.destroyed = true; };
      contents.setWindowOpenHandler = () => {};
      contents.loadFile = async file => { contents.mainFrame.url = pathToFileURL(file).href; };
      contents.getURL = () => contents.mainFrame.url;
      contents.send = () => {};
      views.push(this);
    }
    setBackgroundColor() {}
    setBounds() {}
  }
  const startup = createStartup(win, { onFailure() {}, contentInset: 0, focusContents: page, focusTop: 44 }, {
    WebContentsView: View, session: { fromPartition: () => local }, ipcMain,
    setTimer: () => ({ unref() {} }), clearTimer() {},
  });
  await startup.loaded;
  const layer = views[0].webContents;
  // As Electron delivers it: no modifiers, whatever is held.
  const press = (y, type = 'mouseDown', button = 'left') => {
    const event = { prevented: false, preventDefault() { this.prevented = true; } };
    layer.emit('before-mouse-event', event, { type, button, clickCount: 1, x: 26, y });
    return event.prevented;
  };
  const wheel = detail => ipcMain.emit(CHANNEL, { sender: layer, senderFrame: layer.mainFrame }, 'wheel', detail);

  assert.equal(press(158), false, 'the layer keeps its own input until the workbench is ready');
  wheel({ x: 400, y: 300, deltaX: 0, deltaY: 120 });
  assert.deepEqual(sent, []);
  assert.equal(focused, 0);

  startup.finish();
  assert.equal(focused, 1, 'the keyboard moves to the page when the fade begins');
  assert.equal(press(158), true);
  assert.equal(press(158, 'mouseUp'), true);
  assert.deepEqual(sent.map(input => [input.type, input.x, input.y]), [['mouseDown', 26, 114], ['mouseUp', 26, 114]]);
  assert.equal(focused, 2, 'a press on the layer must not keep the keyboard there');
  assert.equal(press(20), false, 'the title bar above the page stays the window drag region');
  assert.equal(sent.length, 2);
  wheel({ x: 400, y: 300, deltaX: 0, deltaY: 120, control: true });
  assert.deepEqual(sent[2], { type: 'mouseWheel', x: 400, y: 256, deltaX: -0, deltaY: -120, canScroll: true, modifiers: ['control'] });
  wheel({ x: 400, y: 300, deltaX: 0, deltaY: 'far' });
  ipcMain.emit(CHANNEL, { sender: {}, senderFrame: layer.mainFrame }, 'wheel', { x: 400, y: 300, deltaX: 0, deltaY: 120 });
  assert.equal(sent.length, 3, 'only well-formed wheel reports from the layer itself are passed on');


  sent.length = 0;
  press(158); press(190, 'mouseMove', 'none');
  assert.deepEqual(sent.map(input => input.modifiers), [['leftbuttondown'], ['leftbuttondown']], 'a drag keeps its button while it moves');
  assert.equal(press(-20 + 44, 'mouseMove', 'none'), true);
  assert.equal(press(-20 + 44, 'mouseUp'), true, 'a press that began on the page is followed to its release over the title bar');
  assert.deepEqual([sent[3].type, sent[3].y, sent[3].modifiers], ['mouseUp', -20, []]);
  assert.equal(press(20, 'mouseMove', 'none'), false);
  assert.equal(press(20, 'mouseLeave', 'none'), true, 'the page learns that the pointer left it');
  page.emit('before-input-event', {}, { type: 'keyDown', key: 'Control', control: true });
  press(158); press(158, 'mouseUp');
  assert.deepEqual(sent.slice(-2).map(input => input.modifiers), [['control', 'leftbuttondown'], ['control']]);
  page.emit('before-input-event', {}, { type: 'keyUp', key: 'Control', control: false });
  const before = sent.length;
  assert.equal(press(158, 'mouseDown', 'back'), true);
  assert.equal(press(158, 'mouseUp', 'back'), true);
  assert.equal(sent.length, before, 'a side button is not turned into a click');
  press(158, 'mouseDown', 'right');
  assert.deepEqual(sent.at(-1).modifiers, ['rightbuttondown']);

  ipcMain.emit(CHANNEL, { sender: layer, senderFrame: layer.mainFrame }, 'complete');
  assert.equal(await startup.finished, true);
  assert.equal(layer.listenerCount('before-mouse-event'), 0);
  assert.equal(page.listenerCount('before-input-event') + layer.listenerCount('before-input-event'), 0);
  const after = sent.length;
  wheel({ x: 400, y: 300, deltaX: 0, deltaY: 120 });
  press(158);
  assert.equal(sent.length, after);
});

test('Main tells the startup layer where the business view begins', () => {
  const source = require('node:fs').readFileSync(require('node:path').join(__dirname, '..', 'main.cjs'), 'utf8');
  assert.match(source, /HEIGHT: TITLEBAR_HEIGHT \} = require\('\.\/window-shell\.cjs'\)/);
  assert.match(source, /createStartup\(primary, \{[^}]*focusContents: primaryContents, focusTop: TITLEBAR_HEIGHT,/);
});
