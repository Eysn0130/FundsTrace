'use strict';
const assert = require('node:assert/strict');
const {test} = require('node:test');
const {createHash} = require('node:crypto');
const {crc32} = require('node:zlib');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const transform = require('../../static/transform');
const built = new WebAssembly.Module(readFileSync(join(__dirname, '../../static/ftxform.wasm')));

function packet(body, filename = '测试.csv') {
  const name = Buffer.from(filename);
  const sha = createHash('sha256').update(body).digest();
  return Buffer.concat([Buffer.from([name.length]), name, sha, Buffer.from(body)]);
}

function open() {
  assert.deepEqual(WebAssembly.Module.imports(built), []);
  const codec = transform.create(new WebAssembly.Instance(built).exports);
  assert(codec.available && codec.checked);
  return codec;
}

for (const eol of ['\n', '\r\n']) {
  test('FTC3 preserves raw fields, quotation and ' + (eol.length === 1 ? 'LF' : 'CRLF'), () => {
    const codec = open();
    const rows = ['\uFEFF业务时间,金额,编号,摘要,附注'];
    for (let i = 0; i < 2048; i++) {
      const id = String(i * 137 + 51).padStart(24, '0');
      rows.push('2026-01-01 12:36:' + String(i%60).padStart(2, '0') + ',' +
        (i % 2 ? '-' : '') + (i + 17) + '.050,' + id + ',"合成,样例 ""A""",');
    }
    const original = packet(rows.join(eol) + eol + 'part of a line');
    const packed = codec.pack(original);
    assert(packed && packed.length < original.length);
    assert.equal(Buffer.from(packed.subarray(0, 4)).toString(), 'FTC3');
    const check = crc32(original);
    assert.deepEqual(Buffer.from(codec.restore(packed, original.length, check)), original);
    assert.throws(() => codec.restore(packed, original.length, (check + 1) >>> 0));
    assert.throws(() => codec.unpack(packed, original.length - 1));
    assert.throws(() => codec.unpack(packed.subarray(0, -1), original.length));
    const bad = packed.slice();
    bad[bad.length >>> 1] ^= 1;
    assert.throws(() => codec.restore(bad, original.length, check));
    assert.deepEqual(Buffer.from(codec.unpack(packed, original.length)), original);
  });
}

test('unsafe names and ambiguous or truncated records stay on the generic path', () => {
  const codec = open();
  assert.equal(codec.pack(packet('x,y,z\n'.repeat(800), '../sample.csv')), null);
  assert.equal(codec.pack(packet('x,y,z\n'.repeat(800), 'not.csv.txt')), null);
  assert.equal(codec.pack(packet('x,y\n1,"bad\n'.repeat(100))), null);
  assert.equal(codec.pack(packet('alone\n'.repeat(1024))), null);
  assert.equal(codec.pack(new Uint8Array(8*1024*1024+154)), null);
});
