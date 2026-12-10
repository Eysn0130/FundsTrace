// First use of the installed app (synthetic, with the unpack stand-in harness/tests/unpack-fixture.cjs): the canvas
// and panel open at once, the panel shows the Agent's preparation with progress, and the conversation starts when
// the tree is ready. Run: FT_HARNESS_STAGE=<stage> FT_HARNESS_NODE=<node> FUNDS_TRACE_PYTHON=<python> node desktop/harness/tests/preparing.mjs
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {setTimeout as delay} from 'node:timers/promises';
import { _electron as electron } from 'playwright-core';

const desktop = fileURLToPath(new URL('../../', import.meta.url));
const env = {...process.env, FT_HARNESS_UNPACK_FIXTURE: 'slow', FT_HARNESS_UNPACK_FIXTURE_TICK: '1500'};
delete env.ELECTRON_RUN_AS_NODE;
let app;
try {
  app = await electron.launch({args: [desktop, '--synthetic', '--agent-workbench'],
    executablePath: process.env.FT_ELECTRON_BINARY || createRequire(path.join(desktop, 'package.json'))('electron'), env, timeout: 60000});
  let page;
  for (let i = 0; i < 240 && !page; i++) { page = app.context().pages().find(p => /^http:\/\/127\.0\.0\.1:\d+\/\?/.test(p.url())); if (!page) await delay(250); }
  assert.ok(page, 'the canvas opened while the Agent was still preparing');
  // While preparing: switch to another case and back (A→B→A). The window must end bound to A, with A's conversation.
  await page.locator('#caseSelect option').nth(1).waitFor({state: 'attached', timeout: 60000});
  const caseA = await page.locator('#caseSelect').inputValue();
  const caseB = await page.evaluate(a => [...document.querySelectorAll('#caseSelect option')].map(o => o.value).find(v => /^\d+$/.test(v) && v !== a), caseA);
  const choose = value => page.evaluate(v => { const s = document.querySelector('#caseSelect'); s.value = v; s.dispatchEvent(new Event('change', {bubbles: true})); }, value);
  await delay(1500); await choose(caseB); await delay(1500); await choose(caseA);
  assert.equal((await page.evaluate(() => window.FundsRuntimeState.get())).state, 'preparing', 'the switches happened while preparing');
  const notes = new Set();
  let live = false;
  for (let i = 0; i < 240 && !live; i++) {
    const chat = page.frames().find(frame => frame.url().includes('/__agent/ui/index.html'));
    const note = chat ? await chat.evaluate(() => document.querySelector('.harness-preparing')?.textContent || '').catch(() => '') : '';
    if (note) notes.add(note);
    live = page.frames().some(frame => /\/__agent\/[0-9a-f-]{36}\/$/.test(frame.url())) && !note;
    await delay(250);
  }
  assert.ok([...notes].some(note => /Agent 组件准备中… \d+%/.test(note)), 'progress was shown: ' + [...notes].join(' | '));
  assert.ok(live, 'the conversation started once ready');
  const shown = await page.evaluate(() => { const f = [...document.querySelectorAll('#agentPreviewDock iframe')].find(x => !x.hidden); return f && {caseId: f.dataset.caseId, live: Boolean(f.contentDocument?.querySelector('iframe.harness-live')?.src)}; });
  assert.deepEqual(shown, {caseId: caseA, live: true}, 'the visible panel is case A with its conversation');
  // One binding for the window: the dock's path is the one the conversation frame loaded, so no second open.
  const paths = await page.evaluate(async () => {
    const f = [...document.querySelectorAll('#agentPreviewDock iframe')].find(x => !x.hidden);
    return {dock: await window.agentPreviewDock.harnessPath(), live: new URL(f.contentDocument.querySelector('iframe.harness-live').src).pathname};
  });
  assert.ok(paths.live.startsWith(paths.dock), 'the conversation uses the window\'s one binding: ' + JSON.stringify(paths));
  const listed = await page.evaluate(async () => (await fetch('/__agent/outputs/list', {cache: 'no-store'})).status);
  assert.equal(listed, 200, 'the window is bound (its case files list)');
  assert.deepEqual(await page.evaluate(() => window.FundsRuntimeState.get()), {state: 'ready', done: 40, total: 40});
  console.log('first use: progress shown (' + notes.size + ' steps), then the conversation started');
} finally {
  await app?.close().catch(() => {});
}
