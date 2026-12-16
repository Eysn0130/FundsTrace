import { mock, test } from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { EventEmitter } from 'node:events';
import { createServer } from 'node:net';
import { Agent, get as httpsGet } from 'node:https';
import { Duplex, PassThrough } from 'node:stream';
import { fetchPublicDoH, fetchPublicNative, resolvePublicAddresses, verifyPublic } from './verify-public.mjs';

const githubUrl = 'https://api.github.com/repos/Eysn0130/FundsTrace/releases/latest';
const siteUrl = 'https://analytix.top/fundstrace/latest.yml?verify=12345';
const downloadUrl = 'https://download.analytix.top/releases/windows/site/fundstrace/latest.yml?verify=12345';
const installerUrl = 'https://download.analytix.top/releases/fundstrace/windows/0.1.8/FundsTrace-0.1.8-windows-x64-unsigned.exe';
const sha256 = 'a'.repeat(64), sha512 = Buffer.alloc(64, 7).toString('base64');
const github = { id: 123, tag_name: 'v0.1.8', draft: false, prerelease: false, published_at: '2026-10-20T12:00:00Z',
  body: '  修复节点标签。\r\n稳定公开下载。\r\n',
  assets: [{ id: 456, name: 'FundsTrace-0.1.8-windows-x64-unsigned.exe', size: 2048, digest: `sha256:${sha256}`,
    browser_download_url: 'https://github.com/Eysn0130/FundsTrace/releases/download/v0.1.8/FundsTrace-0.1.8-windows-x64-unsigned.exe' }] };
const document = { schemaVersion: 1, product: 'com.eysn.fundstrace', version: '0.1.8',
  files: [{ url: installerUrl, sha512, size: 2048 }], path: installerUrl, sha512,
  checksumSha256: sha256, releaseDate: '2026-10-20T12:00:00Z', githubReleaseId: 123, githubAssetId: 456,
  releaseNotes: '修复节点标签。\n稳定公开下载。' };
const json = value => new Response(JSON.stringify(value), { headers: { 'Content-Type': 'application/json' } });
const networkError = code => Object.assign(new TypeError('SENSITIVE_RAW_NETWORK_ERROR'), { cause: { code } });

function harness(respond = () => undefined) {
  const calls = [], waits = [], events = [], counts = new Map();
  const request = transport => async (url, options) => {
    assert.ok([githubUrl, siteUrl, downloadUrl].includes(url), 'only the three fixed public endpoints are requested');
    assert.equal(options.method, 'GET');
    assert.deepEqual(options.headers, { Accept: 'application/json', 'User-Agent': 'FundsTrace-public-verifier' });
    assert.equal(options.redirect, 'error');
    assert.ok(options.signal instanceof AbortSignal);
    const attempt = (counts.get(url) || 0) + 1;
    counts.set(url, attempt); calls.push({ url, options, transport });
    return await respond(url, attempt, transport, options) || json(url === githubUrl ? github : document);
  };
  const verify = options => verifyPublic({ expectedTag: 'v0.1.8', run: '12345', fetchImpl: request('fetch'),
    nativeFetchImpl: request('https-system'), dohFetchImpl: request('https-doh'),
    wait: async delay => { waits.push(delay); }, report: event => events.push(event), ...options });
  return { verify, calls, counts, waits, events };
}

test('each allowed transient network error retries twice then verifies all original endpoints on the third attempt', async t => {
  const timeouts = [];
  t.mock.method(AbortSignal, 'timeout', delay => { timeouts.push(delay); return new AbortController().signal; });
  for (const code of ['UND_ERR_CONNECT_TIMEOUT', 'ECONNRESET', 'EAI_AGAIN', 'ETIMEDOUT', 'ECONNREFUSED', 'ENETUNREACH', 'EHOSTUNREACH']) {
    const h = harness((url, attempt) => { if (url === siteUrl && attempt < 3) throw networkError(code); });
    const latest = await h.verify();
    assert.equal(latest.version, '0.1.8');
    assert.equal(h.counts.get(siteUrl), 3);
    assert.equal(h.counts.get(githubUrl), 1);
    assert.equal(h.counts.get(downloadUrl), 1);
    assert.deepEqual(h.waits, [2000, 5000]);
    assert.equal(new Set(h.calls.map(call => call.options.signal)).size, 5, 'every attempt receives a fresh timeout signal');
    assert.deepEqual(h.events.filter(event => event.code), [
      { endpoint: 'site', attempt: 1, transport: 'fetch', stage: 'request', code },
      { endpoint: 'site', attempt: 2, transport: 'https-system', stage: 'request', code },
    ]);
    assert.deepEqual(h.calls.filter(call => call.url === siteUrl).map(call => call.transport),
      ['fetch', 'https-system', 'https-doh']);
  }
  assert.equal(timeouts.length, 35);
  assert.ok(timeouts.every(delay => delay === 30000), 'each GET keeps its original 30 second budget');
});

test('a persistent permitted network error stops after exactly three GET attempts', async () => {
  for (const url of [githubUrl, siteUrl, downloadUrl]) {
    const h = harness(target => { if (target === url) throw networkError('UND_ERR_CONNECT_TIMEOUT'); });
    await assert.rejects(h.verify());
    assert.equal(h.counts.get(url), 3);
    assert.deepEqual(h.waits, [2000, 5000]);
    assert.equal(h.events.filter(event => event.code).length, 3);
    assert.equal(h.events.at(-1).attempt, 3);
    assert.deepEqual([...h.counts.keys()].sort(), [githubUrl, siteUrl, downloadUrl].sort());
  }
});

test('HTTP, JSON, TLS, external aborts and unknown errors fail on every transport without further retry', async () => {
  for (const url of [githubUrl, siteUrl, downloadUrl]) {
    for (const level of [1, 2, 3]) {
      for (const respond of [() => new Response('Redirect', { status: 302 }),
        () => new Response('Forbidden', { status: 403 }), () => new Response('Not found', { status: 404 }),
        () => new Response('Unavailable', { status: 503 }), () => new Response('{invalid json'),
        () => { throw new TypeError('SENSITIVE_UNKNOWN_ERROR'); },
        () => { throw new DOMException('SENSITIVE_EXTERNAL_ABORT', 'AbortError'); },
        () => { throw new DOMException('SENSITIVE_EXTERNAL_TIMEOUT', 'TimeoutError'); },
        ...['ENOTFOUND', 'ERR_TLS_CERT_ALTNAME_INVALID', 'CERT_HAS_EXPIRED', 'ABORT_ERR'].map(code =>
          () => { throw networkError(code); })]) {
        const h = harness((target, attempt) => {
          if (target !== url) return;
          if (attempt < level) throw networkError('ECONNRESET');
          return respond();
        });
        await assert.rejects(h.verify());
        assert.equal(h.counts.get(url), level);
        assert.deepEqual(h.waits, [2000, 5000].slice(0, level - 1));
        assert.equal(JSON.stringify(h.events).includes('SENSITIVE'), false);
      }
    }
  }
});

