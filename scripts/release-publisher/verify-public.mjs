import { pathToFileURL } from 'node:url';
import { Agent, get as httpsGet } from 'node:https';
import { BlockList, isIPv4 } from 'node:net';
import { setTimeout as sleep } from 'node:timers/promises';
import { selectRelease, validateCurrent } from './publish.mjs';

const networkCodes = new Set(['UND_ERR_CONNECT_TIMEOUT', 'ECONNRESET', 'EAI_AGAIN',
  'ETIMEDOUT', 'ECONNREFUSED', 'ENETUNREACH', 'EHOSTUNREACH']);
const diagnosticCodes = new Set([...networkCodes, 'ABORT_ERR', 'ENOTFOUND',
  'ERR_TLS_CERT_ALTNAME_INVALID', 'CERT_HAS_EXPIRED', 'DEPTH_ZERO_SELF_SIGNED_CERT', 'UNABLE_TO_VERIFY_LEAF_SIGNATURE']);
const delays = [2000, 5000];
const attemptMs = 30000;
const supplementalDnsMs = 3000;
const publicHosts = new Set(['api.github.com', 'analytix.top', 'download.analytix.top']);
const nonPublic = new BlockList();
for (const [network, bits] of [
  ['0.0.0.0', 8], ['10.0.0.0', 8], ['100.64.0.0', 10], ['127.0.0.0', 8], ['169.254.0.0', 16],
  ['172.16.0.0', 12], ['192.0.0.0', 24], ['192.0.2.0', 24], ['192.88.99.0', 24], ['192.168.0.0', 16],
  ['198.18.0.0', 15], ['198.51.100.0', 24], ['203.0.113.0', 24], ['224.0.0.0', 3],
]) nonPublic.addSubnet(network, bits);
const dnsName = value => typeof value === 'string' && value.toLowerCase().replace(/\.$/, '');
const failureStages = new WeakMap();

// Aggregate connection attempts may contain different errors. Every branch,
// including an explicit outer code, must permit retry; never cherry-pick one.
function classifyFailure(error, deadline, seen = new Set()) {
  if (!error || typeof error !== 'object' || seen.has(error)) return { code: 'UNKNOWN', retry: false };
  seen.add(error);
  if (deadline.aborted && error === deadline.reason) return { code: 'DEADLINE', retry: true };
  const code = diagnosticCodes.has(error.code) ? error.code
    : error.name === 'AbortError' ? 'ABORTED' : error.name === 'TimeoutError' ? 'TIMEOUT' : 'UNKNOWN';
  if (error.code !== undefined && !networkCodes.has(error.code) && error.code !== 'ABORT_ERR')
    return { code, retry: false };
  if (error.errors !== undefined) {
    if (!Array.isArray(error.errors) || !error.errors.length) return { code: 'UNKNOWN', retry: false };
    const children = [...error.errors, ...(error.cause === undefined ? [] : [error.cause])]
      .map(value => classifyFailure(value, deadline, new Set(seen)));
    return children.every(value => value.retry) && (error.code === undefined || networkCodes.has(error.code))
      ? { code: 'NETWORK_AGGREGATE', retry: true } : { code: 'AGGREGATE_REJECTED', retry: false };
  }
  if (deadline.aborted && error.cause === deadline.reason
      && (error.code === undefined || error.code === 'ABORT_ERR')) return { code: 'DEADLINE', retry: true };
  if (error.name === 'AbortError' || error.name === 'TimeoutError' || error.code === 'ABORT_ERR')
    return { code, retry: false };
  if (error.cause !== undefined) {
    const cause = classifyFailure(error.cause, deadline, seen);
    if (!cause.retry) return cause;
    return { code: networkCodes.has(error.code) ? error.code : cause.code, retry: true };
  }
  return { code, retry: networkCodes.has(error.code) };
}

