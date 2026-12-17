// FundsTrace host-side icon, matrix-orb working indicator, wording and navigation regression
// against the staged official DeepSeek Harness runtime (synthetic data only, zero edits to upstream source).
//
// Harness upgrade procedure:
//   1. Pin and stage the candidate upstream version in an isolated candidate (desktop/harness/runtime/stage.py).
//   2. From ordinary UI entry points, verify the newly added or changed upstream features first.
//   3. Run this regression alongside workbench.mjs / browser.mjs / preparing.mjs / tabs.mjs to verify:
//      - Normal path (whale visible on ANY frame = style regression failure):
//          * five preview toolbar icons & dual states + fullscreen round-trip React unmount safety,
//          * borderless matrix-dot working orb from the very first visible working frame (dark / light / reduced-motion),
//          * running wording & live elapsed timer ("循迹思考中，用时 …") without rewriting user draft text,
//          * session navigation drawer ("本案工作台"), 24x24 icon sprite, running row orb, new/switch session.
//      - Fault path (the branded dots must remain visible, even with an asset blocked):
//          * blocking standalone matrix-orb.js in BOTH frames still allows "本案工作台" to open,
//            create/switch sessions and send messages; the full FundsTrace renderer remains visible in both frames,
//            including reduced motion and upstream icon class changes. Neither upstream whale may appear.
//
// Run:
//   FT_HARNESS_STAGE=<stage> FT_HARNESS_NODE=<node 24.22.3> FUNDS_TRACE_PYTHON=<python> node desktop/harness/tests/icons.mjs
// Optional (for isolated worktrees without local node_modules):
//   FT_ELECTRON_BINARY=<electron> FT_PLAYWRIGHT_MODULE=<path-to-playwright-core>
import assert from 'node:assert/strict';
import {randomBytes} from 'node:crypto';
import {mkdtemp, readdir, rm, writeFile} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {setTimeout as delay} from 'node:timers/promises';
import {verifyWorkIconInventory} from '../runtime/verify-work-icons.mjs';
import {verifyWorkVariants} from './work-icons.mjs';

await verifyWorkIconInventory(process.env.FT_HARNESS_STAGE);

const require = createRequire(import.meta.url);
const {_electron: electron} = process.env.FT_PLAYWRIGHT_MODULE
  ? require(process.env.FT_PLAYWRIGHT_MODULE)
  : await import('playwright-core');

const desktop = fileURLToPath(new URL('../../', import.meta.url));
const gateDir = await mkdtemp(path.join(tmpdir(), 'fundstrace-icons-gate-'));
const userData = await mkdtemp(path.join(tmpdir(), 'fundstrace-icons-ud-'));
const env = {
  ...process.env,
  FT_HARNESS_TEST_GATE: gateDir,
  FUND_DATA_DIR: path.join(userData, 'data'),
  XDG_CONFIG_HOME: path.join(userData, 'cfg'),
};
delete env.ELECTRON_RUN_AS_NODE;

const NAV_SYMBOLS = [
  'i-fold', 'i-new-chat', 'i-plugins', 'i-tasks', 'i-search', 'i-sort',
  'i-more', 'i-pin', 'i-pinned', 'i-unpin', 'i-edit', 'i-read',
  'i-branch', 'i-copy', 'i-archive', 'i-trash', 'i-clock',
];

async function until(read, description, timeoutMs = 45000, stepMs = 150) {
  const end = Date.now() + timeoutMs;
  while (Date.now() < end) {
    const value = await read();
    if (value) return value;
    await delay(stepMs);
  }
  throw Error('TIMEOUT: ' + description);
}

async function waitGate(suffix, timeoutMs = 30000) {
  return until(async () => {
    const names = await readdir(gateDir);
    const hit = names.find(name => name.endsWith(suffix));
    return hit ? path.join(gateDir, hit) : null;
  }, `gate file *${suffix}`, timeoutMs, 100);
}

