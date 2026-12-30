'use strict';

const https = require('node:https');
const zlib = require('node:zlib');
const path = require('node:path');
const threads = require('node:worker_threads');
const { createHash, randomBytes } = require('node:crypto');
const { types } = require('node:util');
const { createTransferProfile } = require('./transfer-profile.cjs');

const CHANNEL = 'funds-trace:file-transfer';
const ZSTD_WORKER = path.join(__dirname, 'zstd-worker.cjs');
const ORIGIN = 'https://transfer.fundstrace.cn';
const RELAY_LIMIT = 10 * 1024 * 1024;
const WIRE_LIMIT = 15 * 1024 * 1024;
const MAX = 80 * 1024 * 1024;
const LEGACY_MAX = 32 * 1024 * 1024;
const CHUNK = 8 * 1024 * 1024;
const PER_ROUND = 4;
const digest = bytes => createHash('sha256').update(bytes).digest('hex');
const TOKEN = /^[A-Za-z0-9_-]{43}$/;
const UNREACHABLE = new Set(['ENETUNREACH', 'EHOSTUNREACH', 'ENOTFOUND', 'EAI_AGAIN', 'ECONNREFUSED', 'ETIMEDOUT']);
const messages = {
  INVALID: '请选择一份支持的非空文件，原件不超过 80 MiB。',
  UNCONFIGURED: '这台电脑尚未启用联网发送。',
  OFFLINE: '暂时无法连接发送服务。',
  DENIED: '联网发送未获授权。',
  BUSY: '发送任务尚未结束或服务繁忙。',
  UNAVAILABLE: '暂时无法确认发送服务状态。',
  UNKNOWN: '未能确认发送结果。请先核对接收情况，避免重复发送。',
};
const failure = code => ({ ok: false, code, message: messages[code] });
const isBundle = name => /\.(zip|7z|rar|tar|tgz|gz|tbz|tbz2|bz2|txz|xz)$/i.test(name);
const safeOffline = code => ({ ...failure(code), safeOffline: true });

function selectedFile(input) {
  if (!input || Object.keys(input).length !== 2 || !Object.hasOwn(input, 'name') || !Object.hasOwn(input, 'bytes')
      || typeof input.name !== 'string' || !types.isArrayBuffer(input.bytes)
      || !input.bytes.byteLength || input.bytes.byteLength > MAX) return;
  const name = input.name.normalize('NFC');
  if (name.trim() !== name || Buffer.byteLength(name) > 120 || name.startsWith('.') || name.includes('..')
      || /[\p{C}\p{Zl}\p{Zp}<>:"/\\|?*]/u.test(name) || /^(con|prn|aux|nul|com[1-9]|lpt[1-9])\s*\./i.test(name)
      || !/\.(txt|csv|pdf|png|jpe?g|docx|xlsx|zip|7z|rar|tar|tgz|gz|tbz|tbz2|bz2|txz|xz)$/i.test(name)) return;
  return { name, bytes: Buffer.from(input.bytes) };
}

// Bound both the decoder window and output retained by Node. A small saving
// does not justify switching a receiver from the legacy single/pair formats.
async function compressDocument(bytes, signal) {
  const savings = bytes.length > WIRE_LIMIT ? 1 : Math.max(1024, Math.ceil(bytes.length * 0.03));
  const maxOutputLength = Math.min(WIRE_LIMIT, bytes.length - savings);
  const packed = await new Promise(resolve => {
    let worker, settled = false;
    const abort = () => finish(null);
    function finish(value) {
      if (settled) return;
      settled = true;
      signal.removeEventListener('abort', abort);
      if (!worker) return resolve(value);
      // Join the worker on every exit, including timeout and navigation.
      worker.terminate().then(() => resolve(value), () => resolve(value));
    }
    try {
      worker = new threads.Worker(ZSTD_WORKER, {
        // A slice of the file must never clone adjacent rounds into the worker.
        workerData: bytes.length === bytes.buffer.byteLength ? bytes.buffer :
          bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.length),
        env: {}, execArgv: [], argv: [], stdout: true, stderr: true,
      });
      signal.addEventListener('abort', abort, { once: true });
      worker.once('error', () => finish(undefined));
      worker.once('messageerror', () => finish(undefined));
      worker.once('exit', () => finish(undefined));
      worker.once('message', result => {
        if (result === null) return finish(null);
        if (!types.isArrayBuffer(result) || result.byteLength < 4 || result.byteLength > maxOutputLength) {
          return finish(undefined);
        }
        const data = Buffer.from(result);
        finish(data.readUInt32LE() === 0xfd2fb528 ? data : undefined);
      });
    } catch { finish(undefined); }
  });
  if (packed !== undefined || signal.aborted || typeof zlib.zstdCompress !== 'function') return packed || null;
  const { ZSTD_c_compressionLevel, ZSTD_c_windowLog } = zlib.constants;
  return new Promise(resolve => {
    const abort = () => resolve(null);
    signal.addEventListener('abort', abort, { once: true });
    try {
      zlib.zstdCompress(bytes, {
        maxOutputLength,
        params: { [ZSTD_c_compressionLevel]: 9, [ZSTD_c_windowLog]: 21 },
      }, (error, data) => {
        signal.removeEventListener('abort', abort);
        resolve(!error && Buffer.isBuffer(data) && data.length > 0 && data.length <= maxOutputLength ? data : null);
      });
    } catch {
      signal.removeEventListener('abort', abort);
      resolve(null);
    }
  });
}

