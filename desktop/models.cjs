'use strict';

// Main-owned background download of the local review models. The renderer only
// sends fixed action names and receives a fixed-shape progress snapshot: no
// path, URL, source host, token, memory size or exception text crosses IPC.
const fs = require('node:fs');
const fsp = require('node:fs/promises');
const path = require('node:path');
const crypto = require('node:crypto');

const CHANNEL = 'funds-trace:models';
const ACTIONS = Object.freeze(['state', 'start', 'pause', 'import', 'auto-on', 'auto-off']);
const PREFERENCE = 'fund_model_auto';
const MiB = 1024 ** 2, GiB = 1024 ** 3;
// Nominal 16 GB machines report 14–16 GiB after firmware and integrated-graphics
// reservations; common 12 GB machines stay below 12 GiB. User text says 16 GB.
const MEMORY_FLOOR = 14 * GiB;
const ERROR_CODES = Object.freeze(['NETWORK', 'CHECKSUM', 'ENOSPC', 'IO']);
// IMPORT_PARTIAL: some chosen files were imported and others were rejected.
const IMPORT_CODES = Object.freeze(['IMPORTED', 'IMPORT_UNKNOWN', 'IMPORT_MISMATCH', 'ENOSPC', 'IO', 'IMPORT_PARTIAL']);
const SNAPSHOT_KEYS = Object.freeze(['phase', 'percent', 'auto', 'errorCode', 'importCode', 'ready', 'total', 'files']);
// Below the memory floor the whole feature is unsupported and reports only this.
const UNSUPPORTED = Object.freeze({ phase: 'unsupported' });
const DEFAULTS = Object.freeze({
  // Free public sources: stay conservative until cloud-PC and mainland measurements.
  connections: 2, maxConnections: 4, chunkSize: 16 * MiB, writeBuffer: MiB,
  // The primary source is probed first; fallbacks are probed only when it is slow or fails.
  probeBytes: 256 * 1024, probeTimeoutMs: 8000, probeSlowFirstByteMs: 3000, probeSlowBytesPerSecond: MiB,
  stallTimeoutMs: 30_000, cooldownMs: 5 * 60_000,
  retryDelays: [1000, 2000, 4000, 8000, 16_000], maxRetryAfterMs: 60_000, maxRetryDelayMs: 60_000, sourceFailureLimit: 4,
  rounds: 3, roundDelays: [15_000, 60_000], checksumAttempts: 2, retryAfterErrorMs: 10 * 60_000,
  reserveBytes: 512 * MiB, notifyIntervalMs: 250, persistIntervalMs: 2000, disposeTimeoutMs: 5000,
  // Let the first workbench session settle before 6 GB of background transfer starts.
  autoStartDelayMs: 60_000,
});
const UUID = '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}';
const VERIFIED = 'verified.json';

function sourceUrl(value, allowLoopback = false) {
  let url;
  try { url = new URL(value); } catch { return null; }
  if (url.username || url.password || url.hash) return null;
  if (url.protocol === 'https:') return url.href;
  if (allowLoopback && url.protocol === 'http:' && ['127.0.0.1', '[::1]', 'localhost'].includes(url.hostname)) return url.href;
  return null;
}

function readManifest(value, { allowLoopback = false } = {}) {
  const fail = () => { throw new Error('Invalid model manifest'); };
  const id = /^[a-z0-9][a-z0-9-]{0,31}$/;
  if (!value || typeof value !== 'object' || value.schema !== 1 || !Array.isArray(value.files)
      || !value.files.length || value.files.length > 8) fail();
  const ids = new Set(), names = new Set();
  const files = value.files.map(file => {
    if (!file || typeof file !== 'object') fail();
    const { name, bytes, sha256, sources } = file;
    if (typeof file.id !== 'string' || !id.test(file.id) || ids.has(file.id)) fail();
    // Windows names are case-insensitive; only a plain GGUF basename is accepted.
    if (typeof name !== 'string' || !/^[A-Za-z0-9][A-Za-z0-9._-]{0,127}\.gguf$/.test(name) || names.has(name.toLowerCase())) fail();
    if (!Number.isSafeInteger(bytes) || bytes <= 0 || bytes > 64 * GiB) fail();
    if (typeof sha256 !== 'string' || !/^[0-9a-f]{64}$/.test(sha256)) fail();
    if (!Array.isArray(sources) || !sources.length || sources.length > 6) fail();
    const sourceIds = new Set();
    const checked = sources.map(source => {
      if (!source || typeof source.id !== 'string' || !id.test(source.id) || sourceIds.has(source.id)) fail();
      const url = sourceUrl(source.url, allowLoopback);
      if (!url) fail();
      sourceIds.add(source.id);
      return Object.freeze({ id: source.id, url });
    });
    ids.add(file.id); names.add(name.toLowerCase());
    return Object.freeze({ id: file.id, name, bytes, sha256, sources: Object.freeze(checked) });
  });
  return Object.freeze({ schema: 1, files: Object.freeze(files) });
}

// The one memory verdict: the download service and the backend's model runtime both use it.
function belowMemoryFloor(totalMemory) { return !(Number(totalMemory) >= MEMORY_FLOOR); }

