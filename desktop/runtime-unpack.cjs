'use strict';

// The Agent panel's Harness runtime ships as one archive (resources/harness-runtime.tar): NSIS writes its ~42k
// files far slower than an archive unpacks. Main unpacks it in the background, once per Harness version, to
// %LOCALAPPDATA%\FundsTrace\r\h-<first 8 hex of the reviewed manifest digest>. Every file is read before the
// first use; each later start checks the inventory, that exactly its files are there and the CLI and native digests
// (as the installed tree was checked before archives) and then reads every file again in the background. Like the
// install folder this one is the user's to write: the checks find damage and missing files, not tampering. A tree
// failing the first two is deleted and unpacked again before use; one failing the background read may serve until
// then, is marked for a fresh unpack at the next start and reported now. The background review's tree is unpacked
// by the data service itself (app/services), not here.
// ready() names how the tree was checked when this start prepared it (once per process): verified 'full' (just
// unpacked) or 'quick' (reused); the unchecked tree of other platforms carries no verified, so callers check it.
// State crossing IPC carries only state, counts and a reason code: no path, archive name or exception text.
const fs = require('node:fs');
const fsp = require('node:fs/promises');
const path = require('node:path');
const crypto = require('node:crypto');
const { spawn: spawnProcess, execFile } = require('node:child_process');

const CHANNEL = 'funds-trace:runtime-state';
const REASONS = Object.freeze(['tar_missing', 'disk_full', 'verify_failed', 'unpack_failed', 'path_too_long']);
const ID = /^[0-9a-f]{8}$/;
const OWNED = /^h-[0-9a-f]{8}(\.ok)?$/;
const MAX_PATH = 259;
const ATTEMPTS = 2;
const QUIET_MS = 180_000;
const REMOVE = { recursive: true, force: true, maxRetries: 5, retryDelay: 200 };

class UnpackError extends Error {
  constructor(reason) { super(reason); this.code = reason; }
}

// Same Local AppData folder as the models (models.cjs modelDirectory), beside them.
function unpackRoot({ env = process.env, userData, appData }) {
  const win = path.win32;
  const local = typeof env?.LOCALAPPDATA === 'string' && win.isAbsolute(env.LOCALAPPDATA)
    ? env.LOCALAPPDATA : win.join(win.dirname(appData), 'Local');
  return win.join(local, win.basename(userData), 'r');
}

function readReceipt(resourcesPath) {
  const receipt = JSON.parse(fs.readFileSync(path.join(resourcesPath, 'runtime-archives.json'), 'utf8')).harness;
  const valid = receipt && receipt.archive === 'harness-runtime.tar' && ID.test(receipt.id)
    && /^[0-9a-f]{64}$/.test(receipt.sha256) && [receipt.bytes, receipt.entries, receipt.deepest]
      .every(n => Number.isSafeInteger(n) && n > 0);
  if (!valid) throw new UnpackError('unpack_failed');
  return receipt;
}

// The 8.3 form of an existing folder, when the volume keeps 8.3 names: a long user profile path then still fits.
function shortPath(folder) {
  return new Promise(resolve => execFile(path.win32.join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'cmd.exe'),
    ['/d', '/c', `for %I in ("${folder}") do @echo %~sI`], { windowsHide: true, timeout: 10_000 },
    // A short name the console page cannot spell (a non-ASCII user name) does not resolve: keep the long one.
    (error, stdout) => resolve(!error && stdout.trim() && fs.existsSync(stdout.trim()) ? stdout.trim() : folder)));
}

// The verifier ships outside app.asar, with the adapter (electron-builder.cjs: harness-adapter/runtime/verify.cjs).
// progress(checked, total) follows the files read back, at most once per percent; a verifier without onProgress
// reports nothing.
async function verifyInWorker(dir, resourcesPath, mode = 'full', track = () => {}, progress = () => {}) {
  const { Worker } = require('node:worker_threads');
  const verifier = path.join(resourcesPath, 'harness-adapter', 'runtime', 'verify.cjs');
  await new Promise((resolve, reject) => {
    const worker = new Worker(`const { parentPort } = require('node:worker_threads'); let last = -1;
      const onProgress = (checked, total) => {
        if (checked === total || checked - last >= total / 100) { last = checked; parentPort.postMessage([checked, total]); }
      };
      require(${JSON.stringify(verifier)}).verifyStage(${JSON.stringify(dir)}, { mode: ${JSON.stringify(mode)}, onProgress })
      .then(() => process.exit(0), () => process.exit(1))`, { eval: true });
    track(worker);
    worker.on('message', ([checked, total]) => progress(checked, total));
    worker.once('error', reject);
    worker.once('exit', code => (code === 0 ? resolve() : reject(new UnpackError('verify_failed'))));
  });
}

