'use strict';

// One bounded document per worker. No merchant, relay, filename or path is
// provided by the caller. Only the adjacent reviewed encoder is loaded.
const { parentPort, workerData } = require('node:worker_threads');
const { readFileSync } = require('node:fs');
const path = require('node:path');
const { types } = require('node:util');

function encode(input) {
  const module = new WebAssembly.Module(readFileSync(path.join(__dirname, 'zstd-encoder.wasm')));
  if (WebAssembly.Module.imports(module).length) throw Error();
  const wasm = new WebAssembly.Instance(module, {}).exports;
  const n = input.byteLength;
  try {
    const source = wasm.input(n);
    if (!source) throw Error();
    new Uint8Array(wasm.memory.buffer, source, n).set(input);
    const output = wasm.encode(n, 9);
    const size = wasm.size(), status = wasm.status();
    if (!output && !size && status === 0) return null;
    if (!output || status !== 1 || size <= 0 || size > 15 * 1024 * 1024 || size >= n) throw Error();
    // encode may grow memory. Copy out before clearing the worker's arena.
    return new Uint8Array(wasm.memory.buffer, output, size).slice().buffer;
  } finally {
    wasm.clear();
  }
}

if (parentPort) {
  let result;
  if (types.isArrayBuffer(workerData) && workerData.byteLength >= 4096 && workerData.byteLength <= 32 * 1024 * 1024) {
    const input = new Uint8Array(workerData);
    try { result = encode(input); }
    catch { /* An unavailable codec falls back to the native encoder in Main. */ }
    finally { input.fill(0); }
  }
  // null means the original bytes won; undefined means the codec failed.
  parentPort.postMessage(result, result ? [result] : []);
}