test('both documents retain every existing metadata and notes comparison without retry', async () => {
  const mutations = [
    value => { value.version = '0.1.7'; }, value => { value.githubReleaseId++; }, value => { value.githubAssetId++; },
    value => { value.checksumSha256 = 'b'.repeat(64); }, value => { value.files[0].size++; },
    value => { value.releaseDate = '2026-10-20T13:00:00Z'; }, value => { value.releaseNotes = 'stale release notes'; },
    value => { delete value.releaseNotes; }, value => { value.product = 'another-product'; },
    value => { value.path = 'https://foreign.invalid/installer.exe'; },
    value => { value.sha512 = Buffer.alloc(64, 8).toString('base64'); },
    value => { value.sha512 = value.files[0].sha512 = Buffer.alloc(64, 8).toString('base64'); },
  ];
  for (const url of [siteUrl, downloadUrl]) {
    for (const mutate of mutations) {
      const changed = structuredClone(document); mutate(changed);
      const h = harness(target => target === url ? json(changed) : undefined);
      await assert.rejects(h.verify());
      assert.deepEqual([...h.counts.entries()].sort(), [[githubUrl, 1], [siteUrl, 1], [downloadUrl, 1]].sort());
      assert.deepEqual(h.waits, []);
    }
  }
  const wrongTag = harness();
  await assert.rejects(wrongTag.verify({ expectedTag: 'v0.1.7' }));
  assert.deepEqual(wrongTag.waits, []);
  const changedLatest = harness(url => url === githubUrl ? json({ ...github, id: 124 }) : undefined);
  await assert.rejects(changedLatest.verify());
  assert.deepEqual(changedLatest.waits, []);
});

test('both endpoints must match the original installer SHA-512 even if they agree with each other', async () => {
  const changed = structuredClone(document);
  changed.sha512 = changed.files[0].sha512 = Buffer.alloc(64, 8).toString('base64');
  for (const targets of [[siteUrl], [downloadUrl], [siteUrl, downloadUrl]]) {
    const h = harness(url => targets.includes(url) ? json(changed) : undefined);
    await assert.rejects(h.verify({ expectedSha512: sha512 }), /SHA-512/);
    assert.deepEqual(h.waits, []);
  }
  assert.equal((await harness().verify({ expectedSha512: sha512 })).version, '0.1.8');
});

test('the CLI uses EXPECTED_TAG and reports failures without printing raw exceptions', () => {
  const script = fileURLToPath(new URL('./verify-public.mjs', import.meta.url));
  const bootstrap = `globalThis.fetch=async url=>new Response(JSON.stringify(url.startsWith('https://api.github.com/')?${JSON.stringify(github)}:${JSON.stringify(document)}));`;
  const run = (expectedTag, code = bootstrap, env = {}) => spawnSync(process.execPath,
    ['--import', `data:text/javascript,${encodeURIComponent(code)}`, script], {
      env: { EXPECTED_TAG: expectedTag, GITHUB_RUN_ID: '12345', ...env }, encoding: 'utf8', timeout: 10000,
    });
  const passed = run('v0.1.8');
  assert.equal(passed.status, 0, passed.stderr);
  assert.match(passed.stdout, /Public FundsTrace 0\.1\.8 version, installer and release notes verified/);
  const publishing = { GITHUB_WORKFLOW_REF: 'Eysn0130/FundsTrace/.github/workflows/domestic-downloads.yml@refs/heads/main' };
  assert.equal(run('v0.1.8', bootstrap, { ...publishing, FUNDS_TRACE_INSTALLER_SHA512: sha512 }).status, 0);
  for (const result of [run('v0.1.7'), run('v0.1.8', bootstrap, publishing),
    run('v0.1.8', bootstrap, { ...publishing, FUNDS_TRACE_INSTALLER_SHA512: Buffer.alloc(64, 8).toString('base64') }),
    run('v0.1.8', `globalThis.fetch=async()=>{throw new Error('SENSITIVE_RAW_CLI_ERROR')};`)]) {
    assert.equal(result.status, 1);
    assert.match(result.stderr, /Public FundsTrace metadata verification failed/);
    assert.equal((result.stdout + result.stderr).includes('SENSITIVE'), false);
    assert.equal(result.stderr.includes('Error:'), false);
  }
});

test('a failed fetch changes transport to native system DNS then DoH within three attempts', async () => {
  const transports = [];
  const request = transport => async url => {
    if (url === siteUrl) {
      transports.push(transport);
      if (transport !== 'https-doh') throw networkError('UND_ERR_CONNECT_TIMEOUT');
    }
    return json(url === githubUrl ? github : document);
  };
  const latest = await verifyPublic({ expectedTag: 'v0.1.8', run: '12345',
    fetchImpl: request('fetch'), nativeFetchImpl: request('https-system'), dohFetchImpl: request('https-doh'),
    wait: async () => {}, report: () => {},
  });
  assert.equal(latest.version, '0.1.8');
  assert.deepEqual(transports, ['fetch', 'https-system', 'https-doh']);
});

const dnsDocument = hostname => ({ Status: 0, TC: false, CD: false, AD: false,
  Question: [{ name: `${hostname}.`, type: 1 }],
  Answer: [{ name: hostname, type: 5, data: 'cdn.example.' },
    { name: 'cdn.example.', type: 1, data: '8.8.8.8' },
    { name: 'cdn.example.', type: 1, data: '1.1.1.1' },
    { name: 'cdn.example.', type: 1, data: '8.8.8.8' }] });
const loopbackResolver = async () => [{ address: '127.0.0.1', family: 4 }];

test('fixed DoH requests preserve DNSSEC, suppress client subnet disclosure and deduplicate A addresses', async () => {
  for (const hostname of ['api.github.com', 'analytix.top', 'download.analytix.top']) {
    const signal = new AbortController().signal;
    const addresses = await resolvePublicAddresses(hostname, { signal, fetchImpl: async (value, options) => {
      const url = new URL(value);
      assert.equal(url.origin + url.pathname, 'https://dns.google/resolve');
      assert.deepEqual([...url.searchParams], [['name', hostname], ['type', 'A'], ['edns_client_subnet', '0.0.0.0/0']]);
      assert.deepEqual(options, { method: 'GET', redirect: 'error', signal,
        headers: { Accept: 'application/json', 'User-Agent': 'FundsTrace-public-verifier' } });
      return json(dnsDocument(hostname));
    } });
    assert.deepEqual(addresses, [{ address: '8.8.8.8', family: 4 }, { address: '1.1.1.1', family: 4 }]);
  }
});