let app;
try {
  app = await electron.launch({
    args: [desktop, `--user-data-dir=${userData}`, '--synthetic', '--agent-workbench', '--agent-workbench-acceptance'],
    executablePath: process.env.FT_ELECTRON_BINARY || createRequire(path.join(desktop, 'package.json'))('electron'),
    env,
    timeout: 60000,
  });

  const pageErrors = [];
  const consoleErrors = [];
  const blockedLog = [];
  const allowedLog = [];
  let blockingOrb = false;
  let blockedWorkIcons = 0;
  await app.context().route('**/work-icons.js*', route => {
    if (!blockingOrb) return route.continue();
    blockedWorkIcons++;
    return route.abort();
  });

  await app.context().route('**/matrix-orb.js*', route => {
    const info = {frameUrl: route.request().frame()?.url() || '', url: route.request().url()};
    if (blockingOrb) {
      blockedLog.push(info);
      return route.abort();
    }
    allowedLog.push(info);
    return route.continue();
  });

  const page = await until(
    () => app.context().pages().find(p => /^http:\/\/127\.0\.0\.1:\d+\/.*case_id=/.test(p.url())),
    'synthetic canvas did not open',
    60000,
  );
  page.on('pageerror', error => pageErrors.push(String(error?.stack || error)));
  page.on('console', msg => { if (msg.type() === 'error') consoleErrors.push(msg.text()); });

  await page.waitForFunction(() => typeof window.FundsAgentPanel?.toggle === 'function', null, {timeout: 30000});
  await page.evaluate(() => {
    if (document.getElementById('agentPreviewDock')?.hidden) window.FundsAgentPanel.toggle();
  });

  const waitPanelAndConv = async () => until(async () => {
    const conv = page.frames().find(f => /\/__agent\/[0-9a-f-]{36}\/$/.test(f.url()) && !f.isDetached());
    if (!conv) return null;
    const panel = conv.parentFrame();
    if (!panel || panel.isDetached()) return null;
    try {
      const [convOk, panelOk] = await Promise.all([
        conv.evaluate(() => Boolean(window.FundsHarnessEmbed && document.querySelector('[data-composer-input]'))),
        panel.evaluate(() => Boolean(document.getElementById('agentNavigation'))),
      ]);
      return convOk && panelOk ? {panel, conv} : null;
    } catch { return null; }
  }, 'Agent panel and Harness conversation frame ready', 60000, 200);

  const openDrawer = async panel => {
    const hidden = await panel.evaluate(() => document.getElementById('agentNavigation')?.hidden);
    if (hidden) {
      await panel.evaluate(() => document.getElementById('history')?.click());
      await delay(250);
    }
    assert.equal(await panel.evaluate(() => document.getElementById('agentNavigation')?.hidden), false, '本案工作台 drawer opened');
  };

  const setTheme = async theme => {
    await page.evaluate(next => {
      window.FundsAppearance.save({...window.FundsAppearance.get(), theme: next});
    }, theme);
    await delay(220);
  };

  const {panel, conv} = await waitPanelAndConv();

  // =========================================================================
  // 1. Normal path: first-frame matrix orb (whale = style regression),
  //    dark/light/reduced-motion, wording + live timer, draft safety, navigation
  // =========================================================================
  await setTheme('dark');

  await verifyWorkVariants(conv);

  // Install per-frame rAF + MutationObserver watchdog BEFORE sending.
  // Any visible upstream whale or blank running icon on ANY frame is a style regression failure.
  await conv.evaluate(() => {
    const state = {
      samples: 0,
      firstVisibleMs: null,
      whaleViolations: [],
      blankViolations: [],
      runningTexts: [],
      stop: null,
    };
    const t0 = performance.now();
    const inspectVisibleBox = el => {
      if (!el || !el.isConnected) return {exists: false, visible: false, width: 0, height: 0, display: null};
      const ownCs = getComputedStyle(el);
      let visible = true;
      for (let cur = el; cur && cur !== document.documentElement; cur = cur.parentElement) {
        const cs = getComputedStyle(cur);
        if (cs.display === 'none' || cs.visibility === 'hidden' || Number(cs.opacity) === 0) {
          visible = false;
          break;
        }
      }
      const r = el.getBoundingClientRect();
      const width = r.width, height = r.height;
      return {exists: true, visible: visible && width > 0 && height > 0, width, height, display: ownCs.display};
    };
    const sample = source => {
      const running = document.querySelector('[data-chat-running]');
      if (!running || running.hasAttribute('data-holding')) return;
      const rcs = getComputedStyle(running);
      if (rcs.visibility === 'hidden' || Number(rcs.opacity) === 0) return;
      const relMs = Math.round(performance.now() - t0);
      if (state.firstVisibleMs === null) state.firstVisibleMs = relMs;
      state.samples++;
      const icon = running.querySelector('[class*="_runningIcon"]');
      const anim = icon?.querySelector('[class*="_runningWhaleAnimated"]');
      const still = icon?.querySelector('[class*="_runningWhaleStill"]');
      const animBox = inspectVisibleBox(anim);
      const stillBox = inspectVisibleBox(still);
      const orbActive = Boolean(icon?.hasAttribute('data-ft-orb-active'));
      const svg = icon?.querySelector('svg[data-ft-matrix-orb]');
      const svgBox = inspectVisibleBox(svg);
      const circles = [...(svg?.querySelectorAll('circle') || [])];
      const activeDots = circles.filter(c => Number(c.getAttribute('r')) > 0.5 && Number(c.getAttribute('opacity')) > 0.15).length;
      const text = (running.querySelector('[class*="_runningText"]')?.textContent || '').trim();
      if (text && state.runningTexts[state.runningTexts.length - 1] !== text) state.runningTexts.push(text);
      if (animBox.visible || stillBox.visible) {
        state.whaleViolations.push({source, relMs, animVisible: animBox.visible, stillVisible: stillBox.visible, orbActive, activeDots});
      }
      if (!orbActive || !svgBox.visible || svgBox.width <= 0 || svgBox.height <= 0 || activeDots < 9) {
        state.blankViolations.push({source, relMs, orbActive, svgBox, activeDots, totalCircles: circles.length});
      }
    };
    const mo = new MutationObserver(() => sample('mutation'));
    mo.observe(document.body, {childList: true, subtree: true, attributes: true, attributeFilter: ['class', 'data-holding', 'data-ft-orb-active']});
    let rafId = 0;
    let alive = true;
    const tick = () => {
      if (!alive) return;
      sample('raf');
      rafId = requestAnimationFrame(tick);
    };
    rafId = requestAnimationFrame(tick);
    state.stop = () => { alive = false; cancelAnimationFrame(rafId); mo.disconnect(); };
    window.__ftIconWatch = state;
  });

  // Draft wording safety: "深度求索中" in user composer must never be rewritten.
  const composer = conv.locator('[data-conversation-variant=main] [data-composer-input]').first();
  await composer.click();
  const guardDraft = '复核原文：深度求索中';
  await composer.pressSequentially(guardDraft, {delay: 8});
  await delay(200);
  assert.equal((await composer.innerText()).trim(), guardDraft, 'plainWording must not rewrite composer draft');
  await page.keyboard.press(process.platform === 'darwin' ? 'Meta+A' : 'Control+A');
  await page.keyboard.press('Backspace');

  const msg1 = 'FT164-' + randomBytes(6).toString('hex');
  await composer.pressSequentially(msg1, {delay: 8});
  await composer.press('Enter');

  const gate1Open = await waitGate(msg1 + '.stream-open');
  await until(() => conv.evaluate(() => Boolean(document.querySelector('[data-chat-running]:not([data-holding])'))), 'running status visible', 20000);

  // Dark theme orb + wording + live elapsed timer check
  const readOrbSnap = () => conv.evaluate(() => {
    const inspectVisibleBox = el => {
      if (!el || !el.isConnected) return {exists: false, visible: false, width: 0, height: 0, display: null};
      const ownCs = getComputedStyle(el);
      let visible = true;
      for (let cur = el; cur && cur !== document.documentElement; cur = cur.parentElement) {
        const cs = getComputedStyle(cur);
        if (cs.display === 'none' || cs.visibility === 'hidden' || Number(cs.opacity) === 0) {
          visible = false;
          break;
        }
      }
      const r = el.getBoundingClientRect();
      return {exists: true, visible: visible && r.width > 0 && r.height > 0, width: r.width, height: r.height, display: ownCs.display};
    };
    const running = document.querySelector('[data-chat-running]');
    const icon = running?.querySelector('[class*="_runningIcon"]');
    const svg = icon?.querySelector('svg[data-ft-matrix-orb]');
    const svgBox = inspectVisibleBox(svg);
    const circles = [...(svg?.querySelectorAll('circle') || [])];
    const active = circles.filter(c => Number(c.getAttribute('r')) > 0.5 && Number(c.getAttribute('opacity')) > 0.15);
    const sig = active.map(c => `${c.getAttribute('cx')},${c.getAttribute('cy')},${c.getAttribute('r')},${c.getAttribute('opacity')},${c.getAttribute('fill')}`).join('|');
    const ics = icon ? getComputedStyle(icon) : null;
    return {
      theme: document.documentElement.dataset.ftTheme || '',
      orbActive: Boolean(icon?.hasAttribute('data-ft-orb-active')),
      svgExists: svgBox.exists,
      svgVisible: svgBox.visible,
      svgWidth: svgBox.width,
      svgHeight: svgBox.height,
      width: ics?.width,
      height: ics?.height,
      overflow: ics?.overflow,
      totalCircles: circles.length,
      activeDots: active.length,
      fills: [...new Set(active.map(c => c.getAttribute('fill')))],
      sig,
      text: (running?.querySelector('[class*="_runningText"]')?.textContent || '').trim(),
      srText: (running?.querySelector('[role="status"]')?.textContent || '').trim(),
    };
  });

  const darkSnap = await readOrbSnap();
  assert.equal(darkSnap.orbActive, true, 'dark mode orb active');
  assert.equal(darkSnap.svgExists, true, 'dark mode matrix-orb svg exists');
  assert.equal(darkSnap.svgVisible, true, 'STYLE REGRESSION: dark mode matrix-orb svg is not visible');
  assert.ok(darkSnap.svgWidth > 0 && darkSnap.svgHeight > 0, 'STYLE REGRESSION: dark mode matrix-orb svg has zero size');
  assert.equal(darkSnap.width, '20px');
  assert.equal(darkSnap.height, '20px');
  assert.equal(darkSnap.overflow, 'visible');
  assert.equal(darkSnap.totalCircles, 36);
  assert.ok(darkSnap.activeDots >= 9, 'dark mode active dots painted');
  assert.ok(darkSnap.text.startsWith('循迹整理回复中'), 'running text follows composing: ' + darkSnap.text);
  assert.equal(darkSnap.text.includes('深度求索中'), false, 'running text never contains 深度求索中');
  assert.equal(darkSnap.srText, '循迹整理回复中', 'a11y live region announces composing');

  // Verify live timer updates (upstream clamps 0..1999ms to 1秒 before ticking to 2秒)
  const timerSnap = await until(async () => {
    const snap = await readOrbSnap();
    return snap.text !== darkSnap.text && /^循迹整理回复中，用时\s*\d+/.test(snap.text) ? snap : null;
  }, 'elapsed timer updated from ' + darkSnap.text, 6000, 200);
  assert.match(timerSnap.text, /^循迹整理回复中，用时\s*\d+/, 'elapsed timer shown: ' + timerSnap.text);
  assert.notEqual(timerSnap.text, darkSnap.text, 'elapsed timer updated');

  // Light theme check
  await setTheme('light');
  const lightSnap = await readOrbSnap();
  assert.equal(lightSnap.theme, 'light', 'light theme propagated to conversation frame');
  assert.equal(lightSnap.orbActive, true, 'light mode orb active');
  assert.equal(lightSnap.svgExists, true, 'light mode matrix-orb svg exists');
  assert.equal(lightSnap.svgVisible, true, 'STYLE REGRESSION: light mode matrix-orb svg is not visible');
  assert.ok(lightSnap.svgWidth > 0 && lightSnap.svgHeight > 0, 'STYLE REGRESSION: light mode matrix-orb svg has zero size');
  assert.ok(lightSnap.activeDots >= 9, 'light mode active dots painted');
  assert.notDeepEqual(lightSnap.fills, darkSnap.fills, 'light mode palette differs from dark mode');
  await setTheme('dark');

  // This activity indicator keeps animating under either motion preference.
  await page.emulateMedia({reducedMotion: 'reduce'});
  await delay(150);
  const rm1 = await readOrbSnap();
  await delay(280);
  const rm2 = await readOrbSnap();
  assert.equal(rm1.svgExists, true, 'reduced motion matrix-orb svg exists');
  assert.equal(rm1.svgVisible, true, 'STYLE REGRESSION: reduced motion matrix-orb svg is not visible');
  assert.ok(rm1.svgWidth > 0 && rm1.svgHeight > 0, 'STYLE REGRESSION: reduced motion matrix-orb svg has zero size');
  assert.ok(rm1.activeDots >= 9, 'reduced motion renders painted dots');
  assert.notEqual(rm1.sig, rm2.sig, 'activity animation remains live with reduced motion enabled');

  await page.emulateMedia({reducedMotion: 'no-preference'});
  await delay(260);
  const anim1 = await readOrbSnap();
  await delay(260);
  const anim2 = await readOrbSnap();
  assert.notEqual(anim1.sig, anim2.sig, 'restoring no-preference resumes orb motion');

  // Session navigation drawer + 24x24 icon sprite + running row orb
  await openDrawer(panel);
  const navCheck = await panel.evaluate(async expectedIds => {
    const inspectVisibleBox = el => {
      if (!el || !el.isConnected) return {exists: false, visible: false, width: 0, height: 0};
      let visible = true;
      for (let cur = el; cur && cur !== document.documentElement; cur = cur.parentElement) {
        const cs = getComputedStyle(cur);
        if (cs.display === 'none' || cs.visibility === 'hidden' || Number(cs.opacity) === 0) {
          visible = false;
          break;
        }
      }
      const r = el.getBoundingClientRect();
      return {exists: true, visible: visible && r.width > 0 && r.height > 0, width: r.width, height: r.height};
    };
    const label = document.getElementById('history')?.getAttribute('aria-label') || '';
    const rowOrb = document.querySelector('.nav-working svg[data-ft-matrix-orb]');
    const rowBox = inspectVisibleBox(rowOrb);
    const rowCircles = rowOrb ? [...rowOrb.querySelectorAll('circle')] : [];
    const rowActive = rowCircles.filter(c => Number(c.getAttribute('r')) > 0.5 && Number(c.getAttribute('opacity')) > 0.15).length;
    const raw = await (await fetch('/__agent/ui/navigation/art/icons.svg', {cache: 'no-store'})).text();
    const doc = new DOMParser().parseFromString(raw, 'image/svg+xml');
    const missing = [];
    const badViewBox = [];
    for (const id of expectedIds) {
      const sym = doc.getElementById(id);
      if (!sym) missing.push(id);
      else if (sym.getAttribute('viewBox') !== '0 0 24 24') badViewBox.push(`${id}:${sym.getAttribute('viewBox')}`);
    }
    return {
      label,
      rowOrbWidth: rowOrb?.getAttribute('width') || null,
      rowBox,
      rowCircles: rowCircles.length,
      rowActive,
      missing,
      badViewBox,
    };
  }, NAV_SYMBOLS);
  assert.equal(navCheck.label, '本案工作台');
  assert.equal(navCheck.rowOrbWidth, '16');
  assert.equal(navCheck.rowBox.exists, true, 'running session row matrix-orb svg exists');
  assert.equal(navCheck.rowBox.visible, true, 'STYLE REGRESSION: running session row matrix-orb svg is not visible');
  assert.ok(navCheck.rowBox.width > 0 && navCheck.rowBox.height > 0, 'STYLE REGRESSION: running session row matrix-orb svg has zero size');
  assert.equal(navCheck.rowCircles, 36);
  assert.ok(navCheck.rowActive >= 9, 'running session row renders active matrix orb');
  assert.deepEqual(navCheck.missing, [], 'all navigation symbols present');
  assert.deepEqual(navCheck.badViewBox, [], 'all navigation symbols use 24x24 viewBox');

  // Finish turn 1 cleanly
  await writeFile(gate1Open + '.release', '', {flag: 'wx'});
  const gate1Tool = await waitGate(msg1 + '.tool-result');
  await conv.locator('[data-chat-call-id="todo-' + msg1 + '"] [data-tool="todo_write"] [data-ft-glyph="checklist"]').waitFor({state:'visible'});
  await writeFile(gate1Tool + '.release', '', {flag: 'wx'});
  await until(() => conv.evaluate(() => !document.querySelector('[data-chat-running]')), 'turn 1 ended', 25000);
  await delay(200);

  const watchResult = await conv.evaluate(() => {
    const w = window.__ftIconWatch;
    w.stop();
    return {
      samples: w.samples,
      firstVisibleMs: w.firstVisibleMs,
      whaleViolations: w.whaleViolations,
      blankViolations: w.blankViolations,
      runningTexts: w.runningTexts,
      leftoverOrbs: document.querySelectorAll('[data-ft-orb-active], svg[data-ft-matrix-orb]').length,
    };
  });
  assert.ok(watchResult.samples > 0, 'frame watchdog observed running frames');
  assert.deepEqual(watchResult.whaleViolations, [], 'STYLE REGRESSION: upstream whale appeared on normal path');
  assert.deepEqual(watchResult.blankViolations, [], 'STYLE REGRESSION: blank/unmounted icon appeared on normal path');
  assert.equal(watchResult.leftoverOrbs, 0, 'no leftover orb DOM after turn end');

  // Observe one real Harness turn with controlled pauses. Keeping the drawer
  // docked makes both indicators visible while the composer or question has focus.
  const splitter = page.locator('#agentPreviewSplitter');
  await splitter.press('End');
  const quietPrompt = 'FT-ORB-' + randomBytes(6).toString('hex');
  await composer.click();
  await composer.pressSequentially(quietPrompt);
  await composer.press('Enter');
  const thinkingGate = await waitGate(quietPrompt + '.thinking');
  await openDrawer(panel);
  await conv.evaluate(() => {
    window.__ftStopQuietWatch = window.FundsHarnessEmbed.subscribe(snapshot => {
      const row = snapshot.sessions.find(item => item.id === snapshot.current);
      window.__ftQuietActivity = [snapshot.state?.activity, row?.activity];
    });
  });
  const rowPick = panel.locator('.nav-thread[data-active=true] .nav-thread-pick');
  const rowDots = rowPick.locator('.nav-working circle');
  // Keep references to the real nodes: recreating identical markup on each
  // snapshot used to flash the external SVGs and restart the matrix animation.
  const drawerNodes = await panel.evaluateHandle(() => {
    const row = document.querySelector('.nav-thread[data-active=true]');
    return {row, orb: row.querySelector('svg[data-ft-matrix-orb]'), more: row.querySelector('.nav-ellipsis'),
      newIcon: document.querySelector('.nav-new svg'), searchIcon: document.querySelector('.nav-tools svg')};
  });
  const painted = circles => circles.filter(c => +c.getAttribute('r') > 0.5 && +c.getAttribute('opacity') > 0.15).length;
  const phases = [];
  async function expectActivity(state, density, label) {
    await until(async () => {
      const published = await conv.evaluate(() => window.__ftQuietActivity);
      if (!published.every(a => a?.state === state && a.density === density)) return false;
      const reply = await readOrbSnap();
      return reply.activeDots === density ** 2 && await rowDots.evaluateAll(painted) === Math.min(density, 4) ** 2
        && reply.srText === label && reply.text.startsWith(label + '，用时')
        && await rowPick.getAttribute('aria-description') === label;
    }, state + ' ' + density + ': matching dots, wording and accessible status', 18000);
    assert.equal(await drawerNodes.evaluate(nodes => Object.values(nodes).every(node => node?.isConnected)), true,
      'session row, working orb and navigation controls stay mounted during ' + state);
    phases.push([state, density]);
  }
  async function motionSample() {
    const radii = circles => circles.map(c => c.getAttribute('r') + '/' + c.getAttribute('opacity')).join('|');
    return Promise.all([conv.locator('[data-ft-orb-active] circle').evaluateAll(radii), rowDots.evaluateAll(radii)]);
  }
  try {
    await expectActivity('thinking', 3, '循迹思考中');
    const more = panel.locator('.nav-thread[data-active=true] .nav-ellipsis');
    await more.click();
    await expectActivity('solving', 5, '循迹深度研判中');
    assert.equal(await more.getAttribute('aria-expanded'), 'true', 'stream updates preserve the open menu anchor');
    await panel.locator('.nav-menu:popover-open button:focus').press('Escape');
    assert.equal(await more.evaluate(button => button === document.activeElement), true, 'Escape returns to the original button');
    const moving = await motionSample();
    await delay(320);
    (await motionSample()).forEach((sample, i) => assert.notEqual(sample, moving[i], 'both quiet-turn orbs keep moving'));
    await expectActivity('solving', 6, '循迹深度研判中');
    await page.emulateMedia({reducedMotion: 'reduce'});
    await delay(150);
    const withReduce = await motionSample();
    await delay(320);
    (await motionSample()).forEach((sample, i) => assert.notEqual(sample, withReduce[i], 'both orbs keep moving with reduced motion enabled'));
    await writeFile(thinkingGate + '.release', '', {flag: 'wx'});
    const searchingGate = await waitGate(quietPrompt + '.searching');
    await expectActivity('searching', 4, '循迹检索查证中');
    await writeFile(searchingGate + '.release', '', {flag: 'wx'});
    await expectActivity('waiting', 3, '循迹等待确认');
    const card = conv.locator('[data-question-key]').last();
    await card.getByText('合成选项甲', {exact: true}).click();
    await card.getByRole('button', {name: '提交', exact: true}).click();
    const composingGate = await waitGate(quietPrompt + '.composing');
    await expectActivity('composing', 4, '循迹整理回复中');
    await more.click();
    await writeFile(composingGate + '.release', '', {flag: 'wx'});
    const tail = await waitGate(quietPrompt + '.composing-tail');
    await conv.getByText('已收到合成答复', {exact:true}).first().waitFor({state:'visible'});
    assert.equal(await drawerNodes.evaluate(nodes => Object.values(nodes).every(node => node.isConnected)), true,
      'streamed text preserves the drawer SVGs and their controls');
    assert.equal(await more.getAttribute('aria-expanded'), 'true', 'streamed text preserves the menu anchor');
    await panel.locator('.nav-menu:popover-open button:focus').press('Escape');
    await writeFile(tail + '.release', '', {flag: 'wx'});
    await until(() => conv.evaluate(() => !document.querySelector('[data-chat-running]')), 'turn ended');
  } finally {
    await drawerNodes.dispose();
    await conv.evaluate(() => window.__ftStopQuietWatch());
  }
  await page.emulateMedia({reducedMotion: 'no-preference'});
  await splitter.press('Home');

  // =========================================================================
  // 2. Five preview toolbar icons & dual states + fullscreen React safety
  // =========================================================================
  await page.evaluate(() => document.querySelector('#appRail .op-rail').click());
  await page.waitForSelector('#caseFilesMenu [role=treeitem]', {state: 'attached', timeout: 20000});
  assert.ok(
    await page.evaluate(() => {
      const row = [...document.querySelectorAll('#caseFilesMenu [role=treeitem]')].find(r => r.textContent.trim() === '浏览器');
      row?.click();
      return Boolean(row);
    }),
    '浏览器 entry exists in 本案文件',
  );
  const preview = await until(
    () => page.frames().find(f => f.url().includes('ft-preview') && f.url().includes('browser')),
    'preview browser frame opened',
    30000,
  );
  await preview.locator('input[aria-label="输入 HTTP(S) 地址"]').first().waitFor({timeout: 45000});

  const readPreviewIcons = () => preview.evaluate(() => {
    const inspect = sel => {
      const btn = document.querySelector(sel);
      if (!btn) return null;
      const own = [...btn.querySelectorAll(':scope > svg[data-ft-icon]')];
      const origVisible = [...btn.querySelectorAll('svg:not([data-ft-icon])')].filter(s => getComputedStyle(s).display !== 'none').length;
      return {
        ownCount: own.length,
        iconId: own[0]?.getAttribute('data-ft-icon') || null,
        href: own[0]?.firstElementChild?.getAttribute('href') || null,
        origVisible,
        ariaLabel: btn.getAttribute('aria-label') || '',
        ariaPressed: btn.getAttribute('aria-pressed'),
        mode: btn.getAttribute('data-sidebar-right-mode'),
      };
    };
    return {
      split: inspect('button[data-dockkit-split-button]'),
      fullscreen: inspect('button[data-sidebar-right-mode]'),
      back: inspect('[data-sidebar-right-toggle]'),
      external: inspect('[class*="_toolbar"] form + button, button:has(svg[data-icon="dsw-icon-right-up-outline-regular"])'),
      shield: inspect('[class*="_toolbar"] button[aria-label*="沙箱"][aria-pressed]'),
      addressVisible: Boolean(document.querySelector('input[aria-label="输入 HTTP(S) 地址"]')),
    };
  });

  const prevInitial = await until(async () => {
    const snap = await readPreviewIcons();
    return snap.split?.iconId && snap.fullscreen?.iconId && snap.back?.iconId && snap.external?.iconId && snap.shield?.iconId ? snap : null;
  }, 'all 5 preview toolbar icons swapped', 15000);

  assert.equal(prevInitial.split.iconId, 'i-split');
  assert.equal(prevInitial.fullscreen.iconId, 'i-fullscreen');
  assert.equal(prevInitial.back.iconId, 'i-return-canvas');
  assert.match(prevInitial.back.ariaLabel, /返回/);
  assert.equal(prevInitial.external.iconId, 'i-external');
  assert.equal(prevInitial.shield.iconId, 'i-shield-check');
  for (const key of ['split', 'fullscreen', 'back', 'external', 'shield']) {
    assert.equal(prevInitial[key].ownCount, 1, `${key} renders exactly one host icon`);
    assert.equal(prevInitial[key].origVisible, 0, `${key} hides upstream svg`);
  }

  // Fullscreen round-trip x2 (regression guard against React removeChild / rightbar.session crash)
  const fsBtn = preview.locator('button[data-sidebar-right-mode]').first();
  await fsBtn.click();
  await until(async () => (await readPreviewIcons()).fullscreen?.iconId === 'i-exit-fullscreen', 'fullscreen entered (i-exit-fullscreen)', 10000);
  await fsBtn.click();
  await until(async () => (await readPreviewIcons()).fullscreen?.iconId === 'i-fullscreen', 'fullscreen exited (i-fullscreen)', 10000);
  await fsBtn.click();
  await until(async () => (await readPreviewIcons()).fullscreen?.iconId === 'i-exit-fullscreen', 'fullscreen re-entered', 10000);
  await fsBtn.click();
  await until(async () => (await readPreviewIcons()).fullscreen?.iconId === 'i-fullscreen', 'fullscreen re-exited', 10000);

  // Shield toggle round-trip (i-shield-check <-> i-shield-off)
  const shieldBtn = preview.locator('[class*="_toolbar"] button[aria-label*="沙箱"][aria-pressed]').first();
  await shieldBtn.click();
  await until(async () => (await readPreviewIcons()).shield?.iconId === 'i-shield-off', 'shield toggled to i-shield-off', 10000);
  await shieldBtn.click();
  await until(async () => (await readPreviewIcons()).shield?.iconId === 'i-shield-check', 'shield restored to i-shield-check', 10000);

  const prevAfter = await readPreviewIcons();
  assert.equal(prevAfter.addressVisible, true, 'preview body remains mounted after fullscreen & shield round-trips');

  // Return to canvas via i-return-canvas button
  await preview.locator('[data-sidebar-right-toggle]').first().click();
  await delay(300);

  // =========================================================================
  // 3. Blocked standalone module: navigation, new/switch session,
  //    sending and both FundsTrace indicators must keep working;
  //    a CSS-module rename must never bring back the upstream whale
  // =========================================================================
  blockingOrb = true;
  blockedLog.length = 0;
  await page.evaluate(() => {
    const f = [...document.querySelectorAll('#agentPreviewDock iframe')].find(x => !x.hidden);
    if (!f) throw Error('visible panel iframe missing');
    f.contentWindow.location.reload();
  });
  await delay(600);
  const blocked = await waitPanelAndConv();
  await delay(400);

  const blockedParent = blockedLog.some(item => item.frameUrl.includes('/__agent/ui/'));
  const blockedConv = blockedLog.some(item => /\/__agent\/[0-9a-f-]{36}\//.test(item.frameUrl));
  assert.ok(blockedParent, 'parent panel matrix-orb.js request was blocked');
  assert.ok(blockedConv, 'conversation frame matrix-orb.js request was blocked');

  // Navigation still opens, creates a new session, and switches sessions under block
  await openDrawer(blocked.panel);
  await blocked.panel.locator('#agentNavigation .nav-new').first().click();
  await delay(500);
  await openDrawer(blocked.panel);
  const threads = blocked.panel.locator('#agentNavigation .nav-thread-pick');
  const threadCount = await threads.count();
  assert.ok(threadCount >= 2, `new session created under block (count=${threadCount})`);
  await threads.nth(1).click();
  await delay(300);
  await openDrawer(blocked.panel);
  await threads.nth(0).click();
  await delay(300);

  // Send a message while the standalone asset is blocked.
  const blockedComposer = blocked.conv.locator('[data-conversation-variant=main] [data-composer-input]').first();
  await blockedComposer.click();
  const msg2 = 'FT164-' + randomBytes(6).toString('hex');
  await blockedComposer.pressSequentially(msg2, {delay: 8});
  await blockedComposer.press('Enter');
  const gate2Open = await waitGate(msg2 + '.stream-open');
  await until(() => blocked.conv.evaluate(() => Boolean(document.querySelector('[data-chat-running]:not([data-holding])'))), 'blocked turn running', 20000);
  await openDrawer(blocked.panel);
  await delay(250);

  // Use the original nodes when testing a rename, so a selector miss cannot
  // be mistaken for a hidden whale.
  const indicators = await blocked.conv.evaluateHandle(() => {
    const status = document.querySelector('[data-chat-running]');
    return {status, seat: status.querySelector('[class*="_runningIcon"]'),
      animated: status.querySelector('[class*="_runningWhaleAnimated"]'),
      still: status.querySelector('[class*="_runningWhaleStill"]')};
  });
  const observeRunningIcon = () => indicators.evaluate(({status, seat, animated, still}) => {
    const visible = el => {
      if (!el?.checkVisibility({opacityProperty: true, visibilityProperty: true})) return false;
      const box = el.getBoundingClientRect();
      return box.width > 0 && box.height > 0;
    };
    const svg = seat.querySelector('svg[data-ft-matrix-orb]');
    return {dots: svg?.querySelectorAll('circle').length ?? 0, visible: visible(svg),
      hosts: status.querySelectorAll('[data-ft-matrix-orb-host]').length,
      animated: visible(animated), still: visible(still)};
  });
  const expected = {dots: 36, visible: true, hosts: 1, animated: false, still: false};
  for (const mode of ['no-preference', 'reduce']) {
    await page.emulateMedia({reducedMotion: mode});
    assert.deepEqual(await observeRunningIcon(), expected, 'branded reply under module failure: ' + mode);
    const rowOrb = blocked.panel.locator('.nav-thread[data-active=true] .nav-working svg[data-ft-matrix-orb]');
    assert.ok(await rowOrb.isVisible(), 'branded session row under module failure');
    assert.equal(await rowOrb.locator('circle').count(), 36);
    for (const key of ['animated', 'seat']) {
      const original = await indicators.evaluate((parts, key) => {
        const node = parts[key], original = node.className;
        node.className = 'changed-upstream-class';
        return original;
      }, key);
      await blocked.conv.evaluate(() => new Promise(requestAnimationFrame));
      assert.deepEqual(await observeRunningIcon(), expected, 'upstream renamed ' + key + ' (' + mode + ')');
      await indicators.evaluate((parts, {key, original}) => { parts[key].className = original; }, {key, original});
    }
  }
  blockingOrb = false;
  await indicators.dispose();

  // Finish turn 2 cleanly
  await writeFile(gate2Open + '.release', '', {flag: 'wx'});
  const gate2Tool = await waitGate(msg2 + '.tool-result');
  assert.ok(blockedWorkIcons > 0, 'the independent D icon module was blocked');
  // Bind to this turn's own call: an earlier turn's work row stays mounted but folded.
  await blocked.conv.locator('[data-chat-call-id="todo-' + msg2 + '"] [data-tool="todo_write"] [data-ft-glyph="checklist"]').waitFor({state:'visible'});
  await writeFile(gate2Tool + '.release', '', {flag: 'wx'});
  await until(() => blocked.conv.evaluate(() => !document.querySelector('[data-chat-running]')), 'turn 2 ended', 25000);

  // Both sessions have been opened in this frame. Removing the inactive row
  // must leave the selected session's conversation and composer connected.
  await openDrawer(blocked.panel);
  const selected = await blocked.conv.locator('[data-conversation-region=chat]').first().getAttribute('data-conversation-session');
  const inactive = blocked.panel.locator('.nav-thread[data-active=false]').first();
  const removedKey = await inactive.locator('.nav-thread-pick').getAttribute('data-focus-key');
  await inactive.locator('.nav-ellipsis').click();
  await blocked.panel.locator('.nav-menu:popover-open').getByRole('button', {name:'删除', exact:true}).click();
  await page.locator('dialog.feedback-confirm[open]').getByRole('button', {name:'删除', exact:true}).click();
  await openDrawer(blocked.panel);
  await until(() => blocked.panel.evaluate(key => document.querySelector('.nav-thread[data-active=true]') &&
    !document.querySelector('[data-focus-key="' + CSS.escape(key) + '"]'), removedKey), 'inactive session removed');
  assert.equal(blocked.conv.isDetached(), false, 'removing an inactive session must not remove the shared Harness frame');
  assert.equal(await blocked.conv.locator('[data-conversation-region=chat]').first().getAttribute('data-conversation-session'), selected);
  assert.ok(await blockedComposer.isVisible());
  const removedId = removedKey.slice('thread-'.length);
  await blocked.conv.evaluate(id => window.FundsHarnessEmbed.open(id), selected);
  await blocked.panel.getByRole('button', {name:'视图选项',exact:true}).click();
  await blocked.panel.locator('.nav-menu:popover-open').getByRole('button', {name:'仅已归档',exact:true}).click();
  await blocked.panel.getByText('暂无已归档会话', {exact:true}).waitFor();
  assert.equal(await blocked.panel.evaluate(id => window.agentPreviewPanel.navigation.searchRecords().some(s => s.id === id), removedId), false,
    'a later snapshot must not restore a removed live session to search or archives');

  const reactErrors = consoleErrors.filter(line => /removeChild|rightbar\.session|NotFoundError/i.test(line));
  assert.deepEqual(pageErrors, [], 'zero pageerrors: ' + JSON.stringify(pageErrors));
  assert.deepEqual(reactErrors, [], 'zero React unmount console errors: ' + JSON.stringify(reactErrors));

  console.log(JSON.stringify({
    pass: true,
    normalPath: {
      phases,
      samples: watchResult.samples,
      firstVisibleMs: watchResult.firstVisibleMs,
      whaleViolations: 0,
      blankViolations: 0,
      darkText: darkSnap.text,
      darkOrbBox: {width: darkSnap.svgWidth, height: darkSnap.svgHeight},
      timerUpdatedText: timerSnap.text,
      lightThemeApplied: lightSnap.theme === 'light',
      lightOrbBox: {width: lightSnap.svgWidth, height: lightSnap.svgHeight},
      animatedWithReducedMotion: true,
      reducedMotionOrbBox: {width: rm1.svgWidth, height: rm1.svgHeight},
      navSymbolsChecked: NAV_SYMBOLS.length,
      navRowOrbBox: {width: navCheck.rowBox.width, height: navCheck.rowBox.height},
      previewIcons: ['i-split', 'i-fullscreen/i-exit-fullscreen', 'i-return-canvas', 'i-external', 'i-shield-check/i-shield-off'],
    },
    fallbackPath: {
      blockedParent,
      blockedConv,
      threadCount,
      brandedWhileBlocked: true,
      parentAndChildRenames: true,
    },
    pageErrors: 0,
    reactErrors: 0,
  }));
} finally {
  await app?.close().catch(() => {});
  await rm(gateDir, {recursive: true, force: true});
  await rm(userData, {recursive: true, force: true});
}
