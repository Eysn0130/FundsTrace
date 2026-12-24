'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const models = require('../models.cjs');

// Run the installed journey's decision and probes without starting an application.
const source = fs.readFileSync(path.join(__dirname, '../harness/tests/installed-model-journey.mjs'), 'utf8');
const begin = source.indexOf("console.log('FTQA memory MiB'");
const end = source.indexOf("phase('passed');", begin);
assert.ok(begin > 0 && end > begin);
const journey = vm.compileFunction(`return (async () => { ${source.slice(begin, end)} })()`,
  ['process', 'os', 'assert', 'console', 'phase', 'start', 'stop', 'panel', 'state', 'snapshot',
    'evaluate', 'fs', 'path', 'root']);

function fixture({ memory = 8 * 2 ** 30, accept, visibleSwitch = false, created = false, saved = false } = {}) {
  const calls = [], phases = [];
  const service = models.modelService({ totalMemory: 8 * 2 ** 30, enabled: true });
  const electron = {
    contextBridge: { exposeInMainWorld(name, bridge) { window[name] = bridge; } },
    ipcRenderer: { on() {}, invoke(channel, action) {
      assert.equal(channel, 'funds-trace:models');
      calls.push(action);
      return action === accept ? { phase: 'idle' } : service.action(action);
    } },
  };
  const window = { addEventListener() {} };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../preload.cjs'), 'utf8'), {
    window, require(name) { assert.equal(name, 'electron'); return electron; },
  });
  const document = {
    querySelector: () => ({ innerText: '本机内存不足 16 GB，智能判断（2+1）不启用。' }),
    querySelectorAll: selector => [{ getClientRects: () => visibleSwitch && /input|switch/.test(selector) ? [1] : [] }],
  };
  const disk = {
    async lstat() { if (!created) throw Object.assign(new Error(), { code: 'ENOENT' }); return {}; },
    async readFile() { return JSON.stringify(saved ? { fund_model_auto: '0' } : {}); },
  };
  const run = (...args) => journey({ argv: ['node', 'journey', ...args], env: { APPDATA: 'synthetic' } },
    { totalmem: () => memory }, assert, { log() {} }, value => phases.push(value), () => phases.push('start'),
    () => phases.push('stop'), () => {}, service.snapshot(), () => service.snapshot(),
    expression => vm.runInNewContext(expression, { window, document }), disk, path, 'synthetic-models');
  return { run, calls, phases };
}

test('the low-memory installed check probes all five Main actions via preload and never qualifies the full job', async () => {
  const low = fixture();
  await low.run('--low-memory-only');
  assert.deepEqual(low.calls, ['start', 'pause', 'import', 'auto-on', 'auto-off']);
  assert.equal(low.phases.at(-1), 'low-memory-only passed');
  const full = fixture();
  await assert.rejects(full.run(), /low-memory/);
  assert.deepEqual(full.calls, low.calls);
  const supported = fixture({ memory: 14 * 2 ** 30 });
  await assert.rejects(supported.run('--low-memory-only'), /low-memory/);
  assert.ok(!supported.phases.includes('start'));
});

test('a visible switch, accepted action, model directory or saved switch fails low-memory acceptance', async () => {
  for (const accept of ['start', 'pause', 'import', 'auto-on', 'auto-off']) {
    const profile = fixture({ accept });
    await assert.rejects(profile.run('--low-memory-only'), { code: 'ERR_ASSERTION' });
    assert.equal(profile.calls.at(-1), accept);
  }
  for (const failure of [{ visibleSwitch: true }, { created: true }, { saved: true }])
    await assert.rejects(fixture(failure).run('--low-memory-only'), { code: 'ERR_ASSERTION' });
});