// Parsed lazily by the service, so a damaged manifest disables models, not startup.
function loadManifest(file = path.join(__dirname, 'model-manifest.json')) {
  return readManifest(JSON.parse(fs.readFileSync(file, 'utf8')));
}

function modelError(code) { return Object.assign(new Error(code), { modelCode: code }); }
function abortReason(signal) { return signal.reason ?? Object.assign(new Error('Aborted'), { name: 'AbortError' }); }
function sleep(milliseconds, signal) {
  return new Promise((resolve, reject) => {
    if (signal.aborted) { reject(abortReason(signal)); return; }
    const stop = () => { clearTimeout(timer); reject(abortReason(signal)); };
    const timer = setTimeout(() => { signal.removeEventListener('abort', stop); resolve(); }, milliseconds);
    signal.addEventListener('abort', stop, { once: true });
  });
}
function parseContentRange(value) {
  const match = /^bytes (\d+)-(\d+)\/(\d+)$/.exec(String(value || '').trim());
  if (!match) return null;
  const [first, last, total] = match.slice(1).map(Number);
  return [first, last, total].every(Number.isSafeInteger) && first <= last && last < total ? { first, last, total } : null;
}
function retryAfter(value, cap) {
  if (value === null || value === undefined || value === '') return undefined;
  const seconds = Number(value);
  if (Number.isFinite(seconds) && seconds >= 0) return Math.min(cap, seconds * 1000);
  const date = Date.parse(value);
  return Number.isFinite(date) ? Math.min(cap, Math.max(0, date - Date.now())) : undefined;
}
// Exponential backoff with jitter; a later Retry-After wins and every wait is capped.
function retryDelay(attempt, retryAfterMs, { retryDelays, maxRetryDelayMs }, random = Math.random) {
  const base = retryDelays[Math.min(attempt, retryDelays.length - 1)] * (0.8 + random() * 0.4);
  return Math.min(maxRetryDelayMs, Math.max(base, retryAfterMs ?? 0));
}
async function writeAll(handle, buffer, position) {
  let offset = 0;
  while (offset < buffer.length) {
    const { bytesWritten } = await handle.write(buffer, offset, buffer.length - offset, position + offset);
    if (!bytesWritten) throw Object.assign(new Error('Write failed'), { code: 'EIO' });
    offset += bytesWritten;
  }
}
async function writeAtomic(file, text) {
  const temporary = `${file}.${crypto.randomUUID()}.tmp`;
  try {
    await fsp.writeFile(temporary, text, { flag: 'wx', mode: 0o600 });
    await fsp.rename(temporary, file);
  } finally { await fsp.rm(temporary, { force: true }).catch(() => {}); }
}

// Windows scanners and indexers can briefly hold a just-written file open.
async function renameRetry(from, to, signal) {
  for (let attempt = 0; ; attempt++) {
    try { return await fsp.rename(from, to); }
    catch (error) {
      if (attempt >= 5 || !['EPERM', 'EACCES', 'EBUSY'].includes(error?.code)) throw error;
      await sleep(200 * 2 ** attempt, signal);
    }
  }
}

// Requests one byte range and streams validated bytes to onData. Integrity is
// established later by the complete-file SHA-256, never by the transport.
async function transfer({ fetch, url, start, end, bytes, signal, stallMs, deadlineMs, allowLoopback, onData, maxRetryAfterMs = DEFAULTS.maxRetryAfterMs }) {
  const local = new AbortController();
  const linked = AbortSignal.any([signal, local.signal]);
  let deadline, reader, received = 0;
  // Cancel the reader directly on abort: Node's fetch can lose the request's
  // abort link after garbage collection, leaving a pending read unresolved.
  const onAbort = () => { reader?.cancel(linked.reason).catch(() => {}); };
  linked.addEventListener('abort', onAbort, { once: true });
  if (deadlineMs) deadline = setTimeout(() => local.abort(Object.assign(new Error('Deadline'), { deadline: true })), deadlineMs);
  const stall = setTimeout(() => local.abort(Object.assign(new Error('Stalled'), { stalled: true })), stallMs);
  try {
    const response = await fetch(url, { headers: { Range: `bytes=${start}-${end}`, 'Accept-Encoding': 'identity' },
      credentials: 'omit', redirect: 'follow', signal: linked });
    const reject = error => { response.body?.cancel().catch(() => {}); throw error; };
    if (response.url && !sourceUrl(response.url, allowLoopback)) reject(Object.assign(new Error('Insecure source'), { permanent: true }));
    if (response.status !== 206) {
      // 408/429 and temporary 5xx are retried; 401/403 and 416 get one
      // re-check by the caller; 200 (Range ignored), 404/410 and the rest
      // move to the next source at once.
      const status = response.status;
      const retryable = [408, 425, 429, 500, 502, 503, 504].includes(status);
      const unsatisfied = /^bytes \*\/(\d+)$/.exec(String(response.headers.get('content-range') || '').trim());
      reject(Object.assign(new Error('HTTP'), { status, permanent: !retryable && ![401, 403, 416].includes(status),
        retryAfterMs: retryAfter(response.headers.get('retry-after'), maxRetryAfterMs),
        ...(status === 416 && unsatisfied ? { total: Number(unsatisfied[1]) } : {}) }));
    }
    const range = parseContentRange(response.headers.get('content-range'));
    if (!range || range.total !== bytes || range.first !== start || range.last > end || !response.body)
      reject(Object.assign(new Error('Unexpected range'), { permanent: true }));
    const expected = range.last - range.first + 1;
    reader = response.body.getReader();
    if (linked.aborted) throw abortReason(linked);
    while (received < expected) {
      const { done, value } = await reader.read();
      if (done) break;
      stall.refresh();
      const take = Math.min(value?.byteLength || 0, expected - received);
      if (!take) continue;
      await onData(Buffer.from(value.buffer, value.byteOffset, take));
      received += take;
      stall.refresh();
    }
    if (received < expected) throw Object.assign(new Error('Short response'), { short: true });
    return received;
  } catch (error) {
    // A disk failure stays the reported cause even if a stall timer also fired.
    if (error?.fatal) throw error;
    if (local.signal.aborted && !signal.aborted) throw Object.assign(local.signal.reason, { received });
    throw error;
  } finally {
    clearTimeout(stall); clearTimeout(deadline);
    linked.removeEventListener('abort', onAbort);
    reader?.cancel().catch(() => {});
    // Also releases a rejected non-206 or partly read request, not only its body.
    if (!local.signal.aborted) local.abort();
  }
}

