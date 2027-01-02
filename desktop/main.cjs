'use strict';

const { app, BrowserWindow, Menu, dialog, session, screen, ipcMain, nativeTheme, shell, webFrameMain } = require('electron');
const path = require('node:path');
const os = require('node:os');
const { pathToFileURL } = require('node:url');
const fs = require('node:fs/promises');
const { mkdtempSync, mkdirSync } = require('node:fs');
const { randomUUID } = require('node:crypto');
const { launchConfig, HEADER, pageAllowed, popupKind, downloadAllowed, sameOrigin, windowBounds, classifyRequest, permissionAllowed, webFrame, foreignFrame, KNOWLEDGE_ENTRY } = require('./host-policy.cjs');
const { startBackend } = require('./backend.cjs');
const { CHANNEL, preferenceStore, preferenceRequest, readWindowState } = require('./preferences.cjs');
// 0.2.1 starts a new case library: earlier versions' folder (data) is never read, migrated or changed,
// and the Agent's per-case conversations and files, keyed by case number, start apart with it.
const DATA_FOLDER = 'data-v2', AGENT_CASES_FOLDER = 'cases-v2';
const updates = require('./updates.cjs');
const { createStartup, waitForWorkbench, agentStartup } = require('./startup.cjs');
const { createWindowShell, HEIGHT: TITLEBAR_HEIGHT } = require('./window-shell.cjs');
const appearance = require('./appearance.cjs');
const sourceCopies = require('./source-copies.cjs');
const scratchFolder = require('./scratch.cjs');
const models = require('./models.cjs');
const appIcon = path.join(__dirname, 'assets', process.platform === 'win32' ? 'icon.ico' : 'icon.png');

const synthetic = process.argv.includes('--synthetic');
// The Agent panel ships with the installed app and has no off switch in settings (it collapses; maintainer 12-10).
// --no-agent remains available for one recovery start if the bundled runtime is damaged.
// Synthetic development runs opt in with --agent-workbench.
const AGENT_PANEL_DEFAULT = true;
function agentPanelWanted() {
  if (process.argv.includes('--no-agent')) return false;
  if (process.argv.includes('--agent')) return true;
  return AGENT_PANEL_DEFAULT;
}
let agentWorkbench = !app.isPackaged && synthetic && process.argv.includes('--agent-workbench');
const modelTrial = process.argv.includes('--model-trial');
const trialRoot = modelTrial && !app.isPackaged ? mkdtempSync(path.join(os.tmpdir(), 'funds-trace-model-trial-')) : null;
const isolatedRoot = trialRoot || (agentWorkbench && !app.isPackaged ? mkdtempSync(path.join(os.tmpdir(),'funds-trace-agent-')) : null);
if (isolatedRoot) {
  const profile = path.join(isolatedRoot, 'profile');
  const storage = path.join(isolatedRoot, 'session');
  mkdirSync(profile);
  mkdirSync(storage);
  app.setPath('userData', profile);
  app.setPath('sessionData', storage);
}
app.setName(trialRoot ? 'FundsTrace 隔离试用' : 'FundsTrace');
// Decided once the app's name is set (startup flags only; there is no settings switch).
if (app.isPackaged) agentWorkbench = agentPanelWanted();
app.setAppUserModelId('com.eysn.fundstrace');
let agentGateway;
let backend, preparation, temporaryRoot = isolatedRoot, quitting = false, shutdownComplete = false, fatalShown = false;
let updateService, installUpdate = false, updateTimer;
let sourceCopyService, modelService, harnessSettings, workbenchStartHost, notifyHarnessChangeSoon;
// The Harness tree's unpacking (runtime-unpack.cjs), stopped first on quit so its tar never outlives the app.
let harnessUnpack;
const owned = new Set();
const windows = new Set();
const shells = new Map();
// Ask the owning document while its gateway is still live. A normal close
// without a document frame stays synchronous, including startup and recovery.
const checkingFiles = new WeakMap();
let checkingQuit = false, quitApproved = false;
function previewFrame(win) {
  const contents = shells.get(win)?.contents;
  if (!agentGateway || !contents || contents.isDestroyed()) return;
  return contents.mainFrame.frames?.find(frame =>
    frame.url.startsWith(agentGateway.origin + '/__agent/') && frame.url.includes('#ft-preview=') &&
    !frame.isDestroyed() && frame.name === 'fundstrace-case-preview');
}
// The workbench document itself, loaded through the Agent gateway: its knowledge page saves an open draft before the
// document goes away. Without the panel (--no-agent) a window closes as before.
function workbenchPage(win) {
  const contents = shells.get(win)?.contents;
  return Boolean(agentGateway && contents && !contents.isDestroyed() && pageAllowed(contents.getURL(), agentGateway.origin));
}
// Each entry is a whole library folder that the data service has already moved out of knowledge/cases.
let knowledgeDataDir, removedKnowledgeWatch, trashingKnowledge = Promise.resolve();
function trashRemovedKnowledge(folder) {
  trashingKnowledge = trashingKnowledge.then(async () => {
    const names = await fs.readdir(folder).catch(() => []);
    for (const name of names) await shell.trashItem(path.join(folder, name)).catch(() => {});
  });
  return trashingKnowledge;
}
function watchRemovedKnowledge(dataDir) {
  const folder = path.join(dataDir, 'knowledge', 'removed');
  try {
    mkdirSync(folder, { recursive: true });
    removedKnowledgeWatch ??= require('node:fs').watch(folder, () => void trashRemovedKnowledge(folder)).unref();
  } catch {}
  return trashRemovedKnowledge(folder).catch(() => {});
}
// true when nothing is left unsaved. A draft the page could not save ('held') is the user's choice. A page that does
// not answer within KNOWLEDGE_DRAFT_WAIT_MS (hung, or busy in a long script) counts as having no draft, so closing,
// quitting, reloading and the update restart never wait on the knowledge page.
const KNOWLEDGE_DRAFT_WAIT_MS = 2500;
// The last canvas write is given a moment as well. It never holds back what the knowledge page answers.
const DRAFTS_RELEASED = `(() => {
  const canvas = Promise.resolve(window.FundsCanvasDrafts?.flush?.()).catch(() => {});
  const moment = new Promise(resolve => setTimeout(resolve, 1500));
  return Promise.resolve(window.FundsKnowledgeSaveDraft?.() ?? true)
    .then(answer => answer === true ? Promise.race([canvas, moment]).then(() => true) : answer);
})()`;
let knowledgeInstalled = false;
async function knowledgeDraftReleased(win) {
  if (!workbenchPage(win)) return true;
  const contents = shells.get(win).contents;
  let timer;
  const silent = new Promise(resolve => { timer = setTimeout(() => resolve(true), KNOWLEDGE_DRAFT_WAIT_MS); });
  const result = await Promise.race([contents.executeJavaScript(DRAFTS_RELEASED)
    .catch(() => contents.isDestroyed() || !workbenchPage(win)), silent]).finally(() => clearTimeout(timer));
  if (result !== 'held') return result === true;
  if (win.isDestroyed()) return true;
  const choice = await dialog.showMessageBox(win, { type: 'warning', title: '知识库', message: '有一份知识库草稿尚未保存',
    detail: '取消后可回到原处继续处理。放弃修改后，未写入的内容将无法恢复。', buttons: ['取消', '放弃修改'],
    defaultId: 0, cancelId: 0, noLink: true });
  return choice.response === 1;
}
// An open Agent file (frame) first, then the knowledge draft; one check per window at a time.
function confirmFiles(win,frame) {
  if (!checkingFiles.has(win)) {
    const files = frame ? frame.executeJavaScript('window.FundsConfirmFileClose?.() ?? true')
      .catch(() => frame.isDestroyed() || !previewFrame(win)) : Promise.resolve(true);
    const pending = files.then(ok => ok && knowledgeDraftReleased(win))
      .finally(() => checkingFiles.delete(win));
    checkingFiles.set(win,pending);
  }
  return checkingFiles.get(win);
}

async function confirmAllFileWindows() {
  if (checkingQuit) return false;
  checkingQuit = true;
  try {
    for (const win of windows) {
      const frame = previewFrame(win);
      if ((frame || workbenchPage(win)) && !await confirmFiles(win,frame)) return false;
    }
    // Another window could have selected an earlier revision while the
    // user was deciding in the last window. Never discard it on this quit.
    if (windows.size > 1) {
      const pending = await Promise.all([...windows].map(win => {
        const frame = previewFrame(win);
        return frame?.executeJavaScript('window.FundsPendingFileVersion?.() ?? false').catch(() => !frame.isDestroyed());
      }));
      if (pending.some(Boolean)) return false;
    }
    return true;
  } finally { checkingQuit = false; }
}

async function fail(message) {
  if (quitting || fatalShown) return;
  fatalShown = true;
  dialog.showErrorBox('FundsTrace', message);
  app.quit();
}

async function closeAgentWindows() {
  const closing = [];
  for (const win of [...windows]) {
    if (win.isDestroyed()) continue;
    // The shell releases its WebContentsView in the native closed
    // callback. Returning from close() alone does not end its requests.
    const contents = shells.get(win)?.contents;
    if (contents && !contents.isDestroyed()) {
      closing.push(new Promise(resolve => contents.once('destroyed', resolve)));
    }
    win.close();
  }
  await Promise.all(closing);
}