// Replay the real installed checks from the end of the download to the
// offline import. The fourth file is for search, not a fourth decision role.
const restore = vm.compileFunction(
  'return (async () => {' + source.slice(source.indexOf('for(const file of files)await verify(file)'),
    source.indexOf('await checkFrozenBackend();')) + '})();',
  ['assert', 'files', 'first', 'verify', 'phase', 'stop', 'path', 'fs', 'root', 'local',
    'start', 'until', 'snapshot', 'state', 'panel', 'choose', 'evaluate']);

test('the installed journey verifies all four downloads, one absent file and a complete offline restore', async () => {
  const files = require('../model-manifest.json').files;
  const first = files[0], local = path.join('models', first.name);
  assert.equal(files.length, 4);
  async function replay({ remaining = 3, restored = 4, total = 4 } = {}) {
    const state = { phase: 'ready', ready: 4, total, auto: false };
    const verified = [];
    const disk = {
      mkdtemp: async () => 'offline',
      async rename(from, to) {
        assert.equal(from, local);
        assert.equal(to, path.join('offline', first.name));
        Object.assign(state, { phase: 'paused', ready: remaining });
      },
    };
    const noop = () => {};
    await restore(assert, files, first, file => verified.push(file.id), noop, noop, path,
      disk, 'models', local, noop, async check => assert.ok(await check(), 'state never reached'),
      async () => state, state, noop, async selected => {
        assert.equal(selected, path.join('offline', first.name));
        Object.assign(state, { phase: 'ready', ready: restored, importCode: 'IMPORTED' });
      }, async () => true);
    assert.deepEqual(verified, [...files.map(file => file.id), first.id]);
  }
  await replay();
  for (const wrong of [{ remaining: 2 }, { restored: 3 }, { total: 3 }])
    await assert.rejects(replay(wrong), { code: 'ERR_ASSERTION' });
});

// Exercise the same CDP evaluations and process checks as the installed run,
// with only the API replies and the native observations supplied by this test.
const frozen = vm.compileFunction(
  source.slice(source.indexOf('async function checkFrozenBackend()'), source.indexOf('async function run()'))
    .replace('import.meta.url', '"file:///synthetic/installed-model-journey.mjs"') + '\nreturn checkFrozenBackend();',
  ['assert', 'phase', 'evaluate', 'until', 'console', 'execFile', 'promisify', 'fileURLToPath',
    'child', 'install', 'root', 'path', 'files', 'os']);

const GIB = 2 ** 30;

