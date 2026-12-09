'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

const load = () => import(pathToFileURL(path.join(__dirname, '..', 'harness', 'workbench', 'outputs.mjs')).href);

test('agent outputs list only the case workspace files, relative and without hidden or linked entries', async () => {
  const { listOutputs, resolveOutput, readOutput, deleteOutput } = await load();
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
      assert.equal(await deleteOutput(work, id), false, id);
    }
    assert.equal(String((await readOutput(work, '报告/清单.csv')).bytes), '序号,金额\n1,0.10\n');
    assert.equal(await deleteOutput(work, '小结.md'), true);
    assert.equal(fs.existsSync(path.join(work, '小结.md')), false);
    assert.equal(fs.readFileSync(outside, 'utf8'), 'secret');
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});
