'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { createHash, randomBytes } = require('node:crypto');
const { zstdDecompressSync } = require('node:zlib');
const { createFileTransfer } = require('../file-transfer.cjs');

const MiB = 1024 * 1024, chunk = 8 * MiB;
const digest = b => createHash('sha256').update(b).digest('hex');
const key = () => randomBytes(32).toString('base64url');
const file = (size = 33 * MiB) => ({ name: '样例 文件.csv', bytes: new ArrayBuffer(size) });
const gone = () => Response.json({}, { status: 410 });
const busy = () => Response.json({}, { status: 429 });
const next = () => new Promise(resolve => setImmediate(resolve));

// Only synthetic objects exist in the relay. Each accepted upload has the
// same name, size, digest and TTL contract as /api/transfers.
function relay(hooks = {}) {
  const uploadKey = key();
  const posts = [], deletes = [], info = [], progress = [], ids = new Set();
  let active = 0, peak = 0, clock = 1700000000000, live = true, probes = 0;
  const sender = createFileTransfer({ uploadKey, now: () => clock, isCurrent: () => live,
    async request(url, init) {
      const path = new URL(url).pathname;
      const { method, headers, body } = init;
      peak = Math.max(peak, ++active);
      try {
        await next();
        assert.equal(new URL(url).origin, 'https://transfer.fundstrace.cn');
        assert.equal(headers.Authorization, path === '/api/info' ? undefined : 'Bearer ' + uploadKey);
        if (path === '/api/transfer/ready') {
          probes++;
          return await hooks.ready?.(probes) || Response.json({ protocol: 'FTX1', ready: true });
        }
        if (path === '/api/transfer/progress') {
          assert.equal(method, 'GET');
          assert.equal(headers['X-FT-Ticket'], undefined);
          const row = posts.find(r => r.init.headers['X-FT-Upload-Id'] === headers['X-FT-Upload-Id']);
          assert.ok(row);
          progress.push(row);
          return await hooks.progress?.(row) || Response.json({ received: row.body.length });
        }
        if (method === 'POST') {
          assert.equal(path, '/api/transfers');
          assert.equal(headers['Content-Length'], String(body.length));
          assert.ok(body.length <= 10 * MiB);
          const id = headers['X-FT-Upload-Id'];
          assert.match(id, /^[a-f0-9]{32}$/);
          assert.ok(!ids.has(id));
          ids.add(id);
          const name = decodeURIComponent(headers['X-FT-Name']);
          const data = { name, size: body.length, sha256: digest(body), expiresAt: clock + 300000, ticket: key() };
          const row = { data, body, init };
          posts.push(row);
          return await hooks.post?.(row, posts) || Response.json(data, { status: 201 });
        }
        const part = posts.find(r => r.data.ticket === headers['X-FT-Ticket']);
        assert.ok(part);
        if (method === 'DELETE') {
          assert.equal(path, '/api/transfers');
          deletes.push(part);
          const reply = await hooks.remove?.(part, deletes);
          if (reply) return reply;
          if (part.gone) return gone();
          part.gone = true;
          return Response.json({ revoked: true });
        }
        assert.equal(path, '/api/info');
        info.push(part);
        return await hooks.inspect?.(part, info) || (part.gone ? gone() : Response.json(part.data));
      } finally { active--; }
    } });
  return { sender, posts, info, progress, deletes, uploadKey, peak: () => peak,
    expire() { clock += 300000; }, detach() { live = false; },
    consume() { for (const row of posts) row.gone = true; } };
}

async function nextStatus(sender) {
  const end = Date.now() + 15000;
  while (Date.now() < end) {
    const result = await sender.status();
    if (result.state !== 'sending') return result;
    assert.equal(result.ticket, undefined);
    assert.equal(result.expiresAt, undefined);
    await new Promise(resolve => setTimeout(resolve, 5));
  }
  assert.fail('batch did not settle');
}

