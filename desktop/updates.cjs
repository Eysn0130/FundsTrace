'use strict';

const { pageAllowed } = require('./host-policy.cjs');
const CHANNEL = 'funds-trace:updates';
const FEED = 'https://analytix.top/fundstrace/';
const CDN = 'https://download.analytix.top/releases/fundstrace/windows/';
const FAILURE_CODES = Object.freeze(['EACCES', 'EPERM', 'ENOSPC', 'EROFS', 'ENOENT', 'ENOTDIR',
  'ERR_FAILED', 'ERR_ABORTED', 'ERR_UPDATER_CHECK_TIMEOUT', 'ERR_CONNECTION_REFUSED', 'ERR_CONNECTION_RESET', 'ERR_CONNECTION_CLOSED',
  'ERR_NAME_NOT_RESOLVED', 'ERR_INTERNET_DISCONNECTED', 'ERR_CONTENT_LENGTH_MISMATCH',
  'ERR_CERT_AUTHORITY_INVALID', 'ERR_CERT_COMMON_NAME_INVALID', 'ERR_CERT_DATE_INVALID',
  'ERR_SHA512_CHECKSUM_MISMATCH', 'ERR_UPDATER_INVALID_SIGNATURE']);

function releaseInfo(info) {
  if (!info || typeof info.version !== 'string' || !/^(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})$/.test(info.version) || info.product !== 'com.eysn.fundstrace'
      || !Array.isArray(info.files) || info.files.length !== 1 || info.packages) throw new Error('Invalid update');
  const file = info.files[0];
  const expected = `${CDN}${info.version}/FundsTrace-${info.version}-windows-x64-unsigned.exe`;
  if (!file || file.url !== expected || typeof file.sha512 !== 'string' || !/^[A-Za-z0-9+/]{86}==$/.test(file.sha512)
      || !Number.isSafeInteger(file.size) || file.size <= 0 || file.size > 1024 ** 3) throw new Error('Invalid update');
  return { version: info.version, file };
}

function allowed(event, origin, owned) {
  const sender = event.sender, frame = event.senderFrame;
  return !!sender && !sender.isDestroyed() && owned.has(sender.id) && !!frame
    && frame === sender.mainFrame && pageAllowed(frame.url, origin);
}

// One native Chromium GET for the immutable EXE. A range probe can put this
// CDN on a much slower path. Keep the mutable feed's cache bypass separate.
async function downloadInstaller(executor, file, url, destination, options) {
  if (!file || url.href !== file.url || options.sha512 !== file.sha512) throw new Error('Unexpected installer');
  const { CancellationError, DigestTransform, ProgressCallbackTransform, configureRequestUrl } = require('builder-util-runtime');
  const { Transform } = require('node:stream');
  const { pipeline } = require('node:stream/promises');
  const { createWriteStream } = require('node:fs');
  const { cancellationToken, onProgress } = options;
  const controller = new AbortController();
  const { signal } = controller;
  const cancel = () => controller.abort(new CancellationError());
  const stall = setTimeout(() => controller.abort(new Error('Installer download stalled')), 60_000);
  let request, received = 0;
  cancellationToken.onCancel(cancel);
  try {
    signal.throwIfAborted();
    const settings = { method: 'GET', redirect: 'error', credentials: 'omit', priority: 'highest',
      headers: { Accept: '*/*', 'User-Agent': 'electron-builder', 'Accept-Encoding': 'identity' } };
    configureRequestUrl(url, settings);
    const response = await new Promise((resolve, reject) => {
      signal.addEventListener('abort', () => reject(signal.reason), { once: true });
      request = executor.createRequest(settings, incoming => {
        // An invalid response may be aborted before pipeline attaches.
        incoming.on('error', reject);
        incoming.once('aborted', () => incoming.destroy(new Error('Installer response aborted')));
        resolve(incoming);
      });
      request.on('error', error => controller.abort(error));
      request.end();
    });
    signal.throwIfAborted();
    const headers = response.headers;
    if (response.statusCode !== 200 || headers['content-range'] != null
        || (headers['content-length'] != null && headers['content-length'] !== String(file.size))
        || (headers['content-encoding'] || 'identity') !== 'identity'
        || (options.sha2 && headers['x-checksum-sha2'] && headers['x-checksum-sha2'] !== options.sha2))
      throw new Error('Invalid installer response');
    const length = new Transform({
      transform(chunk, _encoding, callback) {
        stall.refresh();
        received += chunk.length;
        if (received > file.size) callback(new Error('Excess installer data'));
        else callback(null, chunk);
      },
      flush(callback) {
        clearTimeout(stall);
        callback(received === file.size ? null : new Error('Incomplete installer data'));
      },
    });
    // Use the locked updater's own progress and SHA-512 transforms. Only a
    // closed, verified file reaches NsisUpdater's signature check and rename.
    const progress = onProgress ? [new ProgressCallbackTransform(file.size, cancellationToken, onProgress)] : [];
    await pipeline(response, length, ...progress, new DigestTransform(options.sha512, 'sha512', 'base64'),
      createWriteStream(destination, { flags: 'wx', highWaterMark: 256 * 1024 }), { signal });
    signal.throwIfAborted();
    return destination;
  } catch (error) {
    const reason = error.name === 'AbortError' ? signal.reason || error : error;
    request?.abort();
    throw reason;
  } finally {
    clearTimeout(stall);
    cancellationToken.off('cancel', cancel);
  }
}