// A new verified TLS connection per request. No browser session, general-purpose
// proxy, automatic redirect or automatic POST retry is involved.
function directRequest(url, { method, headers, signal, body }) {
  return new Promise((resolve, reject) => {
    const req = https.request(url, { method, headers, signal, agent: false, rejectUnauthorized: true }, res => {
      resolve({ status: res.statusCode, headers: res.headers, body: res });
    });
    req.on('error', reject);
    req.end(body);
  });
}

async function readJson(response) {
  const type = response.headers?.get?.('content-type') || response.headers?.['content-type'];
  if (!/^application\/json(?:\s*;|$)/i.test(type)) throw Error();
  let size = 0;
  const chunks = [];
  for await (const part of response.body) {
    size += part.length;
    if (size > 8192) throw Error();
    chunks.push(part);
  }
  const data = JSON.parse(Buffer.concat(chunks, size).toString('utf8'));
  if (!data || typeof data !== 'object' || Array.isArray(data)) throw Error();
  return data;
}

function createFileTransfer({ uploadKey, request = directRequest, isCurrent = () => true, now = Date.now }) {
  const pending = new Set(), retiring = new Set();
  let current, closed = false, probe;
  const active = () => !closed && isCurrent();
  const auth = { Authorization: 'Bearer ' + uploadKey };

  async function call(path, headers, method = 'GET', body) {
    const controller = new AbortController();
    // Deletion is cleanup, not an upload. Retiring the document must
    // still allow this bounded request to finish.
    if (method !== 'DELETE') pending.add(controller);
    const deadline = new Error('timeout');
    const timeout = setTimeout(() => controller.abort(deadline), body ? 60000 : 5000);
    let response;
    try {
      response = await request(ORIGIN + path, {
        method, headers: { ...headers }, signal: controller.signal, body,
        redirect: 'error', credentials: 'omit', cache: 'no-store',
      });
      if (response.redirected || !Number.isInteger(response.status)) throw Error();
      const status = response.status;
      if (status === 401 || status === 403) return failure('DENIED');
      if (status === 429 || status === 409) return failure('BUSY');
      const ready = path === '/api/transfer/ready';
      if (ready && status === 503) {
        const data = await readJson(response);
        if (data.offline === true && (data.ready === undefined || data.ready === false)
            && (data.protocol === undefined || data.protocol === 'FTX1')) return safeOffline('OFFLINE');
      }
      if ((path === '/api/info' || method === 'DELETE') && status === 410) return { ok: true, state: 'gone' };
      if (path === '/api/transfer/progress' && status === 404) return { ok: true, data: { received: 0 } };
      if (status !== (body ? 201 : 200)) throw Error();
      return { ok: true, data: await readJson(response) };
    } catch (error) {
      // A local deadline is different from closing the page. Never suggest
      // another channel for an incomplete response or any attempted POST.
      const timedOut = controller.signal.reason === deadline
        && (error === deadline || error?.code === 'ABORT_ERR' || error?.name === 'AbortError');
      if (!response && path === '/api/transfer/ready' && (timedOut ||
          (!controller.signal.aborted && UNREACHABLE.has(error?.code || error?.cause?.code)))) return safeOffline('OFFLINE');
      return failure(body ? 'UNKNOWN' : 'UNAVAILABLE');
    } finally {
      clearTimeout(timeout);
      pending.delete(controller);
      controller.abort();
      response?.body?.destroy?.();
      response?.body?.cancel?.().catch(() => {});
    }
  }

  async function preflight() {
    if (!active()) return failure('DENIED');
    if (!uploadKey) return safeOffline('UNCONFIGURED');
    if (!TOKEN.test(uploadKey)) return failure('DENIED');
    const result = await call('/api/transfer/ready', { ...auth, 'X-FT-Accept-Archives': '1' });
    if (!active()) return failure('DENIED');
    if (!result.ok) return result;
    const { protocol, ready, offline } = result.data;
    return protocol === 'FTX1' && ready === true && (offline === undefined || offline === false)
      ? { ok: true, ...(result.data.archives === true ? { archives: true } : {}) } : failure('UNAVAILABLE');
  }

  function ready() {
    if (current?.parts || current?.compressing) return Promise.resolve(failure('BUSY'));
    return probe ??= preflight().finally(() => { probe = null; });
  }

  function matches(data, part) {
    return data.name === part.name && data.size === part.size && Number.isSafeInteger(data.expiresAt)
      && ((!part.requireDigest && data.sha256 === undefined) || data.sha256 === part.hash);
  }

  // A single use remains one user action. The relay accepts objects up to
  // 10 MiB. FTX2 keeps its historical balanced split. FTX3 fills the first
  // object before using a second one. Both carry a single user-facing QR.
  async function upload(part, body) {
    const result = await call('/api/transfers', {
      ...auth, 'Content-Type': 'application/octet-stream', 'Content-Length': String(part.size),
      'X-FT-Name': encodeURIComponent(part.name), 'X-FT-Upload-Id': part.id,
    }, 'POST', body);
    if (!result.ok) return result;
    const { ticket, expiresAt } = result.data;
    if (typeof ticket !== 'string' || !TOKEN.test(ticket) || ticket === uploadKey
        || !matches(result.data, part) || expiresAt <= now()) return failure('UNKNOWN');
    Object.assign(part, { ticket, expiresAt, received: part.size });
    return { ok: true };
  }

  async function encode(job, bytes) {
    if (bytes.length < 4096) return { wire: bytes };
    const controller = new AbortController();
    pending.add(controller);
    job.compressing = true;
    const timer = setTimeout(() => controller.abort(), 15000);
    try {
      job.encoder = compressDocument(bytes, controller.signal);
      const wire = await job.encoder || bytes;
      if (!active() || current !== job) return failure('DENIED');
      if (controller.signal.aborted) return failure('UNAVAILABLE');
      return { wire };
    } finally {
      clearTimeout(timer);
      pending.delete(controller);
      job.encoder = null;
      job.compressing = false;
    }
  }

  // FTX4 uses the existing one-use relay. Never issue the manifest until
  // every referenced object has its own verified, distinct receipt.
  const owns = job => current === job && !job.cancelled && active();
  const roundFields = job => ({ batch: job.batch, batches: job.batches, partCount: job.partCount });

  async function inPairs(items, run) {
    const results = [];
    for (let i = 0; i < items.length; i += 2) {
      results.push(...await Promise.all(items.slice(i, i + 2).map(run)));
    }
    return results;
  }

  function startBatch(job, source) {
    const partCount = Math.ceil(source.length / CHUNK);
    Object.assign(job, {
      source, partCount, batches: Math.ceil(partCount / PER_ROUND),
      sha256: digest(source), seen: new Set(), batch: 1,
    });
    return runRound(job);
  }

  async function runRound(job) {
    // Only this round retains receipts. Drop the previous QR before any
    // asynchronous work, including a new readiness check.
    Object.assign(job, { state: 'sending', ticket: undefined, expiresAt: undefined,
      received: 0, wireSize: 0, parts: [], ack: undefined, manifest: undefined });
    let result;
    try { result = await publishRound(job); }
    catch { result = failure(job.attempted ? 'UNKNOWN' : 'UNAVAILABLE'); }
    if (result.ok && owns(job)) return result;
    job.cancelled = true;
    job.source = null;
    const cleanup = await withdraw(job);
    if (result.ok || !cleanup.ok || (job.attempted && !cleanup.revoked)) return failure('UNKNOWN');
    return result;
  }

  async function publishRound(job) {
    const { batch, partCount, sha256, size, name } = job;
    if (batch > 1) {
      const check = await preflight();
      if (!check.ok) return failure(check.safeOffline ? 'UNAVAILABLE' : check.code);
      if (isBundle(name) && !check.archives) return failure('UNAVAILABLE');
    }
    const prefix = 'ft-' + sha256.slice(0, 16);
    const first = (batch - 1) * PER_ROUND;
    const bodies = [];
    const parts = [];
    for (let i = first; i < Math.min(first + PER_ROUND, partCount); i++) {
      if (!owns(job)) return failure('DENIED');
      const source = job.source.subarray(i * CHUNK, (i + 1) * CHUNK);
      const encoded = await encode(job, source);
      if (!encoded.wire) return encoded;
      const { wire } = encoded;
      parts.push({ index: i + 1, bytes: source.length, wire: wire.length,
        codec: wire === source ? 'raw' : 'zstd', sha256: digest(source) });
      bodies.push(wire);
    }
    if (batch === job.batches) job.source = null;
    job.wireSize = parts.reduce((sum, part) => sum + part.wire, 0);

    async function post(body, suffix) {
      if (!owns(job)) return failure('DENIED');
      if (job.parts.some(p => p.expiresAt <= now())) return failure('UNKNOWN');
      const part = { id: randomBytes(16).toString('hex'), name: prefix + suffix + '.txt',
        size: body.length, hash: digest(body), requireDigest: true, received: 0 };
      job.parts.push(part);
      job.attempted = true;
      const result = await upload(part, body);
      if (!result.ok) return result;
      if (job.seen.has(part.ticket)) {
        delete part.ticket;
        return failure('UNKNOWN');
      }
      job.seen.add(part.ticket);
      if (!owns(job)) return failure('UNKNOWN');
      return { ok: true, part };
    }

    for (let i = 0; i < parts.length; i += 2) {
      const pair = parts.slice(i, i + 2);
      const results = await Promise.all(pair.map(async (part, offset) => {
        const slot = i + offset;
        const result = await post(bodies[slot], '.part' + part.index);
        bodies[slot] = null;
        if (result.ok) {
          part.ticket = result.part.ticket;
          job.received += part.wire;
        }
        return result;
      }));
      const error = results.find(r => r.code === 'UNKNOWN') || results.find(r => !r.ok);
      if (error) return error;
    }
    const ack = await post(Buffer.from('FTACK4:' + sha256 + ':' + batch, 'ascii'), '.ack' + batch);
    if (!ack.ok) return ack;
    job.ack = ack.part;
    const manifest = Buffer.from(JSON.stringify({
      v: 4, title: name, bytes: size, sha256, batch, ack: job.ack.ticket, parts,
    }));
    if (manifest.length > 4096) return failure('UNAVAILABLE');
    const receipt = await post(manifest, '.batch' + batch);
    if (!receipt.ok) return receipt;
    const expiresAt = Math.min(...job.parts.map(p => p.expiresAt));
    if (!owns(job) || expiresAt <= now()) return failure('UNKNOWN');
    job.manifest = receipt.part;
    const ticket = 'M' + job.manifest.ticket + ':' + sha256 + ':' + batch;
    Object.assign(job, { state: 'ready', ticket, expiresAt });
    return { ok: true, ticket, size, expiresAt, wireSize: job.wireSize, ...roundFields(job) };
  }

  async function send(input) {
    if (current && current.state !== 'gone' && current.state !== 'confirmed') return failure('BUSY');
    const file = selectedFile(input);
    if (!file) return failure('INVALID');
    const { name, bytes } = file;
    const job = current = { state: 'sending', name, size: bytes.length, received: 0 };
    try {
      const check = await ready();
      if (!check.ok) return check;
      if (!active() || current !== job) return failure('DENIED');
      if (isBundle(name) && !check.archives) return safeOffline('UNCONFIGURED');
      const encoded = bytes.length > LEGACY_MAX ? { wire: bytes } : await encode(job, bytes);
      if (!encoded.wire) return encoded;
      if (!active() || current !== job) return failure('DENIED');
      const { wire } = encoded;
      if (wire.length > WIRE_LIMIT) return await startBatch(job, bytes);
      const compressed = wire !== bytes;
      if (compressed) job.wireSize = wire.length;
      const split = wire.length > RELAY_LIMIT;
      const midpoint = compressed ? RELAY_LIMIT : Math.ceil(wire.length / 2);
      const bodies = split ? [wire.subarray(0, midpoint), wire.subarray(midpoint)] : [wire];
      job.parts = bodies.map(body => ({
        id: randomBytes(16).toString('hex'), name, size: body.length, requireDigest: split || compressed,
        hash: digest(body), received: 0,
      }));
      const outcomes = await Promise.all(job.parts.map((part,i) => upload(part, bodies[i])));
      const error = outcomes.find(result => !result.ok);
      const accepted = job.parts.filter(part => part.ticket);
      const tokens = accepted.map(part => part.ticket);
      if (error || !active() || current !== job || new Set(tokens).size !== bodies.length
          || accepted.some(part => part.expiresAt <= now())) {
        // Never publish a half ticket or automatically retry a write. Even
        // late receipts after a navigation must be withdrawn when available.
        const cleanup = await Promise.all(accepted.map(withdrawPart));
        if (!active() || current !== job || !error || outcomes.some(r => r.code === 'UNKNOWN')
            || cleanup.some(r => !r.revoked)) return failure('UNKNOWN');
        return error;
      }
      const ticket = compressed ? ['Z' + job.size.toString(16).padStart(7, '0'), digest(bytes), ...tokens].join(':')
        : split ? [...tokens, digest(bytes)].join(':') : tokens[0];
      const expiresAt = Math.min(...accepted.map(p => p.expiresAt));
      Object.assign(job, { state: 'ready', ticket, expiresAt });
      return { ok: true, ticket, size: job.size, expiresAt, ...(compressed ? { wireSize: job.wireSize } : {}) };
    } finally {
      if (current === job && job.state === 'sending') current = null;
    }
  }

  function snapshot() {
    if (!current) return { ok: true, state: 'idle' };
    if (current.state === 'confirmed') return { ok: true, state: 'confirmed', ...roundFields(current) };
    if (current.state === 'gone') return current.error || { ok: true, state: 'gone',
      ...(current.batch ? roundFields(current) : {}) };
    const { state, size, wireSize, compressing, received, expiresAt } = current;
    const batch = current.batch ? { ...roundFields(current),
      ...(state === 'ready' && owns(current) ? { ticket: current.ticket } : {}) } : {};
    return { ok: true, state, size, ...batch, ...(wireSize ? { wireSize } : {}), ...(compressing ? { compressing: true } : {}),
      ...(state === 'sending' ? { received } : { expiresAt }) };
  }

  function checkRound(job) {
    if (current !== job || job.cancelled || job.withdrawing) return { ...roundFields(job), ok: true, state: 'gone' };
    if (!active()) return expire(job, failure('DENIED'));
    if (job.expiresAt <= now()) return expire(job);
  }

  async function refreshBatch(job) {
    const info = part => call('/api/info', { 'X-FT-Ticket': part.ticket });
    // A normal poll checks one object. After the manifest is consumed, wait
    // for the phone's separate receipt, never just the last data download.
    for (const part of job.state === 'ready' ? [job.manifest, job.ack] : [job.ack]) {
      const result = await info(part);
      const stopped = checkRound(job);
      if (stopped) return stopped;
      if (!result.ok) {
        if (result.code === 'DENIED') return expire(job, result);
        return { ...result, ...roundFields(job) };
      }
      if (result.state !== 'gone') {
        if (!matches(result.data, part) || result.data.expiresAt !== part.expiresAt) {
          return expire(job, failure('UNKNOWN'));
        }
        return snapshot();
      }
      job.state = 'receiving';
    }

    // A 410 may also mean expiry or a lost relay. Require the remaining
    // tickets to be gone and the same live upload history to corroborate
    // the ack. Recheck ownership and the earliest deadline after each await.
    const others = job.parts.filter(part => part !== job.ack);
    const results = await inPairs(others, part => owns(job) && job.expiresAt > now()
      ? info(part) : failure('UNAVAILABLE'));
    let stopped = checkRound(job);
    if (stopped) return stopped;
    if (!results.every(r => r.ok && r.state === 'gone')) return expire(job, failure('UNKNOWN'));
    const history = await call('/api/transfer/progress', { ...auth, 'X-FT-Upload-Id': job.ack.id });
    stopped = checkRound(job);
    if (stopped) return stopped;
    if (!history.ok || history.data.received !== job.ack.size) {
      return expire(job, failure(history.code === 'DENIED' ? 'DENIED' : 'UNKNOWN'));
    }
    if (job.batch === job.batches) {
      current = { state: 'confirmed', ...roundFields(job) };
    } else {
      job.batch++;
      // Clear the previous ticket and timer synchronously, then let serial
      // polls observe progress. Preserve terminal errors across missed polls.
      const finish = result => {
        if (!result.ok && current === job && !job.withdrawing) {
          current = { state: 'gone', error: { ...result, state: 'gone', ...roundFields(job) } };
        }
      };
      void runRound(job).then(finish, () => finish(failure('UNKNOWN')));
    }
    return snapshot();
  }

  async function refresh(job) {
    if (job.batch) return checkRound(job) || refreshBatch(job);
    const uploading = job.state === 'sending';
    const results = await inPairs(job.parts, part => {
      if (!owns(job) || job.withdrawing) return failure('DENIED');
      return uploading ? call('/api/transfer/progress', { ...auth, 'X-FT-Upload-Id': part.id })
        : call('/api/info', { 'X-FT-Ticket': part.ticket });
    });
    if (current !== job) return { ok: true, state: 'gone' };
    if (job.cancelled || job.withdrawing || uploading !== (job.state === 'sending')) return snapshot();
    if (!active()) return failure('DENIED');
    if (job.expiresAt <= now()) return expire(job);
    const error = results.find(r => !r.ok);
    if (error) return error;
    if (uploading) {
      for (const [i, result] of results.entries()) {
        const { received } = result.data;
        const part = job.parts[i];
        if (!Number.isSafeInteger(received) || received < 0 || received > part.size) return failure('UNAVAILABLE');
        part.received = Math.max(part.received, received);
      }
      job.received = job.parts.reduce((n, part) => n + part.received, 0);
    } else if (results.every(r => r.state === 'gone')) {
      current = { state: 'gone' };
    } else {
      // The second half may not have started yet. A consumed first
      // ticket is not a reason to withdraw the second one.
      for (const [i, result] of results.entries()) {
        if (result.state === 'gone') continue;
        if (!matches(result.data, job.parts[i]) || result.data.expiresAt !== job.parts[i].expiresAt)
          return failure('UNAVAILABLE');
      }
      if (results.some(r => r.state === 'gone')) job.state = 'receiving';
    }
    return snapshot();
  }

  async function expire(job, error) {
    job.source = null;
    job.cancelled = true;
    const fields = job.batch ? roundFields(job) : {};
    const result = { ...(error || { ok: true }), state: 'gone', ...fields };
    current = { state: 'gone', ...fields, ...(error ? { error: result } : {}) };
    if (job.parts?.length > 1 && !job.withdrawing) await withdraw(job);
    return result;
  }

  async function status() {
    const job = current;
    if (job?.expiresAt <= now()) return expire(job);
    if (!job?.parts || job.withdrawing || (job.batch && job.state === 'sending')) return snapshot();
    if (job.cancelled) return { ...failure('UNAVAILABLE'), ...roundFields(job) };
    return job.poll ??= refresh(job).finally(() => { job.poll = null; });
  }

  function withdrawPart(part) {
    if (part.cleaning) return part.cleaning;
    const task = removePart(part).finally(() => {
      retiring.delete(task);
      part.cleaning = null;
    });
    part.cleaning = task;
    retiring.add(task);
    return task;
  }

  async function removePart(part) {
    if (part.retired) return part.retired;
    const result = await call('/api/transfers', { ...auth, 'X-FT-Ticket': part.ticket }, 'DELETE');
    if (!result.ok) return result;
    if (result.state === 'gone') return part.retired = result;
    if (result.data.revoked !== true) return failure('UNAVAILABLE');
    return part.retired = { ok: true, revoked: true };
  }

  async function withdraw(job) {
    const results = await inPairs(job.parts.filter(part => part.ticket), withdrawPart);
    return results.find(r => !r.ok) || results.find(r => !r.revoked) || { ok: true, revoked: true };
  }

  async function revoke() {
    const job = current;
    if (job?.batch && job.parts) {
      job.cancelled = true;
      job.source = null;
      for (const controller of pending) controller.abort();
    } else if (job?.state === 'sending') return failure('BUSY');
    else if (!job?.ticket) return { ok: true, state: 'gone' };
    job.withdrawing ??= withdraw(job);
    const result = await job.withdrawing;
    if (result.ok && current === job) current = { state: 'gone', ...(job.batch ? roundFields(job) : {}) };
    job.withdrawing = null;
    // A prior round or an in-flight request cannot be recalled with certainty.
    return job.batch && (job.batch > 1 || job.state === 'sending') && result.ok
      ? { ok: true, state: 'gone' } : result;
  }

  async function close() {
    closed = true;
    const job = current;
    current = null;
    for (const controller of pending) controller.abort();
    if (job?.batch && job.parts) {
      job.source = null;
      job.cancelled = true;
      if (job.encoder) await job.encoder;
      const result = await (job.withdrawing || withdraw(job));
      if (!result.ok) return result;
      if (!job.attempted) return { ok: true, beforeUpload: true };
      return job.batch === 1 && job.ticket ? result : { ok: true };
    }
    if (job?.encoder) await job.encoder;
    if (job?.ticket) return job.withdrawing || withdraw(job);
    // A parallel upload may have returned one valid receipt before the
    // other failed. Join the same DELETE, even before a QR exists.
    for (const part of job?.parts || []) if (part.ticket) withdrawPart(part);
    const results = await Promise.all(retiring);
    // Only this exact job, still in preflight or encoding when retired,
    // proves no POST was attempted. An empty session alone proves nothing.
    return results.find(r => !r.ok) || (job?.state === 'sending' && !job.parts
      ? { ok: true, beforeUpload: true } : { ok: true });
  }

  return { ready, send, status, revoke, close };
}