function modelService({ enabled = true, manifest, manifestFile, directory, totalMemory, preferences, fetch, chooseFiles = async () => [],
  statfs = fsp.statfs, notify = () => {}, options = {}, allowLoopback = false, now = () => performance.now() } = {}) {
  const config = { ...DEFAULTS, ...options };
  config.connections = Math.max(1, Math.min(config.maxConnections, Math.floor(config.connections) || 1));
  const lowMemory = belowMemoryFloor(totalMemory);
  let list = null;
  if (enabled && !lowMemory) {
    try { list = manifest || loadManifest(manifestFile); } catch { enabled = false; }
  }
  // An unsupported machine never reads the manifest, scans or downloads.
  const supported = enabled && !lowMemory;
  const files = supported ? list.files.map(entry => ({ entry, ready: false, written: 0 })) : [];
  const totalBytes = files.reduce((sum, file) => sum + file.entry.bytes, 0);
  // The registered names and sizes, for the user to see what will be downloaded.
  const listing = files.map(({ entry }) => ({ name: entry.name, bytes: entry.bytes }));
  const lifetime = new AbortController();
  const target = entry => path.join(directory, entry.name);
  const partPath = entry => path.join(directory, `${entry.name}.part`);
  let phase = enabled ? 'idle' : 'unavailable', errorCode = '', importCode = '';
  let job = null, importing = null, importActive = false, importController = null, choosing = false, resumeAfterImport = false;
  let prepared = null, initialized = null, scanController = null, retryTimer, notifyTimer, autoTimer, lastSent = '', verifiedWrite = Promise.resolve();

  const auto = () => preferences?.getItem?.(PREFERENCE) !== '0';
  const allReady = () => files.every(file => file.ready);
  const rest = () => allReady() ? 'ready' : files.some(file => file.ready || file.written > 0) ? 'paused' : 'idle';
  function percent() {
    const done = files.reduce((sum, file) => sum + (file.ready ? file.entry.bytes : Math.min(file.written, file.entry.bytes)), 0);
    return Math.floor(done / totalBytes * 1000) / 10;
  }
  function snapshot() {
    if (enabled && lowMemory) return { ...UNSUPPORTED };
    return { phase, percent: enabled ? percent() : 0, auto: enabled && auto(),
      errorCode, importCode, ready: files.filter(file => file.ready).length, total: files.length, files: listing };
  }
  function emit() {
    clearTimeout(notifyTimer); notifyTimer = undefined;
    if (lifetime.signal.aborted) return;
    const value = snapshot(), key = JSON.stringify(value);
    if (key === lastSent) return;
    lastSent = key;
    try { notify(value); } catch { /* A closed window cannot stop the download. */ }
  }
  function progressed() {
    if (notifyTimer) return;
    notifyTimer = setTimeout(emit, config.notifyIntervalMs);
    notifyTimer.unref?.();
  }
  function classify(error) {
    if (ERROR_CODES.includes(error?.modelCode)) return error.modelCode;
    if (error?.code === 'ENOSPC') return 'ENOSPC';
    if (error?.fatal || (typeof error?.code === 'string' && /^E[A-Z]+$/.test(error.code))) return 'IO';
    return 'NETWORK';
  }

  // Verification records let a later start skip rehashing unchanged complete files.
  async function readVerified() {
    try {
      const saved = JSON.parse(await fsp.readFile(path.join(directory, VERIFIED), 'utf8'));
      return saved?.version === 1 && saved.files && typeof saved.files === 'object' && !Array.isArray(saved.files) ? saved.files : {};
    } catch { return {}; }
  }
  function recordVerified(file) {
    verifiedWrite = verifiedWrite.catch(() => {}).then(async () => {
      const stats = await fsp.stat(target(file.entry));
      const saved = await readVerified();
      const next = Object.fromEntries(Object.entries(saved).filter(([name]) => files.some(item => item.entry.name === name)));
      next[file.entry.name] = { sha256: file.entry.sha256, bytes: file.entry.bytes, mtimeMs: stats.mtimeMs };
      await writeAtomic(path.join(directory, VERIFIED), JSON.stringify({ version: 1, files: next }) + '\n');
    });
    return verifiedWrite;
  }
  async function digest(file, signal) {
    const hash = crypto.createHash('sha256');
    const handle = await fsp.open(file, 'r');
    try {
      const buffer = Buffer.allocUnsafe(4 * MiB);
      for (let position = 0; ;) {
        if (signal.aborted) throw abortReason(signal);
        const { bytesRead } = await handle.read(buffer, 0, buffer.length, position);
        if (!bytesRead) break;
        hash.update(buffer.subarray(0, bytesRead)); position += bytesRead;
      }
    } finally { await handle.close(); }
    return hash.digest('hex');
  }

  const chunkCount = entry => Math.ceil(entry.bytes / config.chunkSize);
  const chunkLength = (entry, index) => Math.min(config.chunkSize, entry.bytes - index * config.chunkSize);
  async function partState(entry) {
    let size;
    try { const stats = await fsp.stat(partPath(entry)); if (!stats.isFile()) return null; size = stats.size; }
    catch { return null; }
    try {
      const saved = JSON.parse(await fsp.readFile(`${partPath(entry)}.json`, 'utf8'));
      if (saved?.version !== 1 || saved.sha256 !== entry.sha256 || saved.bytes !== entry.bytes || saved.chunkSize !== config.chunkSize
          || !Array.isArray(saved.written) || saved.written.length !== chunkCount(entry)
          || !saved.written.every((value, index) => Number.isSafeInteger(value) && value >= 0 && value <= chunkLength(entry, index))) return null;
      // Never trust recorded progress beyond bytes present in the partial file.
      return saved.written.map((value, index) => Math.max(0, Math.min(value, size - index * config.chunkSize)));
    } catch { return null; }
  }
  async function openPart(file) {
    const { entry } = file, name = partPath(entry), stateFile = `${name}.json`;
    const restored = await partState(entry);
    const written = restored || new Array(chunkCount(entry)).fill(0);
    const handle = await fsp.open(name, restored ? 'r+' : 'w+');
    file.written = written.reduce((sum, value) => sum + value, 0);
    let saving = null, again = false, savedAt = now(), closed = false;
    const part = {
      written, servedBy: new Set(),
      pending: () => written.flatMap((value, index) => value < chunkLength(entry, index) ? [index] : []),
      complete: () => written.every((value, index) => value === chunkLength(entry, index)),
      async write(buffer, position) {
        try { await writeAll(handle, buffer, position); }
        catch (error) { throw Object.assign(error, { fatal: true }); }
      },
      // At most one sync runs and one more is coalesced behind it, so a slow
      // disk cannot build an unbounded queue that delays pause or quit.
      persist(force = false) {
        if (closed) return Promise.resolve();
        if (saving) { if (force) again = true; return saving; }
        if (!force && now() - savedAt < config.persistIntervalMs) return Promise.resolve();
        saving = (async () => {
          try {
            do {
              again = false; savedAt = now();
              // Snapshot before syncing: every counted byte was written before the sync.
              const text = JSON.stringify({ version: 1, sha256: entry.sha256, bytes: entry.bytes, chunkSize: config.chunkSize, written: [...written] }) + '\n';
              await handle.datasync();
              await writeAtomic(stateFile, text);
            } while (again);
          } finally { saving = null; }
        })();
        return saving;
      },
      // Trust only bytes actually present in the part file.
      async reconcile() {
        const { size } = await handle.stat();
        written.forEach((value, index) => { written[index] = Math.max(0, Math.min(value, size - index * config.chunkSize)); });
        file.written = written.reduce((sum, value) => sum + value, 0);
      },
      async close() {
        if (closed) return;
        await part.persist(true).catch(() => {});
        closed = true;
        await handle.close();
      },
    };
    return part;
  }
  // The progress record goes first, so an interruption never leaves a record
  // that describes bytes of a part file that no longer exists.
  async function discardPart(file) {
    await fsp.rm(`${partPath(file.entry)}.json`, { force: true });
    await fsp.rm(partPath(file.entry), { force: true });
    file.written = 0;
  }

  // Reading state never creates the directory; a download or import does.
  async function scan() {
    // A paused job that is still waiting here also stops startup rehashing.
    const controller = scanController = new AbortController();
    const signal = AbortSignal.any([lifetime.signal, controller.signal]);
    try { await inspect(signal); }
    finally { if (scanController === controller) scanController = null; }
  }
  async function inspect(signal) {
    const names = new Set(files.map(file => file.entry.name));
    const stale = new RegExp(`^(.+?)\\.(?:import-${UUID}\\.part|part\\.json\\.${UUID}\\.tmp)$`);
    let items = [];
    try { items = await fsp.readdir(directory, { withFileTypes: true }); }
    catch (error) { if (error?.code !== 'ENOENT') throw error; }
    for (const item of items) {
      const match = stale.exec(item.name);
      if (item.isFile() && ((match && names.has(match[1])) || new RegExp(`^${VERIFIED.replace('.', '\\.')}\\.${UUID}\\.tmp$`).test(item.name)))
        await fsp.rm(path.join(directory, item.name), { force: true });
    }
    const verified = await readVerified();
    for (const file of files) {
      if (signal.aborted) throw abortReason(signal);
      const { entry } = file;
      let stats;
      try { stats = await fsp.stat(target(entry)); } catch { stats = null; }
      if (stats?.isFile() && stats.size === entry.bytes) {
        const record = verified[entry.name];
        if (record?.sha256 === entry.sha256 && record.bytes === entry.bytes && record.mtimeMs === stats.mtimeMs) file.ready = true;
        else {
          const previous = phase; phase = 'verifying'; emit();
          try { file.ready = await digest(target(entry), signal) === entry.sha256; }
          finally { phase = previous; }
          if (file.ready) await recordVerified(file).catch(() => {});
        }
      }
      // Resume data left beside a verified model is no longer needed.
      if (file.ready) await discardPart(file).catch(() => {});
      if (!file.ready) file.written = (await partState(entry) || []).reduce((sum, value) => sum + value, 0);
    }
  }
  function prepare() {
    prepared ||= scan().catch(error => { prepared = null; throw error; });
    return prepared;
  }

  async function ensureSpace(needed) {
    let stats;
    try { stats = await statfs(directory); } catch { return; }
    const available = Number(stats.bavail) * Number(stats.bsize);
    if (Number.isFinite(available) && available < needed + config.reserveBytes) throw modelError('ENOSPC');
  }

  // Sources that recently failed are cooled for a while and kept as a last resort,
  // so a chosen source stays in use instead of switching on every chunk.
  const cooling = new Map();
  const isCooling = source => (cooling.get(source.id) ?? -Infinity) > now();
  const cool = source => { if (source) cooling.set(source.id, now() + config.cooldownMs); };
  async function probe(entry, source, signal, markSlow) {
    const size = Math.min(config.probeBytes, entry.bytes);
    for (let attempt = 0; ; attempt++) {
      const started = now();
      let received = 0, first, partial = false, timer;
      // Once even a full probe would miss the throughput threshold, other
      // sources may compete. Keep this one alive in case they are all slow.
      const watch = ms => {
        clearTimeout(timer);
        if (ms < config.probeTimeoutMs) timer = setTimeout(markSlow, Math.ceil(ms) + 1);
      };
      watch(config.probeSlowFirstByteMs);
      try {
        await transfer({ fetch, url: source.url, start: 0, end: size - 1, bytes: entry.bytes, signal,
          stallMs: config.probeTimeoutMs, deadlineMs: config.probeTimeoutMs, allowLoopback, maxRetryAfterMs: config.maxRetryAfterMs,
          onData: data => {
            if (first === undefined) { first = now(); watch(1000 * size / config.probeSlowBytesPerSecond); }
            received += data.length;
          } });
      } catch (error) {
        if (signal.aborted) throw abortReason(signal);
        // A public file may answer 401/403 for an expired redirect: resolve the fixed entry once more.
        if ((error.status === 401 || error.status === 403) && attempt === 0) continue;
        if (!error.deadline || received === 0)
          return { source, ok: false, permanent: !!error.permanent || [401, 403, 416].includes(error.status) };
        partial = true;
      } finally { clearTimeout(timer); }
      const firstByteMs = (first ?? now()) - started;
      const rate = received / Math.max(1, now() - (first ?? started)) * 1000;
      return { source, ok: true, rate, slow: partial || firstByteMs > config.probeSlowFirstByteMs || rate < config.probeSlowBytesPerSecond };
    }
  }
  // The first usable source (ModelScope) is probed alone; fallbacks are probed
  // only when it is slow or fails. Demoted and cooling sources come later.
  async function rankSources(entry, signal, demoted) {
    const order = entry.sources.map((source, index) => ({ source, index }))
      .sort((a, b) => (demoted.has(a.source.id) - demoted.has(b.source.id)) || (a.index - b.index));
    const fresh = order.filter(item => !isCooling(item.source)).map(item => item.source);
    const cooled = order.filter(item => isCooling(item.source)).map(item => item.source);
    if (!fresh.length) return cooled;
    const [primary, ...fallbacks] = fresh;
    const stop = new AbortController();
    const linked = AbortSignal.any([signal, stop.signal]);
    const start = source => {
      const slow = Promise.withResolvers();
      const result = probe(entry, source, linked, slow.resolve).catch(error => {
        if (signal.aborted || !stop.signal.aborted) throw error;
        // A slow, cancelled probe remains a last resort, never a confirmed hit.
        return { source, ok: false };
      });
      return { result, decision: Promise.race([result, slow.promise]) };
    };
    const preferred = start(primary);
    const fast = item => item?.ok && !item.slow;
    if (fast(await preferred.decision)) return [primary, ...fallbacks, ...cooled];
    signal.throwIfAborted();
    const backups = fallbacks.map(start);
    const decisions = await Promise.all(backups.map(item => item.decision));
    // Compare every source that can still qualify. Do not wait for a hard
    // timeout on the rest, or let probe requests overlap the chunk workers.
    if (decisions.some(fast)) stop.abort();
    const [first, ...others] = await Promise.all([preferred.result, ...backups.map(item => item.result)]);
    const fastest = list => list.sort((a, b) => b.rate - a.rate).map(item => item.source);
    return [
      ...fastest(others.filter(fast)),
      ...(first.ok ? [primary] : []),
      ...fastest(others.filter(item => item.ok && item.slow)),
      ...[first, ...others].filter(item => !item.ok && !item.permanent).map(item => item.source),
      ...cooled,
    ];
  }

  async function fetchChunk(file, part, index, source, signal, buffers) {
    const { entry } = file;
    const base = index * config.chunkSize, end = base + chunkLength(entry, index) - 1;
    // A server may answer with a shorter 206 than requested; continue from there.
    while (base + part.written[index] <= end) {
      signal.throwIfAborted();
      const start = base + part.written[index];
      const disk = new AbortController();
      const linked = AbortSignal.any([signal, disk.signal]);
      // One in-flight write per worker. Fill the other buffer while the disk
      // is busy, then apply backpressure before reusing the first one.
      let filling = 0, buffered = 0, writing, position = start;
      const flush = async () => {
        if (writing) await writing;
        if (!buffered) return;
        const buffer = buffers[filling].subarray(0, buffered);
        filling = 1 - filling; buffered = 0;
        writing = part.write(buffer, position).then(() => {
          // Only completed writes count toward resume state and source demotion.
          part.servedBy.add(source.id);
          position += buffer.length; part.written[index] += buffer.length; file.written += buffer.length;
          progressed(); void part.persist().catch(() => {});
        });
        // Interrupt even a stalled read. The final await propagates the disk error.
        writing.catch(error => disk.abort(error));
      };
      try {
        await transfer({ fetch, url: source.url, start, end, bytes: entry.bytes, signal: linked, stallMs: config.stallTimeoutMs, allowLoopback,
          maxRetryAfterMs: config.maxRetryAfterMs, onData: async data => {
            for (let offset = 0; offset < data.length;) {
              const buffer = buffers[filling];
              const copied = data.copy(buffer, buffered, offset);
              buffered += copied; offset += copied;
              if (buffered === buffer.length) await flush();
            }
          } });
      } finally {
        // Bytes received before a network failure remain valid resume data.
        await flush();
        await writing;
      }
      if (base + part.written[index] === start) throw Object.assign(new Error('No progress'), { short: true });
    }
  }

  async function fetchChunks(file, part, ranking, signal) {
    const queue = part.pending();
    const siblings = new AbortController();
    const linked = AbortSignal.any([signal, siblings.signal]);
    let current = 0, consecutive = 0, active = new AbortController();
    const reresolved = new Set(), rechecked = new Set();
    const exhausted = () => Object.assign(new Error('Sources exhausted'), { exhausted: true });
    const leave = at => {
      if (at !== current) return;
      cool(ranking[at]); current++; consecutive = 0;
      // Retire stalled reads and pending backoff on the old source together.
      active.abort(); active = new AbortController();
    };
    async function worker() {
      const size = Math.max(1, Math.min(config.writeBuffer, config.chunkSize));
      const buffers = [Buffer.allocUnsafe(size), Buffer.allocUnsafe(size)];
      while (!linked.aborted) {
        const index = queue.shift();
        if (index === undefined) return;
        for (let attempt = 0; ;) {
          const at = current, source = ranking[at];
          if (!source) throw exhausted();
          const sourceSignal = AbortSignal.any([linked, active.signal]);
          try {
            await fetchChunk(file, part, index, source, sourceSignal, buffers);
            if (at === current) consecutive = 0;
            break;
          } catch (error) {
            if (error.fatal) throw error;
            if (linked.aborted) return;
            if (at !== current) { attempt = 0; continue; }
            // 401/403 may be an expired temporary redirect: request the fixed entry once more.
            if ((error.status === 401 || error.status === 403) && !reresolved.has(source.id)) { reresolved.add(source.id); continue; }
            // 416: re-check the full length and the bytes actually on disk, then retry once.
            if (error.status === 416) {
              const sameLength = error.total === undefined || error.total === file.entry.bytes;
              if (sameLength && !rechecked.has(index)) { rechecked.add(index); await part.reconcile(); continue; }
              leave(at); attempt = 0; continue;
            }
            if (error.permanent || error.status === 401 || error.status === 403 || ++consecutive >= config.sourceFailureLimit) {
              leave(at); attempt = 0; continue;
            }
            await sleep(retryDelay(attempt++, error.retryAfterMs, config), sourceSignal).catch(() => {});
            if (at !== current) attempt = 0;
          }
        }
      }
    }
    const results = await Promise.allSettled(Array.from({ length: Math.min(config.connections, queue.length) },
      () => worker().catch(error => { siblings.abort(); throw error; })));
    if (signal.aborted) throw abortReason(signal);
    const failures = results.filter(result => result.status === 'rejected').map(result => result.reason);
    if (failures.length) throw failures.find(error => error.fatal) || failures[0];
    if (!part.complete()) throw exhausted();
  }

  async function downloadFile(file, signal) {
    const demoted = new Set();
    for (let attempt = 0; attempt < config.checksumAttempts; attempt++) {
      const part = await openPart(file);
      let sum;
      try {
        for (let failedRounds = 0; !part.complete();) {
          const before = file.written;
          const ranking = await rankSources(file.entry, signal, demoted);
          try {
            if (ranking.length) { await fetchChunks(file, part, ranking, signal); break; }
          } catch (error) { if (!error.exhausted) throw error; }
          // A round that still moved data does not count toward giving up.
          failedRounds = file.written > before ? 0 : failedRounds + 1;
          if (failedRounds >= config.rounds) throw modelError('NETWORK');
          await sleep(config.roundDelays[Math.min(Math.max(failedRounds - 1, 0), config.roundDelays.length - 1)], signal);
        }
        await part.close();
        phase = 'verifying'; emit();
        sum = await digest(partPath(file.entry), signal);
      } finally { await part.close().catch(() => {}); }
      if (sum === file.entry.sha256) {
        await renameRetry(partPath(file.entry), target(file.entry), signal);
        await fsp.rm(`${partPath(file.entry)}.json`, { force: true });
        file.ready = true;
        // A missing record only costs one rehash on a later start.
        await recordVerified(file).catch(() => {});
        phase = 'downloading'; emit();
        return;
      }
      // The manifest carries only a whole-file hash, so the whole file is fetched
      // again with the sources that served the rejected bytes tried last.
      for (const id of part.servedBy) demoted.add(id);
      await discardPart(file);
      phase = 'downloading'; emit();
    }
    throw modelError('CHECKSUM');
  }

  function scheduleRetry() {
    clearTimeout(retryTimer); retryTimer = undefined;
    if (errorCode !== 'NETWORK' || !auto() || lifetime.signal.aborted) return;
    retryTimer = setTimeout(() => { retryTimer = undefined; startJob(); }, config.retryAfterErrorMs);
    retryTimer.unref?.();
  }
  function startJob() {
    if (!supported || lifetime.signal.aborted || job || importActive) return;
    clearTimeout(retryTimer); retryTimer = undefined;
    clearTimeout(autoTimer); autoTimer = undefined;
    const controller = new AbortController();
    const signal = AbortSignal.any([lifetime.signal, controller.signal]);
    errorCode = ''; phase = 'downloading'; emit();
    const current = { controller };
    current.promise = (async () => {
      try {
        await prepare();
        phase = 'downloading'; emit();
        await fsp.mkdir(directory, { recursive: true });
        await ensureSpace(files.reduce((sum, file) => sum + (file.ready ? 0 : file.entry.bytes - file.written), 0));
        for (const file of files) {
          if (signal.aborted) throw abortReason(signal);
          if (!file.ready) await downloadFile(file, signal);
        }
        phase = 'ready';
      } catch (error) {
        if (signal.aborted) phase = importActive ? 'importing' : rest();
        else { errorCode = classify(error); phase = 'error'; scheduleRetry(); }
      } finally {
        if (job === current) job = null;
        emit();
      }
    })();
    job = current;
  }
  function requestStart() {
    if (importActive) resumeAfterImport = true;
    else startJob();
  }
  async function stopJob() {
    clearTimeout(retryTimer); retryTimer = undefined;
    clearTimeout(autoTimer); autoTimer = undefined;
    const current = job;
    if (!current) return;
    current.controller.abort();
    scanController?.abort(Object.assign(new Error('Paused'), { paused: true }));
    await current.promise;
  }

  async function importOne(source, signal) {
    let stats;
    try { stats = await fsp.stat(source); } catch { return 'IO'; }
    if (!stats.isFile()) return 'IMPORT_UNKNOWN';
    const candidates = files.filter(file => file.entry.bytes === stats.size);
    if (!candidates.length) return 'IMPORT_UNKNOWN';
    try { await ensureSpace(stats.size); } catch { return 'ENOSPC'; }
    const temporary = path.join(directory, `${candidates[0].entry.name}.import-${crypto.randomUUID()}.part`);
    try {
      const hash = crypto.createHash('sha256');
      const input = await fsp.open(source, 'r');
      let copied = 0;
      try {
        const output = await fsp.open(temporary, 'wx');
        try {
          const buffer = Buffer.allocUnsafe(4 * MiB);
          for (;;) {
            if (signal.aborted) throw abortReason(signal);
            const { bytesRead } = await input.read(buffer, 0, buffer.length, copied);
            if (!bytesRead) break;
            hash.update(buffer.subarray(0, bytesRead));
            await writeAll(output, buffer.subarray(0, bytesRead), copied);
            copied += bytesRead;
          }
          await output.datasync();
        } finally { await output.close(); }
      } finally { await input.close(); }
      const sum = hash.digest('hex');
      const match = copied === stats.size ? candidates.find(file => file.entry.sha256 === sum) : undefined;
      if (!match) return 'IMPORT_MISMATCH';
      if (match.ready) return 'IMPORTED';
      // Rename before discarding resume data, so a failure never loses both.
      await renameRetry(temporary, target(match.entry), signal);
      await discardPart(match).catch(() => {});
      match.ready = true;
      await recordVerified(match).catch(() => {});
      return 'IMPORTED';
    } catch (error) {
      if (signal.aborted) throw error;
      return error?.code === 'ENOSPC' ? 'ENOSPC' : 'IO';
    } finally { await fsp.rm(temporary, { force: true }).catch(() => {}); }
  }
  async function runImport(paths) {
    importActive = true;
    // A running, scheduled or retrying download continues after the import
    // unless pause or turning automatic download off cancels it meanwhile.
    resumeAfterImport = !!job || !!autoTimer || !!retryTimer;
    importCode = ''; phase = 'importing'; emit();
    const controller = importController = new AbortController();
    const signal = AbortSignal.any([lifetime.signal, controller.signal]);
    let result = '';
    try {
      await stopJob();
      await prepare();
      await fsp.mkdir(directory, { recursive: true });
      const codes = [];
      for (const source of paths) codes.push(await importOne(source, signal));
      const imported = codes.filter(code => code === 'IMPORTED').length;
      result = imported && imported < codes.length ? 'IMPORT_PARTIAL'
        : codes.reduce((worst, code) => IMPORT_CODES.indexOf(code) > IMPORT_CODES.indexOf(worst) ? code : worst, '');
    } catch (error) {
      if (!signal.aborted) result = error?.code === 'ENOSPC' ? 'ENOSPC' : 'IO';
    } finally {
      importActive = false; importing = null; importController = null;
      if (!lifetime.signal.aborted) {
        importCode = result;
        phase = allReady() ? 'ready' : errorCode ? 'error' : rest();
        if (resumeAfterImport && !allReady()) startJob();
        resumeAfterImport = false;
        emit();
      }
    }
  }

  return {
    snapshot,
    // Physical memory below the floor never enables the review model.
    reviewEnabled: () => supported && allReady(),
    init() {
      if (!supported || lifetime.signal.aborted) return Promise.resolve();
      initialized ||= (async () => {
        try { await prepare(); }
        catch (error) {
          if (lifetime.signal.aborted || job || importActive) return;
          if (error?.paused) { phase = rest(); emit(); return; }
          errorCode = classify(error); phase = 'error'; emit(); return;
        }
        if (job || importActive) return;
        phase = rest(); emit();
        if (allReady() || !auto()) return;
        const begin = () => { autoTimer = undefined; if (auto() && !allReady()) startJob(); };
        if (config.autoStartDelayMs > 0) { autoTimer = setTimeout(begin, config.autoStartDelayMs); autoTimer.unref?.(); }
        else begin();
      })();
      return initialized;
    },
    async action(name, owner) {
      // Below the memory floor start, import and the switch are all refused.
      if (!supported || lifetime.signal.aborted || !ACTIONS.includes(name)) return snapshot();
      if (name === 'start') { importCode = ''; requestStart(); }
      else if (name === 'pause') { resumeAfterImport = false; await stopJob(); }
      else if (name === 'import' && !importActive && !choosing) {
        let selected = [];
        choosing = true;
        try { selected = await chooseFiles(owner); } catch { selected = []; } finally { choosing = false; }
        const paths = Array.isArray(selected) ? selected.filter(item => typeof item === 'string' && path.isAbsolute(item)).slice(0, 8) : [];
        if (paths.length && !importActive && !lifetime.signal.aborted) importing = runImport(paths);
      } else if (name === 'auto-on' || name === 'auto-off') {
        preferences?.setItem?.(PREFERENCE, name === 'auto-on' ? '1' : '0');
        if (name === 'auto-off') { resumeAfterImport = false; await stopJob(); }
        else if (!allReady()) requestStart();
        emit();
      }
      return snapshot();
    },
    async dispose() {
      lifetime.abort();
      clearTimeout(retryTimer); clearTimeout(notifyTimer); clearTimeout(autoTimer);
      importController?.abort(); job?.controller.abort();
      let timer;
      await Promise.race([
        Promise.allSettled([job?.promise, importing, initialized, verifiedWrite]),
        new Promise(resolve => { timer = setTimeout(resolve, config.disposeTimeoutMs); timer.unref?.(); }),
      ]);
      clearTimeout(timer);
    },
  };
}