// Confirm the exact cached file after the user has answered all prompts.
// Stream it once, then check the file identity again at the synchronous
// handoff to NSIS. The application may take time to finish shutting down.
async function verifyInstaller(updater, filename, expected, signal) {
  const fs = require('node:fs');
  const mismatch = () => { throw Object.assign(new Error('Installer changed'), { code: 'ERR_SHA512_CHECKSUM_MISMATCH' }); };
  signal.throwIfAborted();
  if (!filename || filename !== updater.installerPath) mismatch();
  const initial = await fs.promises.lstat(filename, { bigint: true });
  signal.throwIfAborted();
  if (!initial.isFile() || initial.size !== BigInt(expected.size)) mismatch();
  const match = stat => stat.isFile() && stat.dev === initial.dev && stat.ino === initial.ino
    && stat.size === initial.size && stat.mtimeNs === initial.mtimeNs && stat.ctimeNs === initial.ctimeNs;
  const handle = await fs.promises.open(filename, 'r');
  try {
    signal.throwIfAborted();
    if (!match(await handle.stat({ bigint: true }))) mismatch();
    signal.throwIfAborted();
    const digest = require('node:crypto').createHash('sha512');
    let bytes = 0;
    for await (const block of handle.createReadStream({ signal, autoClose: false, highWaterMark: 1024 * 1024, end: expected.size - 1 })) {
      bytes += block.length;
      digest.update(block);
    }
    if (bytes !== expected.size || digest.digest('base64') !== expected.sha512) mismatch();
  } finally { await handle.close(); }
  return () => {
    if (filename !== updater.installerPath || !match(fs.lstatSync(filename, { bigint: true }))) mismatch();
  };
}

function createUpdater() {
  const { NsisUpdater } = require('electron-updater');
  const { GenericProvider } = require('electron-updater/out/providers/GenericProvider');
  const { CancellationToken } = require('builder-util-runtime');
  const token = new CancellationToken();
  let installer;
  // GenericProvider otherwise creates an inaccessible token for feed requests.
  // This instance's token also rejects requests started after it is retired.
  class CheckProvider extends GenericProvider {
    resolveFiles(info) {
      installer = releaseInfo(info).file;
      return super.resolveFiles(info);
    }
    httpRequest(url, headers) { return super.httpRequest(url, headers, token); }
    // The updater adds its per-installation staging ID (userData/.updaterId) to every feed request.
    // No release is staged, so the feed never needs it: a check carries nothing that identifies the user.
    setRequestHeaders(headers) {
      const { 'x-user-staging-id': _staging, ...rest } = headers || {};
      super.setRequestHeaders(rest);
    }
  }
  const updater = new NsisUpdater({ provider: 'custom', updateProvider: CheckProvider, url: FEED });
  // Limit the adapter to this updater instance. NSIS still owns the destination,
  // signature verification, cache validation, rename and installation.
  updater.httpExecutor.download = (url, destination, options) => downloadInstaller(updater.httpExecutor, installer, url, destination, options);
  return {
    updater,
    cancelCheck: () => token.cancel(),
    verifyInstaller,
  };
}

