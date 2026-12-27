'use strict';
// Offline only: synthetic bytes from loopback HTTP servers or scripted responses.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const fsp = require('node:fs/promises');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const vm = require('node:vm');
const models = require('../models.cjs');

const KiB = 1024, GiB = 1024 ** 3;
const CHUNK = 64 * KiB, PROBE = 16 * KiB;
const wait = milliseconds => new Promise(resolve => setTimeout(resolve, milliseconds));
const sha = bytes => crypto.createHash('sha256').update(bytes).digest('hex');
async function until(predicate, timeout = 8000) {
  const deadline = Date.now() + timeout;
  while (!(await predicate())) {
    if (Date.now() > deadline) throw new Error('Timed out waiting for model state');
    await wait(5);
  }
}

async function serve(t, files, behaviors = {}) {
  const log = [];
  let active = 0, maxActive = 0;
  const server = http.createServer(async (request, response) => {
    const [, source, name] = request.url.split('/');
    const behavior = behaviors[source] || {}, file = files[name];
    const match = /^bytes=(\d+)-(\d+)$/.exec(request.headers.range || '');
    const start = match ? Number(match[1]) : 0;
    const end = file ? Math.min(match ? Number(match[2]) : file.length - 1, file.length - 1) : 0;
    const probe = start === 0 && end === PROBE - 1;
    log.push({ source, name, start, end, probe, at: Date.now() });
    // Count chunk transfers until their last byte is written: the client cannot
    // reuse that worker before receiving it, so the count reflects real overlap.
    let open = !probe;
    const done = () => { if (open) { open = false; active--; } };
    if (open) { active++; maxActive = Math.max(maxActive, active); }
    response.on('close', done);
    if (behavior.delayMs) await wait(behavior.delayMs);
    if (behavior.status) { response.writeHead(behavior.status); response.end(); return; }
    // Scripted chunk answers: `chunkReplies` are used once each, `chunkStatus` always.
    const reply = !probe && (behavior.chunkReplies?.shift() || behavior.chunkStatus);
    if (reply) { log.at(-1).status = reply.status; response.writeHead(reply.status, reply.headers || {}); response.end(); return; }
    if (!file) { log.at(-1).status = 404; response.writeHead(404); response.end(); return; }
    if (behavior.noRange || !match) { response.writeHead(200, { 'content-length': file.length }); response.end(file); return; }
    // `short` answers chunks with only the first half of the requested range.
    const last = behavior.short && !probe ? start + Math.max(1, Math.floor((end - start + 1) / 2)) - 1 : end;
    let body = file.subarray(start, last + 1);
    if (behavior.corrupt) body = Buffer.from(body.map(value => value ^ 0xff));
    response.writeHead(206, { 'content-range': `bytes ${start}-${last}/${file.length}`, 'content-length': body.length });
    if (behavior.stallAfter !== undefined && !probe) { response.write(body.subarray(0, behavior.stallAfter)); return; }
    if (behavior.dropAfter !== undefined && !probe && body.length > behavior.dropAfter) {
      response.write(body.subarray(0, behavior.dropAfter));
      setTimeout(() => response.destroy(), 5);
      return;
    }
    for (let offset = 0; offset < body.length; offset += 4 * KiB) {
      if (response.destroyed) return;
      if (offset + 4 * KiB >= body.length) done();
      response.write(body.subarray(offset, offset + 4 * KiB));
      if (behavior.pauseMs && offset + 4 * KiB < body.length) await wait(behavior.pauseMs);
    }
    response.end();
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  t.after(() => new Promise(resolve => { server.closeAllConnections(); server.close(resolve); }));
  return { base: `http://127.0.0.1:${server.address().port}`, log, maxActive: () => maxActive,
    chunks: (from = 0) => log.slice(from).filter(item => !item.probe) };
}

function synthetic(name, length) {
  const bytes = crypto.randomBytes(length);
  return { name, bytes, entry: { id: name, name: `${name}.gguf`, bytes: length, sha256: sha(bytes) } };
}
function manifest(base, items, sources) {
  return models.readManifest({ schema: 1, files: items.map(item => ({ ...item.entry,
    sources: sources.map(source => ({ id: source, url: `${base}/${source}/${item.entry.name}` })) })) }, { allowLoopback: true });
}
function memoryPreferences(initial = {}) {
  const values = new Map(Object.entries(initial));
  return { values, getItem: key => values.get(key) ?? null, setItem: (key, value) => { values.set(key, value); return true; } };
}
const live = new Set();
async function workspace(t) {
  const root = await fsp.mkdtemp(path.join(os.tmpdir(), 'fundstrace-models-'));
  // Stop every service of the test before removing its directory.
  t.after(async () => {
    await Promise.all([...live].map(instance => instance.dispose()));
    await fsp.rm(root, { recursive: true, force: true, maxRetries: 5, retryDelay: 50 });
  });
  return { root, directory: path.join(root, 'userData', 'models') };
}
function service(t, { manifest: list, directory, totalMemory = 32 * GiB, preferences = memoryPreferences(), statfs, chooseFiles, options = {}, request = fetch }) {
  const notified = [];
  const instance = models.modelService({ enabled: true, manifest: list, directory, totalMemory, preferences, fetch: request, allowLoopback: true,
    statfs: statfs || (async () => ({ bavail: 1e12, bsize: 1 })), chooseFiles, notify: value => notified.push(value),
    options: { chunkSize: CHUNK, writeBuffer: 16 * KiB, probeBytes: PROBE, probeTimeoutMs: 2000, stallTimeoutMs: 1000,
      connections: 3, retryDelays: [5, 10], roundDelays: [5], notifyIntervalMs: 5, persistIntervalMs: 0, retryAfterErrorMs: 600_000,
      // Loopback timing is noisy under load: judge probe slowness by first byte only.
      autoStartDelayMs: 0, probeSlowBytesPerSecond: 1, ...options } });
  live.add(instance);
  t.after(async () => { await instance.dispose(); live.delete(instance); });
  return { instance, notified, preferences };
}
const finished = instance => until(() => ['ready', 'error', 'paused', 'idle'].includes(instance.snapshot().phase));

// Script the order of reads, cancellation and disk writes without relying on
// socket timing. The production service still validates every Range and hash.
function ranged(file, init, stream) {
  const [, start, end] = /^bytes=(\d+)-(\d+)$/.exec(init.headers.Range).map(Number);
  return new Response(stream ?? file.bytes.subarray(start, end + 1), {
    status: 206, headers: { 'content-range': `bytes ${start}-${end}/${file.bytes.length}` },
  });
}

test('the shipped manifest lists ModelScope first, then hf-mirror and Hugging Face, all at pinned revisions', () => {
  const raw = JSON.parse(fs.readFileSync(path.join(__dirname, '../model-manifest.json'), 'utf8'));
  assert.deepEqual(models.loadManifest().files.map(file => [file.id, file.name, file.bytes, file.sha256]), [
    ['d1-2b', 'd1-2B-Q4_K_M.gguf', 1099629888, 'adca5789ad30ae6027e8e936749bb9f19673097492ab26fa1c5b69643ca50b4b'],
    ['d3-nano', 'vllm-d3-nano-Q8_0.gguf', 2552358496, 'a4d7563d9622a4c34cc7276a3381c3e27a25bbf8d4c0f5ee2f1404fc89ce2ab9'],
    ['qwen35-9b', 'Qwen3.5-9B-Q4_K_M.gguf', 5680522464, '03b74727a860a56338e042c4420bb3f04b2fec5734175f4cb9fa853daf52b7e8'],
    ['qwen3-embedding-06b', 'Qwen3-Embedding-0.6B-Q8_0.gguf', 639150592, '06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439'],
  ]);
  for (const file of raw.files) {
    // A new source is added only after its own measurement.
    assert.deepEqual(file.sources.map(source => source.id), ['modelscope', 'hf-mirror', 'huggingface']);
    const checks = { 'qwen35-9b': Array(3).fill('Range 2026-12-15'), 'qwen3-embedding-06b': Array(3).fill('Range 2026-12-16') }[file.id]
      ?? ['E0 v3', 'E0 v3', 'Range 2026-12-02'];
    assert.deepEqual(file.sources.map(source => source.check), checks);
    assert.deepEqual(file.sources.map(source => new URL(source.url).host), ['modelscope.cn', 'hf-mirror.com', 'huggingface.co']);
    assert.equal(new URL(file.sources[2].url).pathname, new URL(file.sources[1].url).pathname, 'Hugging Face uses the hf-mirror revision');
    for (const source of file.sources) {
      assert.equal(new URL(source.url).protocol, 'https:');
      assert.match(source.url, new RegExp(`/resolve/[0-9a-f]{40}/${file.name.replaceAll('.', '\\.')}$`), 'each source pins a revision');
    }
  }
  assert.deepEqual([models.DEFAULTS.connections, models.DEFAULTS.maxConnections, models.DEFAULTS.probeBytes], [2, 4, 256 * KiB],
    'conservative parallelism for free public sources');
  const valid = { schema: 1, files: [{ id: 'x', name: 'x.gguf', bytes: 1, sha256: 'a'.repeat(64), sources: [{ id: 's', url: 'https://example.invalid/x.gguf' }] }] };
  assert.equal(models.readManifest(valid).files.length, 1);
  for (const change of [
    file => { file.name = '../x.gguf'; }, file => { file.name = 'x.exe'; }, file => { file.sha256 = 'A'.repeat(64); },
    file => { file.bytes = 0; }, file => { file.sources[0].url = 'http://example.invalid/x.gguf'; },
    file => { file.sources[0].url = 'https://user:pass@example.invalid/x.gguf'; },
    file => { file.sources[0].url = 'http://127.0.0.1:1/x.gguf'; },
  ]) {
    const copy = structuredClone(valid); change(copy.files[0]);
    assert.throws(() => models.readManifest(copy), /Invalid model manifest/);
  }
  const loopback = structuredClone(valid); loopback.files[0].sources[0].url = 'http://127.0.0.1:1/x.gguf';
  assert.equal(models.readManifest(loopback, { allowLoopback: true }).files.length, 1, 'only tests may opt into loopback HTTP');
});

test('concurrent range chunks merge into the exact file, then atomically replace the part file', async t => {
  const alpha = synthetic('alpha', 11 * CHUNK + 1234);
  const server = await serve(t, { 'alpha.gguf': alpha.bytes }, { a: { pauseMs: 2 } });
  const { directory } = await workspace(t);
  const { instance } = service(t, { manifest: manifest(server.base, [alpha], ['a']), directory,
    // Exactly one request per chunk is asserted below, so a loaded runner must
    // not trip the 1 s stall timer and resume a chunk mid-range.
    options: { stallTimeoutMs: 30_000 } });
  await instance.init(); await finished(instance);
  assert.equal(instance.snapshot().phase, 'ready');
  assert.deepEqual(await fsp.readFile(path.join(directory, 'alpha.gguf')), alpha.bytes);
  assert.deepEqual((await fsp.readdir(directory)).sort(), ['alpha.gguf', 'verified.json']);
  const ranges = server.chunks().map(item => [item.start, item.end]).sort((a, b) => a[0] - b[0]);
  assert.equal(ranges.length, 12);
  ranges.forEach(([start, end], index) => {
    assert.equal(start, index * CHUNK);
    assert.equal(end, Math.min(alpha.bytes.length, (index + 1) * CHUNK) - 1);
  });
  assert.ok(server.maxActive() >= 2, 'chunks are fetched over parallel requests');
  assert.ok(server.maxActive() <= 3, 'the configured connection limit is respected');
  assert.equal(instance.snapshot().percent, 100);
});

test('pause and a later restart resume from recorded bytes without refetching completed ranges', async t => {
  const alpha = synthetic('alpha', 20 * CHUNK + 999);
  const server = await serve(t, { 'alpha.gguf': alpha.bytes }, { a: { pauseMs: 3 } });
  const { directory } = await workspace(t);
  const list = manifest(server.base, [alpha], ['a']);
  const first = service(t, { manifest: list, directory });
  await first.instance.init();
  await until(() => first.instance.snapshot().percent >= 20);
  const paused = await first.instance.action('pause');
  assert.equal(paused.phase, 'paused');
  assert.ok(paused.percent > 0 && paused.percent < 100);
  const state = JSON.parse(await fsp.readFile(path.join(directory, 'alpha.gguf.part.json'), 'utf8'));
  const saved = state.written.reduce((sum, value) => sum + value, 0);
  assert.ok(saved > 0 && saved < alpha.bytes.length);
  assert.equal(state.sha256, alpha.entry.sha256);
  await first.instance.dispose();
  const before = server.log.length;

  const second = service(t, { manifest: list, directory });
  assert.equal((await second.instance.action('state')).phase, 'idle', 'a new process reports nothing until it has read the part');
  await second.instance.init(); await finished(second.instance);
  assert.equal(second.instance.snapshot().phase, 'ready');
  assert.deepEqual(await fsp.readFile(path.join(directory, 'alpha.gguf')), alpha.bytes);
  const resumed = server.chunks(before);
  assert.equal(resumed.reduce((sum, item) => sum + item.end - item.start + 1, 0), alpha.bytes.length - saved,
    'only bytes missing from the recorded part are requested again');
  for (const item of resumed) {
    const index = Math.floor(item.start / CHUNK);
    assert.equal(item.start, index * CHUNK + state.written[index]);
  }
});

test('a slow disk permits one buffer of read-ahead, and pause waits for both writes before saving progress', async t => {
  const alpha = synthetic('alpha', CHUNK);
  const { directory } = await workspace(t);
  const blocked = Promise.withResolvers(), release = Promise.withResolvers();
  const open = fsp.open;
  t.mock.method(fsp, 'open', async (name, ...args) => {
    const handle = await open(name, ...args);
    if (name.endsWith('.gguf.part')) {
      const write = handle.write.bind(handle);
      t.mock.method(handle, 'write', async (...args) => {
        blocked.resolve(); await release.promise;
        return write(...args);
      });
    }
    return handle;
  });
  let pulled = 0;
  const { instance } = service(t, { directory, manifest: manifest('https://example.invalid', [alpha], ['a']),
    request: async (_url, init) => {
      if (init.headers.Range === `bytes=0-${PROBE - 1}`) return ranged(alpha, init);
      return ranged(alpha, init, new ReadableStream({ pull(controller) {
        controller.enqueue(alpha.bytes.subarray(pulled, pulled + PROBE));
        pulled += PROBE;
        if (pulled === CHUNK) controller.close();
      } }, { highWaterMark: 0 }));
    } });
  await instance.init();
  await blocked.promise;
  await new Promise(resolve => setImmediate(resolve));
  const beforePause = pulled;
  const pending = instance.action('pause');
  release.resolve();
  const paused = await pending;
  assert.equal(beforePause, 2 * PROBE, 'read one buffer behind the in-flight write, then apply backpressure');
  assert.equal(pulled, beforePause, 'pause stops the reader');
  assert.equal(paused.percent, 50);
  const part = path.join(directory, 'alpha.gguf.part');
  assert.deepEqual(JSON.parse(await fsp.readFile(part + '.json', 'utf8')).written, [pulled]);
  assert.deepEqual(await fsp.readFile(part), alpha.bytes.subarray(0, pulled));
});

test('an in-flight disk failure interrupts a pending read and cannot credit a partial write', async t => {
  const alpha = synthetic('alpha', CHUNK);
  const { directory } = await workspace(t);
  const open = fsp.open;
  t.mock.method(fsp, 'open', async (name, ...args) => {
    const handle = await open(name, ...args);
    if (name.endsWith('.gguf.part')) {
      const write = handle.write.bind(handle);
      t.mock.method(handle, 'write', async (buffer, offset, _length, position) => {
        if (!offset) return write(buffer, offset, 123, position);
        throw Object.assign(new Error('full'), { code: 'ENOSPC' });
      });
    }
    return handle;
  });
  let cancelled;
  const { instance } = service(t, { directory, manifest: manifest('https://example.invalid', [alpha], ['a']),
    request: async (_url, init) => {
      if (init.headers.Range === `bytes=0-${PROBE - 1}`) return ranged(alpha, init);
      return ranged(alpha, init, new ReadableStream({
        start(controller) { controller.enqueue(alpha.bytes.subarray(0, PROBE)); },
        cancel(reason) { cancelled = reason; },
      }));
    } });
  await instance.init(); await finished(instance);
  assert.equal(cancelled?.code, 'ENOSPC');
  assert.deepEqual([instance.snapshot().phase, instance.snapshot().errorCode, instance.snapshot().percent], ['error', 'ENOSPC', 0]);
  const part = path.join(directory, 'alpha.gguf.part');
  assert.deepEqual(JSON.parse(await fsp.readFile(part + '.json', 'utf8')).written, [0]);
  assert.deepEqual(await fsp.readFile(part), alpha.bytes.subarray(0, 123));
  assert.equal(fs.existsSync(path.join(directory, 'alpha.gguf')), false);
});

test('a checksum mismatch discards the part and refetches with the serving source tried last', async t => {
  const alpha = synthetic('alpha', 5 * CHUNK + 77);
  const server = await serve(t, { 'alpha.gguf': alpha.bytes }, { a: { corrupt: true }, b: { delayMs: 60 } });
  const { directory } = await workspace(t);
  const { instance, notified } = service(t, { manifest: manifest(server.base, [alpha], ['a', 'b']), directory });
  await instance.init(); await finished(instance);
  assert.equal(instance.snapshot().phase, 'ready');
  assert.deepEqual(await fsp.readFile(path.join(directory, 'alpha.gguf')), alpha.bytes);
  const chunks = server.chunks();
  const firstB = chunks.findIndex(item => item.source === 'b');
  assert.ok(firstB > 0 && chunks.slice(0, firstB).every(item => item.source === 'a'), 'the faster source served the rejected attempt');
  assert.ok(chunks.slice(firstB).every(item => item.source === 'b'), 'the rejected source is demoted for the refetch');
  assert.ok(notified.some(value => value.phase === 'verifying'));

  const only = await serve(t, { 'alpha.gguf': alpha.bytes }, { a: { corrupt: true } });
  const other = await workspace(t);
  const failing = service(t, { manifest: manifest(only.base, [alpha], ['a']), directory: other.directory });
  await failing.instance.init(); await finished(failing.instance);
  assert.deepEqual([failing.instance.snapshot().phase, failing.instance.snapshot().errorCode], ['error', 'CHECKSUM']);
  assert.deepEqual(await fsp.readdir(other.directory), [], 'no unverified model or part remains');
  assert.equal(only.chunks().length, 12, 'each attempt fetched the whole file once');
});

test('the primary source is probed alone; fallbacks are probed only when it is slow or failing', async t => {
  const alpha = synthetic('alpha', 4 * CHUNK);
  const fast = await serve(t, { 'alpha.gguf': alpha.bytes });
  const one = await workspace(t);
  const first = service(t, { manifest: manifest(fast.base, [alpha], ['primary', 'mirror', 'hub']), directory: one.directory });
  await first.instance.init(); await until(() => first.instance.snapshot().phase === 'ready');
  assert.deepEqual(new Set(fast.log.map(item => item.source)), new Set(['primary']), 'a fast primary means no fallback is even probed');

  const slow = await serve(t, { 'alpha.gguf': alpha.bytes }, { primary: { delayMs: 400 }, mirror: { status: 404 } });
  const two = await workspace(t);
  const second = service(t, { manifest: manifest(slow.base, [alpha], ['primary', 'mirror', 'hub']), directory: two.directory,
    options: { probeSlowFirstByteMs: 250 } });
  await second.instance.init(); await until(() => second.instance.snapshot().phase === 'ready');
  assert.deepEqual(slow.log.filter(item => item.probe).map(item => item.source).sort(), ['hub', 'mirror', 'primary']);
  assert.deepEqual(new Set(slow.chunks().map(item => item.source)), new Set(['hub']), 'a slow primary yields to a faster fallback; a missing one is skipped');

  const failed = await serve(t, { 'alpha.gguf': alpha.bytes }, { primary: { status: 503 } });
  const three = await workspace(t);
  const third = service(t, { manifest: manifest(failed.base, [alpha], ['primary', 'mirror', 'hub']), directory: three.directory });
  await third.instance.init(); await until(() => third.instance.snapshot().phase === 'ready');
  assert.deepEqual(new Set(failed.chunks().map(item => item.source)), new Set(['mirror']), 'the first working fallback in order is used');
});

test('a late first byte or slow body opens fallback probes before timeout, then a fast source cancels stragglers', async t => {
  const alpha = synthetic('alpha', 2 * CHUNK);
  for (const sendByte of [false, true]) {
    const { directory } = await workspace(t);
    const probes = new Map(), chunks = [];
    let overlapping = false;
    const { instance } = service(t, { directory, manifest: manifest('https://example.invalid', [alpha], ['primary', 'mirror', 'hub']),
      options: { probeTimeoutMs: 800, probeSlowFirstByteMs: 60, probeSlowBytesPerSecond: PROBE * 20 },
      request: async (url, init) => {
        const source = new URL(url).pathname.split('/')[1];
        if (init.headers.Range !== `bytes=0-${PROBE - 1}`) {
          chunks.push({ source, cancelled: [...probes.values()].every(signal => signal.aborted) });
          return ranged(alpha, init);
        }
        probes.set(source, init.signal);
        if (source === 'mirror') {
          overlapping = !probes.get('primary').aborted;
          return ranged(alpha, init);
        }
        return ranged(alpha, init, new ReadableStream({ start(controller) {
          if (sendByte) controller.enqueue(alpha.bytes.subarray(0, 1));
        } }));
      } });
    await instance.init(); await finished(instance);
    assert.equal(instance.snapshot().phase, 'ready');
    assert.deepEqual([...probes.keys()], ['primary', 'mirror', 'hub']);
    assert.ok(overlapping, 'fallback started while the slow primary was still in flight');
    assert.ok(chunks.length && chunks.every(item => item.source === 'mirror' && item.cancelled));
    assert.deepEqual(await fsp.readFile(path.join(directory, 'alpha.gguf')), alpha.bytes);
  }
});

test('when all probes are slow the usable primary is retained, and pause cancels outstanding probes', async t => {
  const alpha = synthetic('alpha', 2 * CHUNK);
  for (const pause of [true, false]) {
    const { directory } = await workspace(t);
    const probes = [], chunks = [];
    const { instance } = service(t, { directory, manifest: manifest('https://example.invalid', [alpha], ['primary', 'mirror']),
      options: { probeSlowFirstByteMs: 20, probeSlowBytesPerSecond: 100 * PROBE },
      request: async (url, init) => {
        const source = new URL(url).pathname.split('/')[1];
        if (init.headers.Range !== `bytes=0-${PROBE - 1}`) {
          chunks.push(source); return ranged(alpha, init);
        }
        probes.push(init.signal);
        return ranged(alpha, init, new ReadableStream({ start(controller) {
          controller.enqueue(alpha.bytes.subarray(0, 1));
          if (!pause) setTimeout(() => { controller.enqueue(alpha.bytes.subarray(1, PROBE)); controller.close(); }, 80);
        } }));
      } });
    await instance.init();
    await until(() => probes.length === 2);
    if (pause) {
      assert.ok(probes.every(signal => !signal.aborted));
      assert.equal((await instance.action('pause')).phase, 'idle');
      assert.deepEqual(chunks, []);
    } else {
      await finished(instance);
      assert.equal(instance.snapshot().phase, 'ready');
      assert.deepEqual(chunks, ['primary', 'primary']);
    }
    assert.ok(probes.every(signal => signal.aborted));
  }
});

test('leaving a failed source cancels its stalled range and backoff, then resumes at exactly the buffered byte count', async t => {
  const alpha = synthetic('alpha', 3 * CHUNK);
  const { directory } = await workspace(t);
  const resumed = [];
  let previous;
  const { instance } = service(t, { directory, manifest: manifest('https://example.invalid', [alpha], ['primary', 'mirror']),
    options: { connections: 3, stallTimeoutMs: 500 },
    request: async (url, init) => {
      if (init.headers.Range === `bytes=0-${PROBE - 1}`) return ranged(alpha, init);
      if (url.includes('/mirror/')) {
        resumed.push({ range: init.headers.Range, cancelled: previous.aborted });
        return ranged(alpha, init);
      }
      if (init.headers.Range.startsWith('bytes=0-')) {
        previous = init.signal;
        return ranged(alpha, init, new ReadableStream({ start(controller) { controller.enqueue(alpha.bytes.subarray(0, 123)); } }));
      }
      if (init.headers.Range.startsWith(`bytes=${CHUNK}-`))
        return new Response(null, { status: 429, headers: { 'retry-after': '60' } });
      await new Promise(resolve => setImmediate(resolve));
      return new Response(null, { status: 404 });
    } });
  await instance.init(); await finished(instance);
  assert.equal(instance.snapshot().phase, 'ready');
  assert.ok(resumed.every(item => item.cancelled), 'a departed source cannot occupy a worker until the stall timeout');
  assert.deepEqual(resumed.map(item => item.range).sort(), [
    `bytes=123-${CHUNK - 1}`, `bytes=${CHUNK}-${2 * CHUNK - 1}`, `bytes=${2 * CHUNK}-${3 * CHUNK - 1}`,
  ].sort());
  assert.deepEqual(await fsp.readFile(path.join(directory, 'alpha.gguf')), alpha.bytes);
});

test('a chosen source stays in use; a failing one is left mid-chunk and cooled for the next file', async t => {
  const alpha = synthetic('alpha', 6 * CHUNK), beta = synthetic('beta', 3 * CHUNK);
  // `flaky` answers probes quickly but drops every chunk after 1000 bytes.
  const server = await serve(t, { 'alpha.gguf': alpha.bytes, 'beta.gguf': beta.bytes }, { flaky: { dropAfter: 1000 }, steady: { delayMs: 40 } });
  const { directory } = await workspace(t);
  const { instance } = service(t, { manifest: manifest(server.base, [alpha, beta], ['flaky', 'steady']), directory, options: { cooldownMs: 60_000 } });
  await instance.init(); await until(() => instance.snapshot().phase === 'ready');
  assert.deepEqual(await fsp.readFile(path.join(directory, 'alpha.gguf')), alpha.bytes);
  const alphaChunks = server.chunks().filter(item => item.name === 'alpha.gguf');
  assert.equal(alphaChunks[0].source, 'flaky');
  const switched = alphaChunks.findIndex(item => item.source === 'steady');
  assert.ok(switched > 0 && alphaChunks.slice(switched).every(item => item.source === 'steady'), 'no switching back and forth per chunk');
  assert.ok(alphaChunks.some(item => item.source === 'steady' && item.start % CHUNK !== 0), 'the next source continues a chunk from bytes already written');
  assert.equal(server.log.some(item => item.name === 'beta.gguf' && item.source === 'flaky'), false, 'the cooled source is not even probed for the next file');

  const down = await serve(t, { 'alpha.gguf': alpha.bytes }, { a: { status: 503 }, b: { status: 503 } });
  const other = await workspace(t);
  const failing = service(t, { manifest: manifest(down.base, [alpha], ['a', 'b']), directory: other.directory, options: { rounds: 2 } });
  await failing.instance.init(); await finished(failing.instance);
  assert.deepEqual([failing.instance.snapshot().phase, failing.instance.snapshot().errorCode], ['error', 'NETWORK']);
  assert.deepEqual(new Set(down.chunks().map(item => item.source)), new Set(['a', 'b']), 'every source is tried before giving up');
  assert.equal(down.log.filter(item => item.probe).length, 2, 'cooled sources are retried as a last resort without new probes');
});

test('HTTP status handling: 401/403 re-resolved once, 404/410 switch at once, 408/429/5xx back off with Retry-After, 416 re-checked', async t => {
  const alpha = synthetic('alpha', 3 * CHUNK);
  const total = String(alpha.bytes.length);
  async function run(primary, options = {}) {
    const server = await serve(t, { 'alpha.gguf': alpha.bytes }, { a: primary });
    const { directory } = await workspace(t);
    const { instance } = service(t, { manifest: manifest(server.base, [alpha], ['a', 'b']), directory, options: { connections: 1, ...options } });
    await instance.init(); await until(() => ['ready', 'error'].includes(instance.snapshot().phase));
    assert.equal(instance.snapshot().phase, 'ready');
    assert.deepEqual(await fsp.readFile(path.join(directory, 'alpha.gguf')), alpha.bytes);
    return server.chunks();
  }
  let chunks = await run({ chunkReplies: [{ status: 403 }] });
  assert.deepEqual([chunks[0].status, chunks[1].start, chunks[1].source], [403, 0, 'a'], 'a single 403 is re-resolved on the same source');
  assert.ok(chunks.every(item => item.source === 'a'));

  chunks = await run({ chunkStatus: { status: 401 } });
  assert.deepEqual(chunks.filter(item => item.source === 'a').map(item => item.start), [0, 0], 'a second refusal disables the source');
  assert.ok(chunks.slice(2).every(item => item.source === 'b'));

  for (const status of [404, 410]) {
    chunks = await run({ chunkStatus: { status } });
    assert.equal(chunks.filter(item => item.source === 'a').length, 1, `${status} moves to the next source at once`);
  }

  for (const status of [408, 429, 503]) {
    chunks = await run({ chunkReplies: [{ status, headers: { 'retry-after': '0.3' } }] });
    assert.deepEqual([chunks[0].status, chunks[1].source, chunks[1].start], [status, 'a', 0], `${status} is retried on the same source`);
    assert.ok(chunks[1].at - chunks[0].at >= 250, `${status} waits for Retry-After`);
  }

  chunks = await run({ chunkReplies: [{ status: 416, headers: { 'content-range': `bytes */${total}` } }] });
  assert.deepEqual([chunks[0].status, chunks[1].source], [416, 'a'], '416 with the expected length is re-checked and retried');
  chunks = await run({ chunkStatus: { status: 416, headers: { 'content-range': 'bytes */1' } } });
  assert.equal(chunks.filter(item => item.source === 'a').length, 1, '416 for a different length moves to the next source');

  const options = { retryDelays: [1000, 2000, 4000], maxRetryDelayMs: 60_000 };
  assert.equal(models.retryDelay(0, undefined, options, () => 0.5), 1000);
  assert.equal(models.retryDelay(0, 5000, options, () => 0.5), 5000, 'a later Retry-After wins');
  assert.equal(models.retryDelay(9, 120_000, options, () => 1), 60_000, 'every wait is capped at 60 s');
  assert.equal(models.retryDelay(0, undefined, { retryDelays: [100_000], maxRetryDelayMs: 60_000 }, () => 1), 60_000);
});

test('insufficient disk space stops before any request and a later retry still downloads', async t => {
  const alpha = synthetic('alpha', 3 * CHUNK);
  const server = await serve(t, { 'alpha.gguf': alpha.bytes });
  const { directory } = await workspace(t);
  let available = 10 * KiB;
  const { instance } = service(t, { manifest: manifest(server.base, [alpha], ['a']), directory,
    statfs: async () => ({ bavail: available, bsize: 1 }), options: { reserveBytes: 4 * KiB } });
  await instance.init(); await finished(instance);
  assert.deepEqual([instance.snapshot().phase, instance.snapshot().errorCode], ['error', 'ENOSPC']);
  assert.equal(server.log.length, 0);
  assert.deepEqual(await fsp.readdir(directory), []);
  available = alpha.bytes.length + 4 * KiB;
  await instance.action('start'); await until(() => instance.snapshot().phase === 'ready');
  assert.equal(instance.snapshot().errorCode, '');
});

test('offline import copies only a file whose SHA-256 matches and never sends its path over IPC', async t => {
  const alpha = synthetic('alpha', 3 * CHUNK + 5), beta = synthetic('beta', 2 * CHUNK + 9);
  const { root, directory } = await workspace(t);
  const sources = path.join(root, 'chosen');
  await fsp.mkdir(sources);
  const files = {
    good: path.join(sources, 'renamed-by-user.gguf'), wrong: path.join(sources, 'alpha.gguf'), unknown: path.join(sources, 'other.gguf'),
  };
  await fsp.writeFile(files.good, alpha.bytes);
  await fsp.writeFile(files.wrong, crypto.randomBytes(beta.bytes.length));
  await fsp.writeFile(files.unknown, crypto.randomBytes(100));
  let choice = [], owners = [];
  const { instance, notified } = service(t, { manifest: manifest('http://127.0.0.1:9', [alpha, beta], ['a']), directory,
    preferences: memoryPreferences({ fund_model_auto: '0' }), chooseFiles: async owner => { owners.push(owner); return choice; } });
  await instance.init();
  assert.equal(instance.snapshot().phase, 'idle');
  const settle = () => until(() => instance.snapshot().phase !== 'importing');

  choice = [files.wrong];
  const started = await instance.action('import', 'owner-window');
  assert.equal(started.phase, 'importing');
  await settle();
  assert.equal(instance.snapshot().importCode, 'IMPORT_MISMATCH');
  assert.equal(fs.existsSync(path.join(directory, 'beta.gguf')), false);

  choice = [files.unknown];
  await instance.action('import'); await settle();
  assert.equal(instance.snapshot().importCode, 'IMPORT_UNKNOWN');

  choice = [files.good];
  await instance.action('import'); await settle();
  assert.deepEqual([instance.snapshot().importCode, instance.snapshot().ready], ['IMPORTED', 1]);
  assert.deepEqual(await fsp.readFile(path.join(directory, 'alpha.gguf')), alpha.bytes);
  assert.deepEqual(await fsp.readFile(files.good), alpha.bytes, 'the chosen original is copied, not moved');
  assert.deepEqual((await fsp.readdir(directory)).sort(), ['alpha.gguf', 'verified.json'], 'temporary import copies are removed');

  // Choosing several files where only some pass is reported as a partial import.
  const betaCopy = path.join(sources, 'beta-copy.gguf');
  await fsp.writeFile(betaCopy, beta.bytes);
  choice = [betaCopy, files.unknown];
  await instance.action('import'); await settle();
  assert.deepEqual([instance.snapshot().importCode, instance.snapshot().ready, instance.snapshot().phase], ['IMPORT_PARTIAL', 2, 'ready']);

  choice = [];
  await instance.action('import');
  assert.equal(instance.snapshot().importCode, 'IMPORT_PARTIAL', 'cancelling the chooser changes nothing');
  assert.equal(owners[0], 'owner-window');
  const leaked = JSON.stringify(notified);
  for (const value of [root, sources, 'renamed-by-user', 'chosen', '127.0.0.1', alpha.entry.sha256]) assert.equal(leaked.includes(value), false, value);
});

test('below the memory floor Main refuses download, import and the switch and never enables the review model', async t => {
  const alpha = synthetic('alpha', 2 * CHUNK);
  const server = await serve(t, { 'alpha.gguf': alpha.bytes });
  const low = await workspace(t);
  let chooser = 0;
  const { instance, notified } = service(t, { manifest: manifest(server.base, [alpha], ['a']), directory: low.directory, totalMemory: 8 * GiB,
    chooseFiles: async () => { chooser++; return []; } });
  await instance.init(); await wait(80);
  assert.deepEqual(instance.snapshot(), { phase: 'unsupported' }, 'only a fixed phase, no other field');
  for (const action of ['state', 'start', 'import', 'auto-on', 'auto-off', 'pause'])
    assert.deepEqual(await instance.action(action), { phase: 'unsupported' }, action);
  await wait(80);
  assert.deepEqual([server.log.length, chooser, notified.length], [0, 0, 0], 'Main refuses start and import and never opens a chooser');
  assert.equal(fs.existsSync(low.directory), false);
  assert.equal(instance.reviewEnabled(), false);

  // A nominal 16 GB machine with a large graphics reservation reports 14.5 GiB.
  const enough = await workspace(t);
  const sixteen = service(t, { manifest: manifest(server.base, [alpha], ['a']), directory: enough.directory, totalMemory: Math.floor(14.5 * GiB) });
  await sixteen.instance.init(); await until(() => sixteen.instance.snapshot().phase === 'ready');
  assert.equal(sixteen.instance.reviewEnabled(), true);
  assert.equal(models.MEMORY_FLOOR, 14 * GiB);
  // A common 12 GB machine reports less than 12 GiB and is never let through.
  const twelve = models.modelService({ enabled: true, manifest: manifest(server.base, [alpha], ['a']), directory: path.join(enough.root, 'twelve'),
    totalMemory: 12 * GiB - 1, fetch: () => { throw new Error('no request expected'); } });
  assert.deepEqual(twelve.snapshot(), { phase: 'unsupported' });
  assert.equal(models.MEMORY_FLOOR > 12 * GiB, true);
  await twelve.dispose();

  // Installed builds wait before the first automatic transfer; quitting cancels it.
  const delayed = await workspace(t);
  const deferred = service(t, { manifest: manifest(server.base, [alpha], ['a']), directory: delayed.directory, options: { autoStartDelayMs: 150 } });
  const count = server.log.length;
  await deferred.instance.init();
  assert.deepEqual([deferred.instance.snapshot().phase, server.log.length], ['idle', count]);
  await until(() => deferred.instance.snapshot().phase === 'ready');
  const cancelled = await workspace(t);
  const quitting = service(t, { manifest: manifest(server.base, [alpha], ['a']), directory: cancelled.directory, options: { autoStartDelayMs: 100 } });
  await quitting.instance.init(); await quitting.instance.dispose();
  const settled = server.log.length;
  await wait(200);
  assert.equal(server.log.length, settled, 'a pending automatic start is cancelled on quit');

  const off = await workspace(t);
  const before = server.log.length;
  const disabled = service(t, { manifest: manifest(server.base, [alpha], ['a']), directory: off.directory, preferences: memoryPreferences({ fund_model_auto: '0' }) });
  await disabled.instance.init(); await wait(80);
  assert.deepEqual([disabled.instance.snapshot().phase, disabled.instance.snapshot().auto, server.log.length], ['idle', false, before]);
  assert.equal(fs.existsSync(off.directory), false, 'reading state never creates the model directory');
  await disabled.instance.action('auto-on');
  await until(() => disabled.instance.snapshot().phase === 'ready');
  assert.equal(disabled.preferences.values.get('fund_model_auto'), '1');
});

test('turning automatic download off pauses the transfer and is remembered by Main', async t => {
  const alpha = synthetic('alpha', 12 * CHUNK);
  const server = await serve(t, { 'alpha.gguf': alpha.bytes }, { a: { pauseMs: 3 } });
  const { directory } = await workspace(t);
  const preferences = memoryPreferences();
  const list = manifest(server.base, [alpha], ['a']);
  const first = service(t, { manifest: list, directory, preferences });
  await first.instance.init(); await until(() => first.instance.snapshot().percent > 0);
  const value = await first.instance.action('auto-off');
  assert.deepEqual([value.phase, value.auto, preferences.values.get('fund_model_auto')], ['paused', false, '0']);
  await first.instance.dispose();
  const count = server.log.length;
  const second = service(t, { manifest: list, directory, preferences });
  await second.instance.init(); await wait(80);
  assert.deepEqual([second.instance.snapshot().phase, server.log.length], ['paused', count]);
});

test('a verified file is not rehashed or fetched again, and a replaced file is downloaded again', async t => {
  const alpha = synthetic('alpha', 2 * CHUNK + 3);
  const server = await serve(t, { 'alpha.gguf': alpha.bytes });
  const { directory } = await workspace(t);
  const list = manifest(server.base, [alpha], ['a']);
  const first = service(t, { manifest: list, directory });
  await first.instance.init(); await until(() => first.instance.snapshot().phase === 'ready');
  await first.instance.dispose();
  const count = server.log.length;
  const second = service(t, { manifest: list, directory });
  await second.instance.init();
  assert.deepEqual([second.instance.snapshot().phase, server.log.length], ['ready', count]);
  assert.equal(second.notified.some(item => item.phase === 'verifying'), false);
  await second.instance.dispose();

  const tampered = Buffer.from(alpha.bytes); tampered[7] ^= 1;
  await fsp.writeFile(path.join(directory, 'alpha.gguf'), tampered);
  const third = service(t, { manifest: list, directory });
  await third.instance.init(); await until(() => third.instance.snapshot().phase === 'ready' && server.log.length > count);
  assert.ok(third.notified.some(item => item.phase === 'verifying'));
  assert.deepEqual(await fsp.readFile(path.join(directory, 'alpha.gguf')), alpha.bytes);
});

test('IPC snapshots carry only fixed fields and the manifest names and sizes, without paths, URLs, hosts, hashes or messages', async t => {
  const alpha = synthetic('alpha', 3 * CHUNK), beta = synthetic('beta', 2 * CHUNK);
  // Beta is missing from `a` and unavailable from `b`, so its download fails.
  const server = await serve(t, { 'alpha.gguf': alpha.bytes }, { b: { status: 503 } });
  const { root, directory } = await workspace(t);
  const chosen = path.join(root, 'secret-folder', 'x.gguf');
  await fsp.mkdir(path.dirname(chosen)); await fsp.writeFile(chosen, crypto.randomBytes(alpha.bytes.length));
  const { instance, notified } = service(t, { manifest: manifest(server.base, [alpha, beta], ['a', 'b']), directory,
    chooseFiles: async () => [chosen], statfs: async () => ({ bavail: 1e12, bsize: 1 }), options: { rounds: 1 } });
  await instance.init(); await finished(instance);
  await instance.action('import'); await until(() => instance.snapshot().phase !== 'importing');
  const disabled = models.modelService({ enabled: false, directory, fetch, totalMemory: 64 * GiB });
  const low = models.modelService({ enabled: true, directory, fetch, totalMemory: 4 * GiB });
  const values = [...notified, instance.snapshot(), await instance.action('state'), await instance.action('not-an-action'), disabled.snapshot()];
  assert.ok(values.some(value => value.errorCode === 'NETWORK') && values.some(value => value.importCode === 'IMPORT_MISMATCH'));
  for (const value of [low.snapshot(), await low.action('start'), await low.action('import')]) assert.deepEqual(value, { phase: 'unsupported' });
  const phases = ['unavailable', 'idle', 'downloading', 'paused', 'verifying', 'importing', 'ready', 'error'];
  for (const value of values) {
    assert.deepEqual(Object.keys(value), [...models.SNAPSHOT_KEYS]);
    assert.ok(phases.includes(value.phase));
    assert.ok(['', ...models.ERROR_CODES].includes(value.errorCode));
    assert.ok(['', ...models.IMPORT_CODES].includes(value.importCode));
    for (const key of ['percent', 'ready', 'total']) assert.equal(typeof value[key], 'number');
    assert.equal(typeof value.auto, 'boolean');
    // The manifest's own names and sizes, nothing about this machine or the sources.
    assert.deepEqual(value.files, value.phase === 'unavailable' ? [] : [alpha, beta].map(({ entry }) => ({ name: entry.name, bytes: entry.bytes })));
  }
  const text = JSON.stringify(values.map(({ files, ...rest }) => rest));
  for (const secret of [root, directory, chosen, 'secret-folder', server.base, '127.0.0.1', 'http', '/', '\\', alpha.entry.sha256, 'alpha', 'Error'])
    assert.equal(text.includes(secret), false, `snapshot leaked ${secret}`);
  assert.equal(disabled.snapshot().phase, 'unavailable');
  assert.equal((await disabled.action('start')).phase, 'unavailable');
});

test('the preload bridge sends only fixed model action names and Main-only preferences stay out of renderer IPC', async () => {
  const calls = [], listeners = new Map(), exposed = {};
  const electron = {
    contextBridge: { exposeInMainWorld: (name, value) => { exposed[name] = value; } },
    ipcRenderer: { invoke: (...args) => { calls.push(args); return Promise.resolve(null); }, sendSync: () => null, send() {},
      on: (channel, listener) => listeners.set(channel, listener), removeListener: channel => listeners.delete(channel) },
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../preload.cjs'), 'utf8'), {
    require: name => { assert.equal(name, 'electron'); return electron; }, window: { addEventListener() {} }, document: { documentElement: { dataset: {} } },
  });
  const bridge = exposed.FundsDesktopModels;
  assert.deepEqual(Object.keys(bridge).sort(), ['import', 'pause', 'setAuto', 'start', 'state', 'subscribe']);
  await bridge.state(); await bridge.start(); await bridge.pause(); await bridge.import('C:\\untrusted.gguf');
  await bridge.setAuto(true); await bridge.setAuto('true'); await bridge.setAuto(false);
  assert.deepEqual(calls, ['state', 'start', 'pause', 'import', 'auto-on', 'auto-off', 'auto-off'].map(action => ['funds-trace:models', action]));
  const received = [];
  const unsubscribe = bridge.subscribe(value => received.push(value));
  listeners.get('funds-trace:models')({ sender: 'ignored' }, { phase: 'idle' });
  assert.deepEqual(received, [{ phase: 'idle' }]);
  unsubscribe(); assert.equal(listeners.has('funds-trace:models'), false);

  const preferences = require('../preferences.cjs');
  assert.equal(preferences.validPreference('fund_model_auto', '0'), true);
  assert.equal(preferences.validPreference('fund_model_auto', 'yes'), false);
  const sender = { id: 1, isDestroyed: () => false, mainFrame: { url: 'http://127.0.0.1:5/' } };
  const event = { sender, senderFrame: sender.mainFrame };
  const store = { getItem: () => '1', setItem: () => true, removeItem: () => true };
  for (const operation of ['get', 'set', 'remove'])
    assert.equal(preferences.preferenceRequest(store, event, 'http://127.0.0.1:5', new Set([1]), operation, 'fund_model_auto', '0'), null);
});

test('servers that ignore Range, stall mid-body or answer short ranges are handled without losing progress', async t => {
  const alpha = synthetic('alpha', 4 * CHUNK + 11);
  const server = await serve(t, { 'alpha.gguf': alpha.bytes }, { whole: { noRange: true }, stuck: { stallAfter: 2000 }, short: { short: true, delayMs: 30 } });
  const one = await workspace(t);
  const first = service(t, { manifest: manifest(server.base, [alpha], ['whole', 'stuck', 'short']), directory: one.directory,
    options: { stallTimeoutMs: 150 } });
  await first.instance.init(); await finished(first.instance);
  assert.equal(first.instance.snapshot().phase, 'ready');
  assert.deepEqual(await fsp.readFile(path.join(one.directory, 'alpha.gguf')), alpha.bytes);
  const chunks = server.chunks();
  assert.equal(chunks.some(item => item.source === 'whole'), false, 'a source without Range support is never used for chunks');
  assert.ok(chunks.some(item => item.source === 'stuck'), 'the stalled source was tried first');
  assert.ok(chunks.some(item => item.source === 'short' && item.start % CHUNK > 0 && item.start % CHUNK % 2000 === 0),
    'the next source resumed after the bytes the stalled source delivered');
  assert.ok(chunks.filter(item => item.source === 'short').length > 5, 'short answers are continued within the same chunk');
});

test('a network failure retries automatically once the waiting period ends', async t => {
  const alpha = synthetic('alpha', 2 * CHUNK);
  const behaviors = { a: { status: 503 } };
  const server = await serve(t, { 'alpha.gguf': alpha.bytes }, behaviors);
  const { directory } = await workspace(t);
  const { instance } = service(t, { manifest: manifest(server.base, [alpha], ['a']), directory, options: { rounds: 1, retryAfterErrorMs: 150 } });
  await instance.init(); await until(() => instance.snapshot().phase === 'error');
  assert.equal(instance.snapshot().errorCode, 'NETWORK');
  delete behaviors.a.status;
  await until(() => instance.snapshot().phase === 'ready');
  assert.equal(instance.snapshot().errorCode, '');
});

test('an offline import pauses and then continues a running or scheduled download unless the user turned it off', async t => {
  const alpha = synthetic('alpha', 2 * CHUNK + 1), beta = synthetic('beta', 10 * CHUNK + 3);
  const server = await serve(t, { 'alpha.gguf': alpha.bytes, 'beta.gguf': beta.bytes }, { a: { pauseMs: 3 } });
  const { root } = await workspace(t);
  const chosen = path.join(root, 'alpha-copy.gguf');
  await fsp.writeFile(chosen, alpha.bytes);
  const list = manifest(server.base, [alpha, beta], ['a']);

  const running = service(t, { manifest: list, directory: path.join(root, 'running'), chooseFiles: async () => [chosen] });
  await running.instance.init(); await until(() => running.instance.snapshot().percent > 0);
  await running.instance.action('import');
  await until(() => running.instance.snapshot().phase === 'ready');
  assert.equal(running.instance.snapshot().importCode, 'IMPORTED');

  // Importing during the delayed automatic start must not cancel it.
  const scheduled = service(t, { manifest: list, directory: path.join(root, 'scheduled'), chooseFiles: async () => [chosen], options: { autoStartDelayMs: 60_000 } });
  await scheduled.instance.init();
  assert.equal(scheduled.instance.snapshot().phase, 'idle');
  await scheduled.instance.action('import');
  await until(() => scheduled.instance.snapshot().phase === 'ready');
  assert.deepEqual(await fsp.readFile(path.join(root, 'scheduled', 'beta.gguf')), beta.bytes);

  let release;
  const off = service(t, { manifest: list, directory: path.join(root, 'off'),
    chooseFiles: () => new Promise(resolve => { release = () => resolve([chosen]); }) });
  await off.instance.init(); await until(() => off.instance.snapshot().percent > 0);
  const choosing = off.instance.action('import');
  await until(() => typeof release === 'function');
  release(); await choosing;
  await off.instance.action('auto-off');
  await until(() => off.instance.snapshot().phase !== 'importing');
  await wait(80);
  assert.deepEqual([off.instance.snapshot().phase, off.instance.snapshot().importCode], ['paused', 'IMPORTED']);
});

test('a write failure is reported as a fixed IO error', { skip: process.platform === 'win32' || process.getuid?.() === 0 }, async t => {
  const alpha = synthetic('alpha', 2 * CHUNK);
  const server = await serve(t, { 'alpha.gguf': alpha.bytes });
  const { directory } = await workspace(t);
  await fsp.mkdir(directory, { recursive: true });
  await fsp.chmod(directory, 0o500);
  t.after(() => fsp.chmod(directory, 0o700).catch(() => {}));
  const { instance } = service(t, { manifest: manifest(server.base, [alpha], ['a']), directory });
  await instance.init(); await finished(instance);
  assert.deepEqual([instance.snapshot().phase, instance.snapshot().errorCode], ['error', 'IO']);
});

test('Windows keeps models in LocalAppData under the existing FundsTrace folder; other platforms use user data', () => {
  const win = path.win32, roaming = 'C:\\Users\\SYN\\AppData\\Roaming', userData = win.join(roaming, 'FundsTrace');
  assert.equal(models.modelDirectory({ platform: 'win32', env: { LOCALAPPDATA: 'D:\\Profiles\\SYN\\Local' }, userData, appData: roaming }),
    'D:\\Profiles\\SYN\\Local\\FundsTrace\\models');
  for (const env of [{}, { LOCALAPPDATA: 'relative\\Local' }])
    assert.equal(models.modelDirectory({ platform: 'win32', env, userData, appData: roaming }), 'C:\\Users\\SYN\\AppData\\Local\\FundsTrace\\models');
  assert.equal(models.modelDirectory({ platform: 'darwin', env: { LOCALAPPDATA: 'C:\\x' }, userData: '/SYN/FundsTrace', appData: '/SYN' }),
    path.join('/SYN/FundsTrace', 'models'));
});

test('the production download session grants nothing and refuses non-HTTPS or credentialed hops', () => {
  const calls = {};
  const session = { fromPartition: (name, options) => {
    calls.partition = [name, options];
    return { setPermissionRequestHandler: handler => { calls.request = handler; }, setPermissionCheckHandler: handler => { calls.check = handler; },
      webRequest: { onBeforeRequest: handler => { calls.before = handler; } } };
  } };
  models.downloadSession(session);
  assert.deepEqual(calls.partition, ['funds-trace-models', { cache: false }], 'an in-memory partition separate from the business session');
  let granted; calls.request(null, 'media', value => { granted = value; });
  assert.equal(granted, false); assert.equal(calls.check(), false);
  const decide = url => { let result; calls.before({ url }, value => { result = value; }); return result.cancel; };
  assert.equal(decide('https://modelscope.cn/models/x/resolve/master/x.gguf'), false);
  for (const url of ['http://cdn.example.invalid/x.gguf', 'https://user:pass@cdn.example.invalid/x.gguf', 'file:///C:/x.gguf', 'http://127.0.0.1:1/x.gguf'])
    assert.equal(decide(url), true, url);
});

test('a damaged manifest disables models without failing, and every request omits credentials', async t => {
  const { root, directory } = await workspace(t);
  const broken = path.join(root, 'model-manifest.json');
  await fsp.writeFile(broken, '{"schema":1,"files":[');
  const unavailable = models.modelService({ enabled: true, manifestFile: broken, directory, totalMemory: 32 * GiB, fetch });
  await unavailable.init();
  assert.equal(unavailable.snapshot().phase, 'unavailable');
  assert.equal((await unavailable.action('start')).phase, 'unavailable');
  assert.equal(fs.existsSync(directory), false);
  await unavailable.dispose();

  const alpha = synthetic('alpha', 3 * CHUNK);
  const server = await serve(t, { 'alpha.gguf': alpha.bytes });
  const inits = [];
  const instance = models.modelService({ enabled: true, manifest: manifest(server.base, [alpha], ['a']), directory, totalMemory: 32 * GiB,
    allowLoopback: true, statfs: async () => ({ bavail: 1e12, bsize: 1 }),
    fetch: (url, init) => { inits.push(init); return fetch(url, init); },
    options: { chunkSize: CHUNK, writeBuffer: 16 * KiB, probeBytes: PROBE, retryDelays: [5], autoStartDelayMs: 0 } });
  t.after(() => instance.dispose());
  await instance.init(); await until(() => instance.snapshot().phase === 'ready');
  assert.ok(inits.length > 0 && inits.every(init => init.credentials === 'omit' && init.redirect === 'follow'));
});

test('a verified model clears leftover resume data, and pausing stops startup rehashing', async t => {
  const alpha = synthetic('alpha', 2 * CHUNK + 5);
  const server = await serve(t, { 'alpha.gguf': alpha.bytes });
  const { directory } = await workspace(t);
  await fsp.mkdir(directory, { recursive: true });
  await fsp.writeFile(path.join(directory, 'alpha.gguf'), alpha.bytes);
  await fsp.writeFile(path.join(directory, 'alpha.gguf.part'), 'stale');
  await fsp.writeFile(path.join(directory, 'alpha.gguf.part.json'), '{"version":1}');
  const list = manifest(server.base, [alpha], ['a']);
  const first = service(t, { manifest: list, directory });
  const initializing = first.instance.init();
  // The start waits on the same startup rehash; pausing it stops that hash too.
  await first.instance.action('start');
  const paused = await first.instance.action('pause');
  await initializing;
  assert.equal(paused.ready, 0, 'the interrupted rehash did not mark the model ready');
  assert.ok(['idle', 'paused'].includes(first.instance.snapshot().phase));
  assert.equal(server.log.length, 0);
  await first.instance.action('start');
  await until(() => first.instance.snapshot().phase === 'ready');
  assert.equal(server.log.length, 0, 'the present file was verified, not downloaded');
  assert.deepEqual((await fsp.readdir(directory)).sort(), ['alpha.gguf', 'verified.json'], 'orphan resume data was removed');
});

test('a disk failure remains the reported cause even when the stall timer fires during the write', async () => {
  const stream = new ReadableStream({ start(controller) { controller.enqueue(new Uint8Array(8)); } });
  const response = new Response(stream, { status: 206, headers: { 'content-range': 'bytes 0-15/16' } });
  const failure = Object.assign(new Error('disk'), { code: 'EIO', fatal: true });
  await assert.rejects(models.transfer({ fetch: async () => response, url: 'https://example.invalid/x.gguf', start: 0, end: 15, bytes: 16,
    signal: new AbortController().signal, stallMs: 10, onData: async () => { await wait(40); throw failure; } }), error => error === failure);
});

test('a failing last file (the embedding model) leaves the review models ready and recorded for the backend', async t => {
  const first = synthetic('first', 2 * CHUNK + 5), second = synthetic('second', CHUNK + 9), review = synthetic('review', 3 * CHUNK);
  const embed = synthetic('embed', 2 * CHUNK + 1);
  const files = Object.fromEntries([first, second, review, embed].map(item => [item.entry.name, item.bytes]));
  // Only the embedding file is served corrupt: the server corrupts by source, so it has a source of its own.
  const server = await serve(t, files, { bad: { corrupt: true } });
  const list = models.readManifest({ schema: 1, files: [first, second, review, embed].map(item => ({ ...item.entry,
    sources: [{ id: item === embed ? 'bad' : 'good', url: `${server.base}/${item === embed ? 'bad' : 'good'}/${item.entry.name}` }] })) },
  { allowLoopback: true });
  const { directory } = await workspace(t);
  const { instance } = service(t, { manifest: list, directory });
  await instance.init(); await finished(instance);
  assert.deepEqual([instance.snapshot().phase, instance.snapshot().errorCode, instance.snapshot().ready, instance.snapshot().total],
    ['error', 'CHECKSUM', 3, 4]);
  // The backend reads verified.json per weight: the three review models are usable without the fourth.
  const verified = JSON.parse(await fsp.readFile(path.join(directory, 'verified.json'), 'utf8'));
  assert.deepEqual(Object.keys(verified.files).sort(), ['first.gguf', 'review.gguf', 'second.gguf']);
  assert.ok(!fs.existsSync(path.join(directory, 'embed.gguf')));
});