function installedPreview(reviewed, memory = 32 * GIB) {
  const install = 'C:\\SYN 安装\\FTModelTest', root = 'C:\\SYN 用户\\FundsTrace\\models';
  const files = require('../model-manifest.json').files;
  const revision = 'af'.repeat(16);
  const direction = {
    position: 'a:0:1:c3', field: 'direction', column: 3, status: 'suggested',
    basis: 'model_header_choice', admission: 'confirm_required', scope: { preview_revision: revision },
    first: [
      { model: 'd1-2b', choice: 'direction', confidence_bucket: '0_75_0_90' },
      { model: 'd3-nano', choice: 'direction', confidence_bucket: reviewed ? 'lt_0_75' : 'ge_0_95' },
    ],
    gate: { threshold: '0.75' }, material_counts: reviewed ? { review_asked: 1 } : {},
    review: reviewed ? { model: 'qwen35-9b', choice: 'direction' } : null,
  };
  const reply = {
    revision, pending: 0, planned: true, decisions: [direction],
    questions: [
      { position: direction.position, field: 'C3', column: 3, state: 'decided', reason: null },
      ...['counter_account', 'counter_name'].map(field => ({
        position: 'a:0:1:' + field, field, column: null, state: 'undecided', reason: 'field_rule_only',
      })),
    ],
  };
  // Under 24 GiB the two first-answer models are stopped before the review model loads.
  const loaded = reviewed && memory < 24 * GIB ? files.slice(2, 3) : files.slice(0, reviewed ? 3 : 2);
  const observed = loaded.map(({id, name}, index) => ({
    pid: 300 + index, parent: 222, alias: id, weight: path.win32.join(root, name),
  })).reverse();
  const evidence = { backend: 222, servers: observed };
  const stats = { case_id: '1', flows: 0, batches: 0, amount_total: '0.00' };
  const calls = [];
  async function fetch(url, options) {
    calls.push(url);
    let value;
    if (url === '/api/v1/cases/1/stats') value = stats;
    else if (url === '/api/v1/cases/1/imports/preview') {
      assert.equal(options.method, 'POST');
      assert.equal(await options.body.get('file').text(),
        '交易时间,交易金额,标记,账号,对方\n2026-01-01 10:00:00,100.25,J,SYN-A,SYN-B\n\n2026-01-01 10:05:00,22.50,D,SYN-A,SYN-C\n2026-01-01 10:07:00,3.00,J,SYN-A,\n2026-01-01 10:09:00,4.00,D,SYN-A,SYN-D\n');
      value = { import_id: 'synthetic', column_questions: 3, ready_evidence: { revision } };
    } else {
      assert.equal(url, '/api/v1/cases/1/imports/synthetic/column-decisions?revision=' + revision);
      value = calls.length === 3 ? { ...reply, questions: [], decisions: [], planned: false } : reply;
    }
    return { ok: true, status: 200, json: () => value };
  }
  const evaluate = async expression => structuredClone(await vm.runInNewContext(expression, { fetch, File, FormData }));
  const until = async read => await read() || await read();
  const inspect = async (command, args) => {
    assert.equal(command, 'pwsh');
    assert.ok(args.includes('/synthetic/installed-model-modules.ps1'));
    assert.deepEqual(args.slice(-2), ['-OwnerProcess', '111']);
    calls.push('native');
    return { stdout: JSON.stringify(evidence) };
  };
  const run = () => frozen(assert, () => {}, evaluate, until, { log() {} }, inspect, fn => fn, url => url.pathname,
    { pid: 111 }, install, root, path.win32, files, { totalmem: () => memory });
  return { run, calls, reply, direction, evidence, stats };
}

test('the original preview requires two first roles or those two and a matching independent review', async () => {
  for (const reviewed of [false, true]) {
    const check = installedPreview(reviewed);
    await check.run();
    assert.equal(check.calls.at(-1), 'native');
    assert.equal(check.calls.filter(value => value.endsWith('/stats')).length, 2);
    assert.equal(check.calls.filter(value => value.includes('column-decisions')).length, 2);
  }
});

test('a missing or inconsistent direction proposal never qualifies either installed route', async () => {
  for (const defect of [
    c => { c.reply.decisions = []; },
    c => c.reply.decisions.push(c.direction),
    c => { c.direction.admission = 'auto'; },
    c => { c.direction.column = 4; },
    c => { c.direction.status = 'frozen'; },
    c => { c.direction.scope.preview_revision = 'stale'; },
    c => { c.reply.questions[0].state = 'undecided'; },
    c => { c.reply.questions[1].reason = 'review_timeout'; },
    c => { c.direction.first[1].model = 'd1-2b'; },
    c => { c.direction.first[0].choice = 'NEW'; },
    c => { c.direction.first[0].confidence_bucket = 'unknown'; },
    c => { c.direction.first[0].confidence_bucket = 'lt_0_75'; },
    c => { c.direction.review = null; },
    c => { c.direction.review.choice = 'NONE'; },
    c => { c.direction.review.model = 'd3-nano'; },
    c => { c.direction.material_counts.review_asked = 0; },
    c => { c.direction.first[1].confidence_bucket = 'ge_0_95'; },
    c => { c.stats.flows = 1; },
  ]) {
    const check = installedPreview(true);
    defect(check);
    await assert.rejects(check.run(), { code: 'ERR_ASSERTION' }, String(defect));
    assert.ok(!check.calls.includes('native'));
  }
});