// One sender per top-level workbench document. The first privileged action
// binds it to the specific frame and URL, including same-document navigation.
function createTransferHost({ uploadKey, allowed, profileDirectory, profile = createTransferProfile({ directory: profileDirectory }) }) {
  const sessions = new Map(), retiring = new Set();
  function retire(contents) {
    const entry = sessions.get(contents);
    if (!entry) return Promise.resolve({ ok: true });
    sessions.delete(contents);
    const task = entry.sender.close().catch(() => failure('UNAVAILABLE')).finally(() => retiring.delete(task));
    retiring.add(task);
    return task;
  }
  function watch(contents) {
    const release = () => { void retire(contents); };
    contents.on('did-navigate', release);
    contents.on('did-navigate-in-page', (_event, url, main) => {
      if (main && url !== sessions.get(contents)?.url) release();
    });
    contents.on('render-process-gone', release);
    contents.once('destroyed', release);
  }
  async function handle(event, action, ...args) {
    try {
      if (!allowed(event)) return failure('DENIED');
      const { sender: contents, senderFrame: frame } = event;
      const url = frame.url, page = new URL(url);
      if (frame !== contents.mainFrame || contents.getURL() !== url || page.pathname !== '/') return failure('DENIED');
      if (action === 'close' && !args.length) return retire(contents);
      const pages = page.searchParams.getAll('page');
      if (pages.length !== 1 || pages[0] !== 'transfer') return failure('DENIED');
      if (!['profile', 'ready', 'send', 'status', 'revoke'].includes(action)
          || args.length !== (action === 'send' ? 1 : 0)) return failure('INVALID');

      let entry = sessions.get(contents);
      if (entry && (entry.frame !== frame || entry.url !== url)) {
        void retire(contents);
        entry = null;
      }
      if (!entry) {
        const isCurrent = () => {
          try {
            return sessions.get(contents) === entry && allowed({ sender: contents, senderFrame: frame })
              && contents.getURL() === url && frame.url === url;
          } catch { return false; }
        };
        entry = { frame, url, isCurrent, sender: module.exports.createFileTransfer({ uploadKey, isCurrent }) };
        sessions.set(contents, entry);
      }
      const reply = action === 'profile' ? await profile() : await entry.sender[action](...args);
      return entry.isCurrent() ? reply : failure('DENIED');
    } catch {
      return failure(action === 'send' ? 'UNKNOWN' : 'UNAVAILABLE');
    }
  }
  async function dispose() {
    for (const contents of sessions.keys()) void retire(contents);
    await Promise.all(retiring);
  }
  return { watch, handle, dispose };
}

module.exports = { CHANNEL, createFileTransfer, createTransferHost };
