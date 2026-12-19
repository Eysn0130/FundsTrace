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
  if (!info || !/^(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})$/.test(info.version) || info.product !== 'com.eysn.fundstrace'
      || !Array.isArray(info.files) || info.files.length !== 1 || info.packages) throw new Error('Invalid update');
  const file = info.files[0];
  const expected = `${CDN}${info.version}/FundsTrace-${info.version}-windows-x64-unsigned.exe`;
  if (file.url !== expected || !/^[A-Za-z0-9+/]{86}==$/.test(file.sha512)
      || !Number.isSafeInteger(file.size) || file.size <= 0 || file.size > 1024 ** 3) throw new Error('Invalid update');
  return { version: info.version, file };
}

function allowed(event, origin, owned) {
  const sender = event.sender, frame = event.senderFrame;
  return !!sender && !sender.isDestroyed() && owned.has(sender.id) && !!frame
    && frame === sender.mainFrame && pageAllowed(frame.url, origin);
}

function createUpdater() {
  const { NsisUpdater } = require('electron-updater');
  const { GenericProvider } = require('electron-updater/out/providers/GenericProvider');
  const { CancellationToken } = require('builder-util-runtime');
  const token = new CancellationToken();
  // GenericProvider otherwise creates an inaccessible token for feed requests.
  // This instance's token also rejects requests started after it is retired.
  class CheckProvider extends GenericProvider {
    httpRequest(url, headers) { return super.httpRequest(url, headers, token); }
    // The updater adds its per-installation staging ID (userData/.updaterId) to every feed request.
    // No release is staged, so the feed never needs it: a check carries nothing that identifies the user.
    setRequestHeaders(headers) {
      const { 'x-user-staging-id': _staging, ...rest } = headers || {};
      super.setRequestHeaders(rest);
    }
  }
  return {
    updater: new NsisUpdater({ provider: 'custom', updateProvider: CheckProvider, url: FEED }),
    cancelCheck: () => token.cancel(),
  };
}

// Main owns the feed, cached installer and install command. Renderer messages
// contain only an action, never a URL, path, token or executable argument.
function updateController({ createUpdater, version, enabled, notify = () => {}, restart = async () => false }) {
  let state = { phase: enabled ? 'idle' : 'unavailable', currentVersion: version, version: '', percent: 0, errorCode: '' };
  let client, operation, accepted, installing = false;
  const snapshot = () => ({ ...state });
  const set = next => { state = { ...state, ...next }; notify(snapshot()); };
  const failed = error => {
    accepted = undefined;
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
    updater.on('error', error => { if (client === owner) failed(error); });
    updater.on('download-progress', progress => {
      if (client !== owner || state.phase !== 'downloading') return;
      set({ percent: Math.min(100, Math.max(0, Number(progress.percent) || 0)) });
    });
    return owner;
  }
  if (enabled) currentClient();
  async function check(owner) {
    let timer;
    try {
      return await Promise.race([
        owner.updater.checkForUpdates(),
        new Promise((_, reject) => {
          timer = setTimeout(() => {
            // Retire before abort can emit errors. A fresh public updater
            // instance avoids reusing the dependency's pending check promise.
            if (client === owner) { client = undefined; accepted = undefined; }
            try { owner.cancelCheck(); }
            catch (_) { /* The retired instance cannot be reused even if abort fails. */ }
            finally { reject(Object.assign(new Error('Update check timed out'), { code: 'ERR_UPDATER_CHECK_TIMEOUT' })); }
          }, 30_000);
        }),
      ]);
    } finally { clearTimeout(timer); }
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
        if (different === -1 || compare[different] < current[different]) {
          set({ phase: 'current', version: '', percent: 0 }); return;
        }
        accepted = info;
        set({ phase: 'available', version: info.version });
      });
      else if (action === 'download' && state.phase === 'available') await run(async () => {
        set({ phase: 'downloading', percent: 0 });
        const files = await currentClient().updater.downloadUpdate();
        if (!accepted || !Array.isArray(files) || files.length !== 1) throw new Error('Download failed');
        // The updater has verified SHA-512 (and Authenticode when configured).
        set({ phase: 'ready', percent: 100 });
      });
      else if (action === 'install' && state.phase === 'ready') {
        installing = true;
        try {
          // The native dialog can disappear before its Promise resolves.
          // Do not invite a second click while the first one still owns confirmation.
          set({ phase: 'confirming' });
          const latest = releaseInfo((await check(currentClient()))?.updateInfo);
          if (!accepted || latest.version !== accepted.version || latest.file.sha512 !== accepted.file.sha512
              || latest.file.size !== accepted.file.size) throw new Error('Downloaded release is no longer current');
          const confirmed = await restart();
          if (state.phase === 'confirming') set({ phase: confirmed ? 'installing' : 'ready' });
        } catch (error) { failed(error); }
        finally { installing = false; }
      }
      return snapshot();
    },
    // Called only after the owned backend has finished its normal shutdown.
    install() { client?.updater.quitAndInstall(true, true); },
  };
}

module.exports = { CHANNEL, FEED, CDN, FAILURE_CODES, releaseInfo, allowed, createUpdater, updateController };