export async function resolvePublicAddresses(hostname, { signal, fetchImpl = fetch, cloudflare = false } = {}) {
  if (!publicHosts.has(hostname) || !(signal instanceof AbortSignal)) throw new Error('Invalid public DNS request');
  signal.throwIfAborted();
  const url = new URL(cloudflare ? 'https://cloudflare-dns.com/dns-query' : 'https://dns.google/resolve');
  url.searchParams.set('name', hostname);
  url.searchParams.set('type', 'A');
  if (!cloudflare) url.searchParams.set('edns_client_subnet', '0.0.0.0/0');
  const response = await fetchImpl(url.href, { method: 'GET', redirect: 'error', signal,
    headers: { Accept: cloudflare ? 'application/dns-json' : 'application/json', 'User-Agent': 'FundsTrace-public-verifier' } });
  if (!response.ok || response.redirected) throw new Error('Public DNS response is unavailable');
  const document = await response.json();
  const question = document?.Question;
  if (document?.Status !== 0 || document.TC !== false || document.CD !== false
      || !Array.isArray(question) || question.length !== 1 || question[0]?.type !== 1
      || dnsName(question[0].name) !== hostname
      || !Array.isArray(document.Answer)) throw new Error('Invalid public DNS response');
  // Accept only A records reached from the actual question through its CNAME chain.
  const aliases = new Map();
  for (const row of document.Answer) {
    if (row?.type !== 5) continue;
    const name = dnsName(row.name), target = dnsName(row.data);
    if (!name || !target || (aliases.has(name) && aliases.get(name) !== target))
      throw new Error('Invalid public DNS alias');
    aliases.set(name, target);
  }
  let owner = hostname;
  for (let hops = 0; aliases.has(owner); hops++) {
    if (hops >= aliases.size) throw new Error('Invalid public DNS alias cycle');
    owner = aliases.get(owner);
  }
  const records = document.Answer.filter(answer => answer?.type === 1);
  if (!records.length || records.some(answer => dnsName(answer.name) !== owner
      || !isIPv4(answer.data) || nonPublic.check(answer.data))) throw new Error('Invalid public DNS addresses');
  signal.throwIfAborted();
  return [...new Set(records.map(answer => answer.data))].map(address => ({ address, family: 4 }));
}

// The two public CDN hosts have returned routes with different reachability. Interleave their
// addresses before one TLS-verified request. The separate single-provider probes stay independent.
export function fetchPublicDoH(url, options, getImpl = httpsGet, fetchImpl = fetch) {
  const { signal, counts = {} } = options;
  if (!['download.analytix.top', 'analytix.top'].includes(new URL(url).hostname))
    return fetchPublicNative(url, options, getImpl, host => resolvePublicAddresses(host, { signal, fetchImpl }));
  return fetchPublicNative(url, { ...options, counts }, getImpl, async (host, { refresh }) => {
    const extraDeadline = AbortSignal.timeout(supplementalDnsMs);
    const supplement = cloudflare => resolvePublicAddresses(host, {
      signal: AbortSignal.any([signal, extraDeadline]), fetchImpl, cloudflare,
    }).catch(error => {
      signal.throwIfAborted();
      if (!classifyFailure(error, extraDeadline).retry) throw error;
      return [];
    });
    const [google, extra] = await Promise.all([
      refresh ? supplement(false) : resolvePublicAddresses(host, { signal, fetchImpl }),
      supplement(true),
    ]);
    const unique = new Map();
    for (let i = 0; i < Math.max(google.length, extra.length); i++) {
      for (const entry of [google[i], extra[i]]) if (entry) unique.set(entry.address, entry);
    }
    if (!refresh) Object.assign(counts, { googleAddresses: google.length, cloudflareAddresses: extra.length,
      uniqueAddresses: unique.size, tcpTimeouts: 0 });
    return [...unique.values()];
  });
}

