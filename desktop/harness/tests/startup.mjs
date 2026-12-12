// The startup page prepares the Agent before entry (synthetic, with the unpack stand-in harness/tests/unpack-fixture.cjs
// in slow mode, which reports a first start): its text follows the real steps, the bar never goes back, and at entry
// the first window's conversation already takes input, with no preparing note left in the panel.
// Run: FT_HARNESS_STAGE=<stage> FT_HARNESS_NODE=<node> FUNDS_TRACE_PYTHON=<python> node desktop/harness/tests/startup.mjs
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {setTimeout as delay} from 'node:timers/promises';
import { _electron as electron } from 'playwright-core';

const desktop = fileURLToPath(new URL('../../', import.meta.url));
const env = {...process.env, FT_HARNESS_UNPACK_FIXTURE: 'slow', FT_HARNESS_UNPACK_FIXTURE_TICK: '600'};
delete env.ELECTRON_RUN_AS_NODE;
let app;
try {
  app = await electron.launch({args: [desktop, '--synthetic', '--agent-workbench'],
    executablePath: process.env.FT_ELECTRON_BINARY || createRequire(path.join(desktop, 'package.json'))('electron'), env, timeout: 60000});
  const startupPage = () => app.context().pages().find(p => p.url().includes('/startup/index.html'));
  const businessPage = () => app.context().pages().find(p => /^http:\/\/127\.0\.0\.1:\d+\/\?/.test(p.url()));
  for (let i = 0; i < 200 && !startupPage(); i++) await delay(50);
  assert.ok(startupPage(), 'the startup page shows');
  const labels = [], bars = [];
  let entered = null;
  for (let i = 0; i < 2400; i++) {
    const page = startupPage();
    if (!page) { entered = Date.now(); break; }
    const seen = await page.evaluate(() => ({label: document.querySelector('.startup-wait-label')?.textContent || '',
      telemetry:document.querySelector('.startup-wait-telemetry')?.textContent || '',
      bar: Number.parseFloat(getComputedStyle(document.querySelector('#startup-surface')).getPropertyValue('--progress')) || 0})).catch(() => null);
    if (seen) {
      assert.deepEqual(seen.telemetry.match(/\d+%/g), [String(Math.round(seen.bar * 100)).padStart(2, '0') + '%'],
        'one overall percentage, matching the bar: ' + seen.telemetry);
      if (labels.at(-1) !== seen.label) labels.push(seen.label);
      bars.push(seen.bar);
    }
    await delay(100);
  }
  assert.ok(entered, 'the startup page ends');
  // At entry: the conversation already takes input, and the panel shows no preparing note.
  const page = businessPage();
  const chat = page.frames().find(frame => /\/__agent\/[0-9a-f-]{36}\/$/.test(frame.url()));
  assert.ok(chat, 'the conversation page is there at entry');
  const input=chat.locator('[data-conversation-variant=main] [data-composer-input]').first();
  assert.ok(await input.isVisible(), 'and its input shows at entry');
  assert.ok(await input.isEditable(), 'the input is already editable at entry');
  await input.click();
  await page.keyboard.insertText('启动后立即输入');
  assert.equal(await input.innerText(),'启动后立即输入');
  const notes = await page.evaluate(() => [...document.querySelectorAll('#agentPreviewDock iframe')].map(f => f.contentDocument?.querySelector('.harness-preparing')?.textContent || '').join(''));
  assert.equal(notes, '', 'no preparing note in the panel at entry');
  // The text followed the real steps of a first start.
  assert.ok(labels.includes('正在准备智能助手'), 'unpacking stage missing: ' + labels.join(' | '));
  assert.ok(labels.some(label => label === '正在启动智能助手' || label === '正在打开会话' || label === '正在应用设置'), 'the Host and Session steps shown: ' + labels.join(' | '));
  for (let i = 1; i < bars.length; i++) assert.ok(bars[i] >= bars[i - 1] - 1e-6, 'the bar never goes back');
  assert.ok(labels.every(label => label && !/undefined|NaN/.test(label)), 'every text is complete: ' + labels.join(' | '));
  // Cancel before the tools path resolves. A late result cannot revive the
  // cancelled browser, even when its service has already been warmed.
  await page.evaluate(() => {
    const dock = window.agentPreviewDock;
    const original = dock.toolsPath;
    dock.toolsPath = () => new Promise(resolve => {
      window.resumeTools = () => { dock.toolsPath = original; resolve(original()); };
    });
  });
  await page.locator('#appRail .op-rail').click();
  await page.locator('#caseFilesMenu [data-kind="browser"] .cf-label').click();
  const mark = page.locator('.op-loading .ft-loading-mark');
  await mark.waitFor();
  const shape = await mark.evaluate(async node => {
    const style = getComputedStyle(node,'::before');
    const img = new Image();
    img.src = style.maskImage.match(/url\("([^"]+)"\)/)[1];
    await img.decode();
    const rect = node.getBoundingClientRect(), area = node.parentElement.getBoundingClientRect();
    return {width:rect.width, height:rect.height, imageWidth:img.naturalWidth,
      x:Math.round(rect.x + rect.width/2 - area.x - area.width/2),
      y:Math.round(rect.y + rect.height/2 - area.y - area.height/2),
      loop:style.animationIterationCount, reduced:matchMedia('(prefers-reduced-motion:reduce)').matches};
  });
  assert.ok(shape.imageWidth > 0 && shape.width === 44 && shape.height === 44);
  assert.ok(Math.abs(shape.x) <= 1 && Math.abs(shape.y) <= 1);
  if (!shape.reduced) assert.equal(shape.loop,'infinite');
  await page.locator('.op-loading button').click();
  await page.evaluate(async () => {
    window.resumeTools();
    await window.agentPreviewDock.toolsPath();
    await new Promise(requestAnimationFrame);
  });
  assert.equal(await page.locator('.op-tools').getAttribute('src'), null);
  assert.ok(await page.locator('#graphPage').isVisible());
  // Cold menu entry: unlike a reply link there is no destination article
  // to wait for. Sample the actual outer frame, including the plugin boot.
  await page.evaluate(() => {
    const frame = document.querySelector('.op-tools');
    const loading = document.querySelector('.op-loading');
    const stats = window.bootSamples = {loading:0, exposed:0};
    const sample = () => {
      if (loading.checkVisibility() && loading.textContent.includes('循迹') && loading.textContent.includes('浏览器')) stats.loading++;
      if (frame.checkVisibility({visibilityProperty:true}) &&
          !frame.contentDocument?.querySelector('[data-dockkit-host]:not([hidden]) input[aria-label="输入 HTTP(S) 地址"]')) stats.exposed++;
      stats.handle = requestAnimationFrame(sample);
    };
    sample();
  });
  await page.locator('#appRail .op-rail').click();
  await page.locator('#caseFilesMenu [data-kind="browser"] .cf-label').click();
  await page.locator('.op-tools').waitFor({state:'visible'});
  assert.ok(await page.locator('.op-tools').evaluate(frame => {
    const area = frame.parentElement.getBoundingClientRect();
    return Math.abs(frame.clientWidth - area.width) <= 1 && Math.abs(frame.clientHeight - area.height) <= 1;
  }), 'the preview fills the entire left area after the mark disappears');
  const address = page.frameLocator('.op-tools').locator('input[aria-label="输入 HTTP(S) 地址"]:visible').first();
  await address.fill('https://example.invalid/');
  assert.equal(await address.inputValue(), 'https://example.invalid/');
  const samples = await page.evaluate(() => {
    cancelAnimationFrame(window.bootSamples.handle);
    return window.bootSamples;
  });
  assert.ok(samples.loading > 0, 'cold browser displays FundsTrace status');
  assert.equal(samples.exposed, 0, 'an unready preview document was visible');
  assert.equal(await page.locator('.op-loading').isVisible(),false);
  assert.equal(await input.innerText(),'启动后立即输入');
  console.log('browser boot',samples);
  console.log('startup: ' + labels.length + ' texts (' + labels.join(' → ') + '), entry with the conversation taking input');
} finally {
  await app?.close().catch(() => {});
}