test('DoH rejects foreign hosts, transport errors and incomplete or invalid DNS answers', async () => {
  const signal = new AbortController().signal;
  let calls = 0;
  await assert.rejects(resolvePublicAddresses('foreign.invalid', { signal, fetchImpl: async () => { calls++; } }));
  assert.equal(calls, 0);
  const mutations = [value => { value.Status = 2; }, value => { value.Status = '0'; },
    value => { value.TC = true; }, value => { delete value.TC; }, value => { value.CD = true; },
    value => { delete value.CD; }, value => { value.Question = []; },
    value => { value.Question.push({ name: 'analytix.top.', type: 1 }); },
    value => { value.Question[0].name = 'foreign.invalid.'; }, value => { value.Question[0].type = 28; },
    value => { value.Answer = []; }, value => { delete value.Answer; },
    value => { value.Answer = [{ type: 5, data: 'cdn.example.' }]; },
    value => { value.Answer[1].name = 'unrelated.invalid.'; },
    value => { value.Answer[0].data = value.Question[0].name; },
    ...['not-an-ip', '2001:db8::1', '192.0.2.999', null, '127.0.0.1', '169.254.169.254', '10.1.2.3',
      '172.16.2.12', '192.168.255.1', '100.64.0.1', '0.0.0.0', '224.0.0.1', '255.255.255.255',
      '192.0.2.10', '198.51.100.5', '203.0.113.1', '198.18.0.1']
      .map(data => value => { value.Answer[1].data = data; })];
  for (const mutate of mutations) {
    const value = dnsDocument('analytix.top'); mutate(value);
    await assert.rejects(resolvePublicAddresses('analytix.top', { signal, fetchImpl: async () => json(value) }));
  }
  const redirected = json(dnsDocument('analytix.top'));
  Object.defineProperty(redirected, 'redirected', { value: true });
  for (const response of [new Response('', { status: 302 }), new Response('', { status: 403 }),
    new Response('SENSITIVE_INVALID_JSON'), redirected]) {
    await assert.rejects(resolvePublicAddresses('analytix.top', { signal, fetchImpl: async () => response }));
  }
  await assert.rejects(resolvePublicAddresses('analytix.top', { signal,
    fetchImpl: async () => { throw networkError('ABORT_ERR'); } }));
});

// No DNS or network calls: the two earlier download attempts fail, and the real DoH code
// receives synthetic DNS responses and sockets. Node sends the GET and parses the response.
const downloadAnswer = (ips, hostname = 'download.analytix.top') => json({ ...dnsDocument(hostname),
  Answer: ips.map(data => ({ name: hostname + '.', type: 1, data })) });
function downloadReadback(dns, result = document, target = downloadUrl, stalls = 0) {
  const h = harness(url => { if (url === target) throw networkError('ETIMEDOUT'); });
  const reads = [], connections = [], writes = [];
  const get = (url, options, receive) => {
    reads.push({ url, options });
    return httpsGet(url, options, receive);
  };
  const connect = options => {
    let addresses;
    options.lookup(options.host, { all: true }, (error, records) => {
      assert.ifError(error);
      addresses = records.map(record => record.address);
    });
    const socket = new Duplex({
      signal: options.signal,
      read() {},
      write(chunk, _encoding, next) {
        writes.push(chunk.toString());
        const body = Buffer.from(JSON.stringify(typeof result === 'function' ? document : result));
        this.push(`HTTP/1.1 200 OK\r\nContent-Length: ${body.length}\r\n\r\n`);
        this.push(body);
        next();
      },
    });
    if (!connections.length) reads.at(-1).addresses = addresses;
    const skipFirst = !connections.length && addresses.length > 1;
    if (addresses.length > 1) socket.autoSelectFamilyAttemptedAddresses = addresses.slice(0, skipFirst ? 2 : 1);
    connections.push({ addresses, options, socket });
    queueMicrotask(() => {
      if (typeof result === 'function') return result(socket, addresses, connections.length);
      if (skipFirst) socket.emit('connectionAttemptTimeout');
      socket.emit('connect');
      if (connections.length <= stalls) return;
      if (result instanceof Error) return socket.destroy(result);
      socket.authorized = true;
      socket.emit('secureConnect');
    });
    return socket;
  };
  return { ...h, reads, connections, writes, run: async () => {
    const stub = mock.method(Agent.prototype, 'createConnection', connect);
    try {
      return await h.verify({ expectedSha512: sha512,
        dohFetchImpl: (url, options) => fetchPublicDoH(url, options, get, dns) });
    } finally { stub.mock.restore(); }
  } };
}

test('download DoH interleaves either address order within the third GET and reports counts only', async () => {
  const many = Array.from({ length: 8 }, (_, i) => '8.8.8.' + (i + 1));
  for (const [google, extra] of [[many, ['1.1.1.1']], [['1.1.1.1'], many], [many, ['1.1.1.1', many[1]]]]) {
    const requests = [];
    const h = downloadReadback(async (url, options) => {
      requests.push({ url, options });
      const primary = url.startsWith('https://dns.google/');
      await Promise.resolve();
      assert.equal(requests.length, 2, 'supplemental DNS runs concurrently with Google');
      assert.equal(options.method, 'GET'); assert.equal(options.redirect, 'error');
      assert.equal(options.headers.Accept, primary ? 'application/json' : 'application/dns-json');
      return downloadAnswer(primary ? google : extra);
    });
    await h.run();
    assert.deepEqual(requests.map(call => call.url), [
      'https://dns.google/resolve?name=download.analytix.top&type=A&edns_client_subnet=0.0.0.0%2F0',
      'https://cloudflare-dns.com/dns-query?name=download.analytix.top&type=A',
    ]);
    assert.equal(h.counts.get(downloadUrl), 2);
    assert.deepEqual(h.waits, [2000, 5000]);
    assert.equal(h.reads.length, 1);
    const [{ url, options, addresses }] = h.reads;
    assert.equal(url, downloadUrl); assert.equal(options.method, 'GET');
    assert.equal(options.signal, requests[0].options.signal);
    assert.equal(options.rejectUnauthorized, true);
    assert.ok(options.agent instanceof Agent); assert.equal(options.agent.keepAlive, false);
    assert.equal(options.autoSelectFamily, true); assert.equal(options.autoSelectFamilyAttemptTimeout, 1000);
    assert.deepEqual(addresses, [google[0], extra[0], ...many.slice(1)]);
    const diagnostic = h.events.find(item => item.transport === 'https-doh');
    assert.deepEqual(diagnostic, { endpoint: 'download', attempt: 3, transport: 'https-doh', stage: 'body',
      event: 'json-read', googleAddresses: google.length, cloudflareAddresses: extra.length,
      uniqueAddresses: 9, addressTimeoutMs: 1000, tcpAttempts: 2, tcpTimeouts: 1, tlsTimeouts: 0 });
  }
});

test('site DoH skips the TCP timeout and stalled TLS peer before sending exactly one verified GET', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  let now = 0;
  t.mock.method(performance, 'now', () => now);
  const dns = async url => {
    now = 1060;
    const prefix = url.startsWith('https://dns.google/') ? '8.8.8.' : '1.1.1.';
    return downloadAnswer(Array.from({ length: 8 }, (_, i) => prefix + (i + 1)), 'analytix.top');
  };
  const h = downloadReadback(dns, document, siteUrl, 1);
  const result = h.run();
  await new Promise(setImmediate);
  assert.equal(h.connections.length, 1);
  assert.equal(h.writes.length, 0);
  t.mock.timers.tick(3000);
  assert.equal((await result).version, '0.1.8');
  assert.equal(h.reads.length, 1);
  assert.equal(h.connections.length, 2);
  const [first, second] = h.connections;
  assert.equal(first.socket.destroyed, true);
  assert.deepEqual(first.addresses.slice(0, 3), ['8.8.8.1', '1.1.1.1', '8.8.8.2']);
  assert.deepEqual(second.addresses, first.addresses.slice(2));
  for (const { options } of h.connections) {
    assert.equal(options.signal, h.reads[0].options.signal);
    assert.equal(options.host, 'analytix.top');
    assert.equal(options.servername, 'analytix.top');
    assert.equal(options.rejectUnauthorized, true);
  }
  assert.equal(h.writes.length, 1);
  assert.match(h.writes[0], /^GET \/fundstrace\/latest\.yml\?verify=12345 HTTP\/1\.1\r\n/);
  assert.match(h.writes[0], /\r\nHost: analytix\.top\r\n/i);
  assert.deepEqual(h.events.find(item => item.transport === 'https-doh'), { endpoint: 'site', attempt: 3,
    transport: 'https-doh', stage: 'body', event: 'json-read', googleAddresses: 8, cloudflareAddresses: 8,
    uniqueAddresses: 16, addressTimeoutMs: 964, tcpAttempts: 3, tcpTimeouts: 1, tlsTimeouts: 1 });
});

