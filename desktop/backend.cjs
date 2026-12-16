'use strict';

const { spawn } = require('node:child_process');
const http = require('node:http');
const { randomBytes } = require('node:crypto');
const { HEADER } = require('./host-policy.cjs');

function verifyHealth(port, token, timeout = 3000) {
  return new Promise((resolve, reject) => {
    const req = http.get({ hostname: '127.0.0.1', port, path: '/__desktop/health', headers: { [HEADER]: token }, timeout }, response => {
      let body = '';
      response.on('data', chunk => { body += chunk; if (body.length > 4096) req.destroy(new Error('Invalid backend health')); });
      response.on('end', () => {
        try {
          const value = JSON.parse(body);
          if (response.statusCode !== 200 || value.protocol !== 1 || value.service !== 'FundsTrace' || value.ready !== true) throw new Error('Invalid backend health');
          resolve();
        } catch { reject(new Error('Backend identity check failed')); }
      });
    });
    req.on('timeout', () => req.destroy(new Error('Backend health timed out')));
    req.on('error', () => reject(new Error('Backend health unavailable')));
  });
}

// A backend still preparing its database (an upgraded case library can take
// minutes) reports {"protocol":1,"starting":true} every few seconds. Each
// report restarts the stall timer; the total startup is still bounded.
function isStartingReport(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value) && value.protocol === 1 && value.starting === true
    && Object.keys(value).length === 2;
}

// The backend reads one line of at most 4096 characters, its newline included. The models' paths come from the user's
// profile, so a very long profile could exceed it: then the backend starts without local models (runtime_absent).
const BOOTSTRAP_LIMIT = 4096;
// The knowledge base's paths (config.knowledge) are optional the same way: without them it runs without an engine.
function bootstrapLine(bootstrap, modelRuntime, knowledge) {
  let value = bootstrap;
  for (const extra of [modelRuntime === undefined ? undefined : { modelRuntime }, knowledge]) {
    if (extra === undefined) continue;
    const next = { ...value, ...extra };
    if ([...JSON.stringify(next)].length + 1 <= BOOTSTRAP_LIMIT) value = next;
  }
  return JSON.stringify(value);
}

function startBackend(config, { spawnProcess = spawn, health = verifyHealth, readyTimeout = 65000, startupLimit = 1200000, stopTimeout = 12000, onExit = () => {}, onStarting = () => {} } = {}) {
  const token = randomBytes(32).toString('hex');
  const child = spawnProcess(config.command, config.args, { cwd: config.cwd, env: config.env, shell: false, windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'] });
  let stopped = false, exited = false, stopPromise, exitResolve;
  const didExit = new Promise(resolve => { exitResolve = resolve; });
  child.stderr.on('data', () => {}); // Drain without exposing process diagnostics or case data.
  child.stdin.on('error', () => {});
  child.on('exit', () => { exited = true; exitResolve(); if (!stopped) onExit(); });
  function stop() {
    if (stopPromise) return stopPromise;
    stopped = true;
    stopPromise = (async () => {
      if (exited) return true;
      child.stdin.end();
      let timer;
      const timeout = new Promise(resolve => { timer = setTimeout(resolve, stopTimeout); });
      await Promise.race([didExit, timeout]); clearTimeout(timer);
      const graceful = exited;
      if (!exited) { child.kill();
        const forceTimer = setTimeout(() => { if (!exited) child.kill('SIGKILL'); }, 1000);
        let finalTimer;
        await Promise.race([didExit, new Promise(resolve => { finalTimer = setTimeout(resolve, 1500); })]); clearTimeout(forceTimer); clearTimeout(finalTimer);
      }
      return graceful;
    })();
    return stopPromise;
  }
  const ready = new Promise((resolve, reject) => {
    let buffer = '', settled = false, announced = false;
    let timer = setTimeout(() => fail('FundsTrace backend startup timed out'), readyTimeout);
    const limit = setTimeout(() => fail('FundsTrace backend startup timed out'), startupLimit);
    function fail(message) { if (settled) return; settled = true; clearTimeout(timer); clearTimeout(limit); void stop(); reject(new Error(message)); }
    child.on('error', () => fail('FundsTrace backend could not start'));
    child.on('exit', () => fail('FundsTrace backend stopped before readiness'));
    child.stdout.on('data', chunk => {
      if (settled) return;
      buffer += chunk.toString('utf8');
      // Nothing may follow the readiness line.
      if (announced) { if (buffer.trim()) fail('FundsTrace backend returned invalid readiness'); return; }
      let newline;
      while ((newline = buffer.indexOf('\n')) >= 0) {
        if (newline > 4096) { fail('FundsTrace backend returned invalid readiness'); return; }
        const line = buffer.slice(0, newline); buffer = buffer.slice(newline + 1);
        let value;
        try { value = JSON.parse(line); } catch { fail('FundsTrace backend returned invalid readiness'); return; }
        if (isStartingReport(value)) {
          clearTimeout(timer); timer = setTimeout(() => fail('FundsTrace backend startup timed out'), readyTimeout);
          try { onStarting(); } catch { /* Progress display never affects startup. */ }
          continue;
        }
        if (buffer.trim() || value === null || typeof value !== 'object' || Array.isArray(value) || value.protocol !== 1 || !Number.isInteger(value.port) || value.port < 1 || value.port > 65535 || Object.keys(value).some(key => !['protocol', 'port'].includes(key))) { fail('FundsTrace backend returned invalid readiness'); return; }
        announced = true;
        // Only the child-held endpoint is checked; never discover or reuse a known port.
        health(value.port, token).then(() => {
          if (settled || stopped || exited) return;
          settled = true; clearTimeout(timer); clearTimeout(limit);
          resolve({ origin: `http://127.0.0.1:${value.port}`, token });
        }, () => fail('FundsTrace backend identity check failed'));
        return;
      }
      if (buffer.length > 4096) fail('FundsTrace backend returned invalid readiness');
    });
    const bootstrap = { protocol: 1, token, dataDir: config.dataDir, synthetic: config.synthetic };
    if (Object.hasOwn(config, 'modelTrial')) bootstrap.modelTrial = config.modelTrial;
    if (Object.hasOwn(config, 'referenceReviewScopeFile')) bootstrap.referenceReviewScopeFile = config.referenceReviewScopeFile;
    child.stdin.write(`${bootstrapLine(bootstrap, config.modelRuntime, config.knowledge)}\n`);
  });
  return { ready, stop };
}

module.exports = { BOOTSTRAP_LIMIT, bootstrapLine, startBackend, verifyHealth };
