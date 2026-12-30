'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const http = require('node:http');
const { createHash, randomBytes } = require('node:crypto');
const { EventEmitter, once } = require('node:events');
const path = require('node:path');
const fs = require('node:fs');
const vm = require('node:vm');
const transfer = require('../file-transfer.cjs');
const { createFileTransfer } = transfer;

const uploadKey = randomBytes(32).toString('base64url');
const origin = 'https://transfer.fundstrace.cn';
const bytes = new TextEncoder().encode('local test only').buffer;
const file = { name: '样本 é.txt', bytes };
const ticket = randomBytes(32).toString('base64url');
const meta = {
  name: file.name, size: bytes.byteLength, expiresAt: Date.now() + 300000,
  sha256: createHash('sha256').update(Buffer.from(bytes)).digest('hex'),
};
const receipt = () => Response.json({ ticket, ...meta }, { status: 201 });
const ready = () => Response.json({ protocol: 'FTX1', ready: true });
const accepted = { ok: true, ticket, size: meta.size, expiresAt: meta.expiresAt };

test('local relay sees only the fixed routes, measured progress and scoped headers; one explicit POST', async t => {
  const posts = Promise.withResolvers(), finish = Promise.withResolvers();
  let progress = 0, gone = false;
  const records = [], requests = [];
  const server = http.createServer(async (req, res) => {
    const json = (status, data) => {
      res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8' });
      res.end(JSON.stringify(data));
    };
    records.push({ method: req.method, url: req.url, headers: req.headers });
    if (req.url === '/api/transfer/ready') return json(200, { protocol: 'FTX1', ready: true });
    if (req.url === '/api/transfer/progress') {
      if (!progress++) return json(404, {});
      return json(200, { received: progress === 2 ? 6 : 1 });
    }
    if (req.url === '/api/transfers' && req.method === 'POST') {
      const parts = [];
      for await (const part of req) parts.push(part);
      posts.resolve(Buffer.concat(parts));
      await finish.promise;
      return json(201, { ...meta, ticket, ignored: uploadKey });
    }
    if (req.url === '/api/info') return gone ? json(410, {}) : json(200, meta);
    if (req.method === 'DELETE' && req.url === '/api/transfers') return json(200, { revoked: true });
    json(404, {});
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(() => { finish.resolve(); server.close(); server.closeAllConnections(); });
  const sender = createFileTransfer({ uploadKey, request(url, init) {
    requests.push({ url, init });
    return fetch('http://127.0.0.1:' + server.address().port + new URL(url).pathname, { ...init, redirect: 'error' });
  } });
  assert.deepEqual(await sender.status(), { ok: true, state: 'idle' });
  assert.equal(requests.length, 0);
  const upload = sender.send({ ...file, name: file.name.normalize('NFD') });
  assert.equal((await sender.send(file)).code, 'BUSY');
  assert.deepEqual(await posts.promise, Buffer.from(bytes));
  assert.equal((await sender.revoke()).code, 'BUSY');
  for (const received of [0, 6, 6]) {
    assert.deepEqual(await sender.status(), { ok: true, state: 'sending', received, size: meta.size });
  }
  finish.resolve();
  assert.deepEqual(await upload, accepted);
  assert.equal((await sender.send(file)).code, 'BUSY');
  assert.deepEqual(await sender.status(), { ok: true, state: 'ready', size: meta.size, expiresAt: meta.expiresAt });
  assert.deepEqual(await sender.revoke(), { ok: true, revoked: true });
  assert.deepEqual(await sender.status(), { ok: true, state: 'gone' });
  assert.equal(records.filter(r => r.method === 'POST').length, 1);
  assert.equal(records.filter(r => r.method === 'DELETE').length, 1);
  const post = records.find(r => r.method === 'POST').headers;
  assert.equal(post['content-type'], 'application/octet-stream');
  assert.equal(post['content-length'], String(bytes.byteLength));
  assert.equal(post['x-ft-name'], encodeURIComponent(file.name));
  assert.match(post['x-ft-upload-id'], /^[0-9a-f]{32}$/);
  for (const { url, init } of requests) {
    assert.equal(new URL(url).origin, origin);
    assert.equal(new URL(url).search, '');
    assert.equal(init.redirect, 'error');
    assert.equal(init.credentials, 'omit');
    assert.equal(init.cache, 'no-store');
  }
  for (const { url, method, headers } of records) {
    assert.equal(headers.authorization, url === '/api/info' ? undefined : 'Bearer ' + uploadKey);
    assert.equal(headers['x-ft-ticket'], method === 'DELETE' || url === '/api/info' ? ticket : undefined);
    assert.equal(headers['x-ft-upload-id'], url.endsWith('/progress') || method === 'POST' ? post['x-ft-upload-id'] : undefined);
    assert.equal(headers.cookie, undefined);
  }
  gone = true;
  assert.deepEqual(await sender.send(file), accepted);
  assert.deepEqual(await sender.status(), { ok: true, state: 'gone' });
  assert.deepEqual(await sender.close(), { ok: true });
  assert.equal(records.filter(r => r.method === 'DELETE').length, 1);
});

test('preflight is mandatory and is the only place to recommend offline confirmation', async () => {
  const unreachable = () => { throw Object.assign(Error(uploadKey), { code: 'ENETUNREACH' }); };
  for (const [reply, code, key = uploadKey] of [
    [unreachable, 'UNCONFIGURED', ''], [unreachable, 'DENIED', 'x'.repeat(42)],
    [unreachable, 'OFFLINE'], [() => Response.json({ offline: true }, { status: 503 }), 'OFFLINE'],
    [() => { throw Object.assign(Error(), { code: 'ETIMEDOUT' }); }, 'OFFLINE'],
    [() => { throw Object.assign(Error(), { cause: { code: 'ETIMEDOUT' } }); }, 'OFFLINE'],
    [() => { throw Object.assign(Error(), { code: 'ABORT_ERR' }); }, 'UNAVAILABLE'],
    [() => { throw Object.assign(Error(), { code: 'ECONNRESET' }); }, 'UNAVAILABLE'],
    [() => ({ status: 200, headers: { 'content-type': 'application/json' }, body: (async function* () {
      yield Buffer.from('{"protocol":');
      throw Object.assign(Error(), { code: 'ETIMEDOUT' });
    })() }), 'UNAVAILABLE'],
    [() => Response.json({ ready: true, offline: true }, { status: 503 }), 'UNAVAILABLE'],
    [() => Response.json({ offline: true }, { status: 401 }), 'DENIED'],
    [() => Response.json({ error: uploadKey }, { status: 403 }), 'DENIED'],
    [() => Response.json({}, { status: 429 }), 'BUSY'],
    [() => Response.redirect('https://example.invalid'), 'UNAVAILABLE'],
    [() => Response.json({ protocol: 'other', ready: true }), 'UNAVAILABLE'],
    [() => new Response('<html>' + uploadKey), 'UNAVAILABLE'],
    [() => Response.json({ ready: true, protocol: 'FTX1', extra: 'x'.repeat(8192) }), 'UNAVAILABLE'],
    [() => { throw Object.assign(Error(uploadKey), { code: 'CERT_HAS_EXPIRED' }); }, 'UNAVAILABLE'],
  ]) {
    const calls = [];
    const sender = createFileTransfer({ uploadKey: key, request(url, init) {
      calls.push([url, init.method]);
      return reply();
    } });
    const result = await sender.send(file);
    assert.equal(result.code, code);
    assert.equal(result.safeOffline, ['OFFLINE', 'UNCONFIGURED'].includes(code) ? true : undefined);
    assert.ok(!JSON.stringify(result).includes(uploadKey));
    assert.deepEqual(calls, key === uploadKey ? [[origin + '/api/transfer/ready', 'GET']] : []);
    assert.deepEqual(await sender.status(), { ok: true, state: 'idle' });
  }
});

test('only an unanswered preflight crossing its 5s deadline allows fallback, never navigation or a started POST', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  for (const phase of ['preflight', 'navigation', 'post']) {
    const waiting = Promise.withResolvers();
    const calls = [];
    const sender = createFileTransfer({ uploadKey, request(_url, { signal, method }) {
      calls.push(method);
      if (phase === 'post' && method === 'GET') return ready();
      return new Promise((_resolve, reject) => {
        signal.addEventListener('abort', () => reject(Object.assign(Error(), { code: 'ABORT_ERR' })), { once: true });
        waiting.resolve(signal);
      });
    } });
    const sending = sender.send(file);
    const signal = await waiting.promise;
    if (phase === 'post') {
      assert.equal((await sender.ready()).code, 'BUSY');
      t.mock.timers.tick(59999);
    } else t.mock.timers.tick(4999);
    assert.equal(signal.aborted, false);
    if (phase === 'navigation') await sender.close();
    t.mock.timers.tick(1);
    assert.equal(signal.aborted, true);
    const result = await sending;
    assert.equal(result.code, { preflight: 'OFFLINE', navigation: 'DENIED', post: 'UNKNOWN' }[phase]);
    assert.equal(result.safeOffline, phase === 'preflight' ? true : undefined);
    assert.deepEqual(calls, phase === 'post' ? ['GET', 'POST'] : ['GET']);
  }
});

test('lost or mismatched upload results never retry, return credentials or offer a different channel', async () => {
  for (const [reply, code = 'UNKNOWN'] of [
    [() => { throw Object.assign(Error(uploadKey), { code: 'ENETUNREACH' }); }],
    [() => { throw Object.assign(Error(uploadKey), { code: 'ETIMEDOUT' }); }],
    [() => Response.json({ offline: true }, { status: 503 })],
    [() => Response.json({ offline: true }, { status: 403 }), 'DENIED'],
    [() => Response.redirect('https://example.invalid/')],
    ...[{ name: 'other.txt' }, { size: 1 }, { expiresAt: 1 }, { ticket: uploadKey },
      { ticket: 'invalid' }, { sha256: '0'.repeat(64) }].map(change => [
      () => Response.json({ ticket, ...meta, ...change }, { status: 201 }),
    ]),
  ]) {
    const calls = [];
    const sender = createFileTransfer({ uploadKey, request(url, init) {
      calls.push([url, init.method]);
      return init.method === 'GET' ? ready() : reply();
    } });
    const result = await sender.send(file);
    assert.equal(result.code, code);
    assert.ok(!result.safeOffline && !JSON.stringify(result).includes(uploadKey));
    assert.deepEqual(calls, [[origin + '/api/transfer/ready', 'GET'], [origin + '/api/transfers', 'POST']]);
  }
});

test('one bounded ArrayBuffer and a plain supported name only; paths, URLs and other fields never reach the wire', async () => {
  let calls = 0;
  const sender = createFileTransfer({ uploadKey, request() { calls++; return Response.json({}, { status: 403 }); } });
  for (const name of ['../a.txt', 'a\\b.csv', 'a.bat', 'a.txt ', ' N.txt', 'NUL.txt', '.secret.txt', 'a..b.png',
    'a\u202eb.pdf', 'a\r\nb.jpg', 'file:///a.txt', 'https://example.invalid/a.txt', '界'.repeat(59) + '.txt']) {
    assert.equal((await sender.send({ ...file, name })).code, 'INVALID');
  }
  for (const input of [null, { ...file, url: origin }, { ...file, key: 'abc' }, { ...file, path: '/tmp/a' },
    ...[new ArrayBuffer(0), new ArrayBuffer(80 * 1024 * 1024 + 1), new SharedArrayBuffer(4),
      new Uint8Array(2), 'raw'].map(bytes => ({ ...file, bytes }))]) {
    assert.equal((await sender.send(input)).code, 'INVALID');
  }
  assert.equal(calls, 0);
  assert.equal((await sender.send({ name: 'allowed.DOCX', bytes: new ArrayBuffer(10 * 1024 * 1024) })).code, 'DENIED');
  assert.equal(calls, 1);
});

test('same-document navigation cancels a preflight before POST; leaving an active page withdraws once', async t => {
  const initial = 'http://127.0.0.1:12345/?page=transfer&case_id=1';
  const contents = Object.assign(new EventEmitter(), { mainFrame: { url: initial }, getURL() { return this.mainFrame.url; } });
  const event = { sender: contents, senderFrame: contents.mainFrame };
  const host = transfer.createTransferHost({ uploadKey, allowed: () => true });
  host.watch(contents);
  const gate = Promise.withResolvers();
  const calls = [], create = transfer.createFileTransfer;
  t.mock.method(transfer, 'createFileTransfer', options => create({ ...options, request(_url, init) {
    calls.push(init);
    if (calls.length === 1) return gate.promise;
    if (init.method === 'DELETE') return Response.json({ revoked: true });
    return init.method === 'POST' ? receipt() : ready();
  } }));
  const leave = url => {
    contents.mainFrame.url = url;
    contents.emit('did-navigate-in-page', {}, url, true);
  };
  const first = host.handle(event, 'send', file);
  leave(initial.replace('case_id=1', 'case_id=2'));
  assert.ok(calls[0].signal.aborted);
  gate.resolve(ready());
  assert.equal((await first).code, 'DENIED');
  assert.deepEqual(calls.map(r => r.method), ['GET']);
  assert.deepEqual(await host.handle(event, 'send', file), accepted);
  contents.emit('did-navigate-in-page', {}, 'https://example.invalid/', false);
  assert.equal(calls.length, 3);
  leave(initial.replace('transfer', 'home'));
  await host.handle(event, 'close');
  contents.emit('destroyed');
  await host.dispose();
  assert.deepEqual(calls.map(r => r.method), ['GET', 'GET', 'POST', 'DELETE']);
  assert.equal(calls[3].headers['X-FT-Ticket'], ticket);
});

test('stale POST receipt may only be withdrawn, never forwarded to a replacement document', async () => {
  const posted = Promise.withResolvers(), result = Promise.withResolvers(), requests = [];
  const sender = createFileTransfer({ uploadKey, request(_url, init) {
    requests.push(init);
    if (init.method === 'POST') {
      posted.resolve(init.signal);
      return result.promise;
    }
    if (init.method === 'DELETE') return Response.json({ revoked: true });
    return ready();
  } });
  const upload = sender.send(file);
  const signal = await posted.promise;
  await sender.close();
  assert.ok(signal.aborted);
  result.resolve(receipt());
  const stale = await upload;
  assert.equal(stale.code, 'UNKNOWN');
  assert.equal(stale.ticket, undefined);
  assert.deepEqual(requests.map(r => r.method), ['GET', 'POST', 'DELETE']);
  assert.equal((await sender.send(file)).code, 'DENIED');
  assert.deepEqual(await sender.status(), { ok: true, state: 'idle' });
});

test('only an explicit successful DELETE confirms revocation on close or revoke', async () => {
  for (const action of ['close', 'revoke']) {
    for (const [status, revoked, expected] of [
      [200, true, { ok: true, revoked: true }],
      [410, true, { ok: true, state: 'gone' }],
      [200, false, null], [200, 'true', null], [503, true, null],
    ]) {
      let attempts = 0;
      const sender = createFileTransfer({ uploadKey, request(_url, init) {
        if (init.method === 'DELETE') {
          attempts++;
          return Response.json({ revoked }, { status });
        }
        return init.method === 'POST' ? receipt() : ready();
      } });
      assert.deepEqual(await sender.send(file), accepted);
      const result = await sender[action]();
      if (expected) assert.deepEqual(result, expected);
      else {
        assert.equal(result.ok, false);
        assert.equal(result.revoked, undefined);
      }
      assert.equal(attempts, 1);
      if (expected || action === 'close') {
        assert.equal((await sender[action]()).revoked, undefined);
        assert.equal(attempts, 1);
      }
    }
  }
  const empty = createFileTransfer({ uploadKey: '' });
  assert.deepEqual(await empty.revoke(), { ok: true, state: 'gone' });
  assert.deepEqual(await empty.close(), { ok: true });
});

test('unknown status is not gone; a failed withdrawal stays retryable; 410 is terminal but cannot establish delivery', async () => {
  let attempts = 0;
  const sender = createFileTransfer({ uploadKey, request(url, init) {
    if (init.method === 'DELETE') {
      attempts++;
      return Response.json({}, { status: attempts === 1 ? 503 : 410 });
    }
    if (url.endsWith('/info')) return Response.json({ ...meta, size: meta.size + 1 });
    return init.method === 'POST' ? receipt() : ready();
  } });
  assert.deepEqual(await sender.send(file), accepted);
  assert.equal((await sender.status()).code, 'UNAVAILABLE');
  assert.equal((await sender.revoke()).code, 'UNAVAILABLE');
  assert.equal((await sender.send(file)).code, 'BUSY');
  const gone = { ok: true, state: 'gone' };
  assert.deepEqual(await Promise.all([sender.revoke(), sender.revoke()]), [gone, gone]);
  assert.deepEqual(await sender.status(), gone);
  assert.equal(attempts, 2);
});

test('preload exposes only fixed operations to the workbench top frame and requires transient user activation', async () => {
  const code = fs.readFileSync(path.resolve(__dirname, '../preload.cjs'), 'utf8');
  const calls = [], activation = { isActive: false };
  const picker = new WeakMap();
  function preload(isMainFrame, url) {
    const window = { location: new URL(url), addEventListener() {}, navigator: { userActivation: activation } };
    vm.runInNewContext(code, { window, ArrayBuffer, URLSearchParams, process: { isMainFrame, argv: [] },
      require: () => ({ webUtils:{getPathForFile(f){ if (!picker.has(f)) throw Error(); return picker.get(f); }},
        contextBridge: { exposeInMainWorld(name, api) { window[name] = api; } },
        ipcRenderer: { on() {}, async invoke(...args) { calls.push(args); return { ok: true }; } } }),
    });
    return window.fundsTransfer;
  }
  const app = 'http://127.0.0.1:12345/?page=transfer';
  assert.equal(preload(false, app), undefined);
  assert.equal(preload(true, 'https://example.invalid/'), undefined);
  assert.equal(preload(true, 'http://127.0.0.1:12345/license'), undefined);
  const bridge = preload(true, app);
  assert.deepEqual(Object.keys(bridge).sort(), ['close', 'previewPath', 'profile', 'ready', 'revoke', 'send', 'status']);
  assert.equal((await bridge.send(file)).code, 'DENIED');
  const grant = {};
  picker.set(grant,'/folder/a #%.txt');
  assert.equal(bridge.previewPath(grant),'');
  activation.isActive = true;
  assert.equal(bridge.previewPath({path:'/elsewhere.txt'}),'');
  assert.equal(bridge.previewPath(grant),'/folder/a #%.txt');
  assert.equal(preload(true, 'http://127.0.0.1:12345/?page=home').previewPath(grant),'');
  picker.set(grant,'//network/share/document.txt');
  assert.equal(bridge.previewPath(grant),'');
  picker.set(grant,'');
  assert.equal(bridge.previewPath(grant),'');
  assert.equal((await bridge.send({ ...file, path: 'elsewhere' })).code, 'INVALID');
  assert.equal((await bridge.send({ ...file, bytes: new ArrayBuffer(80 * 1024 * 1024 + 1) })).code, 'INVALID');
  assert.equal(calls.length, 0);
  await bridge.profile({ path: 'elsewhere' });
  await bridge.ready({ url: 'https://example.invalid' });
  await bridge.send(file);
  await bridge.status(ticket);
  await bridge.revoke(ticket);
  await bridge.close('extra');
  assert.deepEqual(structuredClone(calls), [
    [transfer.CHANNEL, 'profile'], [transfer.CHANNEL, 'ready'], [transfer.CHANNEL, 'send', file], [transfer.CHANNEL, 'status'],
    [transfer.CHANNEL, 'revoke'], [transfer.CHANNEL, 'close'],
  ]);
  const largest = new ArrayBuffer(80 * 1024 * 1024);
  assert.equal((await bridge.send({ name: file.name, bytes: largest })).ok, true);
  assert.equal(calls.at(-1)[2].bytes, largest);
});

test('15 MiB splits in order, aggregates byte progress and keeps the unclaimed half available', async () => {
  const body = randomBytes(15 * 1024 * 1024);
  const parts = [], retired = [], gates = [Promise.withResolvers(), Promise.withResolvers()];
  const started = Promise.withResolvers();
  const hash = bytes => createHash('sha256').update(bytes).digest('hex');
  const vault = createFileTransfer({ uploadKey, async request(url, init) {
    const h = init.headers;
    if (url.endsWith('/ready')) return ready();
    if (init.method === 'POST') {
      const i = parts.length;
      const part = { name: file.name, size: init.body.length, sha256: hash(init.body),
        expiresAt: meta.expiresAt + i, ticket: randomBytes(32).toString('base64url') };
      parts.push({ body: init.body, id: h['X-FT-Upload-Id'], part });
      if (parts.length === 2) started.resolve();
      await gates[i].promise;
      return Response.json(part, { status: 201 });
    }
    if (url.endsWith('/progress')) {
      const i = parts.findIndex(p => p.id === h['X-FT-Upload-Id']);
      assert.notEqual(i,-1);
      return Response.json({ received: 300 + i });
    }
    const i = parts.findIndex(p => p.part.ticket === h['X-FT-Ticket']);
    assert.notEqual(i,-1);
    if (init.method === 'DELETE') retired.push(i);
    if (i === 0) return Response.json({}, { status: 410 });
    return Response.json(init.method === 'DELETE' ? { revoked: true } : parts[i].part);
  } });
  const sending = vault.send({ name: file.name, bytes: Uint8Array.from(body).buffer });
  await started.promise;
  assert.notEqual(parts[0].id, parts[1].id);
  assert.deepEqual(await vault.status(), {ok:true,state:'sending',size:body.length,received:601});
  assert.ok(Buffer.concat(parts.map(p=>p.body)).equals(body));
  gates[1].resolve(); gates[0].resolve();
  const r = await sending;
  assert.equal(r.ticket,[parts[0].part.ticket,parts[1].part.ticket,hash(body)].join(':'));
  assert.equal(r.expiresAt,meta.expiresAt);
  assert.equal((await vault.status()).state,'receiving');
  assert.deepEqual(retired,[]);
  assert.deepEqual(await vault.revoke(),{ok:true,state:'gone'});
  assert.deepEqual(retired.sort(),[0,1]);
});

test('an ambiguous second write never produces a QR or automatic retry, and drops the known object', async () => {
  const requests = [];
  const vault = createFileTransfer({ uploadKey, async request(url, init) {
    requests.push(init.method);
    if (url.endsWith('/ready')) return ready();
    if (init.method === 'DELETE') {
      assert.equal(init.headers['X-FT-Ticket'],ticket);
      return Response.json({ revoked: true });
    }
    if (requests.length === 3) throw Error('lost response');
    assert.equal(init.body.length,5*1024*1024+1);
    return Response.json({ticket,name:file.name,expiresAt:meta.expiresAt,size:init.body.length,
      sha256:createHash('sha256').update(init.body).digest('hex')},{status:201});
  } });
  const r = await vault.send({name:file.name,bytes:Uint8Array.from(randomBytes(10*1024*1024+1)).buffer});
  assert.equal(r.code,'UNKNOWN');
  assert.equal(r.ticket,undefined);
  assert.equal(r.safeOffline,undefined);
  assert.equal((await vault.status()).state,'idle');
  assert.deepEqual(requests,['GET','POST','POST','DELETE']);
});

test('closing during pair cleanup waits for the single DELETE without aborting it', async () => {
  const started = Promise.withResolvers(), finish = Promise.withResolvers();
  let deletes = 0, posts = 0;
  const vault = createFileTransfer({ uploadKey, async request(url, init) {
    if (url.endsWith('/ready')) return ready();
    if (init.method === 'DELETE') {
      deletes++;
      started.resolve(init.signal);
      await finish.promise;
      return Response.json({revoked:true});
    }
    if (++posts===2) return Response.json({}, {status:429});
    return Response.json({ticket,name:file.name,expiresAt:meta.expiresAt,size:init.body.length,
      sha256:createHash('sha256').update(init.body).digest('hex')},{status:201});
  } });
  const sending=vault.send({name:file.name,bytes:Uint8Array.from(randomBytes(10*1024*1024+1)).buffer});
  const signal=await started.promise;
  let closed=false;
  const cleanup=vault.close().then(result=>{closed=true;return result});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(signal.aborted,false);
  assert.equal(closed,false);
  finish.resolve();
  assert.deepEqual(await cleanup,{ok:true});
  assert.equal(deletes,1);
  assert.equal((await sending).ticket,undefined);
});

const zlib = require('node:zlib');
const threads = require('node:worker_threads');
const MiB = 1024 * 1024;
const digest = bytes => createHash('sha256').update(bytes).digest('hex');

function memoryRelay({ gate, response = value => value } = {}) {
  const objects = [], requests = [];
  const sender = createFileTransfer({ uploadKey, async request(url, init) {
    requests.push(init.method);
    if (url.endsWith('/ready')) return ready();
    if (init.method === 'POST') {
      const body = init.body, headers = init.headers;
      const data = { name: decodeURIComponent(headers['X-FT-Name']), size: body.length, sha256: digest(body),
        ticket: randomBytes(32).toString('base64url'), expiresAt: Date.now() + 300000 };
      objects.push({ body, data, headers });
      if (gate) await gate(objects.length);
      return Response.json(response(data, objects.length), { status:201 });
    }
    if (url.endsWith('/progress')) return Response.json({received:100});
    const part = objects.find(row => row.data.ticket === init.headers['X-FT-Ticket']);
    if (!part) return Response.json({}, {status:410});
    if (init.method === 'DELETE') {
      part.revoked = true;
      return Response.json({revoked:true});
    }
    return Response.json(part.data);
  } });
  return { sender, objects, requests };
}

function withoutWorker(t) {
  t.mock.method(threads, 'Worker', class { constructor() { throw Error('worker unavailable'); } });
}

test('native fallback accepts the 32 MiB boundary with a raw digest and a verified compressed receipt', async t => {
  withoutWorker(t);
  const original = new ArrayBuffer(32 * MiB);
  new Uint8Array(original).fill(65);
  const compress = t.mock.method(zlib, 'zstdCompress');
  const {sender, objects} = memoryRelay();
  const result = await sender.send({ name: file.name, bytes: original });
  assert.equal(result.ok, true);
  assert.equal(result.size, original.byteLength);
  assert.equal(compress.mock.callCount(), 1);
  const config = compress.mock.calls[0].arguments[1];
  assert.equal(config.params[zlib.constants.ZSTD_c_compressionLevel], 9);
  assert.equal(config.params[zlib.constants.ZSTD_c_windowLog], 21);
  assert.equal(config.maxOutputLength, 15 * MiB);
  assert.equal(objects.length, 1);
  const [{data, headers, body}] = objects;
  assert.equal(result.ticket.length, 117);
  assert.equal(result.ticket, ['Z2000000', digest(Buffer.from(original)), data.ticket].join(':'));
  assert.equal(result.wireSize, body.length);
  assert.equal(headers['Content-Length'], String(body.length));
  assert.ok(body.length < 65536);
  assert.equal(data.sha256, digest(body));
  assert.ok(zlib.zstdDecompressSync(body, { maxOutputLength: original.byteLength }).equals(Buffer.from(original)));
  const current = await sender.status();
  assert.equal(current.size, original.byteLength);
  assert.equal(current.wireSize, body.length);
  assert.deepEqual(await sender.revoke(), {ok:true,revoked:true});
});

test('Zstandard pair fills 10 MiB first, verifies both objects and reports only actual compressed progress', async () => {
  const original = new ArrayBuffer(18 * MiB);
  new Uint8Array(original).set(randomBytes(11 * MiB));
  const started = Promise.withResolvers(), release = Promise.withResolvers();
  const {sender, objects} = memoryRelay({gate:n => { if (n===2) started.resolve(); return release.promise; }});
  const sending = sender.send({ name:file.name, bytes:original });
  await started.promise;
  const progress = await sender.status();
  const wire = Buffer.concat(objects.map(o=>o.body));
  assert.equal(progress.size, original.byteLength);
  assert.equal(progress.received, 200);
  assert.equal(progress.wireSize, wire.length);
  assert.ok(wire.length <= 15 * MiB && wire.length > 10 * MiB);
  assert.equal(objects[0].body.length, 10 * MiB);
  assert.equal(objects[1].body.length, wire.length - 10 * MiB);
  assert.ok(zlib.zstdDecompressSync(wire).equals(Buffer.from(original)));
  release.resolve();
  const result = await sending;
  assert.equal(result.ticket.length, 161);
  assert.equal(result.ticket, ['Z1200000', digest(Buffer.from(original)), ...objects.map(o=>o.data.ticket)].join(':'));
  assert.equal(result.wireSize, wire.length);
  assert.equal((await sender.status()).state, 'ready');
  assert.equal((await sender.close()).revoked, true);
  assert.ok(objects.every(o=>o.revoked));
});

test('16 MiB incompressible input uses a single raw batch or allows manual parts on explicit safe fallback', async () => {
  const {sender, objects, requests} = memoryRelay();
  const bytes = new ArrayBuffer(16 * MiB);
  new Uint8Array(bytes).set(randomBytes(bytes.byteLength));
  const result = await sender.send({name:file.name, bytes});
  assert.equal(result.ok, true);
  assert.equal(result.batch, 1);
  assert.equal(result.batches, 1);
  assert.equal(result.ticket, 'M' + objects[3].data.ticket + ':' + digest(Buffer.from(bytes)) + ':1');
  assert.deepEqual(requests, ['GET','POST','POST','POST','POST']);
  const manifest = JSON.parse(objects[3].body);
  assert.equal(manifest.ack, objects[2].data.ticket);
  assert.equal(objects[2].body.toString(), 'FTACK4:' + digest(Buffer.from(bytes)) + ':1');
  assert.deepEqual(manifest.parts.map(p => p.codec), ['raw','raw']);
  assert.ok(Buffer.concat(objects.slice(0,2).map(o => o.body)).equals(Buffer.from(bytes)));
  assert.deepEqual(await sender.revoke(), {ok:true, revoked:true});
  const offline = createFileTransfer({uploadKey:''});
  const fallback = await offline.send({name:file.name,bytes});
  assert.equal(fallback.code, 'UNCONFIGURED');
  assert.equal(fallback.safeOffline, true);
  assert.equal(fallback.ticket, undefined);
  assert.equal((await offline.send({name:file.name,bytes:new ArrayBuffer(15 * MiB)})).safeOffline, true);
});

test('a missing encoder or low savings uses the old protocols only within the uncompressed limit', async t => {
  withoutWorker(t);
  const native = zlib.zstdCompress;
  t.after(()=>{zlib.zstdCompress=native});
  for (const implementation of [undefined, ()=>{ throw Error('unsupported'); },
    (input,options,callback)=>callback(null,input.subarray(0,input.length-1))]) {
    zlib.zstdCompress = implementation;
    const {sender, objects} = memoryRelay();
    const bytes = new ArrayBuffer(8192);
    const result = await sender.send({name:file.name,bytes});
    assert.equal(result.ticket, objects[0].data.ticket);
    assert.equal(result.wireSize, undefined);
    assert.ok(objects[0].body.equals(Buffer.from(bytes)));
    await sender.revoke();
    const batch = await sender.send({name:file.name,bytes:new ArrayBuffer(15*MiB+2)});
    assert.equal(batch.partCount,2);
    assert.equal(objects.length,5);
    assert.deepEqual(JSON.parse(objects[4].body).parts.map(p=>p.wire),[8*MiB,7*MiB+2]);
    await sender.revoke();
  }
  zlib.zstdCompress = undefined;
  const {sender,objects} = memoryRelay();
  const bytes = new ArrayBuffer(10 * MiB + 1);
  const result = await sender.send({name:file.name,bytes});
  assert.equal(result.ticket.length,152);
  assert.equal(objects[0].body.length,5*MiB+1);
  assert.equal(objects[1].body.length,5*MiB);
});

test('a closed document or an expired compression deadline discards every late native result', async t => {
  withoutWorker(t);
  t.mock.timers.enable({apis:['setTimeout']});
  let entered;
  t.mock.method(zlib, 'zstdCompress', (_input,_options,callback)=>entered.resolve(callback));
  for (const close of [true,false]) {
    entered = Promise.withResolvers();
    const {sender,requests} = memoryRelay();
    const sending = sender.send({name:file.name,bytes:new ArrayBuffer(64*1024)});
    const callback = await entered.promise;
    assert.equal((await sender.status()).compressing,true);
    assert.equal((await sender.ready()).code,'BUSY');
    if (close) await sender.close();
    else t.mock.timers.tick(15000);
    const result = await sending;
    assert.equal(result.code,close?'DENIED':'UNAVAILABLE');
    callback(null,Buffer.alloc(100));
    await Promise.resolve();
    assert.deepEqual(requests,['GET']);
    assert.equal((await sender.status()).state,'idle');
  }
});

test('a compressed receipt cannot omit the relay digest or substitute the uncompressed digest', async () => {
  const bytes = new ArrayBuffer(64*1024);
  for (const sha256 of [undefined,digest(Buffer.from(bytes))]) {
    const {sender, requests} = memoryRelay({response:data=>({...data, sha256})});
    const result = await sender.send({name:file.name,bytes});
    assert.equal(result.code,'UNKNOWN');
    assert.equal(result.ticket,undefined);
    assert.equal(result.safeOffline,undefined);
    assert.deepEqual(requests,['GET','POST']);
  }
});

test('the reviewed, import-free WASM handles 32 MiB in an isolated worker without caller metadata or inherited options', async t => {
  const entry = path.resolve(__dirname,'../zstd-worker.cjs');
  const source = fs.readFileSync(entry,'utf8');
  assert.doesNotMatch(source, /\beval\s*\(|\bnew\s+Function\b/);
  const module = new WebAssembly.Module(fs.readFileSync(path.resolve(__dirname,'../zstd-encoder.wasm')));
  assert.deepEqual(WebAssembly.Module.imports(module), []);
  const launched = [];
  const Worker = threads.Worker;
  t.mock.method(threads,'Worker',class extends Worker {
    constructor(file, options) {
      super(file,options);
      launched.push({file,options,thread:this});
    }
  });
  const native = t.mock.method(zlib,'zstdCompress');
  const {sender,objects} = memoryRelay();
  const bytes = new ArrayBuffer(32*MiB);
  new Uint8Array(bytes).fill(0x42);
  const result = await sender.send({name:file.name,bytes});
  assert.equal(result.ok,true);
  assert.equal(result.ticket.length,117);
  assert.equal(launched.length,1);
  const [{file:target,options,thread}] = launched;
  assert.equal(target,entry);
  assert.deepEqual(options.env,{});
  assert.deepEqual(options.argv,[]);
  assert.deepEqual(options.execArgv,[]);
  assert.ok(!options.eval);
  assert.ok(options.workerData instanceof ArrayBuffer);
  assert.deepEqual(Object.keys(options.workerData),[]);
  assert.equal(options.workerData.byteLength,bytes.byteLength);
  assert.equal(thread.threadId,-1);
  assert.equal(native.mock.callCount(),0);
  assert.ok(zlib.zstdDecompressSync(objects[0].body).equals(Buffer.from(bytes)));
  assert.equal(result.ticket.split(':')[1],digest(Buffer.from(bytes)));
  await sender.close();
});

test('no-benefit WASM result falls back to the original bytes without a second compression attempt', async t=>{
  const native=t.mock.method(zlib,'zstdCompress');
  const {sender,objects} = memoryRelay();
  const bytes=Uint8Array.from(randomBytes(4096)).buffer;
  const result=await sender.send({name:file.name,bytes});
  assert.equal(native.mock.callCount(),0);
  assert.equal(result.ticket.length,43);
  assert.ok(objects[0].body.equals(Buffer.from(bytes)));
  await sender.close();
});

test('tiny files, unauthorized or offline preflights never start an encoder', async t=>{
  withoutWorker(t);
  const native=t.mock.method(zlib,'zstdCompress');
  const {sender}=memoryRelay();
  assert.equal((await sender.send({name:file.name,bytes:new ArrayBuffer(4095)})).ticket.length,43);
  for (const status of [403,503]) {
    const rejected = createFileTransfer({uploadKey,request:()=>Response.json({offline:true},{status})});
    assert.equal((await rejected.send({name:file.name,bytes:new ArrayBuffer(4096)})).ok,false);
  }
  assert.equal(threads.Worker.mock.callCount(),0);
  assert.equal(native.mock.callCount(),0);
});

test('closing a document during real WASM startup joins the worker before resolving and never uploads',async t=>{
  const started=Promise.withResolvers();
  const Worker=threads.Worker;
  t.mock.method(threads,'Worker',class extends Worker {
    constructor(target,opts) {
      super(target,opts);
      started.resolve(this);
    }
  });
  const native=t.mock.method(zlib,'zstdCompress');
  const {sender,requests}=memoryRelay();
  const sending=sender.send({name:file.name,bytes:new ArrayBuffer(20*MiB)});
  const thread=await started.promise;
  assert.equal((await sender.status()).compressing,true);
  assert.deepEqual(await sender.close(),{ok:true,beforeUpload:true});
  assert.equal(thread.threadId,-1);
  assert.equal((await sending).code,'DENIED');
  assert.equal(native.mock.callCount(),0);
  assert.deepEqual(requests,['GET']);
});

test('a stalled worker is terminated on its deadline; late or duplicate events cannot restart the operation', async t=>{
  t.mock.timers.enable({apis:['setTimeout']});
  const started=Promise.withResolvers(), ended=Promise.withResolvers();
  let stops=0;
  t.mock.method(threads,'Worker',function stalled() {
    const thread=new EventEmitter();
    thread.terminate=()=>{stops++;return ended.promise;};
    started.resolve(thread);
    return thread;
  });
  const native=t.mock.method(zlib,'zstdCompress');
  const {sender,requests}=memoryRelay();
  const sending=sender.send({name:file.name,bytes:new ArrayBuffer(8192)});
  const worker=await started.promise;
  t.mock.timers.tick(14999);
  assert.equal(stops,0);
  t.mock.timers.tick(1);
  assert.equal(stops,1);
  worker.emit('message',new ArrayBuffer(12));
  worker.emit('exit',1);
  ended.resolve();
  assert.equal((await sending).code,'UNAVAILABLE');
  assert.equal(native.mock.callCount(),0);
  assert.equal(stops,1);
  assert.deepEqual(requests,['GET']);
});

test('unavailable or invalid worker output falls back once to the native encoder before any POST',async t=>{
  let outcome;
  t.mock.method(threads,'Worker',function unavailable() {
    const thread=new EventEmitter();
    thread.terminate=async()=>{};
    queueMicrotask(()=>{thread.emit(...outcome);thread.emit('exit',1);});
    return thread;
  });
  const native=t.mock.method(zlib,'zstdCompress');
  let count=0;
  for (outcome of [['error',Error('startup')],['messageerror',Error('transport')],['exit',1],
    ['message',undefined],['message',new ArrayBuffer(8000)],['message',new ArrayBuffer(64)]]) {
    const {sender,requests,objects}=memoryRelay();
    const bytes=new ArrayBuffer(8192);
    const result=await sender.send({name:file.name,bytes});
    assert.equal(native.mock.callCount(),++count);
    assert.deepEqual(requests,['GET','POST']);
    assert.equal(result.ticket.length,117);
    assert.ok(zlib.zstdDecompressSync(objects[0].body).equals(Buffer.from(bytes)));
    await sender.close();
  }
});

test('only cancellation before starting a POST is proven unsent',async ()=>{
  for(const stage of ['GET','POST']){
    const seen=Promise.withResolvers(), gate=Promise.withResolvers(), calls=[];
    const sender=transfer.createFileTransfer({uploadKey,request:async (_url,init)=>{
      calls.push(init.method);
      if(init.method===stage){
        seen.resolve();
        return gate.promise;
      }
      return ready();
    }});
    const sending=sender.send(file);
    await seen.promise;
    const result=await sender.close();
    gate.resolve(ready());
    await sending;
    assert.equal(result.beforeUpload,stage==='GET'?true:undefined);
    assert.deepEqual(calls,stage==='GET'?['GET']:['GET','POST']);
  }
});

test('archive relay is strictly opt-in and preserves preflight, size and name checks', async () => {
  for (const flag of [undefined, false, 'true', 1, true]) {
    const calls = [];
    const sender = createFileTransfer({ uploadKey, request(url, init) {
      calls.push(init.method);
      if (init.method === 'GET') {
        assert.equal(init.headers['X-FT-Accept-Archives'], '1');
        return Response.json({protocol:'FTX1', ready:true, archives:flag});
      }
      assert.equal(flag, true);
      assert.equal(init.method, 'POST');
      return Response.json({ticket, ...meta, name:'档案.zip'}, {status:201});
    } });
    for (const name of ['../file.zip', 'F:/case.rar', 'a.7z.exe', '.zip', 'a.part1.rar.001']) {
      assert.equal((await sender.send({ name, bytes })).code, 'INVALID');
    }
    assert.equal(calls.length,0);
    const res = await sender.send({ name:'档案.zip', bytes });
    if (flag !== true) {
      assert.equal(res.ok,false);
      assert.equal(res.safeOffline, true);
      assert.deepEqual(calls,['GET']);
      assert.equal((await sender.status()).state,'idle');
    } else {
      assert.equal(res.ok,true);
      assert.deepEqual(calls,['GET','POST']);
    }
  }
});
