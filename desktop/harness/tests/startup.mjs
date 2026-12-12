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
      bar: Number.parseFloat(getComputedStyle(document.querySelector('#startup-surface')).getPropertyValue('--progress')) || 0})).catch(() => null);
    if (seen) { if (labels.at(-1) !== seen.label) labels.push(seen.label); bars.push(seen.bar); }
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
  assert.ok(labels.some(label => /^首次启动，正在准备 Agent 组件（只在这一次）\d+%$/.test(label)), 'unpacking shown with its count: ' + labels.join(' | '));
  assert.ok(labels.some(label => label === '正在启动 Agent' || label === '正在打开 Agent 会话' || label === '正在准备 Agent 设置'), 'the Host and Session steps shown: ' + labels.join(' | '));
  for (let i = 1; i < bars.length; i++) assert.ok(bars[i] >= bars[i - 1] - 1e-6, 'the bar never goes back');
  assert.ok(labels.every(label => label && !/undefined|NaN/.test(label)), 'every text is complete: ' + labels.join(' | '));
  console.log('startup: ' + labels.length + ' texts (' + labels.join(' → ') + '), entry with the conversation taking input');
} finally {
  await app?.close().catch(() => {});
}
