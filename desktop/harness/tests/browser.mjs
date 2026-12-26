// Built-in browser regression (synthetic, no real outside traffic): outside names resolve to a documentation address
// and every outside request goes to a local proxy that records it and serves a test page.
// Upstream behaviour: the browser tab opens pages directly from 本案文件 (no switch, no dialogs) and pages load
// normally; outside links open in the system browser.
// FundsTrace baseline: a page never reaches the app through its origin (requests, popups, top navigation, an
// outside redirect back), FundsTrace's headers and cookies never reach the outside, and 全案分析 still opens.
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { mkdtemp, rm } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { setTimeout as delay } from 'node:timers/promises';
import { _electron as electron } from 'playwright-core';
import { verifyHarnessFlow } from './flow.mjs';

const desktop = fileURLToPath(new URL('../../', import.meta.url));
const seen = [], reports = [];
let appOrigin = '';
const testPage = () => `<!doctype html><title>page</title><script>
(async () => {
  const report = data => fetch('/report?d=' + encodeURIComponent(JSON.stringify(data)));
  const attempt = async url => { try { await fetch(url, {mode: 'no-cors'}); return 'reached'; } catch { return 'blocked'; } };
  const result = {
    app: await attempt(${JSON.stringify(appOrigin)} + '/api/cases'),
    agent: await attempt(${JSON.stringify(appOrigin)} + '/__agent/ui/'),
    outside: await attempt('http://cdn.example.net/lib.js'),
  };
  let popup = null; try { popup = window.open(${JSON.stringify(appOrigin)} + '/analysis'); } catch {}
  result.appPopup = popup ? 'opened' : 'refused';
  try { top.location.href = ${JSON.stringify(appOrigin)} + '/license'; result.topNav = 'tried'; } catch { result.topNav = 'blocked'; }
  for (const src of ['/redir']) { const f = document.createElement('iframe'); f.src = src; document.body.append(f); }
  await report(result);
})();
</script>`;
const proxy = createServer((req, res) => {
  seen.push({ method: req.method, url: req.url, headers: req.headers });
  const url = new URL(req.url);
  if (url.pathname === '/report') { reports.push(JSON.parse(url.searchParams.get('d'))); res.end('ok'); return; }
  if (url.pathname === '/redir') { res.writeHead(302, { location: appOrigin + '/api/cases' }).end(); return; }
  if (url.pathname === '/no-embed') { res.writeHead(200, { 'content-type': 'text/html', ...(url.hostname === 'csp.example.com' ? { 'content-security-policy': "frame-ancestors 'none'" } : { 'x-frame-options': 'DENY' }) }).end('refused'); return; }
  if (url.pathname === '/late') { setTimeout(() => req.socket.destroy(), 1500); return; }
  if (url.hostname === 'gone.example.com') { req.socket.destroy(); return; }
  if (url.pathname === '/cut') { res.writeHead(200, { 'content-type': 'text/html', 'content-length': 9000 }); res.write('<p>first part</p>' + ' '.repeat(3000)); setTimeout(() => req.socket.destroy(), 700); return; }
  if (url.pathname === '/plain') { res.writeHead(200, { 'content-type': 'text/html' }).end('<p>plain page</p><a href="http://frame.example.com/no-embed">refusing site</a><iframe src="http://gone.example.com/"></iframe>'); return; }
  if (url.pathname === '/lib.js') { res.writeHead(200, { 'content-type': 'text/javascript' }).end('// ok'); return; }
  res.writeHead(200, { 'content-type': 'text/html' }).end(testPage());
});
await new Promise(resolve => proxy.listen(0, '127.0.0.1', resolve));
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
      '--host-resolver-rules=MAP * 203.0.113.10, EXCLUDE 127.0.0.1, EXCLUDE localhost'],
    executablePath: process.env.FT_ELECTRON_BINARY || createRequire(path.join(desktop, 'package.json'))('electron'), env, timeout: 60000,
  });
  // No native dialog may appear; outside links go to the system browser (recorded here instead of opened).
  await app.evaluate(({ dialog, shell }) => {
    globalThis.ftDialogs = 0; globalThis.ftExternal = [];
    dialog.showMessageBox = async () => { globalThis.ftDialogs++; return { response: 1 }; };
    shell.openExternal = async url => { globalThis.ftExternal.push(url); };
  });
  const page = await until(() => app.context().pages().find(p => /^http:\/\/127\.0\.0\.1:\d+\/.*case_id=/.test(p.url())), 'The synthetic canvas did not open');
  appOrigin = new URL(page.url()).origin;
  await page.waitForFunction(() => typeof window.FundsAgentPanel?.toggle === 'function');
  await page.waitForFunction(() => !document.getElementById('agentPreviewDock')?.hidden || (window.FundsAgentPanel.toggle(), false), null, { timeout: 45000 }).catch(() => {});
  const frame = await until(() => page.frames().find(f => /\/__agent\/[0-9a-f-]{36}\/$/.test(f.url())), 'The Harness frame did not open');
  await frame.locator('[data-composer-input]').first().waitFor({ timeout: 60000 });
  // The file area belongs to a conversation: start one first (synthetic model).
  await verifyHarnessFlow(frame, gateDir);

  // 1. Upstream's flow: 本案文件 → 浏览器 → type an address → the page shows and runs in the file area.
  await page.evaluate(() => document.querySelector('#appRail .op-rail').click());
  await page.waitForSelector('#caseFilesMenu [role=treeitem]', { state: 'attached', timeout: 20000 });
  const openBrowserTab = () => page.evaluate(() => { const row = [...document.querySelectorAll('#caseFilesMenu [role=treeitem]')].find(r => r.textContent.trim() === '浏览器'); row?.click(); return Boolean(row); });
  assert.ok(await openBrowserTab(), 'no 浏览器 row');
  const preview = await until(() => page.frames().find(f => f.url().includes('ft-preview') && f.url().includes('browser')), 'the browser tab did not open in the file area', 120);
  const address = preview.locator('input[aria-label="输入 HTTP(S) 地址"]').first();
  await address.waitFor({ timeout: 45000 });
  await address.fill('http://web.example.com/ui');
  await address.press('Enter');
  const result = await until(() => reports[0], 'the page in the browser tab did not run', 120);
  assert.equal(result.outside, 'reached', 'pages load outside resources normally');
  // 2. Baseline: the page never reaches the app through its origin.
  assert.equal(result.app, 'blocked');
  assert.equal(result.agent, 'blocked');
  assert.equal(result.appPopup, 'refused');
  await delay(2500);
  assert.ok(new URL(page.url()).origin === appOrigin && page.url().includes('case_id='), 'the app window stays on the app');
  assert.ok(!page.frames().some(f => f.url().startsWith(appOrigin + '/api/')), 'an outside redirect reached the app');
  for (const request of seen) {
    const names = Object.keys(request.headers).map(name => name.toLowerCase());
    assert.ok(!names.some(name => name.startsWith('x-fundstrace') || name.startsWith('x-ft-')), 'FundsTrace headers leaked: ' + names);
    assert.ok(!String(request.headers.cookie || '').length, 'cookie sent outside');
  }
  // 3. An outside link opened as a new window goes to the system browser, after the user has seen its address and agreed.
  await preview.evaluate(() => { window.open('https://docs.example.org/guide', '_blank'); });
  const question = page.locator('dialog.feedback-confirm[open]');
  assert.equal(await question.locator('p').innerText(), 'https://docs.example.org/guide');
  assert.equal(await app.evaluate(() => globalThis.ftExternal.length), 0, 'an outside link opened without a yes');
  await question.getByRole('button', { name: '打开' }).click();
  await until(() => app.evaluate(() => globalThis.ftExternal.length > 0), 'outside link did not go to the system browser', 40);
  // A page that forbids embedding or cannot be reached says so and can be opened in the system browser. A failed frame
  // inside a page that did load says nothing, and the next address starts clean.
  const failed = preview.getByRole('status').filter({ hasText: '页面加载失败；请刷新重试或在系统浏览器中打开。' });
  for (const url of ['http://frame.example.com/no-embed', 'http://csp.example.com/no-embed', 'http://gone.example.com/']) {
    await address.fill(url);
    await address.press('Enter');
    await failed.waitFor({ timeout: 20000 });
    await preview.locator('[aria-busy=false] iframe[data-sidebar-browser-frame]').waitFor({ state: 'hidden' });
    if (process.env.FT_BROWSER_SHOTS) await page.screenshot({ path: path.join(process.env.FT_BROWSER_SHOTS, new URL(url).hostname + '.png') });
    const before = await app.evaluate(() => globalThis.ftExternal.length);
    await preview.getByRole('button', { name: '在系统浏览器中打开' }).click();
    await until(() => app.evaluate((_, n) => globalThis.ftExternal.length > n, before), 'the failed page did not open in the system browser', 40);
    assert.equal(await app.evaluate(() => globalThis.ftExternal.at(-1)), url);
    await address.fill('http://web.example.com/plain');
    await address.press('Enter');
    await preview.locator('[aria-busy=false] iframe[data-sidebar-browser-frame]').waitFor();
    await delay(1000);
    assert.equal(await failed.count(), 0, 'a page that loaded shows a failure');
  }
  // A link inside a page to a site that refuses says so too.
  const web = preview.frameLocator('iframe[data-sidebar-browser-frame]');
  await web.getByRole('link', { name: 'refusing site' }).click();
  await failed.waitFor({ timeout: 20000 });
  // A page that is already showing stays when its connection drops.
  await address.fill('http://web.example.com/cut');
  await address.press('Enter');
  await web.getByText('first part').waitFor();
  await delay(2000);
  assert.ok(await web.getByText('first part').isVisible(), 'a dropped connection hid the page');
  assert.equal(await failed.count(), 0);
  // Two tabs: a failure belongs to its own tab.
  const tabs = preview.locator('[data-dockkit-tab]');
  await openBrowserTab();
  await until(async () => await tabs.count() === 2, 'the second browser tab did not open', 40);
  const shownAddress = preview.locator('input[aria-label="输入 HTTP(S) 地址"]:visible');
  await until(async () => await shownAddress.count() === 1 && await shownAddress.inputValue() === '', 'the second browser tab is not shown', 40);
  await shownAddress.fill('http://late.example.net/late');
  await shownAddress.press('Enter');
  await tabs.first().click();
  await until(async () => (await shownAddress.inputValue()).endsWith('/cut'), 'the first browser tab is not shown', 40);
  await shownAddress.fill('http://other.example.org/plain');
  await shownAddress.press('Enter');
  await delay(5000);
  assert.ok(await preview.locator('iframe[data-sidebar-browser-frame]:visible').contentFrame().getByText('plain page').isVisible(), 'the good tab lost its page');
  assert.equal(await failed.filter({ visible: true }).count(), 0, 'the good tab shows the other failure');
  await tabs.nth(1).click();
  await failed.filter({ visible: true }).waitFor({ timeout: 10000 });
  // 4. 全案分析 opened in its own window (modifier click) works while the page is loaded.
  await page.evaluate(() => document.getElementById('analysisLink').dispatchEvent(new MouseEvent('click', {bubbles: true, cancelable: true, metaKey: true, ctrlKey: true, button: 0})));
  await until(() => app.context().pages().find(p => /\/analysis\?case_id=/.test(p.url())), '全案分析 did not open while a web page was loaded', 60);
  await app.evaluate(({ BrowserWindow }) => { for (const w of BrowserWindow.getAllWindows()) if (w.contentView.children.some(v => v.webContents?.getURL().includes('/analysis?'))) w.close(); });
  assert.equal(await app.evaluate(() => globalThis.ftDialogs), 0, 'a native dialog appeared');
  console.log(JSON.stringify({ userFlow: 'rail→browser→typed→shown', pageReachedApp: false, headersLeaked: false, externalLinks: await app.evaluate(() => globalThis.ftExternal), dialogs: 0 }));
} finally {
  await app?.close();
  proxy.close();
  await rm(gateDir, { recursive: true, force: true });
}