test('after a stalled TLS peer a certificate error or bad metadata still ends verification', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  for (const error of [true, false]) {
    const wrong = structuredClone(document);
    wrong.sha512 = wrong.files[0].sha512 = Buffer.alloc(64, 8).toString('base64');
    const h = downloadReadback(async () => downloadAnswer(['8.8.8.8', '8.8.4.4', '1.1.1.1', '1.0.0.1']),
      error ? networkError('ERR_TLS_CERT_ALTNAME_INVALID') : wrong, downloadUrl, 1);
    const result = h.run();
    await new Promise(setImmediate);
    t.mock.timers.tick(3000);
    await assert.rejects(result, error ? { cause: { code: 'ERR_TLS_CERT_ALTNAME_INVALID' } } : /SHA-512/);
    assert.equal(h.reads.length, 1);
    assert.equal(h.connections.length, 2);
    assert.equal(h.writes.length, error ? 0 : 1);
    assert.equal(h.events.at(-1).tlsTimeouts, 1);
    assert.equal(JSON.stringify(h.events).includes('SENSITIVE'), false);
  }
});

function controlAttemptDeadlines(t) {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const deadlines = [];
  t.mock.method(AbortSignal, 'timeout', ms => {
    const controller = new AbortController();
    if (ms === 30000) deadlines.push(controller);
    return controller.signal;
  });
  return deadlines;
}

function stallTcpGroup(socket, addresses) {
  socket.autoSelectFamilyAttemptedAddresses = addresses;
  for (let i = 1; i < addresses.length; i++) socket.emit('connectionAttemptTimeout');
}

function completeHandshake(socket) {
  socket.emit('connect');
  socket.authorized = true;
  socket.emit('secureConnect');
}

test('one stalled site TCP group refreshes both resolvers once and tries only new addresses within the GET', async t => {
  const deadlines = controlAttemptDeadlines(t);
  const dns = [];
  const h = downloadReadback(async (url, options) => {
    dns.push({ url, options });
    const google = url.startsWith('https://dns.google/');
    if (dns.length <= 2) return downloadAnswer(google ? ['1.1.1.1']
      : Array.from({ length: 8 }, (_, i) => '8.8.8.' + (i + 1)), 'analytix.top');
    return downloadAnswer(google ? ['1.1.1.1', '9.9.9.9'] : ['9.9.9.9', '8.8.8.8'], 'analytix.top');
  }, (socket, addresses, attempt) => {
    if (attempt === 1) return stallTcpGroup(socket, addresses);
    completeHandshake(socket);
  }, siteUrl);
  const result = h.run();
  await new Promise(setImmediate);
  t.mock.timers.tick(999);
  assert.equal(dns.length, 2, 'the last original TCP address gets a full turn');
  assert.equal(h.connections[0].socket.destroyed, false);
  t.mock.timers.tick(1);
  await new Promise(setImmediate);
  deadlines.at(-1).abort(new DOMException('own deadline', 'TimeoutError'));
  assert.equal((await result).version, '0.1.8');
  assert.equal(deadlines.length, 5);
  assert.deepEqual(dns.map(item => item.url), [dns[0].url, dns[1].url, dns[0].url, dns[1].url]);
  assert.equal(h.reads.length, 1);
  assert.equal(h.writes.length, 1);
  assert.equal(h.connections.length, 2);
  assert.equal(h.connections[0].socket.destroyed, true);
  assert.deepEqual(h.connections[1].addresses, ['9.9.9.9']);
  assert.equal(h.connections[1].options.signal, h.reads[0].options.signal);
  assert.equal(h.connections[1].options.servername, 'analytix.top');
  assert.equal(h.connections[1].options.rejectUnauthorized, true);
  assert.equal(h.events.at(-1).tcpAttempts, 10);
  assert.equal(h.events.at(-1).newAddresses, 1);
  assert.equal(h.events.at(-1).tlsTimeouts, 0);
});

test('all nine TCP candidates stall and the original deadline ends DoH without sending a GET', async t => {
  const deadlines = controlAttemptDeadlines(t);
  const h = downloadReadback(async url => downloadAnswer(url.startsWith('https://dns.google/')
    ? Array.from({ length: 8 }, (_, i) => '8.8.8.' + (i + 1)) : ['1.1.1.1'], 'analytix.top'), stallTcpGroup, siteUrl);
  const result = h.run();
  await new Promise(setImmediate);
  t.mock.timers.tick(29000);
  await new Promise(setImmediate);
  assert.equal(h.connections[0].socket.destroyed, false, 'no new address leaves the original last attempt open');
  deadlines.at(-1).abort(new DOMException('own deadline', 'TimeoutError'));
  await assert.rejects(result, { code: 'ABORT_ERR' });
  assert.equal(h.connections.length, 1);
  assert.equal(h.writes.length, 0);
  assert.deepEqual(h.events.at(-1), { endpoint: 'site', attempt: 3, transport: 'https-doh', stage: 'tcp',
    code: 'DEADLINE', googleAddresses: 8, cloudflareAddresses: 1, uniqueAddresses: 9,
    addressTimeoutMs: 1000, tcpAttempts: 9, tcpTimeouts: 8, tlsTimeouts: 0, dnsRefreshes: 1, newAddresses: 0 });
});

test('the last TCP connection can win during refresh, but neither invalid DNS answer can be ignored', async t => {
  controlAttemptDeadlines(t);
  for (const primary of [true, false]) {
    for (const issue of ['none', 'timeout', 'certificate', 'http', 'json', 'private', 'wrong host']) {
      let calls = 0, release;
      const h = downloadReadback(async url => {
        if (++calls <= 2) return downloadAnswer(['8.8.8.8', '1.1.1.1']);
        if (url.startsWith('https://dns.google/') !== primary) return downloadAnswer(['9.9.9.9']);
        await new Promise(resolve => { release = resolve; });
        if (issue === 'timeout') throw networkError('ETIMEDOUT');
        if (issue === 'certificate') throw networkError('ERR_TLS_CERT_ALTNAME_INVALID');
        if (issue === 'http') return new Response('', { status: 503 });
        if (issue === 'json') return new Response('{bad json');
        if (issue === 'private') return downloadAnswer(['169.254.169.254']);
        if (issue === 'wrong host') return downloadAnswer(['9.9.9.9'], 'analytix.top');
        return downloadAnswer(['9.9.9.9']);
      }, stallTcpGroup);
      const result = h.run();
      await new Promise(setImmediate);
      t.mock.timers.tick(1000);
      assert.equal(calls, 4);
      completeHandshake(h.connections[0].socket);
      await new Promise(setImmediate);
      assert.equal(h.writes.length, 0, 'wait for both DNS replies before releasing the GET');
      release();
      if (issue === 'none' || issue === 'timeout') {
        assert.equal((await result).version, '0.1.8');
        assert.equal(h.writes.length, 1);
      } else {
        await assert.rejects(result);
        assert.equal(h.events.at(-1).stage, 'dns');
        assert.equal(h.writes.length, 0);
      }
      assert.equal(h.connections.length, 1);
      assert.equal(JSON.stringify(h.events).includes('SENSITIVE'), false);
    }
  }
});

