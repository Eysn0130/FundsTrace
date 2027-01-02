// Windows only: node window.mjs <agent-guard.exe>. The app's Electron keeps its window's storage in a stamped folder:
// written while the stamp is applied, read back after a restart.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { dataGuard } from '../../harness/workbench/data-guard.mjs';

if (process.versions.electron) {
  const { app, BrowserWindow, session } = createRequire(import.meta.url)('electron');
  const { exe, userData, turn } = JSON.parse(process.env.GUARD_WINDOW);
  app.setPath('userData', userData);
  app.on('window-all-closed', () => {});
  // Not awaited here: Electron is ready only once this module has loaded.
  app.whenReady().then(async () => {
  const window = new BrowserWindow({ show: false });
  await window.loadFile(path.join(path.dirname(fileURLToPath(import.meta.url)), 'window.html'));
  const guard = dataGuard({ exe, userData, dataDir: path.join(userData, 'data-v2'), scratch: path.join(userData, 't') });
  await guard.protect();
  const page = text => window.webContents.executeJavaScript(text);
  const before = await page('stored()');
  await page(`store('turn ${turn}')`);
  await session.defaultSession.cookies.set({ url: 'https://example.invalid', name: 'turn', value: String(turn), expirationDate: Date.now() / 1000 + 9999 });
  await session.defaultSession.cookies.flushStore(); session.defaultSession.flushStorageData();
  await new Promise(resolve => setTimeout(resolve, 1500));
  fs.writeFileSync(path.join(userData, 'result-' + turn + '.json'), JSON.stringify({ before, after: await page('stored()') }));
  app.quit();
  }).catch(error => { console.error(error); app.exit(1); });
} else {
  const root = fs.realpathSync.native(fs.mkdtempSync(path.join(process.env.APPDATA, 'FundsTraceWindow'))), userData = path.join(root, 'FundsTrace');
  for (const name of ['data-v2', 't']) fs.mkdirSync(path.join(userData, name), { recursive: true });
  const electron = createRequire(new URL('../../package.json', import.meta.url))('electron');
  for (const turn of [1, 2, 3]) {
    const ran = spawnSync(electron, [fileURLToPath(import.meta.url)], { encoding: 'utf8', timeout: 90000,
      env: { ...process.env, GUARD_WINDOW: JSON.stringify({ exe: path.resolve(process.argv[2]), userData, turn }) } });
    if (ran.status !== 0) console.log(ran.status, ran.error, ran.stdout, ran.stderr);
    const result = JSON.parse(fs.readFileSync(path.join(userData, 'result-' + turn + '.json'), 'utf8'));
    const was = turn === 1 ? null : 'turn ' + (turn - 1), now = 'turn ' + turn;
    assert.deepEqual(result, { before: [was, was], after: [now, now] }, 'turn ' + turn);
  }
  fs.rmSync(root, { recursive: true, force: true, maxRetries: 5 });
  console.log('window test passed');
}
