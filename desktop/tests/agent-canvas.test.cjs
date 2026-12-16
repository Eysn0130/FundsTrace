'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

const root = path.join(__dirname, '..', 'harness', 'client', 'canvas');

test('白板 keeps a JSON Canvas file as it is: fields it does not draw survive a load and save', async () => {
  const { fromCanvas, toCanvas } = await import(pathToFileURL(path.join(root, 'src', 'format.js')).href);
  const doc = {
    version: 'x-synthetic', nodes: [
      { id: 'a', type: 'text', x: 10, y: 20, width: 200, height: 60, text: '合成说明', color: '4', custom: { keep: true } },
      { id: 'f', type: 'file', x: 300, y: 20, width: 240, height: 80, file: '报告/小结.md', subpath: '#一' },
      { id: 'l', type: 'link', x: 0, y: 200, width: 240, height: 80, url: 'https://example.com/' },
      { id: 'g', type: 'group', x: -20, y: -20, width: 600, height: 400, label: '分组', background: 'bg.png' },
    ],
    edges: [
      { id: 'e1', fromNode: 'a', fromSide: 'right', toNode: 'f', toSide: 'left', label: '引用', color: '2', note: 'kept' },
      { id: 'e2', fromNode: 'a', toNode: 'missing' },
    ],
  };
  const shown = fromCanvas(doc);
  const back = toCanvas(shown.nodes, shown.edges, doc);
  assert.equal(back.version, 'x-synthetic');
  assert.deepEqual(back.nodes, doc.nodes);
  assert.deepEqual(back.edges, [doc.edges[0]], 'an edge to a missing node is dropped, the rest kept whole');
  assert.deepEqual(toCanvas(fromCanvas(back).nodes, fromCanvas(back).edges, back), back, 'a second round changes nothing');
  assert.deepEqual(fromCanvas({}), { nodes: [], edges: [] });
});

test('白板 client.js is built from the current sources', () => {
  const src = path.join(root, 'src'), hash = crypto.createHash('sha256');
  for (const name of fs.readdirSync(src).sort()) hash.update(name + '\0').update(fs.readFileSync(path.join(src, name), 'utf8').replaceAll('\r\n', '\n')).update('\0');
  const header = fs.readFileSync(path.join(root, 'client.js'), 'utf8').split(/\r?\n/, 2)[1];
  assert.equal(header, '// sources sha256 ' + hash.digest('hex'), 'run node desktop/harness/client/canvas/build.mjs');
});