test('unreachable or untrusted refreshed addresses fail without another refresh or metadata GET', async t => {
  const deadlines = controlAttemptDeadlines(t);
  for (const certificate of [false, true]) {
    let calls = 0;
    const h = downloadReadback(async () => downloadAnswer(++calls <= 2
      ? ['8.8.8.8', '1.1.1.1'] : ['9.9.9.9', '1.0.0.1']), (socket, addresses, attempt) => {
      if (attempt === 1 || !certificate) return stallTcpGroup(socket, addresses);
      socket.emit('connect');
      socket.destroy(networkError('CERT_HAS_EXPIRED'));
    });
    const result = h.run();
    await new Promise(setImmediate);
    t.mock.timers.tick(1000);
    if (certificate) await assert.rejects(result, { cause: { code: 'CERT_HAS_EXPIRED' } });
    else {
      await new Promise(setImmediate);
      t.mock.timers.tick(20000);
      deadlines.at(-1).abort(new DOMException('own deadline', 'TimeoutError'));
      await assert.rejects(result, { code: 'ABORT_ERR' });
    }
    assert.equal(calls, 4);
    assert.equal(h.connections.length, 2);
    assert.equal(h.reads.length, 1);
    assert.equal(h.writes.length, 0);
    assert.equal(h.events.at(-1).stage, certificate ? 'tls' : 'tcp');
  }
});

test('if the original TCP address connects during refresh but TLS stalls, only fresh addresses remain', async t => {
  controlAttemptDeadlines(t);
  let calls = 0, release;
  const h = downloadReadback(async url => {
    if (++calls <= 2) return downloadAnswer(['8.8.8.8', '1.1.1.1']);
    if (url.startsWith('https://dns.google/')) throw networkError('ETIMEDOUT');
    await new Promise(resolve => { release = resolve; });
    return downloadAnswer(['8.8.8.8', '9.9.9.9']);
  }, (socket, addresses, attempt) => {
    if (attempt === 1) return stallTcpGroup(socket, addresses);
    completeHandshake(socket);
  });
  const result = h.run();
  await new Promise(setImmediate);
  t.mock.timers.tick(1000);
  h.connections[0].socket.emit('connect');
  release();
  await new Promise(setImmediate);
  assert.equal(h.writes.length, 0);
  t.mock.timers.tick(3000);
  assert.equal((await result).version, '0.1.8');
  assert.deepEqual(h.connections[1].addresses, ['9.9.9.9']);
  assert.equal(h.events.at(-1).tlsTimeouts, 1);
  assert.equal(h.writes.length, 1);
});

test('the original deadline cancels both pending refreshes and the pending socket', async t => {
  const deadlines = controlAttemptDeadlines(t);
  let calls = 0, cancelled = 0;
  const h = downloadReadback(async (_url, { signal }) => {
    if (++calls <= 2) return downloadAnswer(['8.8.8.8', '1.1.1.1']);
    return new Promise((_, reject) => signal.addEventListener('abort', () => {
      cancelled++;
      reject(signal.reason);
    }, { once: true }));
  }, stallTcpGroup);
  const result = h.run();
  await new Promise(setImmediate);
  t.mock.timers.tick(1000);
  deadlines.at(-1).abort(new DOMException('own deadline', 'TimeoutError'));
  await assert.rejects(result, { code: 'ABORT_ERR' });
  assert.equal(cancelled, 2);
  assert.equal(h.connections.length, 1);
  assert.equal(h.connections[0].socket.destroyed, true);
  assert.equal(h.writes.length, 0);
});

test('slow initial DNS leaves the last TCP address the remaining budget without a refresh', async t => {
  const deadlines = controlAttemptDeadlines(t);
  let now = 0, calls = 0;
  t.mock.method(performance, 'now', () => now);
  const h = downloadReadback(async () => {
    calls++;
    now = 26000;
    return downloadAnswer(['8.8.8.8', '1.1.1.1']);
  }, stallTcpGroup);
  const result = h.run();
  await new Promise(setImmediate);
  t.mock.timers.tick(3000);
  completeHandshake(h.connections[0].socket);
  assert.equal((await result).version, '0.1.8');
  assert.equal(calls, 2);
  assert.equal(deadlines.length, 5);
});

test('stalled TLS peers allow at most two switches and the original deadline aborts the last socket', async t => {
  const deadlines = controlAttemptDeadlines(t);
  const h = downloadReadback(async () => downloadAnswer(['8.8.8.8', '8.8.4.4', '1.1.1.1', '1.0.0.1', '1.1.1.2']),
    document, downloadUrl, 3);
  const result = h.run();
  for (let i = 0; i < 3; i++) {
    await new Promise(setImmediate);
    t.mock.timers.tick(3000);
  }
  await new Promise(setImmediate);
  assert.equal(h.connections.length, 3);
  assert.equal(deadlines.length, 5);
  deadlines.at(-1).abort(new DOMException('own deadline', 'TimeoutError'));
  await assert.rejects(result, { code: 'ABORT_ERR' });
  assert.ok(h.connections.every(({ socket }) => socket.destroyed));
  assert.equal(h.reads.length, 1);
  assert.equal(h.writes.length, 0);
  assert.equal(h.events.at(-1).stage, 'tls');
  assert.equal(h.events.at(-1).code, 'DEADLINE');
  assert.equal(h.events.at(-1).tlsTimeouts, 2);
});

test('the website also uses both address sources without switching the HTTPS request hostname', async () => {
  const observed = [];
  const h = downloadReadback(async url => {
    const request = new URL(url);
    observed.push(request.hostname);
    assert.equal(request.searchParams.get('name'), 'analytix.top');
    const data = request.hostname === 'dns.google' ? '8.8.8.8' : '1.1.1.1';
    return json({ ...dnsDocument('analytix.top'), Answer: [{ name: 'analytix.top.', type: 1, data }] });
  }, document, siteUrl);
  await h.run();
  assert.deepEqual(observed, ['dns.google', 'cloudflare-dns.com']);
  assert.equal(h.reads.length, 1);
  assert.equal(h.reads[0].url, siteUrl);
  assert.equal(h.reads[0].options.rejectUnauthorized, true);
  assert.deepEqual(h.reads[0].addresses, ['8.8.8.8', '1.1.1.1']);
});

