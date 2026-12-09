'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

const load = () => import(pathToFileURL(path.join(__dirname, '..', 'harness', 'workbench', 'outputs.mjs')).href);

test('agent outputs list only the case workspace files, relative and without hidden or linked entries', async () => {
  const { listOutputs, resolveOutput, renameOutput, trashOutput, systemOpenable } = await load();
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'ft-outputs-'));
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
    assert.deepEqual(trashed, [path.join(fs.realpathSync(work), '小结.md')]);
    assert.equal(fs.readFileSync(outside, 'utf8'), 'secret');
    // Only documents, sheets, slides, images and plain text go to the system's default application.
    for (const name of ['a.docx', 'b.XLSX', 'c.pdf', 'd.png', 'e.md', 'f.pptx']) assert.equal(systemOpenable(name), true, name);
    for (const name of ['a.exe', 'b.sh', 'c.command', 'd.html', 'e.svg', 'f.app', 'g.bat', 'h.ps1', 'i.lnk', 'j.js', 'k.py', 'l.docm', 'm', 'n.doc', 'o.xls', 'p.rtf', 'q.csv', 'r.tsv']) assert.equal(systemOpenable(name), false, name);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('a working folder replaced by a link is never listed or acted on', async () => {
  const { listOutputs, resolveOutput, renameOutput } = await load();
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'ft-outputs-link-'));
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