// The default uses system DNS. The optional resolver changes only addresses;
// the original URL still owns SNI and certificate verification in both modes.
export async function fetchPublicNative(url, { method, headers, signal, counts }, getImpl = httpsGet, resolveImpl) {
  let stage = 'dns';
  try {
    const started = performance.now();
    const hostname = new URL(url).hostname;
    let addresses = resolveImpl ? await resolveImpl(hostname, { signal }) : undefined;
    signal.throwIfAborted();
    return await new Promise((resolve, reject) => {
      let settled = false;
      const fail = error => { if (!settled) { settled = true; reject(error); } };
      const options = { method, headers, signal, family: 0, autoSelectFamily: true, agent: false,
        rejectUnauthorized: true };
      let offset = 0;
      if (counts?.uniqueAddresses > 1) {
        // Node closes every non-final TCP attempt after 250 ms by default. Divide half of the
        // remaining budget among them, respecting Node's 10 ms minimum and the original signal.
        const remainingMs = () => attemptMs - (performance.now() - started);
        const tcpLimit = size => Math.max(10, Math.min(1000, Math.floor(remainingMs() / (2 * (size - 1)))));
        counts.addressTimeoutMs = tcpLimit(addresses.length);
        options.autoSelectFamilyAttemptTimeout = counts.addressTimeoutMs;

        // autoSelectFamily stops at TCP connect. Keep the single GET pending until TLS succeeds.
        // A TLS stall can advance to unused addresses at most twice.
        counts.tlsTimeouts = 0;
        const agent = new Agent();
        options.agent = agent;
        const connect = agent.createConnection.bind(agent);
        agent.createConnection = (connection, done) => {
          stage = 'tcp';
          const socket = connect({ ...connection, signal });
          const stalled = new Error('Public connection stalled');
          let timer, refresh;
          const countAttempts = () => {
            counts.tcpAttempts = offset + (socket.autoSelectFamilyAttemptedAddresses?.length ?? 1);
          };
          const limitHandshake = () => {
            if (counts.tcpAttempts >= addresses.length || counts.tlsTimeouts === 2) return;
            const budget = Math.min(3000, Math.floor(remainingMs() / 4));
            if (budget > 0) timer = setTimeout(() => socket.destroy(stalled), budget);
          };
          // Node leaves the last TCP address open. Keep it alive during the refresh.
          const refreshAddresses = async () => {
            if (signal.aborted || socket.destroyed || remainingMs() < 2 * supplementalDnsMs) return;
            if (socket.autoSelectFamilyAttemptedAddresses?.length !== addresses.length) return;
            counts.dnsRefreshes = 1;
            const records = await resolveImpl(hostname, { signal, refresh: true });
            if (socket.destroyed || signal.aborted) return;
            const seen = new Set(addresses.map(entry => entry.address));
            const fresh = records.filter(entry => !seen.has(entry.address));
            counts.newAddresses = fresh.length;
            if (!fresh.length || socket.authorized) return;
            addresses = addresses.concat(fresh);
            if (fresh.length > 1) connection.autoSelectFamilyAttemptTimeout = tcpLimit(fresh.length);
            if (stage === 'tcp') socket.destroy(stalled);
            else limitHandshake();
          };
          socket.on('connectionAttemptTimeout', () => {
            counts.tcpTimeouts++;
            // Only the first group can trigger a refresh. Give its last address a full turn.
            if (offset || counts.tcpTimeouts !== addresses.length - 1) return;
            timer = setTimeout(() => {
              refresh = refreshAddresses().catch(error => {
                if (socket.destroyed) return;
                stage = 'dns';
                socket.destroy(error);
              });
            }, counts.addressTimeoutMs);
          });
          socket.once('connect', () => {
            clearTimeout(timer);
            countAttempts();
            stage = 'tls';
            limitHandshake();
          });
          const onError = error => {
            clearTimeout(timer);
            countAttempts();
            if (error !== stalled) return done(error);
            if (signal.aborted) return done(signal.reason);
            if (stage === 'tcp') counts.tcpTimeouts++;
            else counts.tlsTimeouts++;
            offset = counts.tcpAttempts;
            agent.createConnection(connection, done);
          };
          socket.once('error', onError);
          socket.once('secureConnect', async () => {
            clearTimeout(timer);
            // A late TCP success must not hide a malformed or untrusted DNS response.
            if (refresh) await refresh;
            if (socket.errored) return; // onError owns the failure
            if (socket.destroyed) return done(new Error('Public connection closed'));
            socket.off('error', onError);
            stage = 'headers';
            done(null, socket);
          });
        };
      }
      if (addresses) options.lookup = (name, lookupOptions, callback) => {
        if (name !== hostname) return callback(new Error('Invalid public DNS hostname'));
        if (lookupOptions.all) callback(null, addresses.slice(offset));
        else callback(null, addresses[offset].address, addresses[offset].family);
      };
      const request = getImpl(url, options, response => {
        stage = 'body';
        response.on('error', fail);
        if (!Number.isInteger(response.statusCode) || response.statusCode < 200 || response.statusCode >= 300) {
          stage = 'headers';
          fail(new Error('Public release metadata is unavailable'));
          response.destroy();
          return;
        }
        const chunks = [];
        response.on('data', chunk => chunks.push(Buffer.from(chunk)));
        response.on('end', () => {
          if (settled) return;
          settled = true;
          resolve(new Response(Buffer.concat(chunks)));
        });
      });
      if (!options.agent) request.on('socket', socket => {
        if (addresses || isIPv4(hostname)) stage = 'tcp';
        socket.once('lookup', error => { if (!error) stage = 'tcp'; });
        socket.once('connect', () => { stage = 'tls'; });
        socket.once('secureConnect', () => { stage = 'headers'; });
      });
      request.on('error', fail);
    });
  } catch (error) {
    if (error && typeof error === 'object') failureStages.set(error, stage);
    throw error;
  }
}

