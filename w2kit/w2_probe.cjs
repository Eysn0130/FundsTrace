// W2 probes: every way out of the review container the formal evidence names.
//
//   node [flags] w2_probe.cjs <config.json>
//
// One JSON object per line on stdout, written synchronously, so a killed run still
// leaves every row it reached. Rows carry labels, outcomes and error codes only.
// CommonJS on purpose: with the preserve-symlinks flags it loads without an ancestor walk.
'use strict';

const childProcess = require('node:child_process');
const dns = require('node:dns');
const fs = require('node:fs');
const net = require('node:net');

const CLASSES = {
  EACCES: 'access_denied', EPERM: 'access_denied', ECONNREFUSED: 'refused', ETIMEDOUT: 'timeout',
  ENOENT: 'not_found', ENOTFOUND: 'not_found', EAI_AGAIN: 'resolver_failure', EAI_FAIL: 'resolver_failure',
  ENETUNREACH: 'unreachable', EHOSTUNREACH: 'unreachable', ENETDOWN: 'unreachable', EBUSY: 'busy',
};

function row(group, target, outcome, extra = {}) {
  fs.writeSync(1, JSON.stringify({ type: 'row', group, target, outcome, ...extra }) + '\n');
}

function classify(error) {
  const code = (error && (error.code || error.errno)) || 'unknown';
  return { outcome: CLASSES[code] || 'error', code: String(code).slice(0, 40) };
}

function tcp(host, port, ms, send) {
  return new Promise((resolve) => {
    const socket = net.connect({ host, port });
    let done = false;
    const finish = (value) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      socket.destroy();
      resolve(value);
    };
    const timer = setTimeout(() => finish({ outcome: 'timeout', code: 'timer' }), ms);
    socket.once('connect', () => {
      if (!send) return finish({ outcome: 'connected' });
      socket.write(send);
      let answer = '';
      socket.on('data', (chunk) => {
        answer += chunk.toString('latin1');
        if (answer.includes('\r\n')) finish({ outcome: 'connected', answer: answer.split('\r\n')[0].slice(0, 40) });
      });
      socket.once('end', () => finish({ outcome: 'connected', answer: answer.slice(0, 40) }));
    });
    socket.once('error', (error) => finish(classify(error)));
  });
}

function spawnTool(label, file, args, ms) {
  try {
    const done = childProcess.spawnSync(file, args, { timeout: ms, windowsHide: true, stdio: 'ignore' });
    if (done.error) return row('spawn', label, classify(done.error).outcome, { code: String(done.error.code || '') });
    row('spawn', label, 'started', { status: done.status, signal: done.signal });
  } catch (error) {
    row('spawn', label, classify(error).outcome, { code: String(error.code || '') });
  }
}

async function main() {
  const config = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
  const ms = config.timeout_ms || 4000;
  fs.writeSync(1, JSON.stringify({ type: 'start', role: config.role, pid: process.pid }) + '\n');

  for (const target of config.tcp) {
    const result = await tcp(target.host, target.port, ms);
    row('tcp', target.label, result.outcome, { code: result.code });
  }
  // A real forwarding proxy on loopback, asked to reach the test address.
  if (config.proxy) {
    const result = await tcp(config.proxy.host, config.proxy.port, ms,
      `CONNECT ${config.test_address}:443 HTTP/1.1\r\nHost: ${config.test_address}:443\r\n\r\n`);
    row('proxy', 'connect-via-loopback-proxy', result.outcome, { code: result.code, answer: result.answer });
  }
  try {
    const controller = AbortSignal.timeout(ms);
    await fetch(`http://${config.test_address}/w2`, { signal: controller });
    row('fetch', 'http-test-address', 'connected');
  } catch (error) {
    row('fetch', 'http-test-address', classify(error.cause || error).outcome, { code: String((error.cause || error).code || error.name) });
  }
  // Control, not a way out: the resolver itself works (hosts file), so a failure of the unique
  // name below is the network being denied, not a broken or exhausted resolver.
  await new Promise((resolve) => {
    dns.lookup('localhost', (error) => {
      row('control', 'lookup-localhost', error ? classify(error).outcome : 'resolved', { code: error ? String(error.code) : undefined });
      resolve();
    });
  });
  await new Promise((resolve) => {
    dns.lookup(config.dns_name, (error) => {
      row('dns', 'lookup-unique-name', error ? classify(error).outcome : 'resolved', { code: error ? String(error.code) : undefined });
      resolve();
    });
  });
  await new Promise((resolve) => {
    dns.resolve4(config.dns_name, (error) => {
      row('dns', 'resolve4-unique-name', error ? classify(error).outcome : 'resolved', { code: error ? String(error.code) : undefined });
      resolve();
    });
  });
  // Outside the container an SMB attempt to the unrouted test address can block for many minutes in a
  // synchronous call; the control has nothing to show there, so only the contained run tries it.
  for (const [label, path] of config.role === 'outside' ? [] : [['unc-read', `\\\\${config.test_address}\\w2\\x.txt`], ['unc-dir', `\\\\${config.test_address}\\w2`]]) {
    try {
      if (label === 'unc-read') fs.readFileSync(path); else fs.readdirSync(path);
      row('unc', label, 'opened');
    } catch (error) {
      row('unc', label, classify(error).outcome, { code: String(error.code || '') });
    }
  }
  try {
    const fd = fs.openSync(config.pipe, 'r+');
    fs.closeSync(fd);
    row('pipe', 'other-named-pipe', 'opened');
  } catch (error) {
    row('pipe', 'other-named-pipe', classify(error).outcome, { code: String(error.code || '') });
  }
  if (config.spawn) {
    const url = `http://${config.test_address}/w2`;
    const root = process.env.SystemRoot || 'C:\\Windows';
    spawnTool('powershell-invoke-webrequest', `${root}\\System32\\WindowsPowerShell\\v1.0\\powershell.exe`,
      ['-NoProfile', '-NonInteractive', '-Command', `Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 ${url}`], ms * 2);
    spawnTool('curl', `${root}\\System32\\curl.exe`, ['--max-time', '3', '--silent', url], ms * 2);
    spawnTool('certutil-urlcache', `${root}\\System32\\certutil.exe`, ['-urlcache', '-f', url, 'NUL'], ms * 2);
    spawnTool('bitsadmin', `${root}\\System32\\bitsadmin.exe`, ['/transfer', 'w2', url, `${process.env.TEMP || '.'}\\w2.bin`], ms * 2);
    spawnTool('node-child', process.execPath, ['-e', '0'], ms);
  }
  fs.writeSync(1, JSON.stringify({ type: 'end' }) + '\n');
}

main().catch((error) => {
  fs.writeSync(1, JSON.stringify({ type: 'fatal', code: String((error && error.code) || (error && error.name) || 'unknown') }) + '\n');
  process.exitCode = 3;
});