// Windows keeps the 9.3 GB of models in LocalAppData so roaming profiles never
// synchronise them; the folder name is the existing user-data folder name.
function modelDirectory({ platform = process.platform, env = process.env, userData, appData }) {
  if (platform !== 'win32') return path.join(userData, 'models');
  const win = path.win32;
  // Without a usable LOCALAPPDATA, use the Local sibling of Roaming AppData.
  const local = typeof env?.LOCALAPPDATA === 'string' && win.isAbsolute(env.LOCALAPPDATA)
    ? env.LOCALAPPDATA : win.join(win.dirname(appData), 'Local');
  return win.join(local, win.basename(userData), 'models');
}

// The download session is in-memory and grants no permissions; it uses the
// Chromium network stack so system proxy and certificate settings apply.
function downloadSession(session) {
  const ses = session.fromPartition('funds-trace-models', { cache: false });
  ses.setPermissionRequestHandler((_contents, _permission, callback) => callback(false));
  ses.setPermissionCheckHandler(() => false);
  // Electron's fetch Response.url is not reliable, so every request and redirect
  // hop in this session is checked here: HTTPS without credentials only.
  ses.webRequest.onBeforeRequest((details, callback) => callback({ cancel: !sourceUrl(details.url) }));
  return ses;
}

module.exports = { CHANNEL, ACTIONS, PREFERENCE, MEMORY_FLOOR, belowMemoryFloor, ERROR_CODES, IMPORT_CODES, SNAPSHOT_KEYS, UNSUPPORTED, DEFAULTS, loadManifest,
  readManifest, sourceUrl, parseContentRange, retryDelay, transfer, modelService, downloadSession, modelDirectory };