export async function verifyPublic({ expectedTag = process.env.EXPECTED_TAG, run = process.env.GITHUB_RUN_ID,
  expectedSha512 = process.env.FUNDS_TRACE_INSTALLER_SHA512,
  fetchImpl = fetch, nativeFetchImpl = fetchPublicNative,
  dohFetchImpl = fetchPublicDoH,
  wait = sleep, report = value => console.log(JSON.stringify(value)) } = {}) {
  const endpoints = [
    { label: 'github', url: 'https://api.github.com/repos/Eysn0130/FundsTrace/releases/latest' },
    { label: 'site', url: `https://analytix.top/fundstrace/latest.yml?verify=${run}` },
    { label: 'download', url: `https://download.analytix.top/releases/windows/site/fundstrace/latest.yml?verify=${run}` },
  ];
  const strategies = [['fetch', fetchImpl], ['https-system', nativeFetchImpl], ['https-doh', dohFetchImpl]];
  const operation = new AbortController();
  const requests = endpoints.map(async ({ label, url }) => {
    for (let attempt = 1; attempt <= strategies.length; attempt++) {
      operation.signal.throwIfAborted();
      const [transport, request] = strategies[attempt - 1];
      const deadline = AbortSignal.timeout(attemptMs);
      const signal = AbortSignal.any([deadline, operation.signal]);
      const counts = transport === 'https-doh' ? {} : undefined;
      let stage = 'request';
      try {
        const response = await request(url, { method: 'GET',
          headers: { Accept: 'application/json', 'User-Agent': 'FundsTrace-public-verifier' },
          redirect: 'error', signal, ...(counts && { counts }) });
        stage = 'headers';
        if (!response.ok || response.redirected) throw new Error('Public release metadata is unavailable');
        stage = 'body';
        const document = await response.json();
        signal.throwIfAborted();
        report({ endpoint: label, attempt, transport, stage, event: 'json-read', ...counts });
        return document;
      } catch (error) {
        if (operation.signal.aborted) throw error;
        const failure = classifyFailure(error, deadline);
        report({ endpoint: label, attempt, transport, stage: failureStages.get(error) || stage, code: failure.code, ...counts });
        if (!failure.retry || attempt === strategies.length) {
          operation.abort(new DOMException('Public verification stopped', 'AbortError'));
          throw error;
        }
        await wait(delays[attempt - 1], undefined, { signal: operation.signal });
      }
    }
  });
  let github, documents;
  try {
    [github, ...documents] = await Promise.all(requests);
  } catch (error) {
    operation.abort(new DOMException('Public verification stopped', 'AbortError'));
    await Promise.allSettled(requests);
    throw error;
  }
  const latest = selectRelease(github);
  for (const document of documents) {
    const value = validateCurrent(document);
    // Standalone metadata checks have no installer bytes. Require both endpoints to agree in that case.
    if (expectedSha512 === undefined) expectedSha512 = value.sha512;
    if (value.sha512 !== expectedSha512) throw new Error('Public installer SHA-512 mismatch');
    if (`v${value.version}` !== expectedTag || value.version !== latest.version
        || value.githubReleaseId !== latest.releaseId || value.githubAssetId !== latest.asset.id
        || value.checksumSha256 !== latest.asset.digest.slice(7) || value.files[0].size !== latest.asset.size
        || value.releaseDate !== latest.releaseDate || value.releaseNotes !== latest.releaseNotes)
      throw new Error('Public version, installer or release notes differ from GitHub');
  }
  return latest;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    if (process.env.GITHUB_WORKFLOW_REF?.includes('/.github/workflows/domestic-downloads.yml@')
        && !process.env.FUNDS_TRACE_INSTALLER_SHA512) throw new Error('Missing published installer SHA-512');
    const latest = await verifyPublic();
    console.log(`Public FundsTrace ${latest.version} version, installer and release notes verified from metadata`);
  } catch {
    console.error('Public FundsTrace metadata verification failed; inspect the fixed endpoint diagnostics.');
    process.exitCode = 1;
  }
}
