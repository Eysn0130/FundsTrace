// A reused Harness tree that fails its background full check after the panel is ready (synthetic, with the unpack
// stand-in harness/tests/unpack-fixture.cjs, mode recheck-fail): the open conversation stays, the app says so once in
// its own notice, and opening another case is refused with the reason.
// Run: FT_HARNESS_STAGE=<stage> FT_HARNESS_NODE=<node> FUNDS_TRACE_PYTHON=<python> node desktop/harness/tests/recheck.mjs
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {setTimeout as delay} from 'node:timers/promises';
import { _electron as electron } from 'playwright-core';

const desktop = fileURLToPath(new URL('../../', import.meta.url));
const env = {...process.env, FT_HARNESS_UNPACK_FIXTURE: 'recheck-fail', FT_HARNESS_UNPACK_FIXTURE_TICK: '100',
  FT_HARNESS_UNPACK_FIXTURE_RECHECK_MS: '30000'};
delete env.ELECTRON_RUN_AS_NODE;
const TITLE = 'Agent 组件校验未通过';
let app;
try {
  app = await electron.launch({args: [desktop, '--synthetic', '--agent-workbench'],
    executablePath: process.env.FT_ELECTRON_BINARY || createRequire(path.join(desktop, 'package.json'))('electron'), env, timeout: 60000});
  let page;
  for (let i = 0; i < 240 && !page; i++) { page = app.context().pages().find(p => /^http:\/\/127\.0\.0\.1:\d+\/\?/.test(p.url())); if (!page) await delay(250); }
  assert.ok(page, 'the canvas opened');
  const liveFrame = () => page.frames().find(frame => /\/__agent\/[0-9a-f-]{36}\/$/.test(frame.url()));
  for (let i = 0; i < 240 && !liveFrame(); i++) await delay(250);
  assert.ok(liveFrame(), 'the conversation started on the ready tree');
  assert.equal((await page.evaluate(() => window.FundsRuntimeState.get())).state, 'ready');
  const notices = () => page.evaluate(title => [...document.querySelectorAll('body *')]
    .filter(node => node.childElementCount === 0 && node.textContent.trim() === title).length, TITLE);
  assert.equal(await notices(), 0, 'nothing is said while the tree is fine');
  // The page reloads after the tree became ready (Main sends only changes): it still learns that it was ready.
  await page.reload();
  for (let i = 0; i < 240 && !liveFrame(); i++) await delay(250);
  assert.ok(liveFrame(), 'the conversation is back after the reload');
  assert.equal((await page.evaluate(() => window.FundsRuntimeState.get())).state, 'ready', 'still ready after the reload');

  // The background check fails: said once, the conversation stays.
  let state;
  for (let i = 0; i < 120; i++) { state = await page.evaluate(() => window.FundsRuntimeState.get()); if (state.state === 'failed') break; await delay(250); }
  assert.deepEqual(state, {state: 'failed', done: 0, total: 0, reason: 'verify_failed'});
  let shown = 0;
  for (let i = 0; i < 40 && !shown; i++) { shown = await notices(); if (!shown) await delay(250); }
  assert.equal(shown, 1, 'the app says it once in its own notice');
  assert.ok(liveFrame(), 'the open conversation stays');
  const composer = liveFrame().locator('[data-conversation-variant=main] [data-composer-input]').first();
  assert.ok(await composer.isVisible(), 'and can still be typed in');

  // Another case is not opened on this tree: its panel gives the reason.
  const caseA = await page.locator('#caseSelect').inputValue();
  const caseB = await page.evaluate(a => [...document.querySelectorAll('#caseSelect option')].map(o => o.value).find(v => /^\d+$/.test(v) && v !== a), caseA);
  assert.ok(caseB, 'a second synthetic case');
  await page.evaluate(v => { const s = document.querySelector('#caseSelect'); s.value = v; s.dispatchEvent(new Event('change', {bubbles: true})); }, caseB);
  let note = '';
  for (let i = 0; i < 120 && !note.includes('组件校验未通过'); i++) {
    note = await page.evaluate(() => [...document.querySelectorAll('#agentPreviewDock iframe')].filter(f => !f.hidden)
      .map(f => f.contentDocument?.querySelector('.harness-preparing')?.textContent || '').join('')).catch(() => '');
    await delay(250);
  }
  assert.match(note, /Agent 暂不可用：组件校验未通过。/, 'the other case gives the reason: ' + note);
  // The notice belongs to the case it was said in (the switch takes it away); it is not said again for this one.
  assert.equal(await notices(), 0, 'not said again on another case');
  console.log('background check failed after ready: said once, the conversation stayed, a new case was refused with the reason');
} finally {
  await app?.close().catch(() => {});
}
