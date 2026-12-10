// The Agent panel's Harness failing to start leaves the rest of the app working (synthetic data only): with a stage
// that does not verify, the canvas, cases and data service come up, the panel's IPC is never offered, and nothing of
// the Harness keeps running.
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
  // The canvas loads only after the workbench step has finished (here: failed and been set aside).
  assert.equal(new URL(page.url()).pathname, '/', 'the canvas is served by the data service, not an Agent gateway');
  assert.ok(await page.evaluate(() => document.querySelectorAll('#caseSelect option').length) > 0, 'cases still load');
  const handlers = await app.evaluate(({ipcMain}) => {
    if (!(ipcMain._invokeHandlers instanceof Map) || !ipcMain._invokeHandlers.has('funds-trace:harness-settings')) return 'cannot see handlers';
    return ['fundstrace:agent-open', 'fundstrace:agent-tools'].filter(name => ipcMain._invokeHandlers.has(name));
  });
  assert.deepEqual(handlers, [], 'no Agent IPC is offered');
  const pid = app.process().pid;
  const children = execFileSync('ps', ['-axo', 'ppid=,command='], {encoding: 'utf8'}).split('\n').filter(line => line.trim().startsWith(pid + ' ') && /dsh\/lib\/bin\.js/.test(line));
  assert.deepEqual(children, [], 'no Harness process runs');
  console.log('degraded start: canvas and cases available, Agent panel unavailable');
} finally {
  await app?.close().catch(() => {});
  await rm(broken, {recursive: true, force: true});
}