test('installed process roles and weights must match the receipt and share one backend', async () => {
  for (const defect of [
    e => e.servers.pop(),
    e => e.servers.shift(),
    e => { e.servers[1].pid = e.servers[0].pid; },
    e => { e.servers[1].parent = 333; },
    e => { e.servers[1].alias = 'd1-2b'; },
    e => { e.servers[1].weight = e.servers[0].weight; },
    e => { e.servers[0].weight = 'C:\\other\\Qwen3.5-9B-Q4_K_M.gguf'; },
  ]) {
    const check = installedPreview(true);
    defect(check.evidence);
    await assert.rejects(check.run(), { code: 'ERR_ASSERTION' }, String(defect));
  }
  const extra = installedPreview(false);
  extra.evidence.servers = installedPreview(true).evidence.servers;
  await assert.rejects(extra.run(), { code: 'ERR_ASSERTION' });
});

test('under 24 GiB the installed check expects one model group at a time', async () => {
  // After a review only Qwen is loaded; without one, the two first-answer models.
  await installedPreview(true, 16 * GIB).run();
  await installedPreview(false, 16 * GIB).run();
  // The three together on such a machine are a defect, and so is a first-answer model left beside Qwen.
  const together = installedPreview(true, 16 * GIB);
  together.evidence.servers = installedPreview(true).evidence.servers;
  await assert.rejects(together.run(), { code: 'ERR_ASSERTION' });
  // At 24 GiB and above the three stay together.
  await installedPreview(true, 24 * GIB).run();
  const alone = installedPreview(true, 24 * GIB);
  alone.evidence.servers = installedPreview(true, 16 * GIB).evidence.servers;
  await assert.rejects(alone.run(), { code: 'ERR_ASSERTION' });
});

