// Uses the isolated runtime described in agent-narrow.mjs. No commercial
// model or transfer credentials, no external apps and no real case files.
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {mkdir, mkdtemp, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {setTimeout as delay} from 'node:timers/promises';

const require = createRequire(import.meta.url);
const {_electron} = process.env.FT_PLAYWRIGHT_MODULE ? require(process.env.FT_PLAYWRIGHT_MODULE) : await import('playwright-core');
const desktop = fileURLToPath(new URL('../../', import.meta.url));
const root = await mkdtemp(path.join(tmpdir(), 'ft-transfer-'));
const env = {...process.env, FT_HARNESS_TEST_GATE: root};
delete env.ELECTRON_RUN_AS_NODE;
delete env.FT_TRANSFER_UPLOAD_KEY;
let app;
try {
  app = await _electron.launch({args:[desktop,'--synthetic','--agent-workbench','--agent-workbench-acceptance'],
    executablePath:process.env.FT_ELECTRON_BINARY || require('electron'), env, timeout:90000});
  let page;
  for (let i=0;i<600 && !page;i++) {
    page=app.context().pages().find(p=>/^http:\/\/127\.0\.0\.1:\d+\/(?:\?|$)/.test(p.url()));
    if (!page) await delay(100);
  }
  assert(page);
  page.setDefaultTimeout(45000);
  const dock=page.locator('#agentPreviewDock');
  const frame=page.frameLocator('#outputsPage iframe:not([hidden])');
  async function enter() {
    await page.click('#navTransfer');
    await page.waitForSelector('#transferPage:visible');
    assert.equal(await dock.isVisible(),false);
    assert.equal(await page.locator('#agentPreviewReopen').isVisible(),false);
  }
  await enter();
  await page.waitForFunction(()=>document.querySelector('#sendRoute').dataset.route==='offline');
  for (const name of ['First','Second']) {
    const dir=path.join(root,name+' # %');
    await mkdir(dir);
    const file=path.join(dir,'同名.txt');
    await writeFile(file,'transfer '+name);
    await page.setInputFiles('#sendPicker',file);
    await page.click('#sendNow');
    await page.waitForFunction(()=>document.querySelector('#transferPage').dataset.phase==='playing');
    assert.equal(await dock.isVisible(),false);
    await page.click('#sendEnd');
  }
  for (const [index,expected,total] of [[0,'Second',1],[1,'First',2],[0,'Second',2]]) {
    const open=page.locator('#sendHistory .send-open').nth(index);
    await open.focus();
    assert.equal(await open.innerText(),'打开');
    assert.equal(await open.locator('svg').count(),0);
    assert.equal(await open.evaluate(n=>getComputedStyle(n,'::before').content),'none');
    await open.click();
    await frame.locator('[data-textpreview-content]:visible').getByText('transfer '+expected,{exact:true}).first().waitFor();
    const label=frame.locator('[data-textpreview-path]:visible').first();
    assert((await label.innerText()).includes(expected+' # %'));
    assert.equal(await frame.locator('[data-dockkit-tab]').count(),total);
    assert.equal(await frame.locator('[aria-label="重新读取文件"]:visible').count(),1);
    assert.equal(await frame.locator('[aria-label="显示文件树"]:visible').count(),1);
    assert.equal(await frame.locator('[aria-label="更多打开方式"]:visible').count(),1);
    assert.equal(await page.locator('dialog[open]').count(),0);
    assert.equal(await page.getByText('返回文件传输').count(),0);
    assert(await dock.isVisible());
    await enter();
  }
  // A real 5 MiB CSV exceeds the default 250k-cell budget. Opening it
  // must stay on the same native document surface as an ordinary file.
  async function openCSV(name, rate) {
    const csv = path.join(root,name);
    const header = 'observation_day,base,quote,rate\n';
    const line = '2025-12-19,EUR,USD,' + rate + '\n';
    const bytes = 5 * 1024 * 1024;
    const rows = Math.floor((bytes - header.length) / line.length);
    await writeFile(csv,(header + line.repeat(rows)).trimEnd().padEnd(bytes));
    await page.setInputFiles('#sendPicker',csv);
    await page.click('#sendNow');
    await page.waitForFunction(()=>document.querySelector('#transferPage').dataset.phase==='playing');
    await page.click('#sendEnd');
    const csvOpen = page.locator('#sendHistory .send-open').first();
    await csvOpen.focus();
    await csvOpen.click();
    await frame.locator('[data-dockkit-tab][aria-selected=true]').filter({hasText:name}).first().waitFor();
    assert(await dock.isVisible());
    assert.equal(await page.locator('.ft-in-place').count(),0);
    assert.equal(await page.evaluate(()=>typeof window.FundsTransferReader),'undefined');
    return 4 * (1 + rows);
  }
  // Same size, opposite sides of the cell limit. Even a refused preview
  // must keep the original tab and toolbar available.
  assert(await openCSV('too-many.csv','1.1712') > 800000);
  await frame.getByText('此表格超过预览大小限制。',{exact:true}).first().waitFor();
  assert.equal(await frame.locator('[aria-label="更多打开方式"]:visible').count(),1);
  await enter();
  const cells = await openCSV('rates.csv','1.171200');
  assert(cells > 250000 && cells < 800000);
  await frame.locator('[data-excel-preview]:visible').first().waitFor();
  assert.equal(await frame.locator('[data-dockkit-tab]').count(),4);
  assert.equal(await frame.locator('[aria-label="显示文件树"]:visible').count(),1);
  assert.equal(await frame.locator('[aria-label="重新读取文件"]:visible').count(),1);
  await frame.locator('[aria-label="更多打开方式"]:visible').first().click();
  await frame.getByText('显示文件位置',{exact:true}).first().waitFor();
  await page.keyboard.press('Escape');
  await enter();
  console.log('Transfer history used native file controls, kept same-name files distinct and restored the dock.');
} finally {
  await app?.close();
  await rm(root,{recursive:true,force:true});
}
