// Tab drags in the file area (synthetic files): the motion layer (embed client.js tabMotion) only draws. Each scenario
// runs twice, with the layer and with reduced motion (upstream's own drag), and every drop must end the same way.
// With the layer: a tab lifted and let go in place stays; within its row it lands where the gap was shown; in another
// pane's row upstream's caret stays visible and no tab is pushed out of sight; nothing is left behind.
// Run: FT_HARNESS_STAGE=<stage> FT_HARNESS_NODE=<node> FUNDS_TRACE_PYTHON=<python> node desktop/harness/tests/tabs.mjs
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {readdir, writeFile} from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {setTimeout as delay} from 'node:timers/promises';
import { _electron as electron } from 'playwright-core';

const desktop = fileURLToPath(new URL('../../', import.meta.url));
const env = {...process.env};
delete env.ELECTRON_RUN_AS_NODE;
const NAMES = ['甲.md', '乙.md', '丙.md', '丁.md'];

async function scenario(reduced) {
  const app = await electron.launch({args: [desktop, '--synthetic', '--agent-workbench'],
    executablePath: process.env.FT_ELECTRON_BINARY || createRequire(path.join(desktop, 'package.json'))('electron'), env, timeout: 60000});
  const log = [], problems = [];
  try {
    let page;
    for (let i = 0; i < 360 && !page; i++) { page = app.context().pages().find(p => /^http:\/\/127\.0\.0\.1:\d+\/\?/.test(p.url())); if (!page) await delay(250); }
    assert.ok(page, 'the canvas opened');
    const native=await app.evaluate(({BrowserWindow},url)=>{
      const win=BrowserWindow.getAllWindows().find(w=>w.contentView.children.some(v=>v.webContents?.getURL()===url));
      const view=win.contentView.children.find(v=>v.webContents?.getURL()===url);
      return {size:win.getContentSize(),bounds:view.getBounds(),zoom:view.webContents.getZoomFactor()};
    },page.url());
    const viewport=await page.evaluate(()=>[innerWidth,innerHeight]);
    assert.equal(native.bounds.width,native.size[0]);
    assert.equal(native.bounds.y+native.bounds.height,native.size[1]);
    assert.deepEqual(viewport.map(n=>Math.round(n*native.zoom)),[native.bounds.width,native.bounds.height]);
    if (reduced) await page.emulateMedia({reducedMotion: 'reduce'});
    for (let i = 0; i < 120 && !page.frames().some(f => /\/__agent\/[0-9a-f-]{36}\/$/.test(f.url())); i++) await delay(500);
    // Each launch has a fresh synthetic home, even with other Electron tests running.
    const root=path.dirname(await app.evaluate(({app})=>app.getPath('userData')));
    const cases=(await readdir(root)).filter(name=>name.startsWith('agent-case-'));
    assert.equal(cases.length,1);
    const work=path.join(root,cases[0],'workspace');
    for (const name of NAMES) await writeFile(path.join(work, name), '# ' + name + '\n\n合成内容。\n');
    await page.evaluate(() => window.FundsAgentOutputs.refresh(true)); await delay(1500);
    for (const name of NAMES) { await page.evaluate(n => window.FundsAgentOutputs.openTarget({address: 'dsh-resource://file/session/x/' + encodeURIComponent(n)}), name); await delay(2000); }
    const frame = () => page.frames().find(f => f.url().includes('ft-preview'));
    const offset = async () => (await frame().frameElement()).boundingBox();
    const rows = async () => {
      const b = await offset();
      return (await frame().evaluate(() => [...document.querySelectorAll('[data-dockkit-strip-tabs]')].map(strip =>
        [...strip.querySelectorAll(':scope > [data-dockkit-tab]')].map(c => { const r = c.getBoundingClientRect(); return {x: r.x, y: r.y, w: r.width, h: r.height, t: c.textContent.trim().slice(0, 4)}; }))))
        .map(tabs => tabs.map(t => ({...t, x: t.x + b.x, y: t.y + b.y})));
    };
    const order = async () => (await rows()).map(tabs => tabs.map(t => t.t).join(' ')).sort().join(' | ');
    // Press clear of the close button, move in steps (through any waypoints), hold, look, let go.
    async function drag(tab, fx, toX, toY, steps, look, via = []) {
      const sx = tab.x + (tab.w - 28) * fx, sy = tab.y + tab.h / 2;
      await page.mouse.move(sx, sy); await page.mouse.down(); await delay(120);
      let x = sx, y = sy;
      for (const [px, py] of [...via, [toX, toY]]) {
        for (let i = 1; i <= steps; i++) { await page.mouse.move(x + (px - x) * i / steps, y + (py - y) * i / steps); await delay(16); }
        x = px; y = py; await delay(120);
      }
      await delay(350);
      const seen = look ? await look() : null;
      await page.mouse.up(); await delay(900);
      log.push(await order());
      return seen;
    }
    const held = () => frame().evaluate(() => {
      const strip = document.querySelector('[data-ft-tab-strip]');
      const rowsNow = [...document.querySelectorAll('[data-dockkit-strip-tabs]')].map(row => {
        const box = row.getBoundingClientRect(), caret = row.querySelector('[data-dockkit-caret]');
        return {own: row === strip, caret: caret ? getComputedStyle(caret, '::before').opacity : null,
          scrollable: row.scrollWidth > row.clientWidth + 1,
          hidden: [...row.querySelectorAll(':scope > [data-dockkit-tab]')].filter(c => getComputedStyle(c).opacity !== '0'
            && (c.getBoundingClientRect().right > box.right + 1 || c.getBoundingClientRect().left < box.left - 1)).length};
      });
      if (!strip) return {rows: rowsNow, gap: null};
      // The tabs by drawn position, and where the gap is (the lifted tab is not drawn).
      const drawn = [...strip.querySelectorAll(':scope > [data-dockkit-tab]')].filter(c => !c.hasAttribute('data-ft-tab-lifted'))
        .map(c => ({t: c.textContent.trim().slice(0, 4), x: c.getBoundingClientRect().left})).sort((a, b) => a.x - b.x);
      const lifted = strip.querySelector('[data-ft-tab-lifted]'), liftedBox = lifted.getBoundingClientRect();
      const tabsAll = [...strip.querySelectorAll(':scope > [data-dockkit-tab]')];
      const caret = strip.querySelector(':scope > [data-dockkit-caret]');
      const at = caret ? tabsAll.filter(c => c !== lifted && (c.compareDocumentPosition(caret) & Node.DOCUMENT_POSITION_FOLLOWING)).length
        : drawn.filter(t => t.x < liftedBox.left).length;
      return {rows: rowsNow, gap: [...drawn.slice(0, at).map(t => t.t), lifted.textContent.trim().slice(0, 4), ...drawn.slice(at).map(t => t.t)].join(' ')};
    });
    const expect = (ok, message) => { if (!ok) problems.push(message); };
    log.push(await order());
    // In place: lifted on its right part or its left part and let go without going anywhere.
    let r = (await rows())[0];
    await drag(r[1], 0.95, r[1].x + (r[1].w - 28) * 0.95 + 6, r[1].y + r[1].h / 2, 6);
    r = (await rows())[0];
    await drag(r[2], 0.1, r[2].x + (r[2].w - 28) * 0.1 - 6, r[2].y + r[2].h / 2, 6);
    expect(log.at(-1) === log[0], 'lifting and letting go in place moved a tab: ' + log.at(-1));
    // Past a neighbour's middle and back to where it was pressed, both ways, pressed on either half: stays.
    for (const [index, fx, toward] of [[2, 0.1, -1], [0, 0.95, 1], [1, 0.95, -1], [1, 0.1, 1]]) {
      r = (await rows())[0];
      const tab = r[index], neighbour = r[index + toward], sx = tab.x + (tab.w - 28) * fx, sy = tab.y + tab.h / 2;
      const past = neighbour.x + neighbour.w * (toward < 0 ? 0.25 : 0.75);
      await drag(tab, fx, sx, sy, 20, null, [[past, sy]]);
      expect(log.at(-1) === log[0], `there and back (tab ${index}, pressed at ${fx}, toward ${toward}) moved a tab: ` + log.at(-1));
    }
    // Within the row: lands where the gap was.
    for (const [from, toward] of [[0, 2.6], [3, 0.3], [1, 3.9], [2, 1.2]]) {
      r = (await rows())[0];
      const seen = await drag(r[from], 0.5, r[0].x + r[0].w * toward, r[0].y + r[0].h / 2, 30, held);
      if (!reduced) expect(seen.gap === log.at(-1), `gap ${seen.gap} but landed ${log.at(-1)}`);
    }
    // Split: the last tab to the right edge of the file area.
    r = (await rows())[0];
    const area = await offset();
    await drag(r[3], 0.5, area.x + area.width - 30, area.y + area.height * 0.55, 40);
    const across = async (pickTarget, label) => {
      const all = await rows();
      if (all.length < 2) { problems.push('two panes expected before ' + label + ': ' + log.at(-1)); return; }
      const [source, target] = [...all].sort((a, b) => b.length - a.length);
      const seen = await drag(source[0], 0.5, ...pickTarget(target), 40, held);
      if (!reduced) {
        const other = seen.rows.filter(row => !row.own);
        expect(other.some(row => row.caret !== null && row.caret !== '0'), label + ': no drop indication in the other row ' + JSON.stringify(seen.rows));
        // The other row is left as upstream lays it out (no tab pushed out, no scrolling); the own row only closes.
        expect(other.every(row => row.hidden === 0 && !row.scrollable), label + ': a tab pushed out of sight ' + JSON.stringify(seen.rows));
        expect(seen.rows.every(row => row.hidden === 0), label + ': a tab outside its row ' + JSON.stringify(seen.rows));
      }
    };
    await across(t => [t.at(-1).x + t.at(-1).w + 12, t[0].y + t[0].h / 2], 'other row, end');
    await across(t => [t.length > 1 ? (t[0].x + t[0].w + t[1].x) / 2 : t[0].x + t[0].w * 0.75, t[0].y + t[0].h / 2], 'other row, middle');
    await across(t => [t[0].x + 4, t[0].y + t[0].h / 2], 'other row, start');
    const left = await frame().evaluate(() => ({marks: document.querySelectorAll('[data-ft-tab-shift],[data-ft-tab-strip],[data-ft-tab-lifted],[data-ft-tab-landing]').length,
      copies: document.querySelectorAll('.ft-tab-ghost').length, dragging: document.documentElement.hasAttribute('data-ft-tab-drag'),
      moved: [...document.querySelectorAll('[data-dockkit-tab]')].filter(c => c.style.transform).length}));
    expect(left.marks === 0 && left.copies === 0 && !left.dragging && left.moved === 0, 'left behind: ' + JSON.stringify(left));
    return {log, problems};
  } finally {
    await app.close().catch(() => {});
  }
}

const motion = await scenario(false), plain = await scenario(true);
assert.deepEqual(motion.problems, []);
assert.deepEqual(motion.log, plain.log, 'every drop ends as upstream alone would end it');
assert.deepEqual(plain.problems, []);
console.log('tab drags: ' + motion.log.length + ' orders identical with and without the motion layer; in place, gap, other rows and clean-up hold');