test('the Windows probe checks the owned executable, CPU command and all model DLLs including Qwen',
  { skip: process.platform !== 'win32' }, () => {
    const { spawnSync } = require('node:child_process');
    // All process/module data are synthetic. No application or server is launched.
    const command = String.raw`
      $ErrorActionPreference = 'Stop'
      $app = Join-Path $env:RUNNER_TEMP 'FTModelTest'
      $lib = Join-Path $app 'resources\llama'
      $program = Join-Path $lib 'funds-trace-llama-server.exe'
      function Get-Process($Id,$Name) {
          if ($Id -eq 111) { return @{ Path = Join-Path $app 'FundsTrace.exe' } }
          if ($Name -ne 'funds-trace-llama-server') { throw 'Unexpected lookup' }
          foreach ($n in 300..302) {
              $loaded = foreach ($dll in 'msvcp140.dll','vcruntime140.dll','vcruntime140_1.dll','libomp.dll','llama.dll','ggml.dll') {
                  if ($bad -eq 'missing' -and $n -eq 302 -and $dll -eq 'libomp.dll') { continue }
                  $folder = if ($bad -eq 'library' -and $n -eq 302 -and $dll -eq 'ggml.dll') { $app } else { $lib }
                  [pscustomobject]@{ ModuleName=$dll; FileName=Join-Path $folder $dll }
              }
              $image = if ($bad -eq 'image' -and $n -eq 302) { "$app\server.exe" } else { $program }
              [pscustomobject]@{ Id=$n; Path=$image; Modules=$loaded }
          }
      }
      function Get-CimInstance($ClassName,$Filter,$Property) {
          if ($Filter -eq "ParentProcessId=111 AND Name='funds-trace-backend.exe'") {
              return @{ ProcessId=222; ExecutablePath=Join-Path $app 'resources\backend\funds-trace-backend.exe' }
          }
          $n = [int]($Filter -replace '^ProcessId=','')
          $role = @('d1-2b','d3-nano','qwen35-9b')[$n-300]
          $argsLine = '"{0}" --model "C:\SYN weights\{1}.gguf" --alias {1} --port 5000 --threads 4 --host 127.0.0.1 --offline --no-webui --no-slots --parallel 1 --no-cache-prompt --cache-ram 0 --ctx-checkpoints 32 --fit off --ctx-size 8192 --gpu-layers 0 --device none --log-disable' -f $program,$role
          if ($n -eq 302 -and $bad -ne 'short') { $argsLine = $argsLine.Replace('--ctx-size 8192','--ctx-size 32768') }
          if ($n -eq 300 -and $bad -eq 'wide') { $argsLine = $argsLine.Replace('--ctx-size 8192','--ctx-size 32768') }
          if ($n -ne 302) { $argsLine += ' --batch-size 8192 --ubatch-size 8192' }
          if ($bad -eq 'first-workers' -and $n -eq 300) { $argsLine = $argsLine.Replace('--threads 4', '--threads 8') }
          if ($bad -eq 'first-batch' -and $n -eq 300) { $argsLine = $argsLine.Replace('--threads 4', '--threads-batch 4 --threads 4') }
          if ($n -eq 302 -and $bad -ne 'no-batch') { $argsLine = $argsLine.Replace('--threads 4', '--threads-batch 8 --threads 4') }
          if ($bad -eq 'wrong-workers' -and $n -eq 302) { $argsLine = $argsLine.Replace('-batch 8','-batch 7') }
          if ($bad -eq 'writes-with-eight' -and $n -eq 302) { $argsLine = $argsLine.Replace('--threads 4','--threads 8') }
          if ($bad -eq 'alias' -and $n -eq 302) { $argsLine += ' --alias d1-2b' }
          $parent = if ($bad -eq 'parent' -and $n -eq 302) { 333 } else { 222 }
          return @{ ParentProcessId=$parent; CommandLine=$argsLine }
      }
      foreach ($bad in 'missing','library','image','alias','parent','short','wide','first-workers','first-batch','no-batch','wrong-workers','writes-with-eight') {
          try { $null = & $env:FT_SYN_SCRIPT -OwnerProcess 111 } catch { continue }
          throw 'Invalid observation accepted'
      }
      $bad = ''
      & $env:FT_SYN_SCRIPT -OwnerProcess 111
    `;
    const result = spawnSync('pwsh.exe', ['-NoProfile', '-NonInteractive', '-Command', command], {
      env: { ...process.env, RUNNER_ENVIRONMENT: 'github-hosted', GITHUB_ACTIONS: 'true',
        RUNNER_TEMP: 'C:\\SYN runner', FT_SYN_SCRIPT: path.resolve(__dirname, '../harness/tests/installed-model-modules.ps1') },
      encoding: 'utf8', timeout: 30000, windowsHide: true,
    });
    assert.equal(result.status, 0, result.stderr);
    const { backend, servers } = JSON.parse(result.stdout);
    assert.equal(backend, 222);
    assert.deepEqual(servers.map(s => s.alias), ['d1-2b', 'd3-nano', 'qwen35-9b']);
    assert.equal(servers[2].weight, 'C:\\SYN weights\\qwen35-9b.gguf');
  });

test('the installed verifier rejects missing, truncated and same-size corrupt weights', async t => {
  const root = fs.mkdtempSync(path.join(require('node:os').tmpdir(), 'ft-weights-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const { createHash } = require('node:crypto');
  const verify = vm.compileFunction(source.slice(source.indexOf('async function verify(file)'),
    source.indexOf('async function progress()')) + 'return verify;',
    ['fs', 'path', 'root', 'assert', 'createHash', 'createReadStream'])(
    fs.promises, path, root, assert, createHash, fs.createReadStream);
  const file = { name: 'fixture.gguf', bytes: 3, sha256: createHash('sha256').update('abc').digest('hex') };
  await assert.rejects(verify(file), { code: 'ENOENT' });
  for (const content of ['ab', 'abd']) {
    fs.writeFileSync(path.join(root, file.name), content);
    await assert.rejects(verify(file), { code: 'ERR_ASSERTION' });
  }
  fs.writeFileSync(path.join(root, file.name), 'abc');
  await verify(file);
});
