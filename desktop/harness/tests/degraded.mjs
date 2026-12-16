// The Agent panel's Harness failing to start leaves the rest of the app working (synthetic data only): with a stage
// that does not verify, the canvas, cases and data service come up, the panel reports the Agent unavailable with its
// reason (no path), opening a case conversation answers at once instead of waiting, and nothing of the Harness runs.
// Run: FT_HARNESS_NODE=<node 24.22.3> FUNDS_TRACE_PYTHON=<python> node desktop/harness/tests/degraded.mjs
import assert from 'node:assert/strict';
import {mkdtemp, rm} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {setTimeout as delay} from 'node:timers/promises';
import {execFileSync} from 'node:child_process';
import { _electron as electron } from 'playwright-core';

const desktop = fileURLToPath(new URL('../../', import.meta.url));
const broken = await mkdtemp(path.join(tmpdir(), 'fundstrace-broken-stage-'));
const env = {...process.env, FT_HARNESS_STAGE: broken};
delete env.ELECTRON_RUN_AS_NODE;
let app;
try {
  app = await electron.launch({args: [desktop, '--synthetic', '--agent-workbench'],
    executablePath: process.env.FT_ELECTRON_BINARY || createRequire(path.join(desktop, 'package.json'))('electron'), env, timeout: 60000});
  let page;
  for (let i = 0; i < 240 && !page; i++) { page = app.context().pages().find(p => /^http:\/\/127\.0\.0\.1:\d+\/\?/.test(p.url())); if (!page) await delay(250); }
  assert.ok(page, 'the canvas opened');
  await page.locator('#caseSelect option').first().waitFor({state: 'attached', timeout: 60000});
  let state;
  for (let i = 0; i < 80; i++) { state = await page.evaluate(() => window.FundsRuntimeState.get()); if (state.state === 'failed') break; await delay(250); }
  assert.deepEqual(state, {state: 'failed', reason: 'harness_start_failed'}, 'the panel learns why, without a path');
  const opened = await page.evaluate(() => window.FundsAgentWorkbench.open('1').then(() => 'opened', error => error.message));
  assert.match(opened, /UNAVAILABLE/, 'opening answers at once, as unavailable');
  let note = '';
  for (let i = 0; i < 80 && !note.includes('不可用'); i++) {
    const chat = page.frames().find(frame => frame.url().includes('/__agent/ui/index.html'));
    note = chat ? await chat.evaluate(() => document.querySelector('.harness-preparing')?.textContent || '').catch(() => '') : '';
    await delay(250);
  }
  assert.match(note, /Agent 暂不可用：Agent 组件未能启动/, 'the panel says why');
  // Text written now is kept, and the panel does not promise to put it anywhere.
  const panel = page.frames().find(frame => frame.url().includes('/__agent/ui/index.html'));
  await panel.locator('#draft').click();
  await panel.locator('#draft').pressSequentially('不可用时写下的合成文字', {delay: 10});
  await panel.locator('#draft').press('Enter');
  await delay(300);
  assert.deepEqual(await panel.evaluate(() => ({draft: document.querySelector('#draft').value,
    said: document.querySelector('#commandState:not([hidden]) span')?.textContent || ''})),
  {draft: '不可用时写下的合成文字', said: 'Agent 暂不可用，这段话已保留'}, 'kept, and said so');
  const pid = app.process().pid;
  const children = execFileSync('ps', ['-axo', 'ppid=,command='], {encoding: 'utf8'}).split('\n').filter(line => line.trim().startsWith(pid + ' ') && /dsh\/lib\/bin\.js/.test(line));
  assert.deepEqual(children, [], 'no Harness process runs');
  console.log('degraded start: canvas and cases available, Agent panel unavailable');
} finally {
  await app?.close().catch(() => {});
  await rm(broken, {recursive: true, force: true});
}
