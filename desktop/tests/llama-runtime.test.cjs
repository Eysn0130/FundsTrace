'use strict';

// The packed or installed resources/llama check: exactly the pinned names, llama.cpp files by hash, the Visual C++
// runtime by receipt or byte for byte as in the candidate, x64, one version not below the floor. Synthetic files and
// pin; signatures are checked by the Windows workflows on real files.
const test = require('node:test');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { verifyLlamaRuntime } = require('../llama-runtime.cjs');

const sha256 = data => crypto.createHash('sha256').update(data).digest('hex');
const CRT = ['msvcp140.dll', 'vcruntime140.dll', 'vcruntime140_1.dll'];

function pe(version, machine = 0x8664) {
  const data = Buffer.alloc(0x200);
  data.write('MZ', 0, 'latin1');
  data.writeUInt32LE(0x80, 0x3c);
  data.write('PE\0\0', 0x80, 'latin1');
  data.writeUInt16LE(machine, 0x84);
  const [a, b, c, d] = version.split('.').map(Number);
  Buffer.from([0xbd, 0x04, 0xef, 0xfe]).copy(data, 0x100);
  data.writeUInt32LE((a << 16 | b) >>> 0, 0x108);
  data.writeUInt32LE((c << 16 | d) >>> 0, 0x10c);
  return data;
}

function runtime(t, { version = '14.52.37029.0' } = {}) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'funds-trace-llama '));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const folder = path.join(root, 'llama');
  fs.mkdirSync(folder);
  const server = Buffer.from('server');
  fs.writeFileSync(path.join(folder, 'funds-trace-llama-server.exe'), server);
  const pin = { server: 'funds-trace-llama-server.exe',
    files: { 'funds-trace-llama-server.exe': { bytes: server.length, sha256: sha256(server) } },
    crt: { files: CRT, minVersion: '14.51.36247.0' } };
  const receipt = { files: { 'funds-trace-llama-server.exe': { bytes: server.length, sha256: sha256(server) } } };
  for (const name of CRT) {
    const data = pe(version);
    fs.writeFileSync(path.join(folder, name), data);
    receipt.files[name] = { bytes: data.length, sha256: sha256(data), crt: true, version };
  }
  const pinFile = path.join(root, 'pin.json');
  const receiptFile = path.join(root, 'receipt.json');
  fs.writeFileSync(pinFile, JSON.stringify(pin));
  fs.writeFileSync(receiptFile, JSON.stringify(receipt));
  const check = (options = { receipt: receiptFile }) => verifyLlamaRuntime(folder, { ...options, pinFile, checkSignatures: false });
  return { root, folder, receiptFile, check };
}

test('a staged runtime passes by its receipt and, copied, by the candidate', t => {
  const { root, folder, check } = runtime(t);
  assert.deepEqual(check(), { files: 4, server: 'funds-trace-llama-server.exe', runtime: '14.52.37029.0' });
  const candidate = path.join(root, 'candidate');
  fs.cpSync(folder, candidate, { recursive: true });
  assert.equal(check({ sameAs: candidate }).runtime, '14.52.37029.0');
});

test('one way to check, not none or both', t => {
  const { folder, receiptFile, check } = runtime(t);
  assert.throws(() => check({}), /receipt or a candidate/);
  assert.throws(() => check({ receipt: receiptFile, sameAs: folder }), /receipt or a candidate/);
});

test('an extra, missing or nested file is refused', t => {
  const { folder, check } = runtime(t);
  fs.writeFileSync(path.join(folder, 'rpc-server.exe'), 'x');
  assert.throws(() => check(), /other files than its pin/);
  fs.rmSync(path.join(folder, 'rpc-server.exe'));
  fs.rmSync(path.join(folder, 'msvcp140.dll'));
  assert.throws(() => check(), /other files than its pin/);
  fs.mkdirSync(path.join(folder, 'msvcp140.dll'));
  assert.throws(() => check(), /Unexpected entry/);
});

test('a changed llama.cpp file or runtime file is refused', t => {
  const { folder, check } = runtime(t);
  fs.appendFileSync(path.join(folder, 'funds-trace-llama-server.exe'), '!');
  assert.throws(() => check(), /differs from its pin/);
});

test('a runtime that differs from its receipt or from the candidate is refused', t => {
  const { root, folder, check } = runtime(t);
  const candidate = path.join(root, 'candidate');
  fs.cpSync(folder, candidate, { recursive: true });
  fs.writeFileSync(path.join(folder, 'vcruntime140.dll'), pe('14.52.37030.0'));
  assert.throws(() => check(), /vcruntime140.dll differs from its receipt/);
  assert.throws(() => check({ sameAs: candidate }), /vcruntime140.dll differs from the candidate/);
});

test('a runtime below the floor, not x64 or of mixed versions is refused', t => {
  for (const [files, message] of [
    [CRT.map(name => [name, pe('14.50.35719.0')]), /at least 14.51.36247.0/],
    [CRT.map(name => [name, pe('14.52.37029.0', 0x14c)]), /x64 runtime/],
    [[['vcruntime140.dll', pe('14.51.36247.0')]], /different versions/],
  ]) {
    const { root, folder, check } = runtime(t);
    const candidate = path.join(root, 'candidate');
    fs.cpSync(folder, candidate, { recursive: true });
    for (const [name, data] of files) for (const target of [folder, candidate]) fs.writeFileSync(path.join(target, name), data);
    assert.throws(() => check({ sameAs: candidate }), message);
  }
});