// Main owns the feed, cached installer and install command. Renderer messages
// contain only an action, never a URL, path, token or executable argument.
function updateController({ createUpdater, version, enabled, notify = () => {}, restart = async () => false, confirmFiles = async () => true }) {
  let state = { phase: enabled ? 'idle' : 'unavailable', currentVersion: version, version: '', percent: 0, errorCode: '' };
  let client, operation, accepted, downloaded, handoff, interruptFinal, installing = false;
  const snapshot = () => ({ ...state });
  const set = next => { state = { ...state, ...next }; notify(snapshot()); };
  const failed = error => {
    // Only an untrusted, previously ready cache needs a new updater. Its
    // in-process fast path checks existence, whereas a fresh instance verifies
    // the on-disk checksum before deciding whether to download again.
    if (downloaded) client = undefined;
    accepted = downloaded = handoff = undefined;
    const code = FAILURE_CODES.includes(error?.code) ? error.code
      : FAILURE_CODES.find(value => error?.message === `net::${value}`) || 'UNKNOWN';
    // Fixed categories only; never return exception messages, paths or URLs.
    set({ phase: 'error', percent: 0, errorCode: code });
  };
  function currentClient() {
    if (client) return client;
    const owner = createUpdater(), updater = owner.updater;
    client = owner;
    updater.autoDownload = false;
    updater.autoInstallOnAppQuit = false;
    updater.allowPrerelease = false;
    updater.allowDowngrade = false;
    updater.disableWebInstaller = true;
    // Full installers avoid depending on old cached installers/blockmaps.
    updater.disableDifferentialDownload = true;
    updater.logger = null;
    // Keep an error receiver on retired instances, but ignore their late events.
    updater.on('error', error => {
      if (client === owner) (interruptFinal || failed)(error);
    });
    updater.on('download-progress', progress => {
      if (client !== owner || state.phase !== 'downloading') return;
      set({ percent: Math.min(100, Math.max(0, Number(progress.percent) || 0)) });
    });
    return owner;
  }
  if (enabled) currentClient();
  function retire(owner) {
    if (client !== owner) return;
    // Cancellation can itself emit an error. Ignore callbacks before aborting.
    client = undefined;
    accepted = undefined;
    try { owner.cancelCheck(); }
    catch (_) { /* Never reuse a retired updater, even if cancellation fails. */ }
  }
  async function check(owner, interrupted) {
    let timer;
    try {
      return await Promise.race([
        ...(interrupted ? [interrupted] : []),
        owner.updater.checkForUpdates(),
        new Promise((_, reject) => {
          timer = setTimeout(() => {
            retire(owner);
            reject(Object.assign(new Error('Update check timed out'), { code: 'ERR_UPDATER_CHECK_TIMEOUT' }));
          }, 30_000);
        }),
      ]);
    } finally { clearTimeout(timer); }
  }
  async function confirmRelease(owner, offer, interrupted) {
    const result = await check(owner, interrupted);
    const latest = releaseInfo(result?.updateInfo);
    if (result.isUpdateAvailable === false || client !== owner || !offer || accepted !== offer
        || latest.version !== offer.version || latest.file.sha512 !== offer.file.sha512
        || latest.file.size !== offer.file.size) throw new Error('Downloaded release is no longer current');
  }
  async function confirmInstaller(owner, offer) {
    const read = new AbortController();
    // An updater error may precede (or replace) rejection of the HTTP promise.
    // Race both tasks so even a stalled OS callback cannot hold the retry gate.
    const interrupted = new Promise((_, reject) => {
      interruptFinal = error => {
        reject(error);
        read.abort(error);
      };
    });
    try {
      const [, recheck] = await Promise.all([
        confirmRelease(owner, offer, interrupted),
        Promise.race([owner.verifyInstaller(owner.updater, downloaded, offer.file, read.signal), interrupted]),
      ]);
      read.signal.throwIfAborted();
      return recheck;
    } catch (error) {
      retire(owner);
      interruptFinal(error); // Also releases check()'s deadline if disk failed first.
      throw error;
    } finally { interruptFinal = undefined; }
  }
  function run(task) {
    if (operation) return operation;
    operation = Promise.resolve().then(task).catch(failed).finally(() => { operation = undefined; });
    return operation;
  }
  return {
    snapshot,
    async action(action) {
      if (!enabled || installing) return snapshot();
      if (action === 'check' && !['ready', 'installing'].includes(state.phase)) await run(async () => {
        accepted = undefined;
        set({ phase: 'checking', version: '', percent: 0, errorCode: '' });
        const result = await check(currentClient());
        if (!result?.updateInfo) throw new Error('No update response');
        const info = releaseInfo(result.updateInfo);
        // electron-updater determines semver availability; independently reject
        // equal/older metadata before permitting an executable download.
        const compare = info.version.split('.').map(Number), current = version.split('.').map(Number);
        const different = compare.findIndex((value, index) => value !== current[index]);
        if (result.isUpdateAvailable === false || different === -1 || compare[different] < current[different]) {
          set({ phase: 'current', version: '', percent: 0 }); return;
        }
        // Pin values independently of the updater's mutable check result.
        accepted = { version: info.version, file: { ...info.file } };
        set({ phase: 'available', version: info.version });
      });
      else if (action === 'download' && state.phase === 'available') await run(async () => {
        set({ phase: 'downloading', percent: 0 });
        const files = await currentClient().updater.downloadUpdate();
        if (!accepted || !Array.isArray(files) || files.length !== 1) throw new Error('Download failed');
        downloaded = files[0];
        // The updater has verified SHA-512 (and Authenticode when configured).
        set({ phase: 'ready', percent: 100 });
      });
      else if (action === 'install' && state.phase === 'ready') {
        installing = true;
        try {
          // The native dialog can disappear before its Promise resolves.
          // Do not invite a second click while the first one still owns confirmation.
          set({ phase: 'confirming' });
          const owner = currentClient(), offer = accepted;
          await confirmRelease(owner, offer);
          const confirmed = await restart();
          if (state.phase !== 'confirming') return snapshot();
          if (!confirmed) set({ phase: 'ready' });
          else {
            const recheck = await confirmInstaller(owner, offer);
            if (client !== owner || accepted !== offer || state.phase !== 'confirming') return snapshot();
            recheck();
            // No asynchronous network or hashing work after the final
            // window/draft decision. Recheck the file stamp on return.
            const released = await confirmFiles();
            if (client !== owner || accepted !== offer || state.phase !== 'confirming') return snapshot();
            if (!released) { set({ phase: 'ready' }); return snapshot(); }
            recheck();
            handoff = recheck;
            set({ phase: 'installing' });
          }
        } catch (error) { failed(error); }
        finally { installing = false; }
      }
      return snapshot();
    },
    // Called only after the owned backend has finished its normal shutdown.
    install() {
      if (state.phase !== 'installing' || !handoff) return;
      const recheck = handoff;
      handoff = undefined;
      try { recheck(); client.updater.quitAndInstall(true, true); }
      catch (error) { failed(error); }
    },
  };
}

module.exports = { CHANNEL, FEED, CDN, FAILURE_CODES, releaseInfo, allowed, createUpdater, updateController };