function checkBatch(r, upload, input, batch) {
  const source = Buffer.from(input.bytes);
  const sha256 = digest(source);
  const prefix = 'ft-' + sha256.slice(0, 16);
  const partCount = Math.ceil(source.length / chunk);
  assert.equal(upload.ok, true);
  assert.equal(upload.size, source.length);
  assert.equal(upload.batch, batch);
  assert.equal(upload.partCount, partCount);
  assert.equal(upload.batches, Math.ceil(partCount / 4));
  const objects = r.posts.slice((batch - 1) * 6);
  const manifest = objects.pop(), ack = objects.pop();
  assert.equal(ack.data.name, prefix + '.ack' + batch + '.txt');
  assert.ok(ack.body.equals(Buffer.from('FTACK4:' + sha256 + ':' + batch, 'ascii')));
  assert.ok(!JSON.stringify(upload).includes(ack.data.ticket));
  assert.ok(!JSON.stringify(upload).includes(ack.init.headers['X-FT-Upload-Id']));
  assert.equal(objects.length, Math.min(partCount - (batch - 1) * 4, 4));
  assert.equal(manifest.data.name, prefix + '.batch' + batch + '.txt');
  assert.ok(manifest.body.length <= 4096);
  assert.equal(upload.ticket, 'M' + manifest.data.ticket + ':' + sha256 + ':' + batch);
  assert.equal(upload.ticket.length, 111);
  assert.ok(!JSON.stringify(upload).includes(r.uploadKey));
  assert.ok(!manifest.body.includes(r.uploadKey));
  const parts = objects.map(({ data, body }, i) => {
    const index = (batch - 1) * 4 + i + 1;
    assert.equal(data.name, prefix + '.part' + index + '.txt');
    assert.ok(!JSON.stringify(upload).includes(data.ticket));
    const raw = source.subarray((index - 1) * chunk, index * chunk);
    const packed = body.length < raw.length;
    const decoded = packed ? zstdDecompressSync(body, { maxOutputLength: raw.length }) : body;
    assert.ok(decoded.equals(raw));
    return { index, bytes: raw.length, wire: body.length, codec: packed ? 'zstd' : 'raw',
      sha256: digest(raw), ticket: data.ticket };
  });
  assert.deepEqual(JSON.parse(manifest.body), { v: 4, title: input.name, bytes: source.length, sha256, batch, ack: ack.data.ticket, parts });
  assert.equal(upload.wireSize, parts.reduce((n, part) => n + part.wire, 0));
  return parts;
}

test('80 MiB in three rounds, real slice compression, raw fallback and one manifest per round', async () => {
  const r = relay(), input = file(80 * MiB);
  const data = new Uint8Array(input.bytes);
  for (let i = 0; i < 10; i++) data.fill(65 + i, i * chunk, (i + 1) * chunk);
  data.set(randomBytes(chunk), chunk);
  const first = await r.sender.send(input);
  assert.deepEqual(checkBatch(r, first, input, 1).map(p => p.codec), ['zstd', 'raw', 'zstd', 'zstd']);
  assert.equal((await r.sender.status()).ticket, first.ticket);
  assert.equal((await r.sender.send(file(8))).code, 'BUSY');
  // Losing only the manifest can never trigger the next round.
  r.posts.at(-1).gone = true;
  const partial = await r.sender.status();
  assert.equal(partial.state, 'receiving');
  assert.equal(partial.ticket, undefined);
  assert.equal(r.posts.length, 6);
  for (const round of [2, 3]) {
    r.consume();
    const results = await Promise.all(Array.from({ length: 8 }, () => r.sender.status()));
    assert.ok(results.every(item => item.state === 'sending' && item.batch === round && !item.ticket && !item.expiresAt));
    const ready = await nextStatus(r.sender);
    assert.equal(ready.state, 'ready');
    checkBatch(r, ready, input, round);
    assert.equal((await r.sender.status()).ticket, ready.ticket);
    assert.equal(r.posts.length, round === 2 ? 12 : 16);
  }
  r.consume();
  const done = { ok: true, state: 'confirmed', batch: 3, batches: 3, partCount: 10 };
  assert.deepEqual(await r.sender.status(), done);
  assert.deepEqual(await r.sender.status(), done);
  assert.deepEqual(r.progress.map(row => r.posts.indexOf(row)), [4, 10, 14]);
  assert.equal(r.deletes.length, 0);
  assert.equal((await r.sender.send(file(12))).ok, true);
  await r.sender.close();
  assert.equal(r.peak(), 2);
});

test('the last partial slice may be one byte and cannot inherit the first slice or its ticket', async () => {
  const r = relay(), input = file(32 * MiB + 1);
  new Uint8Array(input.bytes)[32 * MiB] = 66;
  const first = await r.sender.send(input);
  checkBatch(r, first, input, 1);
  r.consume();
  assert.equal((await r.sender.status()).state, 'sending');
  const second = await nextStatus(r.sender);
  const [last] = checkBatch(r, second, input, 2);
  assert.equal(last.wire, 1);
  assert.equal(last.codec, 'raw');
  assert.deepEqual(await r.sender.revoke(), { ok: true, state: 'gone' });
  assert.equal(r.deletes.length, 3);
});

