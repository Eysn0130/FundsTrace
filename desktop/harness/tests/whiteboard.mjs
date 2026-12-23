// Real browser check of 白板 (JSON Canvas) on its own: the board from src/ runs in Chromium against an in-memory file,
// with what upstream's document tab does to a board when its file changes: as upstream 0.2.3-alpha.4 does it (the body
// is dropped at every new version of the file and built again from a read that was sent before the board's parting
// save), and three simpler ways. Synthetic content only. Run, after
// `npm ci --ignore-scripts` in desktop/harness/client/canvas:
//   [FT_PLAYWRIGHT_MODULE=<playwright>] node desktop/harness/tests/whiteboard.mjs
// Checks: a line's arrow points the way it was dragged, from and to each side; undo and redo keep working after
// saves and reach the file, also clicked in a row and across leaving the tab; a change made elsewhere shows, becomes
// an undo step, and wins over an unsaved edit, also one made the moment the board is opened again.
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { mkdtemp, rm, writeFile, readFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const { chromium } = process.env.FT_PLAYWRIGHT_MODULE ? require(process.env.FT_PLAYWRIGHT_MODULE) : await import('playwright-core');
const canvas = fileURLToPath(new URL('../client/canvas/', import.meta.url));
const { build } = createRequire(path.join(canvas, 'package.json'))('esbuild');
const work = await mkdtemp(path.join(tmpdir(), 'ft-whiteboard-'));

// The page: the board's body as upstream mounts it, a file held in memory, and switches for what upstream does after a save.
await writeFile(path.join(work, 'entry.jsx'), `
import React, {useState} from 'react';
import {createRoot} from 'react-dom/client';
import {makeBody} from ${JSON.stringify(path.join(canvas, 'src', 'index.jsx'))};
const file = {text: window.__initial, n: 0};
const hash = () => 'h' + file.n;
window.__file = file;
const host = {
  async save(id, text, base) {
    if (base !== hash()) return {saved: false, conflict: true};
    file.text = text; file.n++; window.__afterSave?.();
    return {saved: true, hash: hash()};
  },
  async read(id, known) { return known === hash() ? {hash: hash()} : {hash: hash(), text: file.text}; },
  openFile() {}, openLink() {},
};
window.__elsewhere = text => { file.text = text; file.n++; };
const Body = makeBody(host);
function App() {
  const whole = () => ({kind: 'text', eof: true, text: file.text});
  const [content, setContent] = useState(whole);
  const [built, setBuilt] = useState(0);
  const [mounted, setMounted] = useState(true);
  // As upstream does it: a watcher sees the file's new version, the read for it goes out, the body is dropped (its
  // parting save lands after that read), and the body is built again from what was read. The tab keeps that content.
  window.__real = () => {
    let seen = file.n;
    const reload = () => { seen = file.n; const read = whole(); window.__kept = read; setMounted(false); setTimeout(() => { setContent(read); setMounted(true); }, 20); };
    setInterval(() => { if (file.n !== seen && !window.__left) reload(); }, 20);
    window.__kept = whole();
    window.__leave = () => { window.__left = true; setMounted(false); };
    window.__back = () => { window.__left = false; setContent(window.__kept); setMounted(true); };
  };
  // Upstream re-reads the document after a save: the content is away for a moment, then whole again.
  window.__reread = () => { setContent(null); setTimeout(() => setContent(whole()), 150); };
  // Or it builds the tab's body anew from the file.
  window.__rebuild = () => { setContent(whole()); setBuilt(count => count + 1); };
  return <div style={{position: 'fixed', inset: 0}}>{mounted && <Body key={built} content={content} resourceAddress="dsh-resource://file/session/synthetic/board.canvas" />}</div>;
}
createRoot(document.getElementById('root')).render(<App />);
`);
await build({ entryPoints: [path.join(work, 'entry.jsx')], bundle: true, outfile: path.join(work, 'page.js'), format: 'iife', platform: 'browser',
  jsx: 'automatic', loader: { '.css': 'text' }, define: { 'process.env.NODE_ENV': '"production"' }, nodePaths: [path.join(canvas, 'node_modules')], logLevel: 'error' });
const script = await readFile(path.join(work, 'page.js'), 'utf8');

const card = (id, x, y) => ({ id, type: 'text', x, y, width: 200, height: 80, text: id });
const browser = await chromium.launch(process.env.FT_CHROMIUM_BINARY ? { executablePath: process.env.FT_CHROMIUM_BINARY } : {});
async function open(doc, afterSave) {
  const page = await browser.newPage({ viewport: { width: 1200, height: 800 } });
  const errors = []; page.on('pageerror', error => errors.push(error.message));
  await page.setContent('<div id="root"></div>');
  await page.evaluate(([text, after]) => { window.__initial = text; if (after && after !== '__real') window.__afterSave = () => window[after](); }, [JSON.stringify(doc), afterSave]);
  await page.addScriptTag({ content: script });
  if (afterSave === '__real') await page.evaluate(() => window.__real());
  await page.locator('.react-flow__node').first().waitFor();
  const saved = () => page.evaluate(() => JSON.parse(window.__file.text));
  // Everything shown has reached the file: nothing waits, and the board says so.
  // The board is up, says so, and shows as many cards as the file holds, for a while.
  const settled = async (orRefused = false) => {
    await page.waitForTimeout(700);
    for (let calm = 0, tries = 0; calm < 6; tries++) {
      assert.ok(tries < 200, 'the board did not settle: ' + await page.evaluate(() => [document.querySelector('.ftc-state')?.textContent, document.querySelectorAll('.react-flow__node').length, JSON.parse(window.__file.text).nodes.length].join(' / ')));
      calm = await page.evaluate(refused => (document.querySelector('.ftc-state')?.textContent === '已保存' || refused && /已在别处改动/.test(document.querySelector('.ftc-state')?.textContent || ''))
        && document.querySelectorAll('.react-flow__node').length === JSON.parse(window.__file.text).nodes.length, orRefused) ? calm + 1 : 0;
      await page.waitForTimeout(50);
    }
  };
  return { page, errors, saved, settled, shown: () => page.locator('.react-flow__node').count() };
}

try {
  // ---- A line's arrow points the way it was dragged --------------------------------------------------------------
  {
    const board = await open({ nodes: [card('甲', 0, 0), card('乙', 0, 300), card('丙', 400, 150), card('丁', -400, 150)], edges: [] });
    const { page } = board;
    const dot = async (id, side) => {
      const box = await page.locator(`.react-flow__node[data-id="${id}"] .react-flow__handle-${side}`).first().boundingBox();
      return { x: box.x + box.width / 2, y: box.y + box.height / 2 };
    };
    const drags = [['乙', 'top', '甲', 'bottom'], ['甲', 'bottom', '乙', 'top'], ['甲', 'right', '丙', 'left'], ['丙', 'left', '甲', 'right'],
      ['丙', 'bottom', '乙', 'right'], ['丁', 'right', '甲', 'left'], ['乙', 'left', '丁', 'bottom'], ['丁', 'top', '丙', 'top']];
    for (const [from, fromSide, to, toSide] of drags) {
      await page.locator(`.react-flow__node[data-id="${from}"]`).hover();
      const start = await dot(from, fromSide), end = await dot(to, toSide);
      await page.mouse.move(start.x, start.y); await page.mouse.down();
      await page.mouse.move((start.x + end.x) / 2, (start.y + end.y) / 2, { steps: 5 }); await page.mouse.move(end.x, end.y, { steps: 5 });
      await page.mouse.up(); await board.settled();
    }
    assert.deepEqual((await board.saved()).edges.map(edge => [edge.fromNode, edge.fromSide, edge.toNode, edge.toSide]), drags);
    assert.equal(await page.locator('.react-flow__edge path[marker-end]').count(), drags.length, 'every line carries its arrow at the end it was dragged to');
    assert.deepEqual(board.errors, []);
    await page.close();
  }

  // ---- Undo and redo after saves, whatever upstream does with the tab after each one ------------------------------
  for (const afterSave of ['__real', null, '__reread', '__rebuild']) {
    const board = await open({ nodes: [card('甲', 0, 0)], edges: [] }, afterSave);
    const { page } = board, label = afterSave || 'kept';
    const press = async name => { await page.getByRole('button', { name, exact: true }).click(); await board.settled(); };
    const both = async () => [await board.shown(), (await board.saved()).nodes.length];
    for (let count = 2; count <= 4; count++) { await press('文字卡'); assert.deepEqual(await both(), [count, count], label); }
    for (const count of [3, 2, 1]) { await press('撤销'); assert.deepEqual(await both(), [count, count], label + ': undo shows and saves'); }
    await press('撤销'); assert.deepEqual(await both(), [1, 1], label + ': nothing earlier to undo');
    for (const count of [2, 3]) { await press('重做'); assert.deepEqual(await both(), [count, count], label + ': redo shows and saves'); }
    await press('文字卡'); assert.deepEqual(await both(), [4, 4], label);
    await press('重做'); assert.deepEqual(await both(), [4, 4], label + ': a new step ends what could be redone');

    // Changed elsewhere while nothing waits here: it shows, and undoing returns to what this board had.
    await page.evaluate(([extra]) => { const doc = JSON.parse(window.__file.text); doc.nodes.push(extra); window.__elsewhere(JSON.stringify(doc)); }, [card('别处', 600, 600)]);
    await page.waitForFunction(() => document.querySelectorAll('.react-flow__node').length === 5, null, { timeout: 8000 });
    await press('撤销'); assert.deepEqual(await both(), [4, 4], label + ': the change from elsewhere is one undo step');
    await press('重做'); assert.deepEqual(await both(), [5, 5], label);

    // Changed elsewhere at the same moment as an edit here: the file's content wins, the edit is not written over it.
    await page.evaluate(([extra]) => { const doc = JSON.parse(window.__file.text); doc.nodes.push(extra); window.__elsewhere(JSON.stringify(doc)); }, [card('同时', 900, 600)]);
    await page.getByRole('button', { name: '文字卡', exact: true }).click();
    // Upstream's own reload can bring the other content in before the edit is written; then both are kept. Otherwise
    // the board says the edit was not saved.
    if (afterSave === '__real') await board.settled(true);
    else await page.waitForFunction(() => /已在别处改动/.test(document.querySelector('.ftc-state')?.textContent || ''), null, { timeout: 8000 });
    const kept = await board.saved();
    assert.deepEqual(kept.nodes.map(node => node.id).filter(id => id === '别处' || id === '同时'), ['别处', '同时'], label + ': the file keeps what was written elsewhere');
    assert.equal(await board.shown(), kept.nodes.length, label + ': and the board shows it');
    if (afterSave !== '__real') assert.equal(kept.nodes.length, 6, label);
    assert.deepEqual(board.errors, [], label);
    await page.close();
  }
  // ---- As upstream does it: undo clicked in a row, across leaving the tab, and an edit on a board just opened again -----
  for (const gap of [505, 520, 560, 150]) {
    const board = await open({ nodes: [card('甲', 0, 0)], edges: [] }, '__real');
    const { page } = board, click = name => page.getByRole('button', { name, exact: true }).click();
    const both = async () => [await board.shown(), (await board.saved()).nodes.length];
    for (let count = 2; count <= 6; count++) { await click('文字卡'); await board.settled(); }
    // Each click can land while the last step is being saved or the body is being built again.
    for (let times = 0; times < 4; times++) { await click('撤销'); await page.waitForTimeout(gap); }
    await board.settled(); assert.deepEqual(await both(), [2, 2], `four undos ${gap}ms apart`);
    await click('撤销'); await board.settled(); assert.deepEqual(await both(), [1, 1], `a fifth undo, ${gap}ms`);
    for (let times = 0; times < 3; times++) { await click('重做'); await page.waitForTimeout(gap); }
    await board.settled(); assert.deepEqual(await both(), [4, 4], `three redos ${gap}ms apart`);
    assert.deepEqual(board.errors, []);
    await page.close();
  }
  {
    const board = await open({ nodes: [card('甲', 0, 0)], edges: [] }, '__real');
    const { page } = board, click = name => page.getByRole('button', { name, exact: true }).click();
    const both = async () => [await board.shown(), (await board.saved()).nodes.length];
    for (let count = 2; count <= 5; count++) { await click('文字卡'); await board.settled(); }
    // Undo, and leave the tab before the step is saved; the tab comes back with the content it had kept.
    await click('撤销'); await page.waitForTimeout(100);
    await page.evaluate(() => window.__leave()); await page.waitForTimeout(300); await page.evaluate(() => window.__back());
    await board.settled(); assert.deepEqual(await both(), [4, 4], 'the undo made before leaving holds');
    await click('重做'); await board.settled(); assert.deepEqual(await both(), [5, 5], 'and can be redone');
    await click('撤销'); await board.settled(); await click('撤销'); await board.settled(); assert.deepEqual(await both(), [3, 3]);

    // Changed elsewhere while the tab is away; back on the kept content, an edit made at once must not write over it.
    await page.evaluate(() => window.__leave());
    await page.evaluate(([extra]) => { const doc = JSON.parse(window.__file.text); doc.nodes.push(extra); window.__elsewhere(JSON.stringify(doc)); }, [card('离开时', 600, 600)]);
    await page.evaluate(() => window.__back());
    await page.locator('.react-flow__node').first().waitFor();
    await click('文字卡');
    await board.settled();
    const kept = await board.saved();
    assert.ok(kept.nodes.some(node => node.id === '离开时'), 'the file keeps what was written while the tab was away');
    assert.equal(await board.shown(), kept.nodes.length);
    assert.deepEqual(board.errors, []);
    await page.close();
  }
  console.log('whiteboard: ok');
} finally {
  await browser.close();
  await rm(work, { recursive: true, force: true });
}