test('slow DNS leaves time for the last TCP address and the HTTPS response', async t => {
  let now = 0;
  t.mock.method(performance, 'now', () => now);
  const h = downloadReadback(async url => {
    if (!url.startsWith('https://dns.google/')) return downloadAnswer(['1.1.1.1']);
    now = 26000;
    return downloadAnswer(Array.from({ length: 8 }, (_, i) => '8.8.8.' + (i + 1)));
  });
  await h.run();
  assert.equal(h.reads[0].options.autoSelectFamilyAttemptTimeout, 250);
});

test('only the extra resolver can time out or have transient connection errors without losing Google', async t => {
  const timeout = AbortSignal.timeout, budgets = [];
  t.mock.method(AbortSignal, 'timeout', ms => {
    budgets.push(ms);
    if (ms === 30000) return timeout(ms);
    const controller = new AbortController();
    setImmediate(() => controller.abort(new DOMException('own deadline', 'TimeoutError')));
    return controller.signal;
  });
  for (const stall of [false, true]) {
    const h = downloadReadback(async (url, { signal }) => {
      if (url.startsWith('https://dns.google/')) return downloadAnswer(['8.8.8.8']);
      if (!stall) throw networkError('UND_ERR_CONNECT_TIMEOUT');
      return new Promise((_, reject) => signal.addEventListener('abort', () => reject(signal.reason), { once: true }));
    });
    await h.run();
    assert.deepEqual(budgets.splice(0), [30000, 30000, 30000, 30000, 30000, 3000]);
    assert.deepEqual(h.reads.map(call => call.addresses), [['8.8.8.8']]);
    assert.equal(h.events.find(item => item.transport === 'https-doh').cloudflareAddresses, 0);
  }
});

test('Google is mandatory and either invalid DoH response stops before connecting to the download host', async () => {
  for (const primary of [true, false]) {
    const faults = [() => new Response('', { status: 503 }), () => new Response('{bad json'),
      () => { throw networkError('ERR_TLS_CERT_ALTNAME_INVALID'); }, () => { throw networkError('ABORT_ERR'); },
      () => json(dnsDocument('analytix.top')), () => downloadAnswer(['8.8.8.8', '169.254.169.254'])];
    if (primary) faults.push(() => { throw networkError('ETIMEDOUT'); });
    for (const fault of faults) {
      const h = downloadReadback(async url => url.startsWith('https://dns.google/') === primary
        ? fault() : downloadAnswer(['1.1.1.1']));
      await assert.rejects(h.run());
      assert.equal(h.reads.length, 0);
      assert.deepEqual(h.waits, [2000, 5000]);
      assert.equal(h.events.at(-1).stage, 'dns');
    }
  }
});

test('a failed target connection or wrong installer hash on DoH gets no fourth metadata attempt', async () => {
  const wrong = structuredClone(document);
  wrong.sha512 = wrong.files[0].sha512 = Buffer.alloc(64, 8).toString('base64');
  for (const result of [wrong, networkError('ETIMEDOUT'), networkError('ERR_TLS_CERT_ALTNAME_INVALID')]) {
    const h = downloadReadback(async () => downloadAnswer(['8.8.8.8', '1.1.1.1']), result);
    await assert.rejects(h.run());
    assert.equal(h.reads.length, 1);
    assert.deepEqual(h.waits, [2000, 5000]);
    assert.equal(h.events.at(-1).tcpAttempts, 2);
    assert.ok(!JSON.stringify(h.events).includes('SENSITIVE'));
  }
});

test('native HTTPS keeps exact URL, GET headers, TLS validation and the caller deadline', async () => {
  const signal = new AbortController().signal;
  const headers = { Accept: 'application/json', 'User-Agent': 'FundsTrace-public-verifier' };
  const response = await fetchPublicNative(siteUrl, { method: 'GET', headers, signal }, (url, options, receive) => {
    assert.equal(url, siteUrl);
    const { lookup, ...connectionOptions } = options;
    assert.deepEqual(connectionOptions, { method: 'GET', headers, signal, family: 0, autoSelectFamily: true, agent: false, rejectUnauthorized: true });
    lookup('analytix.top', { all: true }, (error, addresses) => {
      assert.equal(error, null);
      assert.deepEqual(addresses, [{ address: '8.8.8.8', family: 4 }, { address: '1.1.1.1', family: 4 }]);
    });
    lookup('analytix.top', {}, (error, address, family) => {
      assert.equal(error, null); assert.equal(address, '8.8.8.8'); assert.equal(family, 4);
    });
    queueMicrotask(() => {
      const incoming = new PassThrough(); incoming.statusCode = 200;
      receive(incoming);
      incoming.end(`\uFEFF${JSON.stringify(document)}`);
    });
    return new EventEmitter();
  }, (hostname, options) => {
    assert.equal(hostname, 'analytix.top'); assert.equal(options.signal, signal);
    return resolvePublicAddresses(hostname, { ...options, fetchImpl: async (_url, dohOptions) => {
      assert.equal(dohOptions.signal, signal, 'DoH and HTTPS consume the same deadline');
      return json(dnsDocument(hostname));
    } });
  });
  assert.equal(response.ok, true);
  assert.deepEqual(await response.json(), document);
});

test('native HTTPS rejects status and TLS failures without following redirects or exposing raw errors', async () => {
  for (const statusCode of [undefined, 302, 403, 404, 503]) {
    let calls = 0;
    await assert.rejects(fetchPublicNative(siteUrl, { method: 'GET', headers: {}, signal: new AbortController().signal },
      (_url, _options, receive) => {
        calls++;
        queueMicrotask(() => {
          const incoming = new PassThrough(); incoming.statusCode = statusCode;
          receive(incoming);
          assert.equal(incoming.destroyed, true);
        });
        return new EventEmitter();
      }, loopbackResolver), /Public release metadata is unavailable/);
    assert.equal(calls, 1);
  }
  const tlsError = Object.assign(new Error('SENSITIVE_RAW_TLS_ERROR'), { code: 'ERR_TLS_CERT_ALTNAME_INVALID' });
  await assert.rejects(fetchPublicNative(siteUrl, { method: 'GET', headers: {}, signal: new AbortController().signal },
    () => {
      const request = new EventEmitter();
      queueMicrotask(() => request.emit('error', tlsError));
      return request;
    }, loopbackResolver), error => error === tlsError);
});

test('a failed DoH resolution never starts an HTTPS request or resets the deadline', async () => {
  let requests = 0;
  const signal = new AbortController().signal;
  await assert.rejects(fetchPublicNative(siteUrl, { method: 'GET', headers: {}, signal },
    () => { requests++; }, (hostname, options) => {
      assert.equal(hostname, 'analytix.top'); assert.equal(options.signal, signal);
      throw new Error('Invalid public DNS response');
    }), /Invalid public DNS response/);
  assert.equal(requests, 0);
});

test('the real native HTTPS request aborts a stalled local TLS handshake within the caller budget', { timeout: 2000 }, async t => {
  const sockets = new Set();
  const server = createServer(socket => { sockets.add(socket); socket.on('close', () => sockets.delete(socket)); });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  t.after(async () => {
    for (const socket of sockets) socket.destroy();
    await new Promise(resolve => server.close(resolve));
  });
  await assert.rejects(fetchPublicNative(`https://127.0.0.1:${server.address().port}/latest.yml`, {
    method: 'GET', headers: { Accept: 'application/json' }, signal: AbortSignal.timeout(50),
  }, httpsGet, loopbackResolver), { code: 'ABORT_ERR' });
});