test('untrusted, duplicate or failed receipts stop the batch and withdraw known accepted objects', async () => {
  for (const fault of ['busy', 'lost', 'digest', 'reuse', 'ack', 'manifest']) {
    const r = relay({ post(row, posts) {
      const i = posts.length;
      if (i === 2 && fault === 'busy') return busy();
      if (i === 2 && fault === 'lost') throw Error('ambiguous');
      if (i === 2 && fault === 'digest') row.data.sha256 = 'f'.repeat(64);
      if (i === 2 && fault === 'reuse') row.data.ticket = posts[0].data.ticket;
      if ((i === 5 && fault === 'ack') || (i === 6 && fault === 'manifest')) return busy();
    } });
    const result = await r.sender.send(file());
    assert.equal(result.ok, false);
    assert.equal(result.ticket, undefined);
    assert.equal(result.safeOffline, undefined);
    assert.equal(r.posts.length, fault === 'manifest' ? 6 : fault === 'ack' ? 5 : 2);
    assert.equal(r.deletes.length, fault === 'manifest' ? 5 : fault === 'ack' ? 4 : 1);
    assert.equal((await r.sender.status()).state, 'idle');
    assert.equal(r.peak(), 2);
  }
});

test('no next round after local expiry, including while the last info response is pending', async () => {
  for (const inFlight of [false, true]) {
    const r = relay({ inspect(_row, info) { if (info.length === 5) r.expire(); } });
    await r.sender.send(file());
    r.consume();
    if (!inFlight) r.expire();
    const result = await r.sender.status();
    assert.deepEqual(result, { ok: true, state: 'gone', batch: 1, batches: 2, partCount: 5 });
    assert.equal(r.posts.length, 6);
    assert.equal(r.deletes.length, 6);
    assert.equal(r.peak(), 2);
  }
});

test('a failed revoke cannot be mistaken for consumption, even if all objects later vanish', async () => {
  const r = relay({ remove(_row, list) { if (list.length === 1) return busy(); } });
  await r.sender.send(file());
  assert.equal((await r.sender.revoke()).ok, false);
  r.consume();
  assert.equal((await r.sender.status()).ticket, undefined);
  assert.equal(r.posts.length, 6);
  assert.deepEqual(await r.sender.revoke(), { ok: true, state: 'gone' });
  assert.equal(r.deletes.length, 7);
});

test('failed second round retains its terminal error, never replays a POST and never suggests offline', async () => {
  for (const stage of ['preflight', 'manifest']) {
    const r = relay({
      ready(i) { if (stage === 'preflight' && i === 2) throw Object.assign(Error(), { code: 'ENETUNREACH' }); },
      post(_row, posts) { if (stage === 'manifest' && posts.length === 9) return busy(); },
    });
    await r.sender.send(file());
    r.consume();
    const first = await r.sender.status();
    assert.equal(first.state, 'sending');
    assert.equal(first.batch, 2);
    assert.equal(first.ticket, undefined);
    const result = await nextStatus(r.sender);
    assert.equal(result.state, 'gone');
    assert.equal(result.ok, false);
    assert.equal(result.batch, 2);
    assert.ok(!result.ticket && !result.safeOffline);
    assert.deepEqual(await r.sender.status(), result);
    assert.equal(r.posts.length, stage === 'manifest' ? 9 : 6);
    assert.equal(r.deletes.length, stage === 'manifest' ? 2 : 0);
  }
});

test('a late second-round POST may only be withdrawn after close, revoke or navigation', async () => {
  for (const action of ['close', 'revoke', 'detach']) {
    const gate = Promise.withResolvers(), wait = Promise.withResolvers();
    const r = relay({ post(row, posts) {
      if (posts.length === 7) { wait.resolve(row); return gate.promise; }
    } });
    await r.sender.send(file());
    r.consume();
    const nextRound = await r.sender.status();
    assert.equal(nextRound.state, 'sending');
    assert.equal(nextRound.ticket, undefined);
    const row = await wait.promise;
    const status = await r.sender.status();
    assert.equal(status.state, 'sending');
    assert.equal(status.batch, 2);
    assert.equal(status.ticket, undefined);
    if (action === 'detach') r.detach();
    else {
      const result = await r.sender[action]();
      assert.equal(result.beforeUpload, undefined);
      assert.equal(result.revoked, undefined);
      assert.ok(row.init.signal.aborted);
    }
    gate.resolve();
    const retired = await nextStatus(r.sender);
    assert.ok(!retired.ticket);
    for (let i = 0; i < 10 && !r.deletes.length; i++) await next();
    assert.equal(r.posts.length, 7);
    assert.equal(r.deletes.length, 1);
    assert.equal(r.deletes[0], row);
  }
});

