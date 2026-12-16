// Real Electron flow for a possible repeat (E line): one ledger exported twice, 30 rows without
// serials, too few to join. Both numbers stay apart; each node carries the yellow dot after its
// number; the dot (and the node details button) opens a read-only side-by-side whose pairs agree in
// time, side, amount and balance. Synthetic data only. Run:
//   FUNDS_TRACE_PYTHON=<python> node desktop/harness/tests/possible-repeats.mjs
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
const ACCOUNT='6230000000000101', CARD='6222000011110001';
const COUNTERS=['6217000000000009','6217000000000017','6217000000000025','6217000000000033','6217000000000041','6217000000000058'];
const start=Date.UTC(2026,0,2,10,0,7), pad=n=>String(n).padStart(2,'0');
const stamp=ms=>{const d=new Date(ms);return `${d.getUTCFullYear()}-${pad(d.getUTCMonth()+1)}-${pad(d.getUTCDate())} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}:${pad(d.getUTCSeconds())}`;};
const rows=[]; let balance=20000;
for(let n=0;n<30;n++){const m=((n%2)?-1:1)*(37+13*(n%11))+(n%4===0?5:0); balance+=m; rows.push([stamp(start+n*(5*3600+7)*1000),COUNTERS[n%6],m>0?'贷':'借',Math.abs(m).toFixed(2),balance.toFixed(2)]);}
const book=(column,own)=>[`交易时间,${column},本方户名,对方账号,对方户名,借贷标志,交易金额,余额`,...rows.map(r=>`${r[0]},${own},李四,${r[1]},张三,${r[2]},${r[3]},${r[4]}`),''].join('\n');

const gate = await mkdtemp(path.join(tmpdir(), 'ft-possible-repeats-'));
const env = { ...process.env, FT_HARNESS_TEST_GATE: gate }; delete env.ELECTRON_RUN_AS_NODE;
let app;
try {
  app = await electron.launch({ args: [desktop, '--synthetic'], executablePath: process.env.FT_ELECTRON_BINARY || require('electron'), env, timeout: 90000 });
  let page; for (let i = 0; i < 600 && !page; i++) { page = app.context().pages().find(p => /^http:\/\/127\.0\.0\.1:\d+\//.test(p.url())); if (!page) await delay(100); }
  assert.ok(page, 'desktop workbench did not open');
  // Keep the disposable window off the user's screen.
  await (await app.browserWindow(page)).evaluate(win => win.setPosition(-3000, 0));
  page.setDefaultTimeout(30000);
  await page.waitForFunction(() => window.fundsWorkbenchReady);
  await page.locator('#caseSelect').selectOption({ label: '合成演示 · 空白案件' });
  await page.waitForFunction(() => !state.graphLoading);
  const cid = await page.evaluate(() => state.caseId);
  for (const [name, column, own] of [['acc.csv', '本方账号', ACCOUNT], ['card.csv', '本方卡号', CARD]]) {
    const stage = await page.evaluate(async ([cid, name, text]) => {
      const base = `/api/v1/cases/${cid}`, form = new FormData(); form.append('file', new Blob([text], { type: 'text/csv' }), name);
      const view = await (await fetch(base + '/imports/preview', { method: 'POST', body: form })).json();
      const body = { mode: view.mode, mapping: view.mapping, mark_accounts: [] }, ready = view.ready_evidence || view.layout_review;
      if (ready) body.ready_revision = ready.revision;
      const url = `${base}/imports/${view.import_id}`;
      await fetch(url + '/commit', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      for (let i = 0; i < 600; i++) { const job = await (await fetch(url)).json(); if (['done', 'error'].includes(job.stage)) return job.stage; await new Promise(r => setTimeout(r, 100)); }
      return 'timeout';
    }, [cid, name, book(column, own)]);
    assert.equal(stage, 'done', name);
  }
  await page.evaluate(async cid => {
    const ids = (await (await fetch(`/api/flows?case_id=${cid}&size=500&granularity=observations`)).json()).rows.map(r => Number(r.id));
    await fetch('/api/track', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ case_id: cid, flow_ids: ids }) });
  }, cid);
  let marked = [];
  for (let i = 0; i < 60 && marked.length < 2; i++) {
    await page.evaluate(() => refreshAll()); await delay(1000);
    marked = await page.evaluate(() => state.lastGraph.nodes.filter(n => (n.possible_repeats?.accounts || []).length).map(n => n.account).sort());
  }
  assert.deepEqual(marked, [CARD, ACCOUNT].sort(), 'both numbers carry the mark');
  await page.evaluate(id => { state.graph.zoomTo(1.4); state.graph.focusItem(state.graph.findById(id), false); }, ACCOUNT); await delay(600);
  const point = await page.evaluate(id => {
    const shape = state.graph.findById(id).getContainer().get('children').find(s => s.get('name') === 'funds-repeat-dot');
    const b = shape.getCanvasBBox(), c = document.querySelector('#graphContainer canvas').getBoundingClientRect();
    return { x: c.x + (b.minX + b.maxX) / 2, y: c.y + (b.minY + b.maxY) / 2 };
  }, ACCOUNT);
  const check = async () => {
    await page.waitForFunction(() => document.getElementById('repeatCompare').open && !document.getElementById('repeatCompareStatus').textContent);
    return page.evaluate(() => {
      const rows = [...document.querySelectorAll('#repeatCompareBody tbody tr')].map(tr => [...tr.children].map(td => td.textContent.trim()));
      return { rows: rows.length, agree: rows.every(c => c.length === 10 && [0, 1, 2, 3].every(i => c[i] === c[i + 5])),
        buttons: document.querySelectorAll('#repeatCompareBody button').length, basis: document.getElementById('repeatCompareBasis').textContent };
    });
  };
  await page.mouse.click(point.x, point.y);
  let panel = await check();
  assert.deepEqual([panel.rows, panel.agree, panel.buttons], [30, true, 0], 'thirty pairs, alike, nothing to decide');
  assert.match(panel.basis, /30 笔逐笔相同/); assert.match(panel.basis, /各计各的/);
  await page.keyboard.press('Escape'); await page.waitForFunction(() => !document.getElementById('repeatCompare').open);
  // The node details open the same panel from a keyboard-reachable button.
  // Select the node, then 查看详情 opens its details.
  await page.evaluate(id => selectItem(state.graph.findById(id)), ACCOUNT);
  await page.locator('#editorToolbar [data-ribbon-command="inspectSelection"]').first().click();
  await page.locator('#ndPossibleRepeats').waitFor();
  await page.locator('#ndPossibleRepeats').focus(); await page.keyboard.press('Enter');
  panel = await check(); assert.equal(panel.rows, 30);
  await page.keyboard.press('Escape');
  assert.ok(await page.locator('#ndPossibleRepeats').evaluate(button => document.activeElement === button), 'focus returns to the button');
  console.log('Possible repeats passed: two exports, 30 pairs alike in time, side, amount and balance, read only, from the dot and the details');
} finally {
  if (app) await app.close();
  await rm(gate, { recursive: true, force: true });
}