test('native HTTPS tries the second DNS address when the first local address does not accept the connection', { timeout: 2000 }, async t => {
  let accepted = 0, lookupAll;
  const sockets = new Set();
  const server = createServer(socket => {
    accepted++;
    sockets.add(socket);
    socket.on('close', () => sockets.delete(socket));
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  t.after(async () => {
    for (const socket of sockets) socket.destroy();
    await new Promise(resolve => server.close(resolve));
  });
  const get = (url, options, receive) => httpsGet(url, { ...options,
    lookup(hostname, lookupOptions, callback) {
      assert.equal(hostname, 'public-readback.test');
      lookupAll = lookupOptions.all;
      options.lookup(hostname, lookupOptions, callback);
    },
  }, receive);
  await assert.rejects(fetchPublicNative(`https://public-readback.test:${server.address().port}/latest.yml`, {
    method: 'GET', headers: { Accept: 'application/json' }, signal: AbortSignal.timeout(600),
  }, get, async hostname => {
    assert.equal(hostname, 'public-readback.test');
    return [{ address: '127.0.0.2', family: 4 }, { address: '127.0.0.1', family: 4 }];
  }), { code: 'ABORT_ERR' });
  assert.equal(lookupAll, true);
  assert.equal(accepted, 1, 'the second address reaches the local stalled TLS server');
});


test('mixed aggregate errors and disallowed outer codes cannot borrow a retryable child', async () => {
  const allowed = () => Object.assign(new Error('SENSITIVE_ADDRESS_FAILURE'), { code: 'ECONNREFUSED' });
  for (const error of [
    new AggregateError([allowed(), Object.assign(new Error('SENSITIVE_CERTIFICATE'), { code: 'CERT_HAS_EXPIRED' })]),
    Object.assign(new AggregateError([allowed(), new Error('SENSITIVE_UNKNOWN')]), { code: 'ETIMEDOUT' }),
    Object.assign(new AggregateError([allowed()]), { code: 'ERR_TLS_CERT_ALTNAME_INVALID' }),
    Object.assign(new Error('SENSITIVE_OUTER'), { code: 'ERR_TLS_CERT_ALTNAME_INVALID', cause: allowed() }),
    Object.assign(new Error('SENSITIVE_EMPTY_AGGREGATE'), { errors: [], code: 'ECONNRESET' }),
    Object.assign(new Error('SENSITIVE_MALFORMED_AGGREGATE'), { errors: 'ECONNRESET', code: 'ECONNRESET' }),
    Object.assign(new AggregateError([allowed()]), { cause: new DOMException('SENSITIVE_ABORT', 'AbortError') }),
  ]) {
    const h = harness(url => { if (url === siteUrl) throw error; });
    await assert.rejects(h.verify());
    assert.equal(h.counts.get(siteUrl), 1);
    assert.deepEqual(h.waits, []);
    assert.equal(JSON.stringify(h.events).includes('SENSITIVE'), false);
  }
  const cycle = new Error('SENSITIVE_CYCLE'); cycle.cause = cycle;
  const circular = harness(url => { if (url === siteUrl) throw cycle; });
  await assert.rejects(circular.verify());
  assert.equal(circular.counts.get(siteUrl), 1);
  const h = harness((url, attempt) => {
    if (url === siteUrl && attempt === 1)
      throw Object.assign(new AggregateError([allowed(), Object.assign(new Error(), { code: 'ETIMEDOUT' })]), { code: 'ETIMEDOUT' });
  });
  assert.equal((await h.verify()).version, '0.1.8');
  assert.deepEqual(h.calls.filter(call => call.url === siteUrl).map(call => call.transport), ['fetch', 'https-system']);
  assert.equal(h.events.find(event => event.code)?.code, 'NETWORK_AGGREGATE');
});

test('only the attempt-owned deadline permits an aborted request to advance', async t => {
  const timeout = AbortSignal.timeout;
  t.mock.method(AbortSignal, 'timeout', ms => { assert.equal(ms, 30000); return timeout(10); });
  for (const external of [false, true]) {
    const h = harness(async (url, attempt, _transport, { signal }) => {
      if (url !== siteUrl || attempt !== 1) return;
      await new Promise(resolve => setTimeout(resolve, 25));
      assert.equal(signal.aborted, true);
      if (external) throw new DOMException('SENSITIVE_FOREIGN_ABORT', 'AbortError');
      throw Object.assign(new Error('SENSITIVE_OWN_ABORT'), { name: 'AbortError', code: 'ABORT_ERR', cause: signal.reason });
    });
    if (external) {
      await assert.rejects(h.verify());
      assert.equal(h.counts.get(siteUrl), 1);
      assert.deepEqual(h.waits, []);
    } else {
      assert.equal((await h.verify()).version, '0.1.8');
      assert.equal(h.counts.get(siteUrl), 2);
      assert.equal(h.events.find(event => event.code)?.code, 'DEADLINE');
    }
  }
});

test('a terminal endpoint failure cancels and drains parallel requests without fallback', async () => {
  const aborted = [], calls = [], events = [];
  const fetchImpl = async (url, { signal }) => {
    calls.push(url);
    if (url === siteUrl) return new Response('Forbidden', { status: 403 });
    return new Promise((resolve, reject) => {
      signal.addEventListener('abort', () => { aborted.push(url); reject(signal.reason); }, { once: true });
    });
  };
  let fallbacks = 0;
  const fallback = async () => { fallbacks++; throw new Error('Unexpected fallback'); };
  await assert.rejects(verifyPublic({ expectedTag: 'v0.1.8', run: '12345', fetchImpl,
    nativeFetchImpl: fallback, dohFetchImpl: fallback, report: value => events.push(value) }));
  assert.deepEqual(calls.sort(), [githubUrl, siteUrl, downloadUrl].sort());
  assert.deepEqual(aborted.sort(), [githubUrl, downloadUrl].sort());
  assert.equal(fallbacks, 0);
  assert.deepEqual(events, [{ endpoint: 'site', attempt: 1, transport: 'fetch', stage: 'headers', code: 'UNKNOWN' }]);
});

test('a terminal endpoint cancels another endpoint waiting before its next transport', async () => {
  let waiting, cancelled = false, fallbacks = 0;
  const ready = new Promise(resolve => { waiting = resolve; });
  await assert.rejects(verifyPublic({ expectedTag: 'v0.1.8', run: '12345',
    fetchImpl: async url => {
      if (url === siteUrl) throw networkError('ECONNRESET');
      if (url === downloadUrl) { await ready; return new Response('Forbidden', { status: 403 }); }
      return json(github);
    },
    nativeFetchImpl: async () => { fallbacks++; }, dohFetchImpl: async () => { fallbacks++; },
    wait: async (_ms, _value, { signal }) => new Promise((resolve, reject) => {
      signal.addEventListener('abort', () => { cancelled = true; reject(signal.reason); }, { once: true });
      waiting();
    }), report: () => {},
  }));
  assert.equal(cancelled, true);
  assert.equal(fallbacks, 0);
});

test('native diagnostics distinguish DNS, TCP, TLS, headers and body without raw network messages', async () => {
  for (const failureStage of ['dns', 'tcp', 'tls', 'headers', 'body']) {
    const get = (_url, options, receive) => {
      assert.equal('lookup' in options, false, 'system DNS stays owned by Node');
      const request = new EventEmitter();
      queueMicrotask(() => {
        const socket = new EventEmitter(); request.emit('socket', socket);
        if (failureStage !== 'dns') socket.emit('lookup', null, '192.0.2.10', 4, 'analytix.top');
        if (['tls', 'headers', 'body'].includes(failureStage)) socket.emit('connect');
        if (['headers', 'body'].includes(failureStage)) socket.emit('secureConnect');
        if (failureStage === 'body') {
          const response = new PassThrough(); response.statusCode = 200; receive(response);
          response.emit('error', Object.assign(new Error('SENSITIVE_BODY_ERROR'), { code: 'ECONNRESET' }));
          response.destroy();
        } else request.emit('error', Object.assign(new Error('SENSITIVE_NATIVE_ERROR'), { code: 'ECONNRESET' }));
      });
      return request;
    };
    const events = [];
    const value = await verifyPublic({ expectedTag: 'v0.1.8', run: '12345',
      fetchImpl: async url => { if (url === siteUrl) throw networkError('ECONNRESET'); return json(url === githubUrl ? github : document); },
      nativeFetchImpl: (url, options) => fetchPublicNative(url, options, get),
      dohFetchImpl: async () => json(document), wait: async () => {}, report: event => events.push(event),
    });
    assert.equal(value.version, '0.1.8');
    assert.deepEqual(events.find(event => event.transport === 'https-system'),
      { endpoint: 'site', attempt: 2, transport: 'https-system', stage: failureStage, code: 'ECONNRESET' });
    assert.equal(JSON.stringify(events).includes('SENSITIVE'), false);
  }
});

test('a real system-DNS native connection that stalls in TLS advances to DoH within the owned deadline', { timeout: 3000 }, async t => {
  const sockets = new Set();
  let accepted = 0, lookupAll = false;
  const server = createServer(socket => {
    accepted++; sockets.add(socket); socket.on('close', () => sockets.delete(socket));
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  t.after(async () => {
    for (const socket of sockets) socket.destroy();
    await new Promise(resolve => server.close(resolve));
  });
  const timeout = AbortSignal.timeout;
  t.mock.method(AbortSignal, 'timeout', ms => { assert.equal(ms, 30000); return timeout(600); });
  const get = (_url, options, receive) => {
    assert.equal('lookup' in options, false, 'the system-native transport does not install a DoH lookup');
    return httpsGet(`https://native-readback.test:${server.address().port}/latest.yml`, { ...options,
      lookup(_hostname, lookupOptions, callback) {
        lookupAll = lookupOptions.all;
        callback(null, [{ address: '127.0.0.2', family: 4 }, { address: '127.0.0.1', family: 4 }]);
      },
    }, receive);
  };
  const events = [], transports = [];
  const latest = await verifyPublic({ expectedTag: 'v0.1.8', run: '12345',
    fetchImpl: async url => {
      if (url === siteUrl) { transports.push('fetch'); throw networkError('UND_ERR_CONNECT_TIMEOUT'); }
      return json(url === githubUrl ? github : document);
    },
    nativeFetchImpl: (url, options) => { transports.push('https-system'); return fetchPublicNative(url, options, get); },
    dohFetchImpl: async () => { transports.push('https-doh'); return json(document); },
    wait: async () => {}, report: event => events.push(event),
  });
  assert.equal(latest.version, '0.1.8');
  assert.deepEqual(transports, ['fetch', 'https-system', 'https-doh']);
  assert.equal(lookupAll, true);
  assert.equal(accepted, 1, 'the refused first address must not prevent connection to the second address');
  assert.deepEqual(events.find(event => event.transport === 'https-system'),
    { endpoint: 'site', attempt: 2, transport: 'https-system', stage: 'tls', code: 'DEADLINE' });
});


test('the default retry timer is cancelled promptly when another endpoint terminates', { timeout: 1500 }, async () => {
  let fallbacks = 0;
  const started = performance.now();
  await assert.rejects(verifyPublic({ expectedTag: 'v0.1.8', run: '12345',
    fetchImpl: async url => {
      if (url === siteUrl) throw networkError('ECONNRESET');
      if (url === downloadUrl) {
        await new Promise(resolve => setTimeout(resolve, 20));
        return new Response('Forbidden', { status: 403 });
      }
      return json(github);
    },
    nativeFetchImpl: async () => { fallbacks++; }, dohFetchImpl: async () => { fallbacks++; }, report: () => {},
  }));
  assert.equal(fallbacks, 0);
  assert.ok(performance.now() - started < 1000, 'the original two-second wait must not survive cancellation');
});

test('one DoH GET discards a stalled local TLS connection and stops on the next TLS error',
  { timeout: 3000 }, async t => {
    let accepted = 0, requests = 0;
    const sockets = new Set();
    const server = createServer(socket => {
      sockets.add(socket);
      socket.on('close', () => sockets.delete(socket));
      // The first peer accepts TCP without answering ClientHello. The second sends invalid TLS.
      if (++accepted === 2) socket.once('data', () => socket.end('invalid TLS'));
    });
    await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
    t.after(async () => {
      for (const socket of sockets) socket.destroy();
      await new Promise(resolve => server.close(resolve));
    });
    const counts = {}, lookups = [];
    const signal = AbortSignal.timeout(1200);
    let now = 0;
    t.mock.method(performance, 'now', () => now);
    const get = (_url, options, receive) => {
      requests++;
      assert.equal(options.signal, signal);
      return httpsGet(`https://analytix.top:${server.address().port}/latest.yml`, { ...options,
        lookup(hostname, flags, callback) {
          options.lookup(hostname, flags, (error, records) => {
            assert.ifError(error);
            lookups.push(records.map(record => record.address));
            // Every connection goes to this local port, with no system DNS or public traffic.
            callback(null, records.map((_, i) => ({ address: '127.0.0.' + (i + 1), family: 4 })));
          });
        },
      }, receive);
    };
    const dns = async url => {
      now = 29000;
      const ips = url.startsWith('https://dns.google/') ? ['8.8.8.8', '8.8.4.4'] : ['1.1.1.1'];
      return downloadAnswer(ips, 'analytix.top');
    };
    await assert.rejects(fetchPublicDoH(siteUrl, { method: 'GET', headers: {}, signal, counts }, get, dns),
      error => error.code?.startsWith('ERR_SSL_'));
    assert.equal(requests, 1);
    assert.equal(accepted, 2);
    assert.deepEqual(lookups, [['8.8.8.8', '1.1.1.1', '8.8.4.4'], ['1.1.1.1', '8.8.4.4']]);
    assert.equal(counts.tlsTimeouts, 1);
    assert.equal(counts.tcpAttempts, 2);
    assert.equal(signal.aborted, false);
  });