test('a serial poll retires the old deadline immediately, even while the new preflight is stalled', async () => {
  const barrier = Promise.withResolvers();
  const r = relay({ ready(i) { if (i === 2) return barrier.promise; } });
  await r.sender.send(file());
  r.consume();
  const pending = await r.sender.status();
  assert.equal(pending.state, 'sending');
  assert.equal(pending.batch, 2);
  assert.ok(!pending.ticket && !pending.expiresAt);
  r.expire();
  assert.deepEqual(await r.sender.status(), pending);
  barrier.resolve();
  const result = await nextStatus(r.sender);
  assert.equal(result.state, 'ready');
  assert.equal(result.batch, 2);
  assert.ok(result.ticket);
  assert.equal(r.posts.length, 9);
  await r.sender.close();
});

test('only the manifest then ack are polled; missing data alone never authorizes the next round', async () => {
  const r = relay();
  const first = await r.sender.send(file());
  const ack = r.posts.at(-2), manifest = r.posts.at(-1);
  assert.equal((await r.sender.status()).ticket, first.ticket);
  assert.deepEqual(r.info, [manifest]);
  for (const row of r.posts) if (row !== ack) row.gone = true;
  for (let i = 0; i < 3; i++) {
    const waiting = await r.sender.status();
    assert.equal(waiting.state, 'receiving');
    assert.equal(waiting.batch, 1);
    assert.equal(waiting.ticket, undefined);
  }
  assert.deepEqual(r.info, [manifest, manifest, ack, ack, ack]);
  assert.equal(r.progress.length, 0);
  assert.equal(r.posts.length, 6);
  ack.gone = true;
  assert.equal((await r.sender.status()).state, 'sending');
  assert.deepEqual(r.progress, [ack]);
  assert.equal((await nextStatus(r.sender)).batch, 2);
  // With all final data claimed but the last ack unused, no confirmation.
  r.consume();
  r.posts.at(-2).gone = false;
  assert.equal((await r.sender.status()).state, 'receiving');
  assert.notEqual((await r.sender.revoke()).state, 'confirmed');
  assert.equal((await r.sender.status()).state, 'gone');
});

test('missing, denied, malformed or stale ack history, unclaimed parts and expiry fail closed', async () => {
  for (const fault of ['restart', 'denied', 'short', 'type', 'network', 'partial', 'expired', 'live manifest']) {
    let manifestChecks = 0;
    const r = relay({
      inspect(row) {
        if (fault === 'live manifest' && row === r.posts.at(-1) && ++manifestChecks === 2) {
          return Response.json(row.data);
        }
      },
      progress(row) {
        if (fault === 'restart') return Response.json({}, { status: 404 });
        if (fault === 'denied') return Response.json({}, { status: 403 });
        if (fault === 'short') return Response.json({ received: row.body.length - 1 });
        if (fault === 'type') return Response.json({ received: String(row.body.length) });
        if (fault === 'network') throw Error('lost reply');
        if (fault === 'expired') r.expire();
      },
    });
    await r.sender.send(file());
    r.consume();
    if (fault === 'partial') r.posts[1].gone = false;
    const result = await r.sender.status();
    assert.equal(result.state, 'gone', fault);
    assert.equal(result.ok, fault === 'expired', fault);
    assert.equal(result.batch, 1);
    assert.equal(result.ticket, undefined);
    assert.equal(r.posts.length, 6);
    assert.equal(r.deletes.length, 6);
    assert.equal(r.progress.length, ['partial', 'live manifest'].includes(fault) ? 0 : 1);
    assert.deepEqual(await r.sender.status(), result);
    await r.sender.close();
  }
});

test('a late successful ack history query can never confirm after revoke or close', async () => {
  for (const action of ['revoke', 'close']) {
    const pending = Promise.withResolvers(), barrier = Promise.withResolvers();
    const r = relay({ progress() { pending.resolve(); return barrier.promise; } });
    const input = file(16 * MiB);
    new Uint8Array(input.bytes).set(randomBytes(16 * MiB));
    assert.equal((await r.sender.send(input)).batches, 1);
    r.consume();
    const poll = r.sender.status();
    await pending.promise;
    const result = await r.sender[action]();
    barrier.resolve();
    assert.notEqual(result.state, 'confirmed');
    assert.notEqual((await poll).state, 'confirmed');
    assert.notEqual((await r.sender.status()).state, 'confirmed');
    assert.equal(r.posts.length, 4);
  }
});