// Main (desktop/main.cjs harnessRuntime) passes the Local AppData folder; the tree goes beside the models
// (LocalAppData\FundsTrace\models), in LocalAppData\FundsTrace\r, which the uninstaller removes.
function runtimeUnpack({
  resourcesPath, localAppData, root = path.join(localAppData, 'FundsTrace', 'r'), notify = () => {},
  tar = path.win32.join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'tar.exe'),
  verify = verifyInWorker, shorten = shortPath, freeBytes = async dir => {
    const stat = await fsp.statfs(dir);
    return stat.bavail * stat.bsize;
  }, quietMs = QUIET_MS, spawn = spawnProcess, platform = process.platform, retryMs = 5_000,
}) {
  let state = { state: 'idle', done: 0, total: 0 };
  let running = null, child = null, input = null, worker = null, closed = false, recheck = null, background = Promise.resolve();
  const set = next => { state = Object.freeze({ ...next }); notify(state); };

  async function clean(base, keep) {
    let names = [];
    try { names = await fsp.readdir(base); } catch { return; }
    for (const name of names) {
      if (!OWNED.test(name) || name === keep || name === `${keep}.ok`) continue;
      const entry = path.join(base, name);
      // Never follow a link someone put here.
      try { if ((await fsp.lstat(entry)).isSymbolicLink()) continue; } catch { continue; }
      await fsp.rm(entry, REMOVE).catch(() => {});
    }
  }

  function unpack(archive, receipt, dir) {
    return new Promise((resolve, reject) => {
      let done = 0, quiet, settled = false;
      const hash = crypto.createHash('sha256');
      const finish = error => {
        if (settled) return;
        settled = true; clearTimeout(quiet); child = null;
        error ? reject(error) : resolve();
      };
      const alive = () => {
        clearTimeout(quiet);
        quiet = setTimeout(() => { proc.kill(); finish(new UnpackError('unpack_failed')); }, quietMs);
      };
      // The archive goes in on stdin and the folder is the working directory: no path on the command line.
      const proc = child = spawn(tar, ['-xvf', '-'], { cwd: dir, windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'] });
      const count = chunk => {
        done += chunk.toString('latin1').split('\n').length - 1;
        alive();
        set({ state: 'preparing', done: Math.min(done, receipt.entries), total: receipt.entries });
      };
      proc.stdout.on('data', count);
      proc.stderr.on('data', count);
      proc.once('error', () => finish(new UnpackError('unpack_failed')));
      proc.stdin.once('error', () => {});
      proc.once('close', code => {
        if (closed) return finish(new UnpackError('unpack_failed'));
        if (code !== 0) return finish(new UnpackError('unpack_failed'));
        finish(hash.digest('hex') === receipt.sha256 ? null : new UnpackError('verify_failed'));
      });
      alive();
      input = fs.createReadStream(archive);
      input.on('data', bytes => hash.update(bytes));
      input.once('error', () => { proc.kill(); finish(new UnpackError('unpack_failed')); });
      input.pipe(proc.stdin);
    });
  }

  async function prepare() {
    // Packages for other platforms carry the tree itself (electron-builder.cjs): nothing to unpack.
    // On Windows a missing receipt is a damaged installation.
    if (!fs.existsSync(path.join(resourcesPath, 'runtime-archives.json'))) {
      if (platform === 'win32') throw new UnpackError('unpack_failed');
      return { runtimeDir: path.join(resourcesPath, 'harness-runtime') };
    }
    const receipt = readReceipt(resourcesPath);
    const archive = path.join(resourcesPath, receipt.archive);
    const name = `h-${receipt.id}`;
    await fsp.mkdir(root, { recursive: true });
    await clean(root, name);
    // tar.exe and Windows tools stop at MAX_PATH. A long profile path falls back to its 8.3 form.
    let base = root;
    if (path.win32.join(base, name).length + 1 + receipt.deepest > MAX_PATH) base = await shorten(root);
    if (path.win32.join(base, name).length + 1 + receipt.deepest > MAX_PATH) throw new UnpackError('path_too_long');
    const dir = path.join(base, name), marker = path.join(base, `${name}.ok`);
    if (!fs.existsSync(tar)) throw new UnpackError('tar_missing');
    let reason = 'unpack_failed';
    for (let attempt = 0; attempt < ATTEMPTS && !closed; attempt++) {
      try {
        if (fs.existsSync(marker) && fs.existsSync(dir)) {
          // A tree read in full when it was unpacked: before use only its inventory, that exactly its files are
          // present and the CLI and native digests (the installed tree's check before archives); every file is
          // read again in the background once the panel is ready.
          set({ state: 'preparing', done: receipt.entries, total: receipt.entries });
          await verify(dir, resourcesPath, 'quick');
          recheck = { dir, marker };
          return { runtimeDir: dir, verified: 'quick' };
        }
        await fsp.rm(marker, REMOVE);
        await fsp.rm(dir, REMOVE);
        // The files' bytes plus up to one 4 KiB cluster each.
        if (await freeBytes(base) < receipt.bytes + receipt.entries * 4096) throw new UnpackError('disk_full');
        await fsp.mkdir(dir);
        set({ state: 'preparing', done: 0, total: receipt.entries });
        await unpack(archive, receipt, dir);
        // tar's listing need not reach the receipt's count: the unpack part is done, so the count shows full while
        // the check runs (done === total), and the files read back so far follow as checked of checkTotal.
        set({ state: 'preparing', done: receipt.entries, total: receipt.entries });
        await verify(dir, resourcesPath, 'full', () => {}, (checked, checkTotal) => {
          if (!closed) set({ state: 'preparing', done: receipt.entries, total: receipt.entries, checked, checkTotal });
        });
        // Main only creates the marker after a full check; a folder without one is unfinished.
        await fsp.writeFile(marker, receipt.id);
        return { runtimeDir: dir, verified: 'full' };
      } catch (error) {
        reason = REASONS.includes(error?.code) ? error.code : 'unpack_failed';
        if (reason === 'disk_full') break;
        await fsp.rm(marker, REMOVE).catch(() => {});
        await fsp.rm(dir, REMOVE).catch(() => {});
      }
    }
    throw new UnpackError(reason);
  }

  // A difference found in the background: the next start does not reuse the tree. Its marker goes, so it is unpacked
  // afresh then, and the panel shows the reason now.
  // A read that fails once may be a file held for a moment (an antivirus scan): one more try before deciding.
  async function checkInBackground({ dir, marker }) {
    for (let attempt = 0; attempt < 2; attempt++) {
      if (attempt) await new Promise(resolve => setTimeout(resolve, retryMs));
      if (closed) return;
      try { return await verify(dir, resourcesPath, 'full', running => { worker = running; }); } catch {}
    }
    if (closed) return;
    await fsp.rm(marker, REMOVE).catch(() => {});
    set({ state: 'failed', done: 0, total: 0, reason: 'verify_failed' });
  }

  function start() {
    running ||= prepare().then(result => {
      set({ state: 'ready', done: state.total, total: state.total });
      if (recheck) background = checkInBackground(recheck);
      return result;
    }, error => {
      set({ state: 'failed', done: 0, total: 0, reason: REASONS.includes(error?.code) ? error.code : 'unpack_failed' });
      throw error;
    });
    return running;
  }

  return {
    start,
    ready: () => start(),
    state: () => ({ harness: state }),
    // Settles when the background full check of a reused tree has ended (tests; nothing waits on it otherwise).
    checked: () => background,
    // Clear old versions' folders even when the panel is off and nothing is unpacked this run.
    clean: () => {
      try { return clean(root, `h-${readReceipt(resourcesPath).id}`); } catch { return Promise.resolve(); }
    },
    // Ends tar and lets go of the archive at once; it never throws.
    close() {
      closed = true;
      try { child?.kill(); } catch {}
      input?.destroy();
      worker?.terminate().catch(() => {});
    },
  };
}

module.exports = { CHANNEL, REASONS, MAX_PATH, unpackRoot, readReceipt, runtimeUnpack };
