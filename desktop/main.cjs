'use strict';

const { app, BrowserWindow, Menu, dialog, session, screen, ipcMain, nativeTheme, shell } = require('electron');
const path = require('node:path');
const os = require('node:os');
const { pathToFileURL } = require('node:url');
const fs = require('node:fs/promises');
const { mkdtempSync, mkdirSync } = require('node:fs');
const { randomUUID } = require('node:crypto');
const { launchConfig, HEADER, pageAllowed, popupKind, requestAllowed, downloadAllowed, windowBounds, classifyRequest, publicWebUrl, publicAddress, foreignFrame, resolvableHost } = require('./host-policy.cjs');
const net = require('node:net');
const { startBackend } = require('./backend.cjs');
const { CHANNEL, preferenceStore, preferenceRequest, readWindowState } = require('./preferences.cjs');
const updates = require('./updates.cjs');
const { createStartup, waitForWorkbench } = require('./startup.cjs');
const { createWindowShell, HEIGHT: TITLEBAR_HEIGHT } = require('./window-shell.cjs');
const appearance = require('./appearance.cjs');
const sourceCopies = require('./source-copies.cjs');
const models = require('./models.cjs');
const appIcon = path.join(__dirname, 'assets', process.platform === 'win32' ? 'icon.ico' : 'icon.png');

const synthetic = process.argv.includes('--synthetic');
const agentWorkbench = !app.isPackaged && synthetic && process.argv.includes('--agent-workbench');
const modelTrial = process.argv.includes('--model-trial');
const trialRoot = modelTrial && !app.isPackaged ? mkdtempSync(path.join(os.tmpdir(), 'funds-trace-model-trial-')) : null;
const isolatedRoot = trialRoot || (agentWorkbench ? mkdtempSync(path.join(os.tmpdir(),'funds-trace-agent-')) : null);
if (isolatedRoot) {
  const profile = path.join(isolatedRoot, 'profile');
  const storage = path.join(isolatedRoot, 'session');
  mkdirSync(profile);
  mkdirSync(storage);
  app.setPath('userData', profile);
  app.setPath('sessionData', storage);
}
app.setName(trialRoot ? 'FundsTrace 隔离试用' : 'FundsTrace');
app.setAppUserModelId('com.eysn.fundstrace');
let agentGateway;
let backend, preparation, temporaryRoot = isolatedRoot, quitting = false, shutdownComplete = false, fatalShown = false;
let updateService, installUpdate = false, updateTimer;
let sourceCopyService, modelService, harnessSettings, workbenchStartHost, notifyHarnessChangeSoon;
const owned = new Set();
const windows = new Set();
const shells = new Map();

