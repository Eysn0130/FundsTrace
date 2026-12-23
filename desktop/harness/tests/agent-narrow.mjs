// Real Electron check: where the Agent cannot sit beside the workspace it starts folded behind its
// edge tab, so the toolbar stays reachable; opened by the user it floats and stays open; back at a
// width that fits it beside, an Agent folded this way opens again, and one the user folded stays
// folded. Synthetic data only. Run:
//   FT_HARNESS_STAGE=<stage> FT_HARNESS_NODE=<node> FUNDS_TRACE_PYTHON=<python> node desktop/harness/tests/agent-narrow.mjs
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { setTimeout as delay } from 'node:timers/promises';

const require = createRequire(import.meta.url);
const { _electron: electron } = process.env.FT_PLAYWRIGHT_MODULE ? require(process.env.FT_PLAYWRIGHT_MODULE) : await import('playwright-core');
const desktop = fileURLToPath(new URL('../../', import.meta.url));
const gate = await mkdtemp(path.join(tmpdir(), 'ft-agent-narrow-'));
const env = { ...process.env, FT_HARNESS_TEST_GATE: gate }; delete env.ELECTRON_RUN_AS_NODE;
let app;
try {
  app = await electron.launch({ args: [desktop, '--synthetic', '--agent-workbench'], executablePath: process.env.FT_ELECTRON_BINARY || require('electron'), env, timeout: 90000 });
  let page; for (let i = 0; i < 600 && !page; i++) { page = app.context().pages().find(p => /^http:\/\/127\.0\.0\.1:\d+\//.test(p.url())); if (!page) await delay(100); }
  assert.ok(page, 'desktop workbench did not open');
  await (await app.browserWindow(page)).evaluate(win => win.setPosition(-3000, 0));
  page.setDefaultTimeout(30000);
  await page.waitForFunction(() => window.fundsWorkbenchReady && window.FundsAgentPanel);
  const startup = app.context().pages().find(p => p.url().endsWith('/startup/index.html'));
  if (startup) await startup.waitForEvent('close', { timeout: 90000 });
  const state = () => page.evaluate(() => ({ overlay: document.getElementById('appShell').hasAttribute('data-agent-overlay'),
    hidden: document.getElementById('agentPreviewDock').hidden, tab: !document.getElementById('agentPreviewReopen').hidden }));
  const settled = () => page.waitForFunction(() => !document.getElementById('appShell').hasAttribute('data-agent-sliding'));
  const size = async (width, height) => { await page.setViewportSize({ width, height }); await delay(400); await settled(); };
  const reachable = () => page.evaluate(() => [...document.querySelectorAll('#editorToolbar button')].filter(b => b.offsetWidth).every(b => {
    const r = b.getBoundingClientRect(), hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
    return !!hit && (hit === b || b.contains(hit)); }));
  await size(1440, 808);
  assert.deepEqual(await state(), { overlay: false, hidden: false, tab: false }, 'wide: docked and open');
  // Focus outside the Agent stays where it is when the Agent folds.
  await page.locator('#fKw').focus();
  const focused = await page.evaluate(() => document.activeElement?.id || document.activeElement?.tagName);
  await size(1024, 676);
  assert.deepEqual(await state(), { overlay: true, hidden: true, tab: true }, 'narrow: folded behind its tab');
  assert.equal(await page.evaluate(() => document.activeElement?.id || document.activeElement?.tagName), focused, 'focus stays');
  assert.ok(await reachable(), 'the toolbar is reachable');
  await page.locator('#agentPreviewReopen').click(); await settled();
  assert.deepEqual(await state(), { overlay: true, hidden: false, tab: false }, 'opened by the user it floats');
  await size(1000, 676);
  assert.equal((await state()).hidden, false, 'a resize while narrow does not fold it again');
  await size(1440, 808);
  assert.deepEqual(await state(), { overlay: false, hidden: false, tab: false });
  await size(1024, 676);
  assert.deepEqual(await state(), { overlay: true, hidden: true, tab: true }, 'narrowing again folds it again');
  await size(1440, 808);
  assert.deepEqual(await state(), { overlay: false, hidden: false, tab: false }, 'back to a fitting width: open again');
  // Focus inside the Agent when it folds moves to its edge tab.
  await page.locator('#agentPreviewDock > iframe:not([hidden])').focus();
  await size(1024, 676);
  assert.equal(await page.evaluate(() => document.activeElement?.id), 'agentPreviewReopen', 'focus from the Agent goes to its tab');
  await size(1440, 808);
    // Opening or closing the query pane never folds or reopens the Agent, at a width where the pane
  // decides whether it fits beside (about 910 wide, as 1366 at 150%).
  await size(910, 640);
  const toggle = async () => { await page.locator('#btnSidebarToggle').click(); await delay(500); await settled(); };
  const pane = () => page.evaluate(() => document.getElementById('btnSidebarToggle').getAttribute('aria-expanded'));
  if (await pane() === 'true') await toggle();
  if ((await state()).hidden) { await page.locator('#agentPreviewReopen').click(); await settled(); }
  const open = await state();
  assert.equal(open.hidden, false);
  assert.equal(open.overlay, false, 'the pane closed: it fits beside');
  await toggle(); assert.equal(await pane(), 'true');
  assert.deepEqual(await state(), { overlay: true, hidden: false, tab: false }, 'opening the pane leaves the Agent open, now floating');
  await toggle(); assert.deepEqual(await state(), { overlay: false, hidden: false, tab: false }, 'closing it docks it again');
  // Folded for want of room with the pane open, then the pane closed: the next window size change
  // that still fits opens it again, though the layout did not cross.
  await toggle(); await size(1440, 808); await size(910, 640);
  assert.deepEqual(await state(), { overlay: true, hidden: true, tab: true }, 'narrowed with the pane open: folded');
  await toggle(); assert.deepEqual(await state(), { overlay: false, hidden: true, tab: true }, 'closing the pane leaves it folded');
  await size(920, 640);
  assert.deepEqual(await state(), { overlay: false, hidden: false, tab: false }, 'a size change where it fits opens it again');
  await size(1440, 808);
    // Folded by the user at a wide width: narrowing and widening leave it folded.
  await page.frameLocator('#agentPreviewDock > iframe:not([hidden])').locator('#fold').click(); await settled();
  await size(1024, 676); await size(1440, 808);
  assert.deepEqual(await state(), { overlay: false, hidden: true, tab: true }, 'the user fold stays');
  console.log('Agent narrow default passed: folded where it cannot dock, toolbar reachable, user-opened stays, restored when wide, user fold kept');
} finally {
  if (app) await app.close();
  await rm(gate, { recursive: true, force: true });
}
