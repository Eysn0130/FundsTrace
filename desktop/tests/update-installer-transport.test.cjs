'use strict';

const { test } = require('node:test');
const assert = require('node:assert/strict');
const { createHash } = require('node:crypto');
const fs = require('node:fs/promises');
const http = require('node:http');
const { createRequire } = require('node:module');
const os = require('node:os');
const path = require('node:path');
const vm = require('node:vm');
const { NsisUpdater } = require('electron-updater');
const { ElectronHttpExecutor } = require('electron-updater/out/electronHttpExecutor');
const { CDN, releaseInfo } = require('../updates.cjs');

const bytes = Buffer.alloc(32 * 1024 ** 2 + 731);
for (let i = 0; i < bytes.length; i++) bytes[i] = (i % 251) ^ (i >>> 20);
const url = `${CDN}0.2.2/FundsTrace-0.2.2-windows-x64-unsigned.exe`;
const sha512 = createHash('sha512').update(bytes).digest('base64');

// Keep the locked NSIS updater, provider, cache and filesystem. Substitute the
// application, native network boundary and Windows signature API only.
async function fixture(t, respond, { signature = null, writeStream, timer = setTimeout, restart, launch, waitForFinalFeed, holdFinalFeed } = {}) {
  const directory = await fs.mkdtemp(path.join(os.tmpdir(), 'funds-installer-'));
  const app = { version: '0.2.1', isPackaged: true, userDataPath: directory, baseCachePath: directory,
    appUpdateConfigPath: path.join(directory, 'app-update.yml'), whenReady: async () => {} };
  await fs.writeFile(app.appUpdateConfigPath, 'updaterCacheDirName: fixture\npublisherName: synthetic\n');
  const metadata = { product: 'com.eysn.fundstrace', version: '0.2.2', files: [{ url, size: bytes.length, sha512 }] };
  const requests = [], checks = [], signatures = [], reports = [], feedAttempts = [];
  const thirdReceived = Promise.withResolvers();
  const server = http.createServer((req, res) => {
    res.on('error', () => {});
    if (req.url.startsWith('/fundstrace/latest')) {
      checks.push(req.headers);
      if (checks.length === 3) thirdReceived.resolve();
      if (req.url === '/fundstrace/latest-held') return;
      res.end(JSON.stringify(metadata)); return;
    }
    requests.push(req);
    respond(req, res, requests);
  });
  t.after(async () => {
    server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
    await fs.rm(directory, { recursive: true, force: true });
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const loopback = `http://127.0.0.1:${server.address().port}`;
  class Executor extends ElectronHttpExecutor {
    createRequest(options, callback) {
      if (options.hostname === 'download.analytix.top') {
        assert.equal(options.protocol + '//' + options.hostname + options.path, url);
        assert.equal(options.redirect, 'error');
        assert.equal(options.credentials, 'omit');
        assert.equal(options.method, 'GET');
      }
      const feed = options.hostname === 'analytix.top';
      const hold = feed && holdFinalFeed && feedAttempts.length === 2;
      const request = http.request(loopback + (hold ? '/fundstrace/latest-held' : options.path),
        { headers: options.headers }, callback);
      if (feed) feedAttempts.push(request);
      return request;
    }
  }
  let updater;
  class Updater extends NsisUpdater {
    constructor(options) {
      super(undefined, app);
      this.httpExecutor = new Executor();
      this.setFeedURL(options);
      this.verifyUpdateCodeSignature = async (names, file) => {
        assert.deepEqual(names, ['synthetic']);
        assert.deepEqual(await fs.readFile(file), bytes);
        signatures.push(file);
        return signature;
      };
      if (launch) this.quitAndInstall = launch;
      updater = this;
    }
  }
  const filename = require.resolve('../updates.cjs'), localRequire = createRequire(filename);
  const module = { exports: {} };
  vm.runInNewContext(await fs.readFile(filename, 'utf8'), {
    module, setTimeout: timer, clearTimeout, AbortSignal, AbortController, Buffer,
    require(name) {
      if (name === 'node:fs' && waitForFinalFeed) return { ...localRequire(name), promises: {
        ...fs,
        async lstat(...args) {
          // Require an actual server receipt before exposing the disk change.
          await thirdReceived.promise;
          return fs.lstat(...args);
        },
      } };
      if (name === 'node:fs' && writeStream) return { createWriteStream: writeStream };
      if (name === 'electron-updater') return { NsisUpdater: Updater };
      return localRequire(name);
    },
  }, { filename });
  const open = () => module.exports.updateController({ createUpdater: module.exports.createUpdater,
    enabled: true, version: app.version, restart, notify: state => reports.push(state) });
  const controller = open();
  assert.equal((await controller.action('check')).phase, 'available');
  assert.equal(requests.length, 0);
  assert.equal(checks[0]['cache-control'], 'no-cache');
  return { controller, get updater() { return updater; }, open, requests, checks, feedAttempts, signatures, reports, metadata, directory };
}

test('versioned installer uses one native GET, then NSIS verifies, caches and rechecks it', async t => {
  const env = await fixture(t, (req, res) => {
    res.setHeader('Accept-Ranges', 'bytes');
    if (req.headers.range) res.writeHead(416).end();
    else res.end(bytes);
  });
  assert.equal((await env.controller.action('download')).phase, 'ready');
  assert.equal(env.signatures.length, 1);
  assert.equal(env.requests.length, 1);
  const [req] = env.requests;
  assert.equal(req.url, new URL(url).pathname);
  for (const key of ['range', 'cache-control', 'authorization', 'cookie', 'x-user-staging-id'])
    assert.equal(req.headers[key], undefined);
  assert.deepEqual(await fs.readFile(env.updater.installerPath), bytes);
  const count = env.requests.length;
  const reopened = env.open();
  await reopened.action('check');
  assert.equal((await reopened.action('download')).phase, 'ready');
  assert.equal(env.requests.length, count, 'the verified NSIS cache is reused after restart');
  env.metadata.files[0].sha512 = Buffer.alloc(64, 7).toString('base64');
  assert.equal((await reopened.action('install')).phase, 'error');
  assert.equal(env.checks.length, 3);
});

test('a legacy server without Range support supplies one complete chunked response', async t => {
  const env = await fixture(t, (_req, res) => {
    res.write(bytes.subarray(0, 1));
    res.end(bytes.subarray(1));
  });
  assert.equal((await env.controller.action('download')).phase, 'ready');
  assert.equal(env.requests.length, 1);
  assert.equal(env.requests[0].headers.range, undefined);
  assert.equal(env.signatures.length, 1);
  assert.equal(env.reports.filter(value => value.phase === 'downloading' && value.percent === 100).length, 1);
});

test('bad headers, lengths, unsolicited ranges and redirects never reach NSIS verification', async t => {
  for (const failure of ['wrong-total', 'short', 'excess', 'encoded', 'partial', 'redirect', '403', '416', '429', 'corrupt']) {
    await t.test(failure, async t => {
      const env = await fixture(t, (_req, res) => {
        if (failure === 'redirect') { res.writeHead(302, { location: '/elsewhere' }).end(); return; }
        if (['403', '416', '429'].includes(failure)) { res.writeHead(Number(failure)).end(); return; }
        if (failure === 'partial') res.writeHead(206, { 'Content-Range': `bytes 0-${bytes.length - 1}/${bytes.length}` });
        const chunk = bytes;
        if (failure === 'wrong-total') res.setHeader('Content-Range', 'bytes 0-4194303/4194304');
        if (failure === 'encoded') res.setHeader('Content-Encoding', 'unknown');
        if (failure === 'short') { res.write(chunk.subarray(0, 2)); res.end(); return; }
        if (failure === 'excess') res.write('X');
        res.end(failure === 'corrupt' ? Buffer.alloc(chunk.length) : chunk);
      });
      assert.equal((await env.controller.action('download')).phase, 'error');
      assert.equal((await env.controller.action('install')).phase, 'error');
      assert.equal(env.signatures.length, 0);
      assert.equal(env.updater.installerPath, null);
      assert.deepEqual(await fs.readdir(path.join(env.directory, 'fixture', 'pending')), []);
      assert.equal(env.requests.length, 1);
    });
  }
});

test('the NSIS publisher check can still veto a complete installer and clean the cache', async t => {
  const env = await fixture(t, (req, res) => res.end(bytes), { signature: 'invalid signature' });
  assert.equal((await env.controller.action('download')).errorCode, 'ERR_UPDATER_INVALID_SIGNATURE');
  assert.equal(env.signatures.length, 1);
  assert.equal((await env.controller.action('install')).phase, 'error');
  assert.deepEqual(await fs.readdir(path.join(env.directory, 'fixture', 'pending')), []);
});

test('an interrupted body never reaches the cache and allows a fresh retry', { timeout: 10000 }, async t => {
  let retry = false;
  const env = await fixture(t, (_req, res) => {
    if (retry) { res.end(bytes); return; }
    res.setHeader('Content-Length', bytes.length);
    res.write(bytes.subarray(0, 8192), () => res.destroy());
  });
  assert.equal((await env.controller.action('download')).phase, 'error');
  assert.equal(env.signatures.length, 0);
  retry = true;
  assert.equal((await env.controller.action('check')).phase, 'available');
  assert.equal((await env.controller.action('download')).phase, 'ready');
  assert.equal(env.signatures.length, 1);
});

test('native updater cancellation terminates an outstanding full response before cleanup', { timeout: 10000 }, async t => {
  let cancel;
  const started = new Promise(resolve => { cancel = resolve; });
  const env = await fixture(t, (_req, res) => { res.write('x'); cancel(); });
  const { CancellationError, CancellationToken } = require('builder-util-runtime');
  const token = new CancellationToken();
  const download = env.updater.downloadUpdate(token);
  await started;
  token.cancel();
  await assert.rejects(download, CancellationError);
  assert.equal(token.listenerCount('cancel'), 0);
  assert.equal(env.signatures.length, 0);
  assert.deepEqual(await fs.readdir(path.join(env.directory, 'fixture', 'pending')), []);
});

test('NSIS eligibility prevents reuse of a stale offer after an unsupported check', async t => {
  const env = await fixture(t, (req, res) => res.end(bytes));
  env.updater.isUpdateSupported = () => false;
  const denied = await env.controller.action('check');
  assert.equal(denied.phase, 'current');
  await env.controller.action('download');
  assert.equal(env.requests.length, 0);
});

test('a tiny installer uses one non-range GET and still requires its full digest', async t => {
  const env = await fixture(t, (req, res) => res.end(bytes.subarray(0, 333)));
  env.metadata.files[0].size = 333;
  assert.equal((await env.controller.action('check')).phase, 'available');
  const state = await env.controller.action('download');
  assert.equal(state.phase, 'error');
  assert.equal(env.requests.length, 1);
  assert.equal(env.requests[0].headers.range, undefined);
  assert.equal(env.signatures.length, 0);
});

test('a later NSIS eligibility veto blocks restart even for the identical manifest', async t => {
  const env = await fixture(t, (req, res) => res.end(bytes));
  assert.equal((await env.controller.action('download')).phase, 'ready');
  env.updater.isUpdateSupported = () => false;
  assert.equal((await env.controller.action('install')).phase, 'error');
  assert.equal(env.checks.length, 2);
});

test('metadata does not coerce a list into the version or SHA-512 string', () => {
  const info = { product: 'com.eysn.fundstrace', version: '0.2.2', files: [{ url, size: bytes.length, sha512 }] };
  assert.throws(() => releaseInfo({ ...info, version: [info.version] }));
  assert.throws(() => releaseInfo({ ...info, files: [{ ...info.files[0], sha512: [sha512] }] }));
});

test('a stalled response releases the update operation without waiting for another chunk', { timeout: 10000 }, async t => {
  let expire;
  const started = new Promise(resolve => { expire = resolve; });
  const env = await fixture(t, (_req, res) => { res.write('x'); expire(); }, {
    timer: (callback, ms) => {
      if (ms === 60_000) started.then(callback);
      return setTimeout(callback, ms);
    },
  });
  assert.equal((await env.controller.action('download')).phase, 'error');
  assert.equal((await env.controller.action('check')).phase, 'available');
  assert.equal(env.signatures.length, 0);
});

test('a disk error aborts the transfer and preserves the updater failure category', { timeout: 10000 }, async t => {
  const { Writable } = require('node:stream');
  const env = await fixture(t, (req, res) => res.write(bytes.subarray(0, 11)), {
    writeStream: () => new Writable({ write(_chunk, _encoding, callback) {
      callback(Object.assign(new Error('synthetic'), { code: 'ENOSPC' }));
    } }),
  });
  const state = await env.controller.action('download');
  assert.equal(state.phase, 'error');
  assert.equal(state.errorCode, 'ENOSPC');
  assert.equal(env.signatures.length, 0);
  assert.deepEqual(await fs.readdir(path.join(env.directory, 'fixture', 'pending')), []);
});

// A user may leave the native prompt open while the release or disk changes.
for (const change of ['manifest', 'truncated', 'same length', 'during shutdown', 'unchanged']) {
  test('the confirmed installer is rebound to the final feed and disk: ' + change, async t => {
    const restart = async () => {
      if (change === 'manifest') env.metadata.files[0].sha512 = Buffer.alloc(64, 8).toString('base64');
      if (change === 'truncated') await fs.truncate(env.updater.installerPath, 1024);
      if (change === 'same length') {
        const handle = await fs.open(env.updater.installerPath, 'r+');
        try { await handle.write(Buffer.from([1]), 0, 1, 0); } finally { await handle.close(); }
      }
      return true;
    };
    const env = await fixture(t, (_req, res) => res.end(bytes), {
      restart, waitForFinalFeed: ['truncated', 'same length'].includes(change),
    });
    const calls = [];
    env.updater.quitAndInstall = (...args) => calls.push(args);
    assert.equal((await env.controller.action('download')).phase, 'ready');
    const result = await env.controller.action('install');
    const pending = ['unchanged', 'during shutdown'].includes(change);
    assert.equal(result.phase, pending ? 'installing' : 'error');
    if (change === 'during shutdown') await fs.truncate(env.updater.installerPath, 1024);
    env.controller.install();
    assert.deepEqual(calls, change === 'unchanged' ? [[true, true]] : []);
    if (change !== 'unchanged') assert.equal(env.controller.snapshot().phase, 'error');
    assert.equal(env.checks.length, 3);
    assert.equal(env.requests.length, 1);
  });
}

for (const failure of ['short', 'wrong bytes']) {
  test('retry replaces a damaged disk cache in the same session: ' + failure, async t => {
    let attempt = 0, launched = 0;
    const env = await fixture(t, (_req, res) => res.end(bytes), { restart: async () => {
      if (attempt++ === 0) {
        if (failure === 'short') await fs.truncate(env.updater.installerPath, 1024);
        else await fs.writeFile(env.updater.installerPath, Buffer.alloc(bytes.length, 3));
      }
      return true;
    }, launch: () => { launched++; } });
    assert.equal((await env.controller.action('download')).phase, 'ready');
    assert.equal((await env.controller.action('install')).errorCode, 'ERR_SHA512_CHECKSUM_MISMATCH');
    env.controller.install();
    assert.equal(launched, 0);
    assert.equal((await env.controller.action('check')).phase, 'available');
    assert.equal((await env.controller.action('download')).phase, 'ready');
    assert.equal(env.requests.length, 2);
    assert.equal(env.signatures.length, 2);
    assert.deepEqual(await fs.readFile(env.updater.installerPath), bytes);
    assert.equal((await env.controller.action('install')).phase, 'installing');
    env.controller.install();
    assert.equal(launched, 1);
  });
}

test('a fast disk rejection cancels the dispatched final GET without waiting for its response', { timeout: 10000 }, async t => {
  let attempt = 0, launched = 0;
  const env = await fixture(t, (_req, res) => res.end(bytes), {
    holdFinalFeed: true,
    restart: async () => {
      if (attempt++ === 0) await fs.truncate(env.updater.installerPath, 1024);
      return true;
    },
    launch: () => { launched++; },
  });
  await env.controller.action('download');
  assert.equal((await env.controller.action('install')).errorCode, 'ERR_SHA512_CHECKSUM_MISMATCH');
  assert.equal(env.feedAttempts.length, 3);
  assert.equal(env.feedAttempts[2].writableEnded, true);
  assert.equal(env.feedAttempts[2].aborted, true);
  env.controller.install();
  assert.equal(launched, 0);
  assert.equal((await env.controller.action('check')).phase, 'available');
  assert.equal((await env.controller.action('download')).phase, 'ready');
  assert.equal(env.requests.length, 2);
  assert.equal(env.signatures.length, 2);
  assert.equal((await env.controller.action('install')).phase, 'installing');
  env.controller.install();
  assert.equal(launched, 1);
});
