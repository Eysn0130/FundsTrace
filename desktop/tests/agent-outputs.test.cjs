'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

const load = () => import(pathToFileURL(path.join(__dirname, '..', 'harness', 'workbench', 'outputs.mjs')).href);

test('agent outputs list only the case workspace files, relative and without hidden or linked entries', async () => {
  const { listOutputs, resolveOutput, renameOutput, trashOutput } = await load();
  // The real long path (Windows runners give os.tmpdir() as an 8.3 short path; the implementation resolves it).
  const root = fs.realpathSync.native(fs.mkdtempSync(path.join(os.tmpdir(), 'ft-outputs-')));
  const work = path.join(root, 'workspace');
  const outside = path.join(root, 'outside.txt');
  try {
    fs.mkdirSync(path.join(work, '报告'), { recursive: true });
    fs.writeFileSync(path.join(work, '小结.md'), '# 合成\n');
    fs.writeFileSync(path.join(work, '报告', '清单.csv'), '序号,金额\n1,0.10\n');
    fs.writeFileSync(path.join(work, '.hidden'), 'x');
    fs.writeFileSync(path.join(work, '~$锁.xlsx'), 'x');
    fs.writeFileSync(outside, 'secret');
    fs.symlinkSync(outside, path.join(work, '链接.txt'));

    const list = await listOutputs(work);
    assert.deepEqual(list.map(item => item.id).sort(), ['小结.md', '报告/清单.csv'].sort());
    assert.ok(list.every(item => !path.isAbsolute(item.path)));
    assert.equal(list.find(item => item.id === '报告/清单.csv').kind, 'spreadsheet');

    for (const id of ['../outside.txt', '/etc/hosts', '报告/../../outside.txt', '链接.txt', '.hidden', '报告\\清单.csv', 'a\0b', '']) {
      assert.equal(await resolveOutput(work, id), null, id);
      assert.equal(await trashOutput(work, id, () => assert.fail('trashed ' + id)), false, id);
      assert.equal(await renameOutput(work, id, 'x.txt'), null, id);
    }
    // Renames stay in the same folder, refuse paths, hidden names and taken names.
    for (const name of ['../逃逸.md', 'a/b.md', '.隐藏', '', 'a\\b.md', '换\n行.csv', '\u202Evsc.exe']) assert.equal(await renameOutput(work, '报告/清单.csv', name), null, name);
    fs.writeFileSync(path.join(work, '报告', '占用.csv'), 'x');
    assert.equal(await renameOutput(work, '报告/清单.csv', '占用.csv'), null);
    assert.equal(await renameOutput(work, '报告/清单.csv', '往来.csv'), '报告/往来.csv');
    // A case-only rename is allowed (same file on case-insensitive volumes, a plain rename elsewhere).
    fs.writeFileSync(path.join(work, 'Report.md'), 'x');
    assert.equal(await renameOutput(work, 'Report.md', 'report.md'), 'report.md');
    assert.deepEqual(fs.readdirSync(work).filter(name => /^report\.md$/i.test(name)), ['report.md']);
    assert.equal(fs.readFileSync(path.join(work, '报告', '往来.csv'), 'utf8'), '序号,金额\n1,0.10\n');
    // Trash goes through the host's trash function with the resolved file.
    const trashed = [];
    assert.equal(await trashOutput(work, '小结.md', file => { trashed.push(file); }), true);
    assert.deepEqual(trashed, [path.join(fs.realpathSync.native(work), '小结.md')]);
    assert.equal(fs.readFileSync(outside, 'utf8'), 'secret');
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('a working folder replaced by a link is never listed or acted on', async () => {
  const { listOutputs, resolveOutput, renameOutput } = await load();
  const root = fs.realpathSync.native(fs.mkdtempSync(path.join(os.tmpdir(), 'ft-outputs-link-')));
  try {
    const outside = path.join(root, 'outside');
    fs.mkdirSync(outside); fs.writeFileSync(path.join(outside, '外部.md'), 'secret');
    const work = path.join(root, 'workspace');
    fs.symlinkSync(outside, work);
    assert.deepEqual(await listOutputs(work), []);
    assert.equal(await resolveOutput(work, '外部.md'), null);
    assert.equal(await renameOutput(work, '外部.md', '改名.md'), null);
    assert.equal(fs.readFileSync(path.join(outside, '外部.md'), 'utf8'), 'secret');
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('白板: a new board is an empty JSON Canvas file; saves replace it whole and accept only JSON Canvas boards', async t => {
  const { createCanvas, saveCanvas, readCanvas } = await load();
  const root = fs.realpathSync.native(fs.mkdtempSync(path.join(os.tmpdir(), 'ft-outputs-canvas-')));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const work = path.join(root, 'workspace');
  fs.mkdirSync(work);
  assert.equal(await createCanvas(work), '白板.canvas');
  assert.equal(await createCanvas(work), '白板 2.canvas', 'a taken name gets a number');
  assert.equal(await createCanvas(work, '../逃出'), '白板 3.canvas', 'a name with a path falls back to 白板');
  assert.deepEqual(JSON.parse(fs.readFileSync(path.join(work, '白板.canvas'), 'utf8')), { nodes: [], edges: [] });
  const board = JSON.stringify({ nodes: [{ id: 'a', type: 'text', x: 0, y: 0, width: 200, height: 60, text: '合成' }], edges: [] });
  const first = await readCanvas(work, '白板.canvas');
  const saved = await saveCanvas(work, '白板.canvas', board, first.hash);
  assert.equal(saved.saved, true);
  assert.equal(fs.readFileSync(path.join(work, '白板.canvas'), 'utf8'), board);
  assert.equal((await readCanvas(work, '白板.canvas')).hash, saved.hash, 'the returned hash is the new base');
  // Changed elsewhere (the Agent, another window) since the board's base: nothing is overwritten.
  const agent = JSON.stringify({ nodes: [{ id: 'b', type: 'text', x: 9, y: 9, width: 200, height: 60, text: 'Agent 写的' }], edges: [] });
  fs.writeFileSync(path.join(work, '白板.canvas'), agent);
  assert.deepEqual(await saveCanvas(work, '白板.canvas', board, saved.hash), { saved: false, conflict: true });
  assert.equal(fs.readFileSync(path.join(work, '白板.canvas'), 'utf8'), agent);
  // Large boards with multi-byte text keep every character.
  const big = JSON.stringify({ nodes: Array.from({ length: 4000 }, (_, i) => ({ id: 'n' + i, type: 'text', x: i, y: 0, width: 200, height: 60, text: '合成流水说明第' + i + '条' })), edges: [] });
  assert.deepEqual(await saveCanvas(work, '白板.canvas', big), { saved: false, conflict: true }, 'no base, no write');
  assert.equal((await saveCanvas(work, '白板.canvas', big, (await readCanvas(work, '白板.canvas')).hash)).saved, true);
  assert.equal((await readCanvas(work, '白板.canvas')).text, big);
  for (const [id, text] of [['白板.canvas', 'not json'], ['白板.canvas', '[]'], ['notes.md', board], ['missing.canvas', board], ['../x.canvas', board]]) {
    assert.equal((await saveCanvas(work, id, text, (await readCanvas(work, '白板.canvas')).hash)).saved, false, id + ' ' + text.slice(0, 10));
  }
  assert.equal(await readCanvas(work, '../x.canvas'), null);
  assert.equal(await readCanvas(work, 'notes.md'), null);
  // Saves from the same base at the same instant: exactly one writes, every other is a conflict (never a failure
  // without a reason, never a second writer), and the file holds the winner's text whole.
  for (let round = 0; round < 20; round++) {
    const base = (await readCanvas(work, '白板.canvas')).hash;
    const texts = [0, 1, 2].map(n => JSON.stringify({ nodes: [{ id: `r${round}-${n}`, type: 'text', x: 0, y: 0, width: 10, height: 10, text: 'x'.repeat(2000) }], edges: [] }));
    const results = await Promise.all(texts.map(text => saveCanvas(work, '白板.canvas', text, base)));
    assert.equal(results.filter(result => result.saved).length, 1, JSON.stringify(results));
    assert.ok(results.filter(result => !result.saved).every(result => result.conflict === true), JSON.stringify(results));
    assert.equal((await readCanvas(work, '白板.canvas')).text, texts[results.findIndex(result => result.saved)]);
  }
  assert.deepEqual(fs.readdirSync(work).filter(name => name.endsWith('.tmp')), [], 'no temporary file is left');
});

test('a board named in full is found inside its case folder on either platform, and nothing outside it is', async () => {
  const { caseRelative, below } = await load();
  const win = path.win32, posix = path.posix;
  // 工作区文件 names the file in full with forward slashes; the Windows working folder has backslashes.
  assert.equal(caseRelative('D:\\a', 'D:/a/b.canvas', win), 'b.canvas');
  assert.equal(caseRelative('D:\\数据\\案件 1\\workspace', 'D:/数据/案件 1/workspace/图/白板.canvas', win), '图/白板.canvas');
  assert.equal(caseRelative('D:\\a', 'D:\\a\\b.canvas', win), 'b.canvas');
  assert.equal(caseRelative('D:\\a', 'd:/A/b.canvas', win), 'b.canvas', 'drive letter and folder case do not matter on Windows');
  assert.equal(caseRelative('D:\\a\\', 'D:/a/x/../b.canvas', win), 'b.canvas');
  for (const outside of ['D:/b.canvas', 'D:/a/../b.canvas', 'D:/ab/b.canvas', 'D:/a', 'E:/a/b.canvas', '//server/share/a/b.canvas',
    '\\\\server\\share\\b.canvas', 'D:/a/../../b.canvas']) assert.equal(caseRelative('D:\\a', outside, win), '', outside);
  // (A path with no drive, /a/b.canvas, is on the process's current drive on Windows: not a fixed answer, not asserted.)
  assert.equal(caseRelative('\\\\server\\share\\a', '//server/share/a/b.canvas', win), 'b.canvas');
  for (const outside of ['\\\\?\\D:\\a\\b.canvas', '//?/D:/a/b.canvas', '\\\\.\\D:\\a\\b.canvas', 'D:/a/']) assert.equal(caseRelative('D:\\a', outside, win), '', outside);
  assert.equal(caseRelative('D:\\a', 'D:/a/图/b.canvas/', win), '图/b.canvas');
  // Drive-relative names are not absolute: they stay as written and resolveOutput refuses them.
  for (const relative of ['D:', 'D:b.canvas']) assert.equal(caseRelative('D:\\a', relative, win), relative);
  assert.equal(caseRelative('/work/a', '/work/a/图/b.canvas', posix), '图/b.canvas');
  for (const outside of ['/work/b.canvas', '/work/a/../b.canvas', '/work/ab/b.canvas', '/work/a', '/work/A/b.canvas'])
    assert.equal(caseRelative('/work/a', outside, posix), '', outside);
  // A name relative to the folder is left for resolveOutput, which refuses traversal and backslashes itself.
  for (const relative of ['b.canvas', '图/b.canvas', '../b.canvas']) assert.equal(caseRelative('D:\\a', relative, win), relative);
  assert.equal(below('D:\\a', 'D:\\a\\..b', win), true); assert.equal(below('D:\\a', 'D:\\a', win), false);
});