async function fail(message) {
  if (quitting || fatalShown) return;
  fatalShown = true;
  dialog.showErrorBox('FundsTrace', message);
  app.quit();
}
if (modelTrial && app.isPackaged) app.exit(2);
else if (!app.requestSingleInstanceLock()) app.quit();
else {
  app.on('second-instance', () => {
    const win = [...windows][0]; if (win) { if (win.isMinimized()) win.restore(); win.show(); win.focus(); }
  });
  app.on('before-quit', event => {
    if (shutdownComplete) return;
    event.preventDefault(); if (quitting) return; quitting = true;
    clearInterval(updateTimer);
    void (async () => {
      try {
        await preparation?.catch(() => {});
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
        if (installUpdate) updateService.install();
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
        removeItem: key => transientPreferences.delete(key),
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
      localSession.setPermissionRequestHandler((_webContents, _permission, callback) => callback(false));
      localSession.setPermissionCheckHandler(() => false);
      // Built-in browser network switch (off by default; disposable profiles always start off). Requests are judged
      // by the origin that started them (host-policy classifyRequest), not by the window: the browser tab is an
      // iframe in the same window and session as the app.
      const web = { on: false, confirmed: new Set(), asking: new Map(), tainted: new Set(), resolved: new Map() };
      const fromApp = details => !details.initiatorOrigin || details.initiatorOrigin === origin;
      const decide = details => classifyRequest({ url: details.url, origin, initiatorOrigin: details.initiatorOrigin,
        resourceType: details.resourceType, network: web.on, confirmed: site => web.confirmed.has(site), tainted: web.tainted.has(details.id) });
      // Every outside request (a page's own included, and confirmed sites again) must resolve only to public
      // addresses: names pointing at this computer or the local network are refused. Answers are kept briefly.
      async function publicName(url) {
        const host = resolvableHost(url);
        if (net.isIP(host)) return publicAddress(host);
        // Only refusals are remembered (briefly); an allowed name is resolved again each time, so a later answer
        // pointing at a local address is still caught (Chromium's own cache serves the repeat lookups).
        const refused = web.resolved.get(host);
        if (refused && refused > Date.now()) return false;
        let ok = false;
        try {
          const answer = await localSession.resolveHost(host);
          ok = Boolean(answer?.endpoints?.length) && answer.endpoints.every(endpoint => publicAddress(endpoint.address));
        } catch { ok = false; }
        if (!ok) web.resolved.set(host, Date.now() + 10000);
        return ok;
      }
      // First visit to a site (scheme, host and port): Main shows the full address and asks.
      async function confirmSite(details) {
        const url = new URL(details.url), site = url.origin;
        if (web.confirmed.has(site)) return true;
        if (!web.asking.has(site)) web.asking.set(site, (async () => {
          try {
            const owner = [...windows].find(win => shells.get(win)?.contents?.id === details.webContentsId && !win.isDestroyed());
            const options = { type: 'question', buttons: ['打开', '取消'], defaultId: 1, cancelId: 1,
              title: '打开网页', message: '要在内置浏览器中打开这个网站吗？' + (url.protocol === 'http:' ? '（未加密的 http 连接）' : ''),
              detail: '网站：' + site + '\n完整网址：' + url.href };
            const choice = await (owner ? dialog.showMessageBox(owner, options) : dialog.showMessageBox(options));
            if (choice.response === 0 && web.on) web.confirmed.add(site);
            return web.confirmed.has(site);
          } finally { web.asking.delete(site); }
        })());
        return web.asking.get(site);
      }
      // The app's own requests are answered at once; only outside ones wait for name resolution or a confirmation.
      function judgeNow(details) {
        if (!owned.has(details.webContentsId)) return false;
        if (agentGateway?.allowsSocket(details.webContentsId, details.url) && fromApp(details)) return true;
        let outside;
        try { outside = new URL(details.url).origin !== origin; } catch { return false; }
        if (!outside) return decide(details).allow;
        web.tainted.add(details.id);
        if (!web.on || details.resourceType === 'mainFrame' || !publicWebUrl(details.url)) return false;
        return null;
      }
      async function judgeOutside(details) {
        if (!await publicName(details.url) || !web.on) return false;
        if (decide(details).allow) return true;
        if (fromApp(details) && details.resourceType === 'subFrame' && await confirmSite(details)) return decide(details).allow;
        return false;
      }
      localSession.webRequest.onBeforeRequest((details, callback) => {
        let now;
        try { now = judgeNow(details); } catch { now = false; }
        if (now !== null) { callback({ cancel: !now }); return; }
        judgeOutside(details).then(allow => callback({ cancel: !allow }), () => callback({ cancel: true }));
      });
      const forget = details => web.tainted.delete(details.id);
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
        // Do not setSavePath: Electron presents the normal Save dialog.
      });
      let menuReady = false;
      const windowContents = win => shells.get(win)?.contents;
      const menuWindow = fallback => process.platform === 'darwin'
        ? [...windows].find(win => !win.isDestroyed() && win.isFocused()) || fallback : fallback;
      const menuTemplate = win => [
        ...(process.platform === 'darwin' ? [{ label: 'FundsTrace', submenu: [{ role: 'about' }, { type: 'separator' }, { role: 'quit' }] }] : []),
        { label: '文件', submenu: [{ label: '资金图谱', click: () => void navigateWorkspace(menuWindow(win), 'home') }, { label: '案件与导入', click: () => void navigateWorkspace(menuWindow(win), 'cases') }, { type: 'separator' }, { role: 'quit' }] },
        { label: '编辑', submenu: [{ role: 'undo' }, { role: 'redo' }, { type: 'separator' }, { role: 'cut' }, { role: 'copy' }, { role: 'paste' }, { role: 'selectAll' }] },
        { label: '显示', submenu: [...(agentWorkbench ? [{ label: '案件助手', accelerator: 'CmdOrCtrl+Alt+A',
          click: () => { void windowContents(menuWindow(win))?.executeJavaScript('window.FundsAgentPanel?.toggle()'); } }] : []), { label: '重新加载', accelerator: 'CmdOrCtrl+R', click: () => windowContents(menuWindow(win))?.reload() },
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
      function createWindow(remember = false) {
        const owner = [...windows][0];
        const savedBounds = remember ? savedWindow?.bounds : null;
        const display = savedBounds ? screen.getDisplayMatching(savedBounds)
          : owner ? screen.getDisplayMatching(owner.getBounds()) : screen.getPrimaryDisplay();
        const initialBounds = windowBounds(display.workArea, savedBounds);
        const host = createWindowShell({
          windowOptions: { title: modelTrial ? '循迹 FundsTrace · 隔离试用' : '循迹 FundsTrace', backgroundColor: '#10171f', icon: appIcon, ...initialBounds, show: false },
          webPreferences: { ...(agentWorkbench ? { additionalArguments: ['--fundstrace-agent-preview'] } : {}), preload: path.join(__dirname, 'preload.cjs'), session: localSession, sandbox: true, contextIsolation: true, nodeIntegration: false, webSecurity: true, allowRunningInsecureContent: false, webviewTag: false, spellcheck: false },
          onFailure: () => void fail('FundsTrace 页面进程已停止，请重新打开应用。'), appearance: resolvedAppearance(),
        });
        const { win, contents } = host;
        const captionContents = win.webContents;
        shells.set(win, host);
        contents.on('did-finish-load', () => sendBusinessAppearance(contents));
        const contentsId = contents.id;
        if (agentWorkbench) {
          contents.on('did-start-navigation', (_event, _url, sameDocument, mainFrame) => {
            if (mainFrame && !sameDocument) agentGateway?.close(contentsId);
          });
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
        const closeWindow = () => { rememberBounds(); saveWindow(); };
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
            if (input.type === 'keyDown' && !input.control && !input.meta && !input.shift) altMenuPending = true;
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
          else if (key === 'f5' || input.control && key === 'r') action = () => contents.reload();
          else if (input.control && key === '0') action = () => contents.setZoomLevel(0);
          else if (input.control && ['+', '=', 'add'].includes(key)) action = () => zoom(win, .5);
          else if (input.control && ['-', 'subtract'].includes(key)) action = () => zoom(win, -.5);
          if (action) { event.preventDefault(); action(); }
        };
        if (process.platform !== 'darwin') {
          const cancelAltMenu = () => { altMenuPending = false; };
          contents.on('before-input-event', shortcuts);
          captionContents.on('before-input-event', shortcuts);
          win.on('blur', cancelAltMenu);
          win.once('closed', () => {
            win.removeListener('blur', cancelAltMenu);
            contents.removeListener('before-input-event', shortcuts);
            captionContents.removeListener('before-input-event', shortcuts);
          });
        }
        contents.setWindowOpenHandler(({ url }) => {
          // The opener cannot be told apart: while any web page is loaded, every popup is refused. The app's own
          // links (全案分析, 版本与许可, exports) open through the page-open request below instead.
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
      const primary = createWindow(true);
      const primaryContents = windowContents(primary);
      startup = createStartup(primary, { contentInset: TITLEBAR_HEIGHT, focusContents: primaryContents, appearance: resolvedAppearance(),
        onFailure: () => void fail('循迹启动页面无法显示，请关闭后重新打开应用。') });
      await Promise.all([shells.get(primary).loaded, startup.loaded]);
      if (quitting || primary.isDestroyed()) return;
      // maximize() also shows a hidden window; wait for both local surfaces first.
      if (savedWindow?.maximized) primary.maximize();
      primary.show();
      preparation = (async () => {
        const dataDir = isolatedRoot ? path.join(isolatedRoot, 'data') : synthetic
          ? path.join(temporaryRoot = await fs.mkdtemp(path.join(os.tmpdir(), 'funds-trace-desktop-')), 'data')
          : path.join(app.getPath('userData'), 'data');
        await fs.mkdir(dataDir, { recursive: true });
        if (quitting || primary.isDestroyed()) return;
        const config = launchConfig({ packaged: app.isPackaged, resourcesPath: process.resourcesPath, repoRoot: path.resolve(__dirname, '..'), python: process.env.FUNDS_TRACE_PYTHON, dataDir, synthetic, modelTrial });
        backend = startBackend(config, { onExit: () => void fail('FundsTrace 数据服务已停止。请关闭后重新打开应用；未完成的任务会在下次启动时识别。') });
      })();
      await preparation;
      if (!backend || quitting || primary.isDestroyed()) return;
      ({ origin, token } = await backend.ready);
      if (quitting || primary.isDestroyed()) return;
      sourceCopyService = sourceCopies.sourceCopies({ origin, token, shell, app });
      if (agentWorkbench) {
        const { createGateway } = await import('./harness/workbench/gateway.mjs');
        const { prepareHosts } = await import('./harness/workbench/host.mjs');
        const localPort = Number(process.env.FT_AGENT_LOCAL_MODEL_PORT) || 0;
        // The settings page's values reach each new case Host; settings themselves persist beside the profile.
        let workbenchSettingsService;
        const settingsFor = async () => workbenchSettingsService?.caseSettings();
        const startHost = await prepareHosts({runtimeDir:process.env.FT_HARNESS_STAGE,
          userSettings:settingsFor, settingsRoot:path.join(app.getPath('userData'), 'agent-workbench-settings'),
          nodePath:process.env.FT_HARNESS_NODE, temporaryRoot,
          localModel: localPort ? {port:localPort, model:process.env.FT_AGENT_LOCAL_MODEL || 'qwen35-4b'} : undefined,
          fixture:process.argv.includes('--agent-workbench-acceptance') ? {
            model:'stream-check', gateDir:await fs.realpath(process.env.FT_HARNESS_TEST_GATE),
            entries:[{id:'fundstrace-synthetic',name:path.join(__dirname,'harness/tests/synthetic-model.mjs')}],
            overlay:'- id: agent-default-model\n  config:\n    provider: fundstrace-synthetic\n    model: stream-check\n',
          } : undefined});
        agentGateway = await createGateway({backendOrigin:origin, bootstrap:token, startHost, shell, webAccess:() => web.on});
        // Main's own requests keep going to the data service; the windows load through the gateway.
        backendOrigin = origin;
        workbenchStartHost = startHost;
        const { workbenchSettings } = await import('./harness/workbench/settings.mjs');
        harnessSettings = workbenchSettingsService = workbenchSettings({startHost, onChange:() => notifyHarnessChangeSoon?.(),
          snapshotFile:path.join(app.getPath('userData'), 'agent-workbench-settings', 'case-settings-v1.json')});
        origin = agentGateway.origin;
        ipcMain.handle('fundstrace:agent-open', (event, caseId) => {
          if (!updates.allowed(event, origin, owned) || quitting || typeof caseId !== 'string') throw Error('案件不可用');
          return agentGateway.open(event.sender.id, caseId).catch(error => { console.error('[agent-workbench] open failed:', error?.message); throw Error('隔离会话未能启动'); });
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
          if (result.response !== 1 || quitting) return false;
          installUpdate = true;
          setImmediate(() => app.quit());
          return true;
        },
      });
      ipcMain.handle(updates.CHANNEL, (event, action) => {
        if (!updates.allowed(event, origin, owned) || quitting) return null;
        if (action === 'state') return updateService.snapshot();
        if (['check', 'download', 'install'].includes(action)) return updateService.action(action);
        return null;
      });
      // Installed builds only: source/synthetic runs never fetch 6 GB of models.
      let modelSession;
      modelService = models.modelService({
        enabled: app.isPackaged && !synthetic && !modelTrial,
        directory: models.modelDirectory({ platform: process.platform, env: process.env,
          userData: app.getPath('userData'), appData: app.getPath('appData') }),
        totalMemory: os.totalmem(), preferences,
        fetch: (url, init) => (modelSession ||= models.downloadSession(session)).fetch(url, init),
        chooseFiles: async owner => {
          const options = { title: '离线导入模型', properties: ['openFile', 'multiSelections'], filters: [{ name: 'GGUF', extensions: ['gguf'] }] };
          const result = await (owner && !owner.isDestroyed() ? dialog.showOpenDialog(owner, options) : dialog.showOpenDialog(options));
          return result.canceled ? [] : result.filePaths;
        },
        notify: value => {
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
      const nodeBinary = process.platform === 'win32' ? 'node.exe' : 'node';
      let harnessPaths;
      async function runtimePaths() {
        if (app.isPackaged) return {
          runtimeDir:path.join(process.resourcesPath, 'harness-runtime'),
          executable:path.join(process.resourcesPath, 'harness-node', 'bin', nodeBinary),
        };
        if (process.env.FUNDS_TRACE_HARNESS_RUNTIME && process.env.FUNDS_TRACE_HARNESS_NODE) {
          const { verifyRuntime, verifyNode } = require('./harness/verify-runtime.cjs');
          const runtimeDir = process.env.FUNDS_TRACE_HARNESS_RUNTIME;
          const nodeDir = path.resolve(path.dirname(process.env.FUNDS_TRACE_HARNESS_NODE), '..');
          await verifyRuntime(runtimeDir, process.platform, process.arch);
          await verifyNode(nodeDir, process.platform, process.arch);
          return {runtimeDir, executable:path.join(nodeDir, 'bin', nodeBinary)};
        }
        const stage = path.resolve(__dirname, '../build/desktop/harness', process.platform + '-' + process.arch + '-rc5');
        return require('./harness/stage-runtime.cjs').stageRuntime(stage);
      }
      notifyHarnessChangeSoon = () => notifyHarnessChange();
      function notifyHarnessChange() {
        for (const host of shells.values()) {
          const contents = host.contents;
          if (!quitting && !contents.isDestroyed() && pageAllowed(contents.getURL(), origin)) contents.send(harnessChannel);
        }
      }
      // Network switch for the built-in browser: turning it on needs a native confirmation (frames sharing the app's
      // origin can reach the preload object, so a page alone cannot switch it on); off is immediate.
      const webChannel = 'funds-trace:web-access';
      function broadcastWeb() {
        for (const host of shells.values()) if (!host.contents.isDestroyed() && pageAllowed(host.contents.getURL(), origin)) host.contents.send(webChannel, web.on);
      }
      ipcMain.handle(webChannel, async (event, operation) => {
        if (quitting || !updates.allowed(event, origin, owned)) throw Error('不可用');
        if (operation === 'state') return web.on;
        if (operation === 'off') {
          web.on = false; web.confirmed.clear(); web.resolved.clear(); broadcastWeb();
          // Unload any web page still loaded (the panel unloads its own first; this is the fallback), which ends its
          // connections. The conversation, the app's own requests and the case Host are left alone.
          for (const host of shells.values()) {
            let frames = [];
            try { frames = host.contents.mainFrame.framesInSubtree; } catch {}
            for (const frame of frames) {
              let page = false;
              try { page = /^https?:/.test(frame.origin) && frame.origin !== origin; } catch {}
              if (page) void frame.executeJavaScript('location.replace("about:blank")').catch(() => {});
            }
          }
          return false;
        }
        if (operation !== 'on') throw Error('不可用');
        if (web.on) return true;
        const owner = BrowserWindow.fromWebContents(event.sender);
        const choice = await dialog.showMessageBox(owner, { type: 'warning', buttons: ['允许联网', '取消'], defaultId: 1, cancelId: 1,
          title: '允许打开网页', message: '允许内置浏览器联网？',
          detail: '开启后，内置浏览器可以打开你确认过的网站；每个网站第一次打开前会显示完整网址。对话、模型和案件数据仍不联网。关闭后立即恢复离线。' });
        if (choice.response === 0 && !quitting) { web.on = true; web.confirmed.clear(); broadcastWeb(); }
        return web.on;
      });
      // The app's own links that open a window (全案分析, 版本与许可, exports) ask Main directly, so they keep working
      // while a web page is loaded (popups are refused then).
      // 在系统浏览器中打开: only with the network on, only public http(s), after Main shows the full address.
      ipcMain.handle('funds-trace:open-external', async (event, url) => {
        if (quitting || !updates.allowed(event, origin, owned) || !web.on || typeof url !== 'string' || !publicWebUrl(url)) return false;
        const target = new URL(url);
        const choice = await dialog.showMessageBox(BrowserWindow.fromWebContents(event.sender), { type: 'question', buttons: ['打开', '取消'],
          defaultId: 1, cancelId: 1, title: '在系统浏览器中打开', message: '要在系统浏览器中打开这个网址吗？',
          detail: '完整网址：' + target.href });
        if (choice.response !== 0 || !web.on) return false;
        await shell.openExternal(target.href);
        return true;
      });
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
          const adapterRoot = app.isPackaged ? path.join(process.resourcesPath, 'harness-adapter') : path.join(__dirname, 'harness');
          const { managedSettings } = await import(pathToFileURL(path.join(adapterRoot, 'managed-runtime.mjs')).href);
          if (!isCurrent()) throw Error('设置不可用');
          // With the Agent workbench, settings run on the workbench's own Harness (one version for the whole product).
          if (!harnessSettings) {
            harnessPaths ??= Promise.resolve().then(runtimePaths).catch(error => { harnessPaths = undefined; throw error; });
            const paths = await harnessPaths;
            if (!isCurrent()) throw Error('设置不可用');
            harnessSettings ??= managedSettings({...paths,
              profileDir:path.join(temporaryRoot || app.getPath('userData'), 'agent-harness'), onChange:notifyHarnessChange});
          }
          if(action==='history'){
            // With one Host per case, linking other workspaces to a case means nothing; the workbench serves the rest.
            const ops=workbenchStartHost?['search','read','archived','restoreArchived','removeArchived']:['search','read','workspaces','link','unlink','archived','restoreArchived','removeArchived'];
            if(!ops.includes(value?.op))throw Error('DSH_INVALID');
            const caseAccess=async()=>{
              const response=await fetch((backendOrigin||origin)+'/api/cases',{headers:{[HEADER]:token},redirect:'error'});
              if(!response.ok||!isCurrent())throw Error('DSH_UNAVAILABLE');
              const rows=await response.json();
              return {scopes:rows.filter(c=>c.scoped_canvas_id==null&&c.created_at).map(c=>({id:String(c.id),created:c.created_at})),
                allowLink:rows.every(c=>c.scoped_canvas_id==null)};
            };
            const access=await caseAccess();
            const result=await harnessSettings.request('history',{action:value,...access},isCurrent);
            if(!isCurrent()||JSON.stringify(access)!==JSON.stringify(await caseAccess()))throw Error('DSH_CONFLICT');
            return result;
          }
          const result = await harnessSettings.request(action, value, isCurrent);
          if (!isCurrent()) throw Error('设置不可用');
          return result;
        } catch (error) {
          const publicCodes = ['DSH_INVALID', 'DSH_CONFIRMATION_REQUIRED', 'DSH_UNAVAILABLE', 'DSH_CONFLICT',
            'DSH_CREDENTIAL_WRITE_FAILED', 'DSH_CREDENTIAL_CLEANUP_FAILED', 'DSH_CREDENTIAL_REQUIRED', 'DSH_REJECTED', 'DSH_TIMEOUT', 'DSH_DISCONNECTED'];
          throw Error(publicCodes.includes(error?.code) ? error.code : 'DSH_UNAVAILABLE');
        }
      });
      const workbench = waitForWorkbench(primary, origin, { ipcMain, contents: primaryContents });
      try {
        await Promise.all([
          primaryContents.loadURL(`${origin}/`).then(() => workbench.navigated()),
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
      startup.finish();
      if (!await startup.finished || quitting || primary.isDestroyed()) return;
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