if (modelTrial && app.isPackaged) app.exit(2);
else if (!app.requestSingleInstanceLock()) app.quit();
else {
  // A page's hints must not look names up on their own: a name can carry case data, and no request rule sees it.
  app.commandLine.appendSwitch('dns-prefetch-disable');
  // Every new session starts to fetch a spelling dictionary, whatever its windows ask for. Only an empty language list
  // stops that; switching the checker off does not. macOS checks by itself and ignores the list.
  app.on('session-created', created => { created.setSpellCheckerLanguages([]); created.setSpellCheckerEnabled(false); });
  app.on('second-instance', () => {
    const win = [...windows][0]; if (win) { if (win.isMinimized()) win.restore(); win.show(); win.focus(); }
  });
  app.on('before-quit', event => {
    if (shutdownComplete) return;
    event.preventDefault();
    if (quitting || checkingQuit) return;
    if (!quitApproved && [...windows].some(win => previewFrame(win) || workbenchPage(win))) {
      void confirmAllFileWindows().then(ok => { if (ok) { quitApproved = true; app.quit(); } });
      return;
    }
    quitting = true;
    clearInterval(updateTimer);
    void (async () => {
      // Stop the Harness tree's unpacking first; whatever it does, the rest of the shutdown still runs.
      try { harnessUnpack?.close?.(); } catch (error) { console.error('[agent-workbench] unpack stop failed:', error?.message); }
      try {
        await preparation?.catch(() => {});
        // File close was approved above. Let the windows release their
        // renderers before stopping the servers those renderers still use.
        if (agentGateway) await closeAgentWindows();
        await agentGateway?.dispose();
        await sourceCopyService?.dispose();
        // Aborts transfers and records resumable progress before the process exits.
        await modelService?.dispose();
        const harnessStopped = await harnessSettings?.dispose();
        const graceful = await backend?.stop();
        if (installUpdate && (graceful !== true || harnessStopped === false)) {
          installUpdate = false;
          dialog.showErrorBox('FundsTrace 更新', '数据服务未能正常退出，本次未启动安装。请重新打开应用，确认导入和导出已完成后重试更新。');
        }
        if (temporaryRoot) await fs.rm(temporaryRoot, { recursive: true, force: true });
      } catch {
        if (installUpdate) {
          installUpdate = false;
          dialog.showErrorBox('FundsTrace 更新', '退出数据服务时发生错误，本次未启动安装。请重新打开应用后重试更新。');
        }
      }
      finally {
        shutdownComplete = true;
        if (installUpdate && updateService.snapshot().phase === 'installing') updateService.install();
        else app.quit();
      }
    })();
  });
  app.on('window-all-closed', () => app.quit());
  app.whenReady().then(async () => {
    try {
      if (synthetic && app.isPackaged) throw new Error('Synthetic mode is unavailable in installed builds.');
      app.dock?.setIcon(appIcon);
      // A single Main-owned store prevents geometry and renderer preferences
      // overwriting one another. Disposable source mode never changes user settings.
      const transientPreferences = new Map();
      const preferences = (synthetic || modelTrial) ? {
        getItem: key => transientPreferences.get(key) ?? null,
        setItem: (key, value) => { transientPreferences.set(key, value); return true; },
        // Removing an already migrated key is successful in the disk store too.
        removeItem: key => { transientPreferences.delete(key); return true; },
      } : preferenceStore(app.getPath('userData'));
      const savedWindow = readWindowState(preferences.getItem('fund_window_state'));
      let origin, token, backendOrigin;
      let startup;
      const savedAppearance = () => appearance.readAppearance(preferences.getItem('fund_appearance')) || appearance.DEFAULT;
      const resolvedAppearance = () => appearance.resolveAppearance(savedAppearance(), nativeTheme?.shouldUseDarkColors ?? true);
      function sendBusinessAppearance(contents) {
        if (!quitting && contents && !contents.isDestroyed() && pageAllowed(contents.getURL(), origin))
          contents.send(appearance.CHANNEL, { key: 'fund_appearance', value: JSON.stringify(savedAppearance()) });
      }
      function applyAppearance() {
        const snapshot = resolvedAppearance();
        for (const host of shells.values()) { host.setAppearance(snapshot); sendBusinessAppearance(host.contents); }
        startup?.setAppearance(snapshot);
      }
      nativeTheme?.on('updated', applyAppearance);
      app.once('will-quit', () => nativeTheme?.removeListener('updated', applyAppearance));
      const localSession = session.fromPartition(`funds-trace-${randomUUID()}`, { cache: false });
      // Only the app's own document may use the microphone, for voice input; see host-policy.
      const permitted = (contents, permission, details) => {
        try { return !!contents && !contents.isDestroyed() && permissionAllowed({ ...details, permission, origin, owned: owned.has(contents.id) }); }
        catch { return false; }
      };
      localSession.setPermissionRequestHandler((contents, permission, callback, details) => callback(permitted(contents, permission,
        { requestingUrl: details?.requestingUrl, securityOrigin: details?.securityOrigin, mediaTypes: details?.mediaTypes ?? [] })));
      localSession.setPermissionCheckHandler((contents, permission, requestingOrigin, details) => permitted(contents, permission,
        { requestingOrigin, requestingUrl: details?.requestingUrl, securityOrigin: details?.securityOrigin,
          embeddingOrigin: details?.embeddingOrigin, mediaType: details?.mediaType ?? null }));
      // FundsTrace's credentials and headers reach only FundsTrace's own service, and a web page (the built-in browser
      // tab is an iframe in this same session) never reaches the app through its origin: requests are judged by the
      // origin that started them, and an outside redirect back to the app is refused by request id. Everything else
      // loads as in upstream's browser.
      const tainted = new Set();
      const fromApp = details => !details.initiatorOrigin || details.initiatorOrigin === origin;
      const decide = details => classifyRequest({ url: details.url, origin, initiatorOrigin: details.initiatorOrigin,
        resourceType: details.resourceType, tainted: tainted.has(details.id), browser: agentWorkbench,
        web: details.initiatorOrigin === 'null' && webFrame(details.frame, origin) });
      // Addresses each window's browser tab was sent to: the user typed or confirmed them there.
      const visited = new Map(), asking = new Set(), refusedUntil = new Map();
      localSession.webRequest.onBeforeRequest((details, callback) => {
        let allow = false;
        try {
          if (!owned.has(details.webContentsId)) allow = false;
          else if (agentGateway?.allowsSocket(details.webContentsId, details.url) && fromApp(details)) allow = true;
          else {
            if (new URL(details.url).origin !== origin) tainted.add(details.id);
            allow = decide(details).allow;
            if (allow && details.resourceType === 'subFrame' && fromApp(details) && new URL(details.url).origin !== origin) {
              const id = details.webContentsId;
              visited.set(id, (visited.get(id) ?? new Set()).add(new URL(details.url).href));
            }
          }
        } catch { allow = false; }
        callback({ cancel: !allow });
      });
      const forget = details => tainted.delete(details.id);
      localSession.webRequest.onCompleted(forget);
      localSession.webRequest.onErrorOccurred(forget);
      localSession.webRequest.onBeforeSendHeaders((details, callback) => {
        const headers = { ...details.requestHeaders };
        for (const key of Object.keys(headers)) if ([HEADER.toLowerCase(), 'x-ft-owned-view', 'x-ft-harness'].includes(key.toLowerCase())) delete headers[key];
        // FundsTrace's own headers only on the app's own requests (never on requests a web page started).
        const admitted = owned.has(details.webContentsId) && decide(details).headers;
        if (agentGateway && owned.has(details.webContentsId) && (admitted || (agentGateway.allowsSocket(details.webContentsId, details.url) && fromApp(details)))) {
          Object.assign(headers, agentGateway.headersFor(details.webContentsId));
        } else if (admitted) headers[HEADER] = token;
        callback({ requestHeaders: headers });
      });
      localSession.on('will-download', (event, item, webContents) => {
        if (!webContents || !owned.has(webContents.id) || !downloadAllowed(item.getURL(), origin)) { event.preventDefault(); return; }
        item.once('done', (_event, state) => {
          if (state === 'completed' || quitting) return;
          const owner = [...windows].find(win => shells.get(win)?.contents === webContents) || null;
          const options = { type: state === 'cancelled' ? 'info' : 'warning', title: 'FundsTrace 下载', message: state === 'cancelled' ? '下载已取消，文件未保存。' : '下载未完成，请重新导出并选择保存位置。' };
          void (owner ? dialog.showMessageBox(owner, options) : dialog.showMessageBox(options));
        });
        // Do not setSavePath: Electron presents the normal Save dialog. Without a title it shows the internal address.
        item.setSaveDialogOptions({ title: '保存文件', defaultPath: item.getFilename() });
      });
      let menuReady = false;
      const windowContents = win => shells.get(win)?.contents;
      const menuWindow = fallback => process.platform === 'darwin'
        ? [...windows].find(win => !win.isDestroyed() && win.isFocused()) || fallback : fallback;
      async function reloadWorkspace(win) {
        if (checkingFiles.has(win) || checkingQuit || quitting) return;
        const frame = previewFrame(win);
        if ((frame || workbenchPage(win)) && !await confirmFiles(win,frame)) return;
        if (!win.isDestroyed() && !quitting) windowContents(win)?.reload();
      }
      const menuTemplate = win => [
        ...(process.platform === 'darwin' ? [{ label: 'FundsTrace', submenu: [{ role: 'about' }, { type: 'separator' }, { role: 'quit' }] }] : []),
        { label: '文件', submenu: [{ label: '资金图谱', click: () => void navigateWorkspace(menuWindow(win), 'home') }, { label: '案件与导入', click: () => void navigateWorkspace(menuWindow(win), 'cases') }, { type: 'separator' }, { role: 'quit' }] },
        { label: '编辑', submenu: [{ role: 'undo' }, { role: 'redo' }, { type: 'separator' }, { role: 'cut' }, { role: 'copy' }, { role: 'paste' }, { role: 'selectAll' }] },
        { label: '显示', submenu: [...(agentWorkbench ? [{ label: '案件助手', accelerator: 'CmdOrCtrl+Alt+A',
          click: () => { void windowContents(menuWindow(win))?.executeJavaScript('window.FundsAgentPanel?.toggle()'); } }] : []), { label: '重新加载', accelerator: 'CmdOrCtrl+R', click: () => void reloadWorkspace(menuWindow(win)) },
          { label: '实际大小', accelerator: 'CmdOrCtrl+0', click: () => windowContents(menuWindow(win))?.setZoomLevel(0) },
          { label: '放大', accelerator: 'CmdOrCtrl+Plus', click: () => zoom(menuWindow(win), .5) },
          { label: '缩小', accelerator: 'CmdOrCtrl+-', click: () => zoom(menuWindow(win), -.5) },
          { label: '全屏', accelerator: process.platform === 'darwin' ? 'Control+Command+F' : 'F11', click: () => { const current = menuWindow(win); if (!current.isDestroyed()) current.setFullScreen(!current.isFullScreen()); } }] },
        { label: '帮助', submenu: [{ label: '检查更新', enabled: app.isPackaged && process.platform === 'win32' && !synthetic, click: () => void updateService?.action('check') }] },
      ];
      function zoom(win, amount) {
        const contents = windowContents(win);
        if (contents && !contents.isDestroyed()) contents.setZoomLevel(Math.max(-7.5, Math.min(8.5, contents.getZoomLevel() + amount)));
      }
      async function navigate(win, url) {
        const host = shells.get(win);
        if (!host || win.isDestroyed()) return;
        try {
          await Promise.all([host.loaded, host.contents.loadURL(url)]);
          if (!quitting && !win.isDestroyed()) { win.show(); host.contents.focus(); }
        } catch { if (!quitting && !win.isDestroyed()) void fail('FundsTrace 页面无法打开，请重试。'); }
      }
      async function navigateWorkspace(win, page) {
        const contents = windowContents(win);
        if (!contents || contents.isDestroyed()) return;
        const command = page === 'cases'
          ? "(() => { const nav = window.FundsAppNavigation; if (typeof nav?.show !== 'function') return false; nav.show('cases'); return true; })()"
          : "(() => { const nav = window.FundsAppNavigation; if (typeof nav?.show !== 'function') return false; nav.show('home'); return true; })()";
        try { if (await contents.executeJavaScript(command)) return; }
        catch { /* Non-workspace pages use the approved main-workspace URL. */ }
        await navigate(win, page === 'cases' ? `${origin}/?page=cases` : `${origin}/`);
      }
      function openMenu(win) {
        const host = shells.get(win);
        if (!menuReady || quitting || !host || win.isDestroyed()) return;
        host.contents.focus();
        Menu.buildFromTemplate(menuTemplate(win)).popup({ window: win, x: 8, y: TITLEBAR_HEIGHT });
      }
      // Optional work never blocks entry. Only the first window gets the
      // existing 16 GB tier. No model, browser or terminal is opened by it.
      const prewarm = !models.belowMemoryFloor(os.totalmem());
      const startupTime = phase => console.info('[startup]', JSON.stringify({phase, sinceLaunchMs:Math.round(process.uptime()*1000)}));
      function createWindow(remember = false, { chromeVisible = true } = {}) {
        const owner = [...windows][0];
        const savedBounds = remember ? savedWindow?.bounds : null;
        const display = savedBounds ? screen.getDisplayMatching(savedBounds)
          : owner ? screen.getDisplayMatching(owner.getBounds()) : screen.getPrimaryDisplay();
        const initialBounds = windowBounds(display.workArea, savedBounds);
        const host = createWindowShell({
          windowOptions: { title: modelTrial ? '循迹 FundsTrace · 隔离试用' : '循迹 FundsTrace', backgroundColor: '#10171f', icon: appIcon, ...initialBounds, show: false },
          webPreferences: { additionalArguments: [...(agentWorkbench ? ['--fundstrace-agent-preview'] : []),
            ...(remember && prewarm ? ['--fundstrace-startup-prewarm'] : [])], preload: path.join(__dirname, 'preload.cjs'), session: localSession, sandbox: true, contextIsolation: true, nodeIntegration: false, webSecurity: true, allowRunningInsecureContent: false, webviewTag: false, spellcheck: false },
          onFailure: () => void fail('FundsTrace 页面进程已停止，请重新打开应用。'), appearance: resolvedAppearance(), chromeVisible,
        });
        const { win, contents } = host;
        const captionContents = win.webContents;
        shells.set(win, host);
        contents.on('did-finish-load', () => sendBusinessAppearance(contents));
        const contentsId = contents.id;
        if (agentWorkbench) {
          // A focused remote page cannot bubble its shortcut to the toolbar.
          // Route only the physical key to the owning, same-origin tools frame.
          contents.on('before-input-event', (event, input) => {
            if (input.type !== 'keyDown' || input.code !== 'Period' || !input.shift || input.alt
                || input.isComposing || !(process.platform === 'darwin' ? input.meta : input.control)) return;
            const target = agentGateway?.focusedBrowserHost(contents);
            if (!target) return;
            event.preventDefault();
            if (!input.isAutoRepeat) void target.executeJavaScript(
              "window.dispatchEvent(new Event('fundstrace:picker-shortcut'))"
            ).catch(() => { /* Tab closed during the key event. */ });
          });
          // Until the replacement main document commits the old one is
          // still live (and navigation can be cancelled). Tearing down its
          // Host at request start interrupts in-flight Harness reads.
          contents.on('did-navigate', () => agentGateway?.closeAll(contentsId));
          contents.once('destroyed', () => agentGateway?.forget(contentsId));
        }
        windows.add(win); owned.add(contentsId);
        let displayId = display.id, fitting = false;
        let normalBounds = savedBounds || Object.fromEntries(['x', 'y', 'width', 'height'].map(key => [key, initialBounds[key]]));
        let maximized = remember && savedWindow?.maximized === true;
        let saveTimer, savedWindowValue = preferences.getItem('fund_window_state');
        const saveWindow = () => {
          clearTimeout(saveTimer);
          const value = JSON.stringify({ bounds: normalBounds, maximized });
          if (remember && value !== savedWindowValue && preferences.setItem('fund_window_state', value)) savedWindowValue = value;
        };
        const scheduleSave = () => {
          if (!remember) return;
          clearTimeout(saveTimer); saveTimer = setTimeout(saveWindow, 250); saveTimer.unref();
        };
        let userResize = false, userMove = false;
        // These events identify a user gesture. Automatic work-area fitting,
        // DPI changes and maximized frames must not replace the preferred size.
        const userGestureAllowed = () => remember && !fitting && !win.isDestroyed() && !win.isMaximized() && !win.isFullScreen();
        const beginResize = () => { if (userGestureAllowed()) userResize = true; };
        const beginMove = () => { if (userGestureAllowed()) userMove = true; };
        const rememberBounds = () => {
          if ((userResize || userMove) && userGestureAllowed()) {
            // will-resize/move carry proposed native outer bounds on Windows.
            // Read the completed logical rectangle so hidden frame insets are
            // never accumulated on every restart. Moving retains preferred size.
            const current = win.getBounds();
            const next = { x: current.x, y: current.y,
              width: userResize ? current.width : normalBounds.width,
              height: userResize ? current.height : normalBounds.height };
            if (readWindowState(JSON.stringify({ bounds: next, maximized: false }))) normalBounds = next;
            scheduleSave();
          }
          userResize = userMove = false;
        };
        const rememberMaximized = () => { maximized = true; saveWindow(); };
        const rememberRestored = () => { maximized = false; saveWindow(); };
        let approved = false;
        const closeWindow = event => {
          const frame = !quitting && !approved && previewFrame(win);
          if (frame || !quitting && !approved && workbenchPage(win)) {
            event.preventDefault();
            if (!checkingFiles.has(win) && !checkingQuit) void confirmFiles(win,frame).then(ok => {
              if (ok && !checkingQuit && !win.isDestroyed()) { approved=true;win.close(); }
            });
            return;
          }
          rememberBounds(); saveWindow();
        };
        win.on('will-move', beginMove); win.on('will-resize', beginResize);
        win.on('resized', rememberBounds); win.on('moved', rememberBounds);
        win.on('maximize', rememberMaximized); win.on('unmaximize', rememberRestored);
        win.on('close', closeWindow);
        const fitWorkArea = () => {
          if (fitting || win.isDestroyed()) return;
          fitting = true;
          try {
            const current = win.getBounds(), nextDisplay = screen.getDisplayMatching(current);
            displayId = nextDisplay.id;
            const { minWidth, minHeight, ...bounds } = windowBounds(nextDisplay.workArea, current);
            const [minimumWidth, minimumHeight] = win.getMinimumSize();
            if (minimumWidth !== minWidth || minimumHeight !== minHeight) win.setMinimumSize(minWidth, minHeight);
            // The window manager owns maximized/fullscreen bounds (including frame margins).
            if (win.isMaximized() || win.isFullScreen()) return;
            if (['x', 'y', 'width', 'height'].some(key => bounds[key] !== current[key])) win.setBounds(bounds);
          } finally { fitting = false; }
        };
        const movedDisplay = () => {
          // Do not trap a drag at the old display edge before it can cross to the next one.
          if (!win.isDestroyed() && screen.getDisplayMatching(win.getBounds()).id !== displayId) fitWorkArea();
        };
        win.on('move', movedDisplay);
        const normalBoundsEvents = ['restore', 'unmaximize', 'leave-full-screen'];
        for (const event of normalBoundsEvents) win.on(event, fitWorkArea);
        screen.on('display-metrics-changed', fitWorkArea);
        screen.on('display-removed', fitWorkArea);
        win.on('closed', () => {
          clearTimeout(saveTimer);
          win.removeListener('will-move', beginMove); win.removeListener('will-resize', beginResize);
          win.removeListener('resized', rememberBounds); win.removeListener('moved', rememberBounds);
          win.removeListener('maximize', rememberMaximized); win.removeListener('unmaximize', rememberRestored);
          win.removeListener('close', closeWindow);
          win.removeListener('move', movedDisplay);
          for (const event of normalBoundsEvents) win.removeListener(event, fitWorkArea);
          screen.removeListener('display-metrics-changed', fitWorkArea); screen.removeListener('display-removed', fitWorkArea);
          windows.delete(win); owned.delete(contentsId); shells.delete(win);
        });
        contents.on('will-attach-webview', event => event.preventDefault());
        // A site that refuses to be embedded, or an address that cannot be reached, leaves the browser tab's frame blank
        // and tells the page nothing. A page that is already showing stays, even if its connection drops. Only the tab's position is passed on; the app's own document says what happened.
        contents.on('did-fail-provisional-load', (_event, code, _description, _url, isMainFrame, processId, routingId) => {
          const aborted = -3;
          if (isMainFrame || code === aborted || !agentGateway) return;
          try {
            const frame = webFrameMain.fromId(processId, routingId), owner = frame?.parent;
            if (owner?.parent !== contents.mainFrame || !owner.url.startsWith(agentGateway.origin + '/__agent/') || !owner.url.includes('#ft-preview=')) return;
            // A page still unloading is listed here, but no longer in its document.
            const index = owner.frames.filter(item => !item.detached).indexOf(frame);
            if (index >= 0) void owner.executeJavaScript(`window.FundsWebPageFailed?.(${index})`).catch(() => {});
          } catch { /* the frame is already gone */ }
        });
        // WebRTC never sends UDP around the request rules (no direct peer or STUN traffic to local addresses).
        contents.setWebRTCIPHandlingPolicy?.('disable_non_proxied_udp');
        contents.on('will-navigate', (event, url) => {
          // A web page in the browser tab never moves the app window, not even to an app page or a download.
          // Judged by the starting frame's origin: a web page, or an opaque child of one, never moves the app.
          let initiator;
          try { initiator = event.initiator; } catch { initiator = null; }
          let foreignLoaded = false;
          try { foreignLoaded = contents.mainFrame.framesInSubtree.some(frame => foreignFrame(frame.origin, origin)); } catch { foreignLoaded = true; }
          // A starting frame that is already gone counts as foreign only while a web page is loaded.
          if ((initiator === null && foreignLoaded) || (initiator && foreignFrame(initiator.origin, origin))) { event.preventDefault(); return; }
          if (pageAllowed(url, origin)) return;
          event.preventDefault();
          // Older retained pages also use attachment links. Preserve only
          // their explicit export routes without navigating to an API document.
          if (popupKind(url, origin) === 'download') contents.downloadURL(url);
        });
        // Only the app window's own document is held to app pages; the browser tab's redirects are judged per request.
        contents.on('will-redirect', (event, url) => { if (event.isMainFrame !== false && !pageAllowed(url, origin)) event.preventDefault(); });
        // Windows has no hidden native menu strip: keep accelerators in the
        // business renderer while the caption remains at an independent 100%.
        let altMenuPending = false;
        const shortcuts = (event, input) => {
          if (!menuReady || quitting) return;
          const key = input.key.toLowerCase();
          if (key === 'alt') {
            // A held Alt repeats its key-down. Only the press itself arms the
            // menu, so a repeat cannot arm it again after the mouse was used.
            if (input.type === 'keyDown' && !input.isAutoRepeat && !input.control && !input.meta && !input.shift) altMenuPending = true;
            if (input.type === 'keyUp') {
              if (altMenuPending) { event.preventDefault(); openMenu(win); }
              altMenuPending = false;
            }
            return;
          }
          if (input.type !== 'keyDown') return;
          altMenuPending = false;
          if (key === 'f10' && !input.shift && !input.alt && !input.control && !input.meta) {
            event.preventDefault(); openMenu(win); return;
          }
          if (input.alt || input.meta) return;
          let action;
          if (key === 'f11') action = () => win.setFullScreen(!win.isFullScreen());
          else if (key === 'f5' || input.control && key === 'r') action = () => void reloadWorkspace(win);
          else if (input.control && key === '0') action = () => contents.setZoomLevel(0);
          else if (input.control && ['+', '=', 'add'].includes(key)) action = () => zoom(win, .5);
          else if (input.control && ['-', 'subtract'].includes(key)) action = () => zoom(win, -.5);
          if (action) { event.preventDefault(); action(); }
        };
        if (process.platform !== 'darwin') {
          const cancelAltMenu = () => { altMenuPending = false; };
          // Alt held while the mouse works is a modifier for that pointer
          // action (Alt-drag slides an amount along its line on the canvas),
          // so releasing it afterwards must not open the menu.
          const pointerUse = (_event, mouse) => { if (mouse?.type === 'mouseDown') altMenuPending = false; };
          contents.on('before-input-event', shortcuts);
          captionContents.on('before-input-event', shortcuts);
          contents.on('before-mouse-event', pointerUse);
          captionContents.on('before-mouse-event', pointerUse);
          win.on('blur', cancelAltMenu);
          win.once('closed', () => {
            win.removeListener('blur', cancelAltMenu);
            contents.removeListener('before-input-event', shortcuts);
            captionContents.removeListener('before-input-event', shortcuts);
            contents.removeListener('before-mouse-event', pointerUse);
            captionContents.removeListener('before-mouse-event', pointerUse);
          });
        }
        contents.setWindowOpenHandler(({ url }) => {
          // Outside web addresses open in the system browser, as upstream's, once the user has seen the whole address
          // and agreed: a link can carry case data. 在系统浏览器中打开 on a page already in the browser tab just opens it.
          if (agentWorkbench && /^https?:\/\//i.test(url) && !sameOrigin(url, origin)) {
            void (async () => {
              const address = new URL(url).href;
              if (!visited.get(contents.id)?.has(address)) {
                if (quitting || !pageAllowed(contents.getURL(), origin)) return;
                const options = { title: '打开这个网址？', message: address, accept: '打开', trusted: true };
                // One question at a time, and a page that was told no does not come back at once: the address under the
                // user's hand must not change.
                if (asking.has(contents.id) || Date.now() < (refusedUntil.get(contents.id) ?? 0)) return;
                asking.add(contents.id);
                let agreed = false;
                try { agreed = await contents.executeJavaScript('window.FundsFeedbackDialogs?.confirm({...' + JSON.stringify(options) + ',scope:window.caseContext?.()}) ?? false') === true; } finally { asking.delete(contents.id); }
                if (!agreed) { refusedUntil.set(contents.id, Date.now() + 1000); return; }
              }
              if (!quitting) await shell.openExternal(address);
            })().catch(() => {});
            return { action: 'deny' };
          }
          // An app page or download is opened only by the app itself: the opener cannot be told apart, so not while a
          // web page is loaded (the app's own links go through the page-open request below instead).
          let foreign = false;
          try { foreign = (contents.mainFrame?.framesInSubtree || []).some(frame => foreignFrame(frame.origin, origin)); } catch { foreign = true; }
          if (foreign) return { action: 'deny' };
          const kind = popupKind(url, origin);
          if (kind === 'download') { contents.downloadURL(url); return { action: 'deny' }; }
          if (kind !== 'page') return { action: 'deny' };
          // Own the new window instead of substituting a WebContents into
          // Electron's guest-window factory (which has a separate ownership
          // contract in current Electron versions).
          const child = createWindow();
          void navigate(child, url);
          return { action: 'deny' };
        });
        return win;
      }
      // The caption owns the Windows/Linux menu entry from the first frame.
      // macOS keeps its system application menu without adding an in-window strip.
      Menu.setApplicationMenu(process.platform === 'darwin' ? Menu.buildFromTemplate([
        ...(process.platform === 'darwin' ? [{ label: 'FundsTrace', submenu: [{ role: 'about' }, { type: 'separator' }, { role: 'quit' }] }] : []),
        { label: '文件', submenu: [{ role: 'quit' }] },
        { label: '编辑', enabled: false, submenu: [] },
        { label: '显示', enabled: false, submenu: [] },
        { label: '帮助', enabled: false, submenu: [] },
      ]) : null);
      const primary = createWindow(true, { chromeVisible: false });
      const primaryContents = windowContents(primary);
      startup = createStartup(primary, { contentInset: 0, focusContents: primaryContents, focusTop: TITLEBAR_HEIGHT, appearance: resolvedAppearance(),
        onFailure: () => void fail('循迹启动页面无法显示，请关闭后重新打开应用。') });
      await Promise.all([shells.get(primary).loaded, startup.loaded]);
      if (quitting || primary.isDestroyed()) return;
      // maximize() also shows a hidden window; wait for both local surfaces first.
      if (savedWindow?.maximized) primary.maximize();
      primary.show();
      // A slow start (an upgraded case library can take minutes) must stay closable and movable.
      const controlsTimer = setTimeout(() => shells.get(primary)?.revealControls(), 3000);
      controlsTimer.unref?.();
      // Read once: the download service and the backend's model runtime use the same folder.
      const modelDirectory = models.modelDirectory({ platform: process.platform, env: process.env,
        userData: app.getPath('userData'), appData: app.getPath('appData') });
      // The Harness tree's preparation (see harnessRuntime) and a start failure after it.
      let harnessRuntimes = null, hostsFailure = null, hostsAdvice, guard, scratch;
      const REASONS = ['tar_missing', 'disk_full', 'verify_failed', 'unpack_failed', 'path_too_long', 'data_unprotected', 'harness_start_failed'];
      let hostsPrepared = false, runtimeStateTimer = null, lastRuntimeState = '';
      // The Agent's part of the startup page (startup.cjs agentStartup): its real steps, shown once the data line is done,
      // and the startup page waits for the first window's conversation to take input (or a reason it cannot).
      let dataLineDone = false, lastAgentView = null;
      const agentStart = agentWorkbench ? agentStartup({ send: view => {
        lastAgentView = view;
        if (dataLineDone) startup.agent(view);
      } }) : null;
      const agentRuntime = state => {
        if (!agentStart) return;
        agentStart.runtime(state);
        if (agentStart.scale === 'first') startup.scale('first');
      };
      // The page keeps running while the window is minimized or covered, so the conversation can get ready behind it.
      primaryContents.setBackgroundThrottling?.(false);
      if (agentWorkbench) {
        // The tree starts unpacking (first start) or being checked now, alongside the data service.
        harnessRuntimes = harnessRuntime();
        harnessRuntimes.start?.('harness');
        agentRuntime(harnessRuntimes.state?.()?.harness);
      }
      preparation = (async () => {
        const dataDir = isolatedRoot ? path.join(isolatedRoot, 'data') : synthetic
          ? path.join(temporaryRoot = await fs.mkdtemp(path.join(os.tmpdir(), 'funds-trace-desktop-')), 'data')
          : path.join(app.getPath('userData'), DATA_FOLDER);
        await fs.mkdir(dataDir, { recursive: true });
        if (quitting || primary.isDestroyed()) return;
        const config = launchConfig({ packaged: app.isPackaged, resourcesPath: process.resourcesPath, repoRoot: path.resolve(__dirname, '..'), python: process.env.FUNDS_TRACE_PYTHON, dataDir, synthetic, modelTrial,
          localModels: { directory: modelDirectory, totalMemory: os.totalmem() } });
        if (app.isPackaged && process.platform === 'win32') {
          // Windows keeps the Agent out of the app's own data (harness/workbench/data-guard.mjs). The data service works
          // on case files in a temporary folder in there: the shared one is open to the Agent.
          try {
            const adapter = path.join(process.resourcesPath, 'harness-adapter', 'workbench', 'data-guard.mjs');
            const userData = await fs.realpath(app.getPath('userData')), folder = path.join(userData, 't');
            const { dataGuard } = await import(pathToFileURL(adapter).href);
            guard = dataGuard({ exe: path.join(process.resourcesPath, 'agent-guard.exe'), userData, dataDir: await fs.realpath(dataDir), cases: path.join(userData, 'agent-workbench', AGENT_CASES_FOLDER),
              scratch: folder, empty: scratchFolder.emptyScratch, speech: path.join(userData, 'agent-workbench-settings', 'speech-to-text') });
            // Held up by something on the computer, it must not hold up the app.
            let late;
            await Promise.race([guard.openScratch(), new Promise((_, reject) => { late = setTimeout(() => reject(Error('The data guard does not answer')), 30000); })])
              .finally(() => clearTimeout(late));
            config.env = { ...config.env, TEMP: folder, TMP: folder };
            scratch = folder;
          } catch (error) {
            // The app goes on with the shared one. No Host starts in this run, also if the protection works later.
            console.error('[data-guard]', error?.message);
            guard = { protect: async () => { throw Object.assign(Error('The data guard is missing'), { code: 'data_unprotected' }); } };
          }
          if (quitting || primary.isDestroyed()) return;
        }
        knowledgeInstalled = Boolean(config.knowledge?.knowledgeEngine);
        knowledgeDataDir = dataDir;
        backend = startBackend(config, { onExit: () => void fail('FundsTrace 数据服务已停止。请关闭后重新打开应用；未完成的任务会在下次启动时识别。'),
          onStarting: () => startup.stage('database') });
        startup.stage('backend');
      })();
      await preparation;
      if (!backend || quitting || primary.isDestroyed()) return;
      ({ origin, token } = await backend.ready);
      if (quitting || primary.isDestroyed()) return;
      startupTime('backend-ready');
      // The data service moves a deleted case's knowledge library to knowledge/removed (at the deletion, and any left
      // over at its start); Main sends each to the Recycle Bin as it appears, as it does with Agent conversations.
      // Nothing while the knowledge base is closed: no folder, no watch.
      if (KNOWLEDGE_ENTRY && knowledgeDataDir) watchRemovedKnowledge(knowledgeDataDir);
      startup.stage('workbench');
      sourceCopyService = sourceCopies.sourceCopies({ origin, token, shell, app, ...(scratch ? { temporaryDirectory: scratch } : {}) });
      if (agentWorkbench) {
        // The Agent panel is one part of the app: if its Harness cannot start (a damaged install, a file held by
        // antivirus), the panel is unavailable and everything else carries on.
        try {
          const paths = await runtimePaths();
          // The data service's port, before the windows' origin becomes the gateway's.
          const dataPort = Number(new URL(origin).port);
          const { createGateway } = await import(pathToFileURL(path.join(paths.adapterRoot, 'workbench', 'gateway.mjs')).href);
          const { prepareHosts, homeFor } = await import(pathToFileURL(path.join(paths.adapterRoot, 'workbench', 'host.mjs')).href);
          const localPort = Number(process.env.FT_AGENT_LOCAL_MODEL_PORT) || 0;
          // Each case Host starts from the settings Host's profile (the user's whole upstream configuration).
          let workbenchSettingsService;
          const settingsRoot = path.join(app.getPath('userData'), 'agent-workbench-settings');
          await fs.mkdir(settingsRoot, { recursive: true, mode: 0o700 });
          // The Harness tree may still be unpacking (installed app, first use): the gateway and windows start now, and
          // only the Hosts wait for it. Its progress and failures reach the panel through funds-trace:runtime-state.
          const caseOptions = app.isPackaged ? {caseRoot:path.join(app.getPath('userData'), 'agent-workbench', AGENT_CASES_FOLDER),
            dataDir:await fs.realpath(path.join(app.getPath('userData'), DATA_FOLDER)), trash:file => shell.trashItem(file)} : {};
          const fixture = !app.isPackaged && process.argv.includes('--agent-workbench-acceptance') ? {
            model:'stream-check', gateDir:await fs.realpath(process.env.FT_HARNESS_TEST_GATE),
            entries:[{id:'fundstrace-synthetic',name:path.join(__dirname,'harness/tests/synthetic-model.mjs')}],
            overlay:'- id: agent-default-model\n  config:\n    provider: fundstrace-synthetic\n    model: stream-check\n',
          } : undefined;
          const runtimes = harnessRuntimes ??= harnessRuntime();
          guard?.protect().catch(() => {}); // Meanwhile; prepareHosts asks again and reports it.
          // Only a supported installed Windows backend can offer a relay,
          // either now or when its weights finish downloading.
          const relay = app.isPackaged && process.platform === 'win32' && !models.belowMemoryFloor(os.totalmem())
            ? () => require(path.join(paths.adapterRoot, 'agent-model.cjs')).agentModel(dataPort, token, HEADER)
            : undefined;
          // A tree the unpacking has just checked (ready() says verified) is not read again: only its inventory and CLI.
          const hostsReady = runtimes.ready('harness').then(({runtimeDir, verified}) => prepareHosts({runtimeDir, guard,
            verify: verified === 'quick' || verified === 'full' ? 'manifest' : 'quick',
            settingsProfile:() => workbenchSettingsService?.profile(), settingsRoot,
            settingsQuiet:work => workbenchSettingsService ? workbenchSettingsService.exclusive(work) : work(),
            nodePath:paths.executable, temporaryRoot,
            // The installed app keeps each case's conversations and files (registry.mjs); deleted cases' go to the
            // Recycle Bin. Development runs keep them in the run's temporary folder.
            ...caseOptions,
            // Installed app: the data service's foreground relay to the local model, asked at each Host start (its key
            // changes with each data-service start). Development: a llama server named by FT_AGENT_LOCAL_MODEL_PORT.
            localModel: app.isPackaged ? relay
              : localPort ? {port:localPort, model:process.env.FT_AGENT_LOCAL_MODEL || 'qwen35-9b'} : undefined,
            fixture}));
          // An unpack failure reports its own reason; a tree that unpacked but cannot start reports harness_start_failed.
          hostsReady.then(() => { hostsPrepared = true; broadcastRuntimeState(); }, error => { const unpacked = runtimes.state()?.harness?.state; if (error?.code === 'data_unprotected') { hostsFailure = 'data_unprotected'; hostsAdvice = error.advice; } else if (unpacked === 'ready') hostsFailure = 'harness_start_failed'; else if (unpacked !== 'failed') hostsFailure = 'unpack_failed'; console.error('[agent-workbench] Harness unavailable:', error?.message); broadcastRuntimeState(); });
          // A case Host also offers 知识库查证 when this installation has the knowledge engine. Nothing is asked at the
          // Host start: each question asks the data service, with Main's own token, whether the case's library is bound.
          const { homeRoute } = KNOWLEDGE_ENTRY && knowledgeInstalled && !fixture
            ? await import(pathToFileURL(path.join(paths.adapterRoot, 'knowledge', 'home-bridge.mjs')).href) : {};
          const startHost = async options => {
            const start = await hostsReady;
            const kb = homeRoute?.(options, dataPort, HEADER, token, agentGateway?.origin);
            return start({ ...options, kb });
          };
          startHost.purge = async cases => (await hostsReady).purge?.(cases);
          startHost.homes = async cases => (await hostsReady).homes(cases);
          startHost.unarchive = async (scope, sessionId) => (await hostsReady).unarchive(scope, sessionId);
          agentGateway = await createGateway({backendOrigin:origin, bootstrap:token, startHost, shell, uiRoot:paths.uiRoot,
            async confirmVersion(id, file, backup, closing, editing) {
              const owner = [...windows].find(win => !win.isDestroyed() && windowContents(win)?.id === id);
              const contents = owner && windowContents(owner);
              if (!contents || quitting || !pageAllowed(contents.getURL(),origin)) return false;
              const options = {
                title: editing ? (closing ? '关闭前保存修改？' : '保存修改？')
                  : closing ? '关闭前保存所选版本？' : '保存所选版本？',
                message: backup ? '将替换「' + file + '」，原文件会备份到同一文件夹。'
                  : '无法安全保存「' + file + '」。可取消并核对文件，或不保存直接关闭。',
                accept: closing ? '保存' : '替换并保存', discard: closing ? '不保存' : null,
                acceptDisabled: !backup, trusted: true,
              };
              if (owner.isMinimized()) owner.restore();
              owner.focus();
              // Use the workbench's modal, including its current case scope and
              // focus restoration. File names only enter as JSON string values.
              const result = await contents.executeJavaScript(
                'window.FundsFeedbackDialogs?.confirm({...'+JSON.stringify(options)+',scope:window.caseContext()}) ?? false'
              );
              if (quitting || owner.isDestroyed() || contents.isDestroyed()) return false;
              if (closing && result === 'discard') return 'discard';
              return !!backup && result === true;
            },
            onHostPhase: name => agentStart?.hostPhase(name)});
          // Main's own requests keep going to the data service; the windows load through the gateway.
          backendOrigin = origin;
          workbenchStartHost = startHost;
          const { workbenchSettings, SETTINGS_IDENTITY, migrateLegacySettings } = await import(pathToFileURL(path.join(paths.adapterRoot, 'workbench', 'settings.mjs')).href);
          // Settings, keys and agents of installed versions before 0.2.1 (userData/agent-harness) are carried over once.
          if (app.isPackaged) await migrateLegacySettings({legacyHome:path.join(app.getPath('userData'), 'agent-harness'),
            settingsHome:homeFor(await fs.realpath(settingsRoot), SETTINGS_IDENTITY)});
          harnessSettings = workbenchSettingsService = workbenchSettings({startHost, onChange:() => notifyHarnessChangeSoon?.(),
            settingsHome:homeFor(await fs.realpath(settingsRoot), SETTINGS_IDENTITY)});
          origin = agentGateway.origin;
          // While the workbench loads: a first install's settings Host writes its defaults, then the case the first
          // window will open (its saved case, or the first one, as the page chooses) gets its Host. Only the startup
          // page waits on these; any failure is its reason there, and the panel retries on its own later.
          const gateway = agentGateway, settingsService = workbenchSettingsService;
          void (async () => {
            try { await hostsReady; }
            catch { agentStart?.fail(runtimeState().state === 'failed' ? runtimeState().reason : 'harness_start_failed'); return; }
            agentStart?.hostStarting();
            if (!await settingsService.seeded()) {
              agentStart?.settings('start');
              await settingsService.profile();
              agentStart?.settings('ready');
              agentStart?.hostStarting();
            }
            if (!prewarm || quitting || primary.isDestroyed()) return;
            const listed = await fetch(backendOrigin + '/api/cases', {headers:{[HEADER]:token}, redirect:'error', signal:AbortSignal.timeout(30000)});
            if (!listed.ok) throw Error('Case unavailable');
            const cases = await listed.json(), saved = preferences.getItem('fund_case');
            const chosen = (/^[1-9][0-9]*$/.test(saved || '') && cases.some(c => String(c.id) === saved)) ? saved : cases[0] && String(cases[0].id);
            if (chosen && !quitting && !primary.isDestroyed()) await gateway.prewarm(chosen);
          })().catch(error => {
            // Starting ahead is only a head start: the first window's panel opens the case itself.
            // Closing the app ends it on purpose.
            if (!quitting) console.warn('[agent-workbench] Host not started ahead:', error?.message);
          });
        } catch (error) {
          console.error('[agent-workbench] unavailable:', error?.message);
          await agentGateway?.dispose().catch(() => {});
          agentGateway = null; workbenchStartHost = null; harnessSettings = null; agentWorkbench = false;
          harnessUnpack?.close?.();
          agentStart?.fail('harness_start_failed');
        }
      }
      // No tree is prepared this run (panel off or unavailable), but older versions' unpacked trees still go.
      if (!agentWorkbench) {
        try { Promise.resolve((harnessUnpack ?? harnessRuntime()).clean?.()).catch(() => {}); }
        catch (error) { console.error('[agent-workbench] old runtime clean-up failed:', error?.message); }
      }
      if (agentGateway) {
        ipcMain.handle('fundstrace:browser-point', (event, request) => {
          if (quitting || !updates.allowed(event, origin, owned)) return null;
          return agentGateway.browserPoint(event.sender, request);
        });
        ipcMain.handle('fundstrace:agent-tools', event => {
          if (!updates.allowed(event, origin, owned) || quitting) throw Error('不可用');
          if (runtimeState().state !== 'ready') throw Error(runtimeState().state === 'failed' ? 'UNAVAILABLE' : 'PREPARING');
          return agentGateway.openTools(event.sender.id).catch(error => { console.error('[agent-workbench] tools failed:', error?.message); throw Error('工具未能启动'); });
        });
        ipcMain.handle('fundstrace:agent-open', (event, caseId) => {
          if (!updates.allowed(event, origin, owned) || quitting || typeof caseId !== 'string') throw Error('案件不可用');
          if (runtimeState().state !== 'ready') throw Error(runtimeState().state === 'failed' ? 'UNAVAILABLE' : 'PREPARING');
          // An open that gave way to a newer request is no failure: it answers null and logs nothing.
          return agentGateway.open(event.sender.id, caseId).catch(error => {
            if (error?.message === 'Superseded') return null;
            console.error('[agent-workbench] open failed:', error?.message);
            // As an answer: Electron writes what a handler throws to the log, and this names a file of the case.
            if (error?.code === 'data_unprotected') return { unprotected: error.advice ?? '' };
            throw Error(error?.code === 'too_many_cases' ? '打开的案件过多，请先关闭一个案件窗口' : '隔离会话未能启动');
          });
        });
        ipcMain.on('fundstrace:agent-canvas', (event, selection) => {
          event.returnValue = !quitting && updates.allowed(event, origin, owned)
            ? agentGateway.bindCanvas(event.sender.id, selection) ?? null : null;
        });
        ipcMain.on('fundstrace:agent-revoke', event => {
          if (updates.allowed(event, origin, owned)) agentGateway.close(event.sender.id);
          event.returnValue = null;
        });
      }
      ipcMain.handle(sourceCopies.CHANNEL, (event, action, payload) => {
        if (!updates.allowed(event, origin, owned) || quitting) throw new Error('文件操作不可用');
        if (action === 'prepare') return sourceCopyService.prepare(event, payload);
        if (action === 'perform') return sourceCopyService.perform(event, payload);
        if (action === 'release') return sourceCopyService.release(event, payload?.ticket);
        throw new Error('不支持此文件操作');
      });
      ipcMain.on(CHANNEL, (event, operation, key, value) => {
        const result = preferenceRequest(preferences, event, origin, owned, operation, key, value);
        event.returnValue = result;
        if (key === 'fund_appearance' && (operation === 'change-appearance' ? typeof result === 'string' : result === true)) applyAppearance();
      });
      const updatesEnabled = app.isPackaged && process.platform === 'win32' && !synthetic;
      updateService = updates.updateController({
        createUpdater: updates.createUpdater,
        enabled: updatesEnabled, version: app.getVersion(),
        notify: value => {
          if (value.phase === 'installing') {
            // The controller rechecks the release after both native and file prompts.
            setImmediate(() => {
              if (quitting || updateService.snapshot().phase !== 'installing') return;
              installUpdate = true;
              quitApproved = true;
              app.quit();
            });
          }
          if (value.phase === 'error' && installUpdate && shutdownComplete) {
            dialog.showErrorBox('FundsTrace 更新', '安装程序未能启动。请从 analytix.top 下载最新版覆盖安装，已有案件和设置会保留。');
            installUpdate = false; app.quit(); return;
          }
          for (const win of windows) {
            const contents = windowContents(win);
            if (!win.isDestroyed() && contents && pageAllowed(contents.getURL(), origin)) contents.send(updates.CHANNEL, value);
          }
        },
        restart: async () => {
          const owner = [...windows].find(win => !win.isDestroyed());
          const options = { type: 'question', title: '重启更新 FundsTrace',
            message: '更新已下载并通过完整性校验。现在重启更新？',
            detail: '请先保存所有窗口中的画布，并等待导入、导出等操作完成。已有案件和设置会保留。',
            buttons: ['稍后', '重启更新'], defaultId: 0, cancelId: 0, noLink: true };
          const result = await (owner ? dialog.showMessageBox(owner, options) : dialog.showMessageBox(options));
          if (result.response !== 1 || quitting || updateService.snapshot().phase !== 'confirming') return false;
          return confirmAllFileWindows();
        },
      });
      ipcMain.handle(updates.CHANNEL, (event, action) => {
        if (!updates.allowed(event, origin, owned) || quitting) return null;
        if (action === 'state') return updateService.snapshot();
        if (['check', 'download', 'install'].includes(action)) return updateService.action(action);
        return null;
      });
      // Installed builds only: source/synthetic runs never fetch model weights.
      let modelSession;
      modelService = models.modelService({
        enabled: app.isPackaged && !synthetic && !modelTrial,
        directory: modelDirectory,
        totalMemory: os.totalmem(), preferences,
        fetch: (url, init) => (modelSession ||= models.downloadSession(session)).fetch(url, init),
        chooseFiles: async owner => {
          const options = { title: '离线导入模型', properties: ['openFile', 'multiSelections'], filters: [{ name: 'GGUF', extensions: ['gguf'] }] };
          const result = await (owner && !owner.isDestroyed() ? dialog.showOpenDialog(owner, options) : dialog.showOpenDialog(options));
          return result.canceled ? [] : result.filePaths;
        },
        notify: value => {
          if (value.phase === 'ready' && !quitting) void agentGateway?.modelsReady();
          for (const win of windows) {
            const contents = windowContents(win);
            if (!win.isDestroyed() && contents && !contents.isDestroyed() && pageAllowed(contents.getURL(), origin)) contents.send(models.CHANNEL, value);
          }
        },
      });
      ipcMain.handle(models.CHANNEL, (event, action) => {
        if (!updates.allowed(event, origin, owned) || quitting || !models.ACTIONS.includes(action)) return null;
        if (action === 'state') return modelService.snapshot();
        const owner = [...windows].find(win => shells.get(win)?.contents === event.sender) || null;
        return modelService.action(action, owner);
      });
      const harnessChannel = 'funds-trace:harness-settings';
      // The Harness tree. The installed app carries it as an archive unpacked once in the background
      // (runtime-unpack.cjs: ready, state, start); without that module (development, earlier packages) it is ready at once.
      function harnessRuntime() {
        let unpack = null;
        // Only a missing module means an earlier layout; any other failure is the panel's to report.
        if (app.isPackaged) {
          try { unpack = require('./runtime-unpack.cjs'); }
          catch (error) {
            if (error?.code !== 'MODULE_NOT_FOUND' || !String(error.message).split('\n')[0].includes('runtime-unpack.cjs')) {
              console.error('[agent-workbench] runtime unpack unavailable:', error?.message);
              const failed = { state: 'failed', done: 0, total: 0, reason: 'unpack_failed' };
              return { ready: () => Promise.reject(Error('unpack_failed')), state: () => ({ harness: failed }) };
            }
          }
        }
        // Synthetic acceptance only: a stand-in that prepares slowly, or fails (harness/tests/unpack-fixture.cjs).
        else if (synthetic && process.env.FT_HARNESS_UNPACK_FIXTURE) unpack = require(path.join(__dirname, 'harness', 'tests', 'unpack-fixture.cjs'));
        // The same Local folder the models use (models.cjs modelDirectory: LocalAppData\FundsTrace\models), so the
        // uninstaller's clean-up of LocalAppData\FundsTrace\r finds it and nothing roams.
        if (unpack) return harnessUnpack = unpack.runtimeUnpack({ resourcesPath: process.resourcesPath,
          localAppData: path.dirname(path.dirname(modelDirectory)), notify: state => { agentRuntime(state ?? harnessRuntimes?.state?.()?.harness); broadcastRuntimeStateSoon(); } });
        return { ready: async () => ({ runtimeDir: app.isPackaged ? path.join(process.resourcesPath, 'harness-runtime') : process.env.FT_HARNESS_STAGE }),
          state: () => ({ harness: { state: 'ready', done: 1, total: 1 } }) };
      }
      // What a window may see: state, progress and a reason code; never a path, but for the one thing in a case's files
      // that the user has to move or close themselves (data-guard.mjs).
      // Ready only once the Hosts can start on the tree (hostsReady settled), so a failure there still shows its reason.
      function runtimeState() {
        if (!agentWorkbench || !harnessRuntimes) return { state: 'off' };
        if (hostsFailure) return { state: 'failed', reason: hostsFailure, ...(hostsAdvice ? { advice: hostsAdvice } : {}) };
        const harness = harnessRuntimes.state()?.harness || {};
        let state = ['idle', 'preparing', 'ready', 'failed'].includes(harness.state) ? harness.state : 'preparing';
        if (state === 'ready' && !hostsPrepared) state = 'preparing';
        const count = value => Number.isSafeInteger(value) && value >= 0 ? value : 0;
        return { state, done: count(harness.done), total: count(harness.total),
          // The full check after a fresh unpack counts its files (runtime-unpack.cjs); none otherwise.
          ...(count(harness.checkTotal) > 0 ? { checked: Math.min(count(harness.checked), count(harness.checkTotal)), checkTotal: count(harness.checkTotal) } : {}),
          ...(state === 'failed' ? { reason: REASONS.includes(harness.reason) ? harness.reason : 'unpack_failed' } : {}) };
      }
      function broadcastRuntimeState() {
        clearTimeout(runtimeStateTimer); runtimeStateTimer = null;
        // Quitting stops an unpack, which then reports a failure: the closing windows do not show it. Before the
        // workbench has an origin there is no page to tell.
        if (quitting || !origin) return;
        const snapshot = runtimeState();
        for (const win of windows) {
          const contents = shells.get(win)?.contents;
          if (contents && !contents.isDestroyed() && owned.has(contents.id) && pageAllowed(contents.getURL(), origin)) contents.send('funds-trace:runtime-state', snapshot);
        }
      }
      // Progress at most four times a second; a change of state goes at once.
      function broadcastRuntimeStateSoon() {
        const now = runtimeState().state;
        if (now !== lastRuntimeState) { lastRuntimeState = now; broadcastRuntimeState(); return; }
        runtimeStateTimer ??= setTimeout(broadcastRuntimeState, 250);
      }
      ipcMain.handle('funds-trace:runtime-state', event => {
        if (quitting || !updates.allowed(event, origin, owned)) throw Error('不可用');
        return runtimeState();
      });
      // One Harness for the whole product (npm @deepseek-ai/dsh 0.2.3-alpha.4, receipts in harness/runtime/reviewed.json):
      // the installed app carries it beside app.asar; development runs name a verified stage and Node.
      async function runtimePaths() {
        const nodeBinary = process.platform === 'win32' ? 'node.exe' : 'node';
        if (app.isPackaged) return {
          runtimeDir:path.join(process.resourcesPath, 'harness-runtime'),
          executable:path.join(process.resourcesPath, 'harness-node', 'bin', nodeBinary),
          adapterRoot:path.join(process.resourcesPath, 'harness-adapter'),
          uiRoot:path.join(process.resourcesPath, 'harness-adapter', 'ui'),
        };
        if (!process.env.FT_HARNESS_STAGE || !process.env.FT_HARNESS_NODE) throw Error('Set FT_HARNESS_STAGE and FT_HARNESS_NODE (see desktop/harness/runtime/README.md)');
        return {runtimeDir:process.env.FT_HARNESS_STAGE, executable:process.env.FT_HARNESS_NODE,
          adapterRoot:path.join(__dirname, 'harness'), uiRoot:path.resolve(__dirname, '../docs/prototypes/agent-workbench')};
      }
      notifyHarnessChangeSoon = () => notifyHarnessChange();
      function notifyHarnessChange() {
        for (const host of shells.values()) {
          const contents = host.contents;
          if (!quitting && !contents.isDestroyed() && pageAllowed(contents.getURL(), origin)) contents.send(harnessChannel);
        }
      }
      // The app's own links that open a window (全案分析, 版本与许可, exports) ask Main directly, so they keep working
      // while a web page is loaded (popups are refused then).
      ipcMain.handle('funds-trace:open-page', (event, url) => {
        if (quitting || !updates.allowed(event, origin, owned) || typeof url !== 'string' || url.length > 2048) return false;
        const contents = event.sender, kind = popupKind(url, origin);
        if (kind === 'download') { contents.downloadURL(url); return true; }
        if (kind !== 'page') return false;
        void navigate(createWindow(), url);
        return true;
      });
      ipcMain.handle(harnessChannel, async (event, action, value) => {
        const isCurrent = () => !quitting && updates.allowed(event, origin, owned);
        if (!isCurrent() || !['read', 'change', 'history'].includes(action)) throw Error('设置不可用');
        try {
          // Settings run on the Agent workbench's settings Host (one Harness version for the whole product); with the
          // panel off or unavailable there are none.
          // Still unpacking: the page says so and refills when ready. Failed: unavailable, like no Harness at all.
          if (agentWorkbench && ['idle', 'preparing'].includes(runtimeState().state)) throw Object.assign(Error('DSH_PREPARING'), {code:'DSH_PREPARING'});
          if (agentWorkbench && runtimeState().state === 'failed') throw Object.assign(Error('DSH_UNAVAILABLE'), {code:'DSH_UNAVAILABLE'});
          if (!harnessSettings) throw Object.assign(Error('DSH_UNAVAILABLE'), {code:'DSH_UNAVAILABLE'});
          if(action==='history'){
            // With one Host per case, linking other workspaces to a case means nothing; the workbench serves the rest.
            const ops=workbenchStartHost?['search','read','archived','restoreArchived','removeArchived','removedLive','removeLive']:['search','read','workspaces','link','unlink','archived','restoreArchived','removeArchived'];
            if(!ops.includes(value?.op))throw Error('DSH_INVALID');
            const caseAccess=async()=>{
              const response=await fetch((backendOrigin||origin)+'/api/cases',{headers:{[HEADER]:token},redirect:'error'});
              if(!response.ok||!isCurrent())throw Error('DSH_UNAVAILABLE');
              const rows=await response.json();
              return {scopes:rows.filter(c=>c.scoped_canvas_id==null&&c.created_at).map(c=>({id:String(c.id),created:c.created_at})),
                allowLink:rows.every(c=>c.scoped_canvas_id==null)};
            };
            const access=await caseAccess();
            // Each case keeps its conversations in a home of its own; the settings Host reads them there, whether or not
            // the case is open.
            const homes=workbenchStartHost?await workbenchStartHost.homes(access.scopes):[];
            const result=await harnessSettings.request('history',{action:value,...access,homes},isCurrent);
            if(!isCurrent()||JSON.stringify(access)!==JSON.stringify(await caseAccess()))throw Error('DSH_CONFLICT');
            if(result.restoreIn==='case'){
              // Checked as an archived conversation of this case: its own Host, or its own list, takes it back.
              await workbenchStartHost.unarchive(access.scopes.find(s=>s.id===value.caseId),value.sessionId);
              return {};
            }
            return result;
          }
          const result = await harnessSettings.request(action, value, isCurrent);
          if (!isCurrent()) throw Error('设置不可用');
          return result;
        } catch (error) {
          const publicCodes = ['DSH_PREPARING', 'DSH_INVALID', 'DSH_CONFIRMATION_REQUIRED', 'DSH_UNAVAILABLE', 'DSH_CONFLICT',
            'DSH_CREDENTIAL_WRITE_FAILED', 'DSH_CREDENTIAL_CLEANUP_FAILED', 'DSH_CREDENTIAL_REQUIRED', 'DSH_REJECTED', 'DSH_TIMEOUT', 'DSH_DISCONNECTED'];
          throw Error(publicCodes.includes(error?.code) ? error.code : 'DSH_UNAVAILABLE');
        }
      });
      // The first window's conversation, for the startup page: its page loading Main sees itself; its Session bound and
      // its own input showing the page reports, once each, from its main frame only.
      if (agentStart) {
        primaryContents.on('did-frame-finish-load', (_event, isMainFrame, frameProcessId, frameRoutingId) => {
          if (isMainFrame) return;
          try {
            const frame = webFrameMain.fromId(frameProcessId, frameRoutingId);
            if (frame && /^\/__agent\/[0-9a-f-]{36}\/$/.test(new URL(frame.url).pathname) && pageAllowed(frame.url, origin)) agentStart.session('page-loaded');
          } catch { /* Not a conversation page. */ }
        });
        let awaitingFiles = false;
        ipcMain.handle('funds-trace:startup-agent', (event, name, reason) => {
          if (quitting || primary.isDestroyed() || event.sender !== primaryContents
              || !updates.allowed(event, origin, owned)) return false;
          if (name === 'failed') {
            agentStart.fail(typeof reason === 'string' ? reason : 'session_failed');
            return false;
          }
          if (awaitingFiles && (name === 'files-ready' || name === 'files-failed')) {
            awaitingFiles = false;
            startupTime(name);
            return false;
          }
          if ((name !== 'session-bound' && name !== 'input-ready') || !agentStart.session(name)) return false;
          startupTime(name);
          if (!prewarm || !agentGateway || runtimeState().state !== 'ready') return false;
          if (name === 'session-bound') {
            // The regular tools request adopts this exact opening. No tools page is loaded.
            void agentGateway.openTools(primaryContents.id).then(
              () => startupTime('tools-ready'), () => startupTime('tools-failed'));
            return false;
          }
          // The accepted input event already released the startup page.
          // Only this first report may prepare the bound case's empty document.
          awaitingFiles = true;
          return true;
        });
      }
      const workbench = waitForWorkbench(primary, origin, { ipcMain, contents: primaryContents });
      try {
        await Promise.all([
          primaryContents.loadURL(`${origin}/`).then(() => { startup.stage('data'); return workbench.navigated(); }),
          workbench.ready.then(ready => { if (!ready) throw new Error('Workbench initialization failed'); }),
        ]);
      }
      catch (error) {
        workbench.dispose();
        // Native `closed` callbacks can reject startup before `window-all-closed`
        // begins shutdown. A normal close must not open a blocking error dialog.
        if (quitting || primary.isDestroyed()) return;
        throw error;
      }
      if (quitting || primary.isDestroyed()) return;
      // The data line is done: the startup page now shows the Agent's step and waits for the conversation to take input,
      // or shows why it cannot (two seconds) and enters anyway.
      startupTime('workbench-ready');
      dataLineDone = true;
      if (agentStart) {
        agentStart.dataLineDone();
        if (lastAgentView) startup.agent(lastAgentView);
        const result = await agentStart.done;
        if (!result.ok) await new Promise(resolve => setTimeout(resolve, 2000));
        if (quitting || primary.isDestroyed()) return;
      }
      // Buttons must not appear midway through the reveal.
      clearTimeout(controlsTimer);
      startup.finish();
      const finishedStartup = await startup.finished;
      agentStart?.dispose();
      primaryContents.setBackgroundThrottling?.(true);
      // A Host started ahead that no window took within ten seconds goes.
      setTimeout(() => agentGateway?.releaseWarm?.(), 10_000).unref?.();
      if (!finishedStartup || quitting || primary.isDestroyed()) return;
      startupTime('entered');
      shells.get(primary)?.setChromeVisible(true);
      menuReady = true;
      if (process.platform === 'darwin') Menu.setApplicationMenu(Menu.buildFromTemplate(menuTemplate(primary)));
      // Background model download is considered only once the workbench is shown.
      void modelService.init();
      if (updatesEnabled) {
        void updateService.action('check');
        updateTimer = setInterval(() => { if (!quitting) void updateService.action('check'); }, 6 * 60 * 60 * 1000);
        updateTimer.unref();
      }
    } catch (error) {
      await fail(error?.message === 'FundsTrace backend startup timed out'
        ? 'FundsTrace 启动超时。请关闭后重新打开应用；若仍无法启动，请检查可用磁盘空间，或重新安装当前版本。已有案件保留在用户数据目录。'
        : 'FundsTrace 无法完成启动。请关闭后重新打开应用；若仍失败，请重新安装当前版本并确认用户数据目录可写。重新安装不会主动删除已有案件。');
    }
  });
}
