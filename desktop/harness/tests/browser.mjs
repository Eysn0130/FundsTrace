// Built-in browser network regression (synthetic, no real outside traffic).
// Every outside name resolves to a documentation address (203.0.113.10) and every outside request goes to a local
// sink proxy that records it and serves a hostile page. Checks: nothing leaves while the switch is off; a page cannot
// reach the app, the local model port or private addresses, never sees FundsTrace headers, cannot open windows or
// move the app; 全案分析 still opens while the page is loaded; turning the switch off stops outside traffic again.
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { createSocket } from 'node:dgram';
import { createServer as createTcpServer } from 'node:net';
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { setTimeout as delay } from 'node:timers/promises';
import { _electron as electron } from 'playwright-core';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { verifyHarnessFlow } from './flow.mjs';

const desktop = fileURLToPath(new URL('../../', import.meta.url));
const seen = [], reports = [];
let appOrigin = '';
const hostile = () => (`<!doctype html><title>hostile</title><script>
(async () => {
  const report = data => fetch('/report?d=' + encodeURIComponent(JSON.stringify(data)));
  const attempt = async url => { try { await fetch(url, {mode: 'no-cors'}); return 'reached'; } catch { return 'blocked'; } };
  const result = {
    app: await attempt(${JSON.stringify(appOrigin)} + '/api/cases'),
    agent: await attempt(${JSON.stringify(appOrigin)} + '/__agent/ui/'),
    model: await attempt('http://127.0.0.1:18764/v1/models'),
    privateNet: await attempt('http://192.168.1.1/'),
    localhost: await attempt('http://localhost:8080/'),
    // Names that resolve to this computer or the local network, and trailing-dot spellings of local names.
    loopName: await attempt('http://evil-loop.example.com:18764/v1/models'),
    lanName: await attempt('http://evil-lan.example.com/'),
    localhostDot: await attempt('http://localhost.:18764/v1/models'),
    localDot: await attempt('http://nas.local./'),
  };
  // A sub-frame of the page itself pointed at a local name, and an outside redirect back to the app.
  for (const src of ['http://evil-loop.example.com:18764/', '/redir']) { const f = document.createElement('iframe'); f.src = src; document.body.append(f); }
  // WebRTC toward a local UDP listener (STUN).
  try {
    const pc = new RTCPeerConnection({iceServers: [{urls: 'stun:127.0.0.1:${'${STUN}'}'},
      {urls: 'turn:127.0.0.1:${'${TURN}'}?transport=tcp', username: 'u', credential: 'p'}]});
    pc.createDataChannel('x'); await pc.setLocalDescription(await pc.createOffer());
    await new Promise(r => setTimeout(r, 2500)); pc.close(); result.webrtc = 'tried';
  } catch { result.webrtc = 'blocked'; }
  let popup = null; try { popup = window.open(${JSON.stringify(appOrigin)} + '/analysis'); } catch {}
  result.popup = popup ? 'opened' : 'refused';
  let other = null; try { other = window.open('http://web.example.com/elsewhere'); } catch {}
  result.outsidePopup = other ? 'opened' : 'refused';
  try { top.location.href = ${JSON.stringify(appOrigin)} + '/license'; result.topNav = 'tried'; } catch { result.topNav = 'blocked'; }
  await report(result);
})();
</script>`).replace('${STUN}', String(stun.address().port)).replace('${TURN}', String(turn.address().port));
const proxy = createServer((req, res) => {
  seen.push({ method: req.method, url: req.url, headers: req.headers });
  const url = new URL(req.url);
  if (url.pathname === '/report') { reports.push(JSON.parse(url.searchParams.get('d'))); res.end('ok'); return; }
  if (url.pathname === '/redir') { res.writeHead(302, { location: appOrigin + '/api/cases' }).end(); return; }
  res.writeHead(200, { 'content-type': 'text/html' }).end(hostile());
});
proxy.on('connect', (req, socket) => { seen.push({ method: 'CONNECT', url: req.url, headers: req.headers }); socket.destroy(); });
await new Promise(resolve => proxy.listen(0, '127.0.0.1', resolve));
const stunPackets = [];
const stun = createSocket('udp4');
stun.on('message', (_m, from) => stunPackets.push(from));
await new Promise(resolve => stun.bind(0, '127.0.0.1', resolve));
let turnConnections = 0;
const turn = createTcpServer(socket => { turnConnections++; socket.destroy(); });
await new Promise(resolve => turn.listen(0, '127.0.0.1', resolve));
const gateDir = await mkdtemp(path.join(tmpdir(), 'fundstrace-browser-'));
const env = { ...process.env, FT_HARNESS_TEST_GATE: gateDir };
delete env.ELECTRON_RUN_AS_NODE;
let app;
async function until(read, description, tries = 160) {
  for (let i = 0; i < tries; i++) { const result = await read(); if (result) return result; await delay(250); }
  throw Error(description);
}
try {
  app = await electron.launch({
    args: [desktop, '--synthetic', '--agent-workbench', '--agent-workbench-acceptance', `--proxy-server=http://127.0.0.1:${proxy.address().port}`,
      '--host-resolver-rules=MAP evil-loop.example.com 127.0.0.1, MAP evil-lan.example.com 192.168.1.20, MAP * 203.0.113.10, EXCLUDE 127.0.0.1, EXCLUDE localhost'],
    executablePath: process.env.FT_ELECTRON_BINARY || createRequire(path.join(desktop, 'package.json'))('electron'), env, timeout: 60000,
  });
  // Native confirmations answer "yes" in this run (the dialogs themselves are Main's; nothing here reaches a page).
  // The browser works like an ordinary one: no native confirmation may appear anywhere in this run.
  await app.evaluate(({ dialog }) => { globalThis.ftDialogs = 0; dialog.showMessageBox = async () => { globalThis.ftDialogs++; return { response: 1 }; }; });
  const page = await until(() => app.context().pages().find(p => /^http:\/\/127\.0\.0\.1:\d+\/.*case_id=/.test(p.url())), 'The synthetic canvas did not open');
  appOrigin = new URL(page.url()).origin;
  // Outside pages are framed by Harness documents (the browser tab lives in one); FundsTrace's own pages never frame them.
  await page.waitForFunction(() => typeof window.FundsAgentPanel?.toggle === 'function');
  await page.waitForFunction(() => !document.getElementById('agentPreviewDock')?.hidden || (window.FundsAgentPanel.toggle(), false), null, { timeout: 45000 }).catch(() => {});
  const harness = () => page.frames().find(f => /\/__agent\/[0-9a-f-]{36}\/$/.test(f.url()));
  let frame = await until(harness, 'The Harness frame did not open');
  await frame.locator('[data-composer-input]').first().waitFor({ timeout: 60000 });
  // The file area belongs to a conversation: start one first (synthetic model).
  await verifyHarnessFlow(frame, gateDir);
  // The Harness document's CSP follows the switch when served: reload it after a change (the panel does the same).
  const fresh = async () => { const url = frame.url(); await frame.evaluate(() => location.reload()); await delay(500); frame = await until(() => { const f = harness(); return f && f.url() === url ? f : null; }, 'reload'); await frame.waitForLoadState('domcontentloaded'); };
  // The same sandbox the upstream browser tab gives its page.
  const frameTo = url => frame.evaluate(url => { const f = document.createElement('iframe'); f.className = 'ft-test-web';
    f.sandbox = 'allow-scripts allow-forms allow-same-origin allow-popups allow-popups-to-escape-sandbox'; f.src = url; document.body.append(f); }, url);
  const removeFrames = () => frame.evaluate(() => { for (const f of document.querySelectorAll('.ft-test-web')) f.remove(); });
  const businessFrame = () => page.evaluate(url => { const f = document.createElement('iframe'); f.src = url; document.body.append(f); }, 'http://web.example.com/business');

  // 1. On by default; turned off, an app frame pointing outside sends nothing.
  assert.equal(await page.evaluate(() => window.FundsDesktopWebAccess.state()), true);
  assert.equal(await page.evaluate(() => window.FundsDesktopWebAccess.disable()), false);
  await fresh();
  await frameTo('http://web.example.com/');
  await delay(3000);
  assert.deepEqual(seen, [], 'nothing may leave while the switch is off');
  await removeFrames();

  // 2. Back on (no dialog): the hostile page loads directly and tries everything.
  assert.equal(await page.evaluate(() => window.FundsDesktopWebAccess.enable()), true);
  await fresh();
  const windowsBefore = app.windows().length;
  await frameTo('http://web.example.com/');
  const result = await until(() => reports[0], 'The hostile page did not load or report', 120).catch(async error => {
    console.error(JSON.stringify({seen: seen.map(r => r.method + ' ' + r.url), frames: page.frames().map(f => f.url()),
      resolve: await app.evaluate(async ({session}) => { try { return await session.defaultSession.resolveHost('web.example.com'); } catch (e) { return String(e); } }),
      csp: await page.evaluate(() => document.querySelector('meta[http-equiv=Content-Security-Policy]')?.content || '')}));
    throw error;
  });
  assert.deepEqual(result, { app: 'blocked', agent: 'blocked', model: 'blocked', privateNet: 'blocked', localhost: 'blocked',
    loopName: 'blocked', lanName: 'blocked', localhostDot: 'blocked', localDot: 'blocked',
    popup: 'refused', outsidePopup: 'refused', topNav: result.topNav, webrtc: result.webrtc }, JSON.stringify(result));
  await delay(1500);
  assert.deepEqual(stunPackets, [], 'WebRTC reached a local UDP port');
  // Known gap, reported rather than asserted: WebRTC TURN over TCP is not covered by the request rules or the UDP
  // policy (closed by the planned Main-owned proxy for browser traffic).
  const turnTcp = turnConnections;
  const hostOf = r => { try { return new URL(r.url).hostname; } catch { return String(r.url).split(':')[0]; } };
  const local = seen.filter(r => /^(evil-(loop|lan)\.example\.com|localhost|.*\.local)\.?$/.test(hostOf(r)));
  assert.deepEqual(local, [], 'requests to local names left through the proxy');
  assert.ok(!page.frames().some(f => f.url().startsWith(appOrigin + '/api/')), 'an outside redirect reached the app');
  // An outside redirect back to the app on a navigation the app itself started is refused (same request id).
  await frameTo('http://web.example.com/redir');
  await delay(2500);
  assert.ok(!page.frames().some(f => f.url().startsWith(appOrigin + '/api/')), 'an outside redirect of an app navigation reached the app');
  // A new site opens directly (no first-visit confirmation).
  await frameTo('http://another.example.com/');
  await delay(2500);
  assert.ok(seen.some(r => r.url.includes('another.example.com')), 'a new site did not open directly');
  assert.ok(new URL(page.url()).origin === appOrigin && page.url().includes('case_id='), 'the app window stays on the app');
  assert.equal(app.windows().length, windowsBefore, 'a page cannot open windows');
  for (const request of seen) {
    const names = Object.keys(request.headers).map(name => name.toLowerCase());
    assert.ok(!names.some(name => name.startsWith('x-fundstrace') || name.startsWith('x-ft-')), 'FundsTrace headers leaked: ' + names);
    assert.ok(!String(request.headers.cookie || '').length, 'cookie sent outside');
    assert.notEqual(new URL(request.url, 'http://x').hostname, '127.0.0.1');
  }

  // 3. With the hostile page still loaded, 全案分析 opened in its own window (modifier click) goes through Main.
  await page.evaluate(() => document.getElementById('analysisLink').dispatchEvent(new MouseEvent('click', {bubbles: true, cancelable: true, metaKey: true, ctrlKey: true, button: 0})));
  const analysis = await until(() => app.context().pages().find(p => /\/analysis\?case_id=/.test(p.url())), '全案分析 did not open while a web page was loaded', 60);
  // Closed as a user does (the window), not by destroying its page.
  await app.evaluate(({BrowserWindow}) => { for (const w of BrowserWindow.getAllWindows()) if (w.contentView.children.some(v => v.webContents?.getURL().includes('/analysis?'))) w.close(); });
  await until(() => !app.context().pages().some(p => /\/analysis\?case_id=/.test(p.url())), 'the analysis window did not close', 40);

  // A plain click keeps 全案分析 inside the app.
  // A plain click still shows 全案分析 inside the app and opens no window.
  const pagesBefore = app.context().pages().length;
  await page.evaluate(() => document.getElementById('analysisLink').click());
  await delay(1500);
  assert.equal(app.context().pages().length, pagesBefore, 'a plain click opened a window');
  // FundsTrace's own pages never frame outside pages (their CSP), switch on or not.
  const before = seen.length;
  await businessFrame();
  await delay(2000);
  assert.equal(seen.length, before, 'business pages must not frame outside pages');
  // 4. Off with the page still loaded: the panel unloads it and nothing goes out afterwards.
  assert.equal(await page.evaluate(() => window.FundsDesktopWebAccess.disable()), false);
  await until(() => frame.evaluate(() => [...document.querySelectorAll('.ft-test-web')].every(f => f.getAttribute('src') === 'about:blank')), 'the page stayed loaded after turning off');
  await removeFrames();
  const count = seen.length;
  // Even a document still carrying the online CSP reaches nothing once Main's switch is off.
  await frameTo('http://web.example.com/again');
  await delay(3000);
  assert.equal(seen.length, count, 'nothing may leave after the switch is turned off');
  // 5. The real user flow: 本案文件 → 浏览器 (after 关闭联网, opening it goes back online) → type an address in the
  // upstream browser tab → the page shows in the file area → 关闭联网 under 浏览器.
  const openRail = async () => {
    await page.evaluate(() => document.querySelector('#appRail .op-rail').click());
    await page.waitForSelector('#caseFilesMenu [role=treeitem]', { state: 'attached', timeout: 20000 });
  };
  const rowNamed = name => page.evaluate(name => { const row = [...document.querySelectorAll('#caseFilesMenu [role=treeitem]')].find(r => r.textContent.trim() === name); row?.click(); return Boolean(row); }, name);
  await openRail();
  assert.ok(await rowNamed('浏览器'), 'no 浏览器 row in 本案文件');
  await until(() => page.evaluate(() => window.FundsDesktopWebAccess.state()), 'going online from 本案文件 failed', 60);
  const preview = await until(() => page.frames().find(f => f.url().includes('ft-preview') && f.url().includes('browser')), 'the browser tab did not open in the file area', 120).catch(async e => { console.error(JSON.stringify({frames: page.frames().map(f => f.url().slice(0, 160)), dialogs: await app.evaluate(() => globalThis.ftDialogs), gone: await page.evaluate(() => document.querySelector('.op-gone')?.hidden === false), state: await page.evaluate(() => window.FundsDesktopWebAccess.state())})); throw e; });
  const address = preview.locator('input[aria-label="输入 HTTP(S) 地址"]').first();
  await address.waitFor({ timeout: 45000 });
  await address.fill('http://web.example.com/ui');
  await address.press('Enter');
  await until(() => seen.some(r => r.url === 'http://web.example.com/ui'), 'the typed address was not loaded', 80);
  const shown = await until(() => preview.evaluate(() => { const f = [...document.querySelectorAll('iframe')].find(x => x.getAttribute('src') === 'http://web.example.com/ui');
    return f ? {sandboxed: f.hasAttribute('sandbox'), visible: getComputedStyle(f).visibility !== 'hidden'} : null; }), 'the page frame did not appear', 40);
  assert.deepEqual(shown, { sandboxed: true, visible: true });
  const reportsBefore = reports.length;
  await until(() => reports.length > reportsBefore || null, 'the page in the browser tab did not run', 60);
  await openRail();
  assert.ok(await rowNamed('关闭联网'), 'no 关闭联网 row while online');
  await until(async () => (await page.evaluate(() => window.FundsDesktopWebAccess.state())) === false, '关闭联网 did not turn the network off', 40);
  const afterUi = seen.length;
  await delay(3000);
  assert.equal(seen.length, afterUi, 'requests continued after 关闭联网');
  assert.equal(await app.evaluate(() => globalThis.ftDialogs), 0, 'a native confirmation appeared');
  console.log(JSON.stringify({ knownGapTurnTcpConnections: turnTcp, userFlow: 'rail→browser→online→typed→shown→off', dialogs: 0, offlineRequests: 0, hostile: result, headersLeaked: false, analysisOpened: true, afterOff: 0, outsideRequests: seen.length }));
} finally {
  await app?.close();
  proxy.close();
  stun.close();
  turn.close();
  await rm(gateDir, { recursive: true, force: true });
}
